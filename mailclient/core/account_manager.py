"""账户生命周期与工作线程。

每个账户一个 QThread、一条连接、一个 SQLite 文件；线程间只通过 EventBus 通信。
"""

from __future__ import annotations

import json
import logging
import os
import queue
import time
import traceback
from pathlib import Path

from PySide6.QtCore import QThread

from ..providers.base import AuthFailedError, MailProvider
from ..providers.imap_smtp import ImapSmtpProvider
from ..providers.outlook_oauth import OAuthConfigError, OutlookTokenManager
from ..security import credentials
from ..security.proxy import effective_proxy_text
from ..storage.db import Database
from ..sync.engine import SyncEngine
from .account import Account, AccountState
from .events import bus
from .retry import classify

log = logging.getLogger("localmail.manager")

KEEPALIVE_INTERVAL = 300  # 秒


def app_dir() -> Path:
    override = os.environ.get("LOCALMAIL_HOME")
    if override:
        path = Path(override)
    else:
        base = os.environ.get("LOCALAPPDATA") or os.path.expanduser("~")
        path = Path(base) / "LocalMail"
    path.mkdir(parents=True, exist_ok=True)
    return path


class AppConfig:
    def __init__(self, base: Path | None = None):
        self.base = base or app_dir()
        self.path = self.base / "config.json"
        self.accounts: list[Account] = []
        self.proxy: str = ""
        self.initial_limit: int = 500
        self.load_remote_images: bool = False
        self.load()

    def load(self) -> None:
        if not self.path.exists():
            return
        try:
            raw = json.loads(self.path.read_text(encoding="utf-8"))
        except Exception as exc:
            log.error("配置文件损坏 %s: %s", self.path, exc)
            return
        self.proxy = raw.get("proxy", "")
        self.initial_limit = int(raw.get("initial_limit", 500))
        self.load_remote_images = bool(raw.get("load_remote_images", False))
        self.accounts = []
        for item in raw.get("accounts", []):
            try:
                self.accounts.append(Account.from_dict(item))
            except Exception as exc:
                log.warning("跳过无效账户配置: %s", exc)

    def save(self) -> None:
        payload = {
            "proxy": self.proxy,
            "initial_limit": self.initial_limit,
            "load_remote_images": self.load_remote_images,
            "accounts": [a.to_dict() for a in self.accounts],
        }
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
        tmp.replace(self.path)

    def account_dir(self, account_id: str) -> Path:
        path = self.base / "data" / account_id
        path.mkdir(parents=True, exist_ok=True)
        return path


