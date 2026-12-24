"""Outlook OAuth 2.0。

微软已对个人账户关闭 IMAP/SMTP 基本认证，只能走 XOAUTH2。
采用 device code flow：无需回调端口、无需客户端密钥，适合本机单人使用。
"""

from __future__ import annotations

import logging
import time

from ..providers.base import AuthFailedError
from ..security import credentials

log = logging.getLogger("localmail.oauth")

# common 同时接受个人账户与组织账户；consumers 只接受个人账户。
# 个人 outlook.com 账号在 Entra 里注册的应用可能挂在默认目录下，用 common 更稳。
AUTHORITY = "https://login.microsoftonline.com/common"
SCOPES = [
    "https://outlook.office.com/IMAP.AccessAsUser.All",
    "https://outlook.office.com/SMTP.Send",
]


class OAuthConfigError(Exception):
    pass


def _msal():
    try:
        import msal
    except ImportError as exc:  # pragma: no cover
        raise OAuthConfigError("未安装 msal，无法使用 Outlook。请执行 pip install msal") from exc
    return msal


class OutlookTokenManager:
    """维护一个账户的 access/refresh token，必要时静默续期。"""

    def __init__(self, account):
        self.account = account
        if not account.oauth_client_id:
            raise OAuthConfigError("该 Outlook 账户缺少 Azure 应用 ID，请在账户设置中填写。")

        msal = _msal()
        self._cache = msal.SerializableTokenCache()
        saved = credentials.load_oauth_state(account.id).get("cache")
        if saved:
            try:
                self._cache.deserialize(saved)
            except Exception:
                log.warning("OAuth 缓存损坏，已忽略")

        self._app = msal.PublicClientApplication(
            client_id=account.oauth_client_id,
            authority=AUTHORITY,
            token_cache=self._cache,
        )
        self._access_token = ""
        self._expires_at = 0.0

    # ------------------------------------------------------------ 持久化

    def _persist(self) -> None:
        if self._cache.has_state_changed:
            credentials.save_oauth_state(self.account.id, {"cache": self._cache.serialize()})

    # ------------------------------------------------------------ 取 token

    def get_token(self, force_refresh: bool = False) -> str:
        if not force_refresh and self._access_token and time.time() < self._expires_at - 300:
            return self._access_token

        accounts = self._app.get_accounts()
        if not accounts:
            raise AuthFailedError(
                "Outlook 尚未授权。请在账户设置中点击「开始 OAuth 授权」完成一次登录。"
            )

        result = self._app.acquire_token_silent(SCOPES, account=accounts[0])
        if not result or "access_token" not in result:
            raise AuthFailedError(
                "Outlook 授权已过期或失效，请在账户设置中重新授权。"
            )

        self._access_token = result["access_token"]
        self._expires_at = time.time() + int(result.get("expires_in", 3600))
        self._persist()
        return self._access_token

    def has_account(self) -> bool:
        try:
            return bool(self._app.get_accounts())
        except Exception:
            return False


def start_device_flow(client_id: str) -> dict:
    """发起设备码流程，返回含 user_code / verification_uri / message 的字典。"""
    if not client_id.strip():
        raise OAuthConfigError("请先填写 Azure 应用（客户端）ID。")

    msal = _msal()
    app = msal.PublicClientApplication(client_id=client_id.strip(), authority=AUTHORITY)
    flow = app.initiate_device_flow(scopes=SCOPES)
    if "user_code" not in flow:
        raise OAuthConfigError(
            "无法发起设备码流程："
            + str(flow.get("error_description") or flow.get("error") or flow)
        )
    return flow


def complete_device_flow(client_id: str, flow: dict) -> dict:
    """阻塞等待用户在浏览器完成登录，成功后把 token 缓存写入 keyring。

    返回 {"account": account_object, "username": email}
    """
    msal = _msal()
    cache = msal.SerializableTokenCache()
    app = msal.PublicClientApplication(
        client_id=client_id.strip(), authority=AUTHORITY, token_cache=cache
    )
    result = app.acquire_token_by_device_flow(flow)
    if "access_token" not in result:
        raise AuthFailedError(
            "授权失败：" + str(result.get("error_description") or result.get("error") or result)
        )

    accounts = app.get_accounts()
    if not accounts:
        raise AuthFailedError("授权成功但未取得账户信息，请重试。")

    account = accounts[0]
    email = account.get("username", "")
    account_id = _account_id_placeholder(email)
    credentials.save_oauth_state(account_id, {"cache": cache.serialize()})
    return {"username": email, "account": account, "cache": cache.serialize()}


def _account_id_placeholder(email: str) -> str:
    """设备码流程发生时账户尚未入库，用邮箱派生临时键。

    调用方在账户创建后需调用 migrate_cache 把缓存迁移到正式 account_id。
    """
    import hashlib

    return "pending-" + hashlib.sha1(email.encode("utf-8")).hexdigest()[:16]


def migrate_cache(email: str, account_id: str) -> None:
    """把 pending 缓存迁移到正式账户 ID 下。"""
    pending = _account_id_placeholder(email)
    state = credentials.load_oauth_state(pending)
    if not state:
        return
    credentials.save_oauth_state(account_id, state)
    credentials.delete_oauth_state(pending)
