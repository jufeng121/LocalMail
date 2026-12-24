"""代理支持（Gmail 在国内必须经代理访问，属一等功能而非可选增强）。"""

from __future__ import annotations

import socket
from dataclasses import dataclass
from urllib.parse import unquote, urlparse


# 账户级线路里表示「不走代理」的写法
DIRECT_TOKENS = {"direct", "none", "off", "no", "直连", "-", "0"}


def is_direct_token(value: str | None) -> bool:
    return (value or "").strip().lower() in DIRECT_TOKENS


def effective_proxy_text(account_proxy: str | None, global_proxy: str | None) -> str:
    """决定某个账户实际使用的代理串（供 Provider 解析）。

    account_proxy 的三种语义：
      ""       跟随全局设置
      direct   强制直连（即便全局配了代理）
      其他     使用该账户自己的代理地址
    返回空串表示直连。
    """
    raw = (account_proxy or "").strip()
    if not raw:
        return (global_proxy or "").strip()
    if is_direct_token(raw):
        return ""
    return raw


def describe_route(account_proxy: str | None, global_proxy: str | None) -> str:
    """人话描述某账户当前走哪条线路（设置界面与日志用）。"""
    raw = (account_proxy or "").strip()
    if not raw:
        eff = (global_proxy or "").strip()
        return f"跟随默认（{eff}）" if eff else "直连（默认未配代理）"
    if is_direct_token(raw):
        return "直连（账户强制）"
    return raw


@dataclass(frozen=True)
class ProxyConfig:
    scheme: str
    host: str
    port: int
    username: str = ""
    password: str = ""

    @property
    def is_socks(self) -> bool:
        return self.scheme.startswith("socks")

    def describe(self) -> str:
        return f"{self.scheme}://{self.host}:{self.port}"


def parse_proxy(value: str | None) -> ProxyConfig | None:
    """解析代理串。支持 socks5:// / socks5h:// / http:// / 裸 host:port。"""
    if not value or not value.strip():
        return None
    raw = value.strip()

    if "://" not in raw:
        raw = "socks5://" + raw

    parsed = urlparse(raw)
    scheme = parsed.scheme.lower()
    if scheme not in {"socks5", "socks5h", "socks4", "http", "https"}:
        raise ValueError(f"不支持的代理协议: {scheme}")
    if not parsed.hostname:
        raise ValueError("代理地址缺少主机名")
    if not parsed.port:
        raise ValueError("代理地址缺少端口")

    return ProxyConfig(
        scheme=scheme,
        host=parsed.hostname,
        port=parsed.port,
        username=unquote(parsed.username or ""),
        password=unquote(parsed.password or ""),
    )


def open_socket(
    host: str,
    port: int,
    timeout: float | None,
    proxy: ProxyConfig | None,
) -> socket.socket:
    """建立到 host:port 的 TCP 连接，必要时经代理。"""
    if proxy is None:
        return socket.create_connection((host, port), timeout)

    try:
        import socks
    except ImportError as exc:  # pragma: no cover
        raise RuntimeError("未安装 PySocks，无法使用代理。请执行 pip install PySocks") from exc

    types = {
        "socks5": socks.SOCKS5,
        "socks5h": socks.SOCKS5,
        "socks4": socks.SOCKS4,
        "http": socks.HTTP,
        "https": socks.HTTP,
    }
    sock = socks.socksocket()
    sock.set_proxy(
        proxy_type=types[proxy.scheme],
        addr=proxy.host,
        port=proxy.port,
        username=proxy.username or None,
        password=proxy.password or None,
        rdns=True,
    )
    if timeout is not None:
        sock.settimeout(timeout)
    sock.connect((host, port))
    return sock


def check_proxy(proxy: ProxyConfig, target_host: str = "imap.gmail.com", port: int = 993,
                timeout: float = 8.0) -> tuple[bool, str]:
    """连通性自检：尝试经代理连接到目标服务器。"""
    sock = None
    try:
        sock = open_socket(target_host, port, timeout, proxy)
        return True, f"经 {proxy.describe()} 可连通 {target_host}:{port}"
    except Exception as exc:
        return False, f"经 {proxy.describe()} 连接 {target_host}:{port} 失败：{exc}"
    finally:
        if sock is not None:
            try:
                sock.close()
            except Exception:
                pass