class AccountWorker(QThread):
    """一个账户的执行线程。所有网络操作必须经由 submit 投递到此线程。"""

    def __init__(self, account: Account, config: AppConfig, parent=None):
        super().__init__(parent)
        self.account = account
        self.config = config
        self._queue: queue.Queue = queue.Queue()
        self._stop = False
        self.provider: MailProvider | None = None
        self.engine: SyncEngine | None = None
        self.db: Database | None = None
        self.state = AccountState.DISCONNECTED
        self._last_keepalive = 0.0
        self._reconnect_delay = 2.0
        self.token_manager: OutlookTokenManager | None = None

    # ------------------------------------------------------------ 对外

    def submit(self, fn, *args, **kwargs) -> None:
        self._queue.put((fn, args, kwargs))

    def stop(self) -> None:
        self._stop = True

    @property
    def account_id(self) -> str:
        return self.account.id

    # ------------------------------------------------------------ 状态

    def _set_state(self, state: AccountState, detail: str = "") -> None:
        self.state = state
        bus.account_state_changed.emit(self.account.id, state.value, detail)

    def _build_provider(self) -> MailProvider:
        secret = credentials.load_secret(self.account.id)
        proxy = effective_proxy_text(self.account.proxy, self.config.proxy)
        token_provider = None

        if self.account.preset.needs_oauth:
            self.token_manager = OutlookTokenManager(self.account)
            token_provider = self.token_manager.get_token

        log.info("%s 连接线路：%s", self.account.email, proxy or "直连")

        return ImapSmtpProvider(
            self.account,
            password=secret,
            token_provider=token_provider,
            proxy=proxy,
        )

    def _ensure_connected(self) -> bool:
        if self.provider is not None:
            now = time.time()
            if now - self._last_keepalive < KEEPALIVE_INTERVAL:
                return True
            try:
                if self.provider.keepalive():
                    self._last_keepalive = now
                    return True
            except Exception:
                pass
            log.info("%s 心跳失败，准备重连", self.account.email)
            try:
                self.provider.disconnect()
            except Exception:
                pass
            self.provider = None

        self._set_state(AccountState.CONNECTING)
        for attempt in range(1, 6):
            try:
                provider = self._build_provider()
                provider.connect()
                self.provider = provider
                if self.engine is None:
                    if self.db is None:
                        self.db = Database(self.config.account_dir(self.account.id) / "mail.db")
                    self.engine = SyncEngine(
                        self.account, provider, self.db, initial_limit=self.config.initial_limit
                    )
                else:
                    self.engine.provider = provider
                self._last_keepalive = time.time()
                self._reconnect_delay = 2.0
                self._set_state(AccountState.CONNECTED)
                return True
            except AuthFailedError as exc:
                self._set_state(AccountState.NEEDS_REAUTH, str(exc))
                bus.notify.emit("error", f"{self.account.title} 需要重新授权", str(exc))
                return False
            except OAuthConfigError as exc:
                self._set_state(AccountState.NEEDS_REAUTH, str(exc))
                bus.notify.emit("error", f"{self.account.title} OAuth 配置缺失", str(exc))
                return False
            except Exception as exc:
                err = classify(exc)
                delay = min(self._reconnect_delay * attempt, 60)
                log.warning("%s 连接失败（第 %d 次）：%s", self.account.email, attempt, err)
                self._set_state(AccountState.RECONNECTING, f"{err}；{int(delay)}s 后重试")
                time.sleep(delay)
        self._set_state(AccountState.ERROR, "多次连接失败，请检查网络或代理设置")
        return False

    # ------------------------------------------------------------ 线程主体

    def run(self) -> None:
        if not self._ensure_connected():
            # 保持线程存活；用户点击「刷新」即触发重连
            while not self._stop:
                try:
                    fn, args, kwargs = self._queue.get(timeout=0.5)
                except queue.Empty:
                    continue
                name = getattr(fn, "__name__", "")
                if name in {"retry_connect", "do_sync"}:
                    self.provider = None
                    if self._ensure_connected():
                        if name == "do_sync":
                            try:
                                fn(*args, **kwargs)
                            except Exception as exc:
                                log.warning("重连后同步失败 %s: %s", self.account.email, exc)
                else:
                    bus.notify.emit(
                        "warn", "账户未连接",
                        "请先在设置中确认授权码或网络状态，然后点击「刷新」重试。",
                    )
            return

        while not self._stop:
            try:
                fn, args, kwargs = self._queue.get(timeout=0.5)
            except queue.Empty:
                self._idle()
                continue
            try:
                fn(*args, **kwargs)
            except AuthFailedError as exc:
                self._set_state(AccountState.NEEDS_REAUTH, str(exc))
                bus.notify.emit("error", f"{self.account.title} 需要重新授权", str(exc))
            except Exception as exc:
                log.error("账户任务失败 %s: %s\n%s", self.account.email, exc, traceback.format_exc())
                bus.notify.emit("error", f"{self.account.title} 操作失败", str(exc))
                self._maybe_reconnect(exc)

    def _idle(self) -> None:
        if self.provider is None:
            return
        if time.time() - self._last_keepalive < KEEPALIVE_INTERVAL:
            return
        try:
            ok = self.provider.keepalive()
        except Exception:
            ok = False
        if ok:
            self._last_keepalive = time.time()
        else:
            self._set_state(AccountState.RECONNECTING, "心跳失败，正在重连")
            self.provider = None
            self._ensure_connected()

    def _maybe_reconnect(self, exc: Exception) -> None:
        err = classify(exc)
        if err.__class__.__name__ in {"NetworkError", "ProtocolError"}:
            try:
                if self.provider:
                    self.provider.disconnect()
            except Exception:
                pass
            self.provider = None

    # ------------------------------------------------------------ 供 UI 投递

    def do_sync(self) -> None:
        if not self._ensure_connected() or self.engine is None:
            return
        try:
            self.engine.sync_all()
        except AuthFailedError:
            raise
        except Exception as exc:
            self._maybe_reconnect(exc)
            raise

    def do_fetch_body(self, folder: str, uid: int) -> None:
        if not self._ensure_connected() or self.engine is None:
            return
        self.engine.fetch_body(folder, uid)

    def do_mark_seen(self, folder: str, uid: int, seen: bool) -> None:
        if not self._ensure_connected() or self.engine is None:
            return
        self.engine.mark_seen(folder, uid, seen)

    def do_mark_flagged(self, folder: str, uid: int, flagged: bool) -> None:
        if not self._ensure_connected() or self.engine is None:
            return
        self.engine.mark_flagged(folder, uid, flagged)

    def do_delete(self, folder: str, uid: int) -> None:
        if not self._ensure_connected() or self.engine is None:
            return
        self.engine.delete(folder, uid)

    def do_send(self, draft) -> None:
        if not self._ensure_connected() or self.engine is None:
            return
        self.engine.send(draft)


class AccountManager:
    def __init__(self, config: AppConfig):
        self.config = config
        self.workers: dict[str, AccountWorker] = {}

    @property
    def accounts(self) -> list[Account]:
        return self.config.accounts

    def start(self, autosync: bool = True) -> None:
        for account in self.config.accounts:
            if not account.enabled:
                continue
            self.start_account(account, autosync=autosync)

    def start_account(self, account: Account, autosync: bool = True) -> AccountWorker:
        if account.id in self.workers:
            return self.workers[account.id]
        worker = AccountWorker(account, self.config)
        self.workers[account.id] = worker
        worker.start()
        if autosync:
            worker.submit(worker.do_sync)
        return worker

    def stop_all(self) -> None:
        for worker in list(self.workers.values()):
            worker.stop()
            worker.wait(3000)
            worker = None
        self.workers.clear()

    def get(self, account_id: str) -> AccountWorker | None:
        return self.workers.get(account_id)

    def add_account(self, account: Account, secret: str = "",
                    oauth_cache: str = "") -> AccountWorker:
        self.config.accounts.append(account)
        self.config.save()
        if secret:
            credentials.save_secret(account.id, secret)
        if oauth_cache:
            credentials.save_oauth_state(account.id, {"cache": oauth_cache})
        return self.start_account(account)

    def remove_account(self, account_id: str) -> None:
        worker = self.workers.pop(account_id, None)
        if worker:
            worker.stop()
            worker.wait(3000)
            if worker.db:
                worker.db.close()
        credentials.delete_secret(account_id)
        credentials.delete_oauth_state(account_id)
        self.config.accounts = [a for a in self.config.accounts if a.id != account_id]
        self.config.save()

    def reload_account(self, account_id: str) -> None:
        worker = self.workers.pop(account_id, None)
        if worker:
            worker.stop()
            worker.wait(3000)
            if worker.db:
                worker.db.close()
        account = next((a for a in self.config.accounts if a.id == account_id), None)
        if account:
            self.start_account(account)
