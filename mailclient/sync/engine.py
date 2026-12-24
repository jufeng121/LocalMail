"""增量同步引擎：一个实例对应一个账户，运行在该账户的工作线程内。"""

from __future__ import annotations

import logging
import time

from ..core import events
from ..core.events import bus
from ..providers.base import AuthFailedError, Folder, MailProvider
from ..storage.db import Database
from ..storage.repository import FolderRepository, MessageRepository, OutboxRepository

log = logging.getLogger("localmail.sync")

SYNC_FOLDERS_SPECIAL = ("\\Sent", "\\Drafts")


class SyncEngine:
    def __init__(
        self,
        account,
        provider: MailProvider,
        db: Database,
        initial_limit: int = 500,
        batch: int = 100,
    ):
        self.account = account
        self.provider = provider
        self.db = db
        self.folders = FolderRepository(db)
        self.messages = MessageRepository(db)
        self.outbox = OutboxRepository(db)
        self.initial_limit = initial_limit
        self.batch = batch

    # ------------------------------------------------------------ 文件夹

    def refresh_folders(self) -> list[Folder]:
        folders = self.provider.list_folders()
        for f in folders:
            self.folders.upsert(f)
        bus.folders_changed.emit(self.account.id)
        return folders

    def inbox_name(self, folders: list[Folder]) -> str | None:
        for f in folders:
            if f.name.upper() == "INBOX":
                return f.name
        return folders[0].name if folders else None

    def syncable_folders(self) -> list[str]:
        """收件箱 + 已发送 + 草稿箱。其余按需加载，避免首同步过慢。"""
        try:
            folders = self.refresh_folders()
        except AuthFailedError:
            raise
        except Exception as exc:
            log.warning("刷新文件夹失败 %s: %s", self.account.email, exc)
            folders = self.folders.all()

        names: list[str] = []
        inbox = self.inbox_name(folders)
        if inbox:
            names.append(inbox)
        for f in folders:
            if f.special_use in SYNC_FOLDERS_SPECIAL and f.name not in names:
                names.append(f.name)
        return names

    # ------------------------------------------------------------ 同步

    def sync_folder(self, folder: str, initial: bool = True) -> int:
        """返回本次新增/更新的邮件条数。"""
        try:
            uidvalidity, uidnext, exists = self.provider.folder_state(folder)
        except AuthFailedError:
            raise
        except Exception as exc:
            log.warning("读取文件夹状态失败 %s/%s: %s", self.account.email, folder, exc)
            uidvalidity, uidnext, exists = 0, 0, 0

        stored_uv, last_uid = self.folders.state(folder)

        if stored_uv and uidvalidity and stored_uv != uidvalidity:
            log.info("%s 的 %s UIDVALIDITY 变化，清空缓存", self.account.email, folder)
            self.folders.invalidate(folder)
            stored_uv, last_uid = 0, 0
            bus.notify.emit(
                "warn",
                "文件夹缓存已重建",
                f"{self.account.title} 的「{folder}」服务器编号已变更，正在重新同步。",
            )

        # 历史版本遗留：指针已推进但库中没有任何邮件（HEADER 解析失败导致），必须回退重来
        force_full = False
        if last_uid > 0 and self.messages.count(folder) == 0:
            log.warning(
                "%s 的 %s 同步指针异常（last_uid=%d 但无邮件），已重置为 0",
                self.account.email, folder, last_uid,
            )
            force_full = True
            last_uid = 0
            self.folders.set_state(folder, stored_uv, 0)
            bus.notify.emit(
                "warn", "正在重建邮件缓存",
                f"{self.account.title} · {folder} 之前的同步未取到邮件，已重置并重新拉取。",
            )

        if last_uid == 0 and uidnext > 1 and initial and not force_full:
            last_uid = max(0, uidnext - 1 - self.initial_limit)

        max_uid = (uidnext - 1) if uidnext else 0
        total_target = max(0, max_uid - last_uid) if uidnext else 0
        done = 0
        fetched = 0

        while True:
            batch = self.provider.fetch_headers(folder, last_uid, self.batch)
            if not batch:
                break
            self.messages.upsert_headers(folder, batch)
            fetched += len(batch)
            last_uid = batch[-1].uid
            self.folders.set_state(folder, uidvalidity or stored_uv, last_uid)
            done += len(batch)
            bus.sync_progress.emit(self.account.id, folder, done, total_target or done)
            # UID 并非总是连续（删信会留空洞），不能以"本批不足 batch 条"作为结束条件
            if max_uid and last_uid >= max_uid:
                break

        if uidvalidity:
            self.folders.set_state(folder, uidvalidity, last_uid)

        removed = self.reconcile(folder)
        if fetched:
            bus.headers_synced.emit(self.account.id, folder, fetched)
        log.info(
            "%s 同步 %s 完成：新增 %d，清理 %d，last_uid=%d",
            self.account.email, folder, fetched, removed, last_uid,
        )
        return fetched

    def reconcile(self, folder: str) -> int:
        """删除服务器上已不存在的本地记录。仅在邮件量可控时执行。"""
        local = self.messages.list_uids(folder)
        if not local or len(local) > 5000:
            return 0
        try:
            server = set(self.provider.list_uids(folder))
        except Exception:
            return 0
        if not server:
            return 0
        stale = [uid for uid in local if uid not in server]
        for uid in stale:
            self.messages.delete(folder, uid)
            bus.message_removed.emit(self.account.id, folder, uid)
        return len(stale)

    def sync_all(self) -> int:
        folders = self.syncable_folders()
        total = 0
        for name in folders:
            try:
                total += self.sync_folder(name)
            except AuthFailedError:
                raise
            except Exception as exc:
                log.warning("同步 %s/%s 失败: %s", self.account.email, name, exc)
                bus.notify.emit(
                    "warn", "部分文件夹同步失败", f"{self.account.title} · {name}：{exc}"
                )
        bus.sync_finished.emit(self.account.id)
        return total

    # ------------------------------------------------------------ 正文

    def fetch_body(self, folder: str, uid: int) -> bool:
        cached = self.messages.load_body(folder, uid)
        if cached is not None and (cached.body_text or cached.body_html):
            bus.body_ready.emit(self.account.id, folder, uid)
            return True
        message = self.provider.fetch_message(folder, uid)
        self.messages.save_body(folder, uid, message)
        self.messages.prune_bodies(2000)
        bus.body_ready.emit(self.account.id, folder, uid)
        return True

    # ------------------------------------------------------------ 操作

    def mark_seen(self, folder: str, uid: int, seen: bool) -> None:
        self.provider.set_seen(folder, [uid], seen)
        self.messages.set_seen(folder, uid, seen)

    def mark_flagged(self, folder: str, uid: int, flagged: bool) -> None:
        self.provider.set_flagged(folder, [uid], flagged)
        self.messages.set_flagged(folder, uid, flagged)

    def delete(self, folder: str, uid: int) -> None:
        self.provider.delete(folder, [uid])
        self.messages.delete(folder, uid)
        bus.message_removed.emit(self.account.id, folder, uid)

    def move(self, folder: str, uid: int, target: str) -> None:
        self.provider.move(folder, [uid], target)
        self.messages.delete(folder, uid)
        bus.message_removed.emit(self.account.id, folder, uid)

    # ------------------------------------------------------------ 发送

    def send(self, draft, max_retries: int = 3) -> bool:
        row_id = self.outbox.add(draft)
        for attempt in range(1, max_retries + 1):
            try:
                self.provider.send(draft)
                self.outbox.mark(row_id, "sent")
                # 立刻回读一次已发送，让刚发出的邮件马上出现在列表里
                self._pull_sent_copy()
                bus.send_finished.emit(self.account.id, True, "发送成功")
                return True
            except AuthFailedError:
                self.outbox.mark(row_id, "failed", "认证失败，需重新授权")
                bus.send_finished.emit(self.account.id, False, "认证失败，请在账户设置中重新授权")
                raise
            except Exception as exc:
                count = self.outbox.bump_retry(row_id, str(exc))
                if attempt >= max_retries:
                    self.outbox.mark(row_id, "failed", str(exc))
                    bus.send_finished.emit(self.account.id, False, f"发送失败：{exc}")
                    return False
                wait = min(2 ** attempt, 20)
                bus.notify.emit(
                    "warn", "发送重试中", f"{self.account.title} 第 {count} 次失败，{wait}s 后重试：{exc}"
                )
                time.sleep(wait)
        return False

    def _pull_sent_copy(self) -> None:
        sent = getattr(self.provider, "_sent_folder", None)
        if not sent:
            return
        try:
            self.sync_folder(sent, initial=False)
        except Exception as exc:
            log.warning("发送后回读已发送失败 %s: %s", self.account.email, exc)

    def flush_outbox(self) -> None:
        for row_id, draft in self.outbox.pending():
            try:
                self.provider.send(draft)
                self.outbox.mark(row_id, "sent")
                bus.send_finished.emit(self.account.id, True, "补发成功")
            except Exception as exc:
                self.outbox.bump_retry(row_id, str(exc))
                log.warning("补发失败 %s: %s", self.account.email, exc)
