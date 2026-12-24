"""凭据存储。磁盘只保存 keyring 的引用键，授权码与 token 一律进系统凭据管理器。"""

from __future__ import annotations

import json

try:
    import keyring
    from keyring.errors import KeyringError
except ImportError:  # pragma: no cover
    keyring = None

    class KeyringError(Exception):
        pass


SERVICE = "LocalMail"


class CredentialError(Exception):
    pass


def _require_backend() -> None:
    if keyring is None:
        raise CredentialError("未安装 keyring，无法安全保存凭据。请执行 pip install keyring")
    try:
        backend = keyring.get_keyring()
    except Exception as exc:  # pragma: no cover
        raise CredentialError(f"系统凭据管理器不可用：{exc}") from exc
    if "fail" in backend.__class__.__name__.lower():
        raise CredentialError(
            "系统凭据管理器不可用（keyring 未找到可用后端）。"
            "Windows 下请确认已安装 keyring 且未被安全软件拦截。"
        )


def save_secret(account_id: str, secret: str) -> None:
    _require_backend()
    try:
        keyring.set_password(SERVICE, account_id, secret)
    except KeyringError as exc:
        raise CredentialError(f"写入凭据失败：{exc}") from exc


def load_secret(account_id: str) -> str:
    if keyring is None:
        return ""
    try:
        return keyring.get_password(SERVICE, account_id) or ""
    except KeyringError:
        return ""


def delete_secret(account_id: str) -> None:
    if keyring is None:
        return
    try:
        keyring.delete_password(SERVICE, account_id)
    except Exception:
        pass


def save_oauth_state(account_id: str, state: dict) -> None:
    save_secret(f"{account_id}#oauth", json.dumps(state, ensure_ascii=False))


def load_oauth_state(account_id: str) -> dict:
    raw = load_secret(f"{account_id}#oauth")
    if not raw:
        return {}
    try:
        return json.loads(raw)
    except json.JSONDecodeError:
        return {}


def delete_oauth_state(account_id: str) -> None:
    delete_secret(f"{account_id}#oauth")
