"""TNode 站点（如朱雀）的只读 API 访问。"""

from __future__ import annotations

import json
import math
import re
from contextlib import closing
from datetime import datetime
from threading import Lock
from time import monotonic
from typing import Any
from urllib.parse import urlsplit

from app.sdk.config import settings
from app.sdk.network import RequestUtils

from .api_sites import ApiUser
from .clock import plugin_now
from .proxy import proxy_for

_TNODE_HOSTS = frozenset({"zhuque.in"})
_CSRF = re.compile(r'<meta\s+name="x-csrf-token"\s+content="([^"]+)"', re.IGNORECASE)
_TOKEN_LOCK = Lock()
_TOKENS: dict[str, tuple[float, str]] = {}
_TOKEN_TTL = 300


def _host(site: Any) -> str:
    raw = str(getattr(site, "url", "") or getattr(site, "domain", "") or "")
    host = urlsplit(raw).hostname or raw
    return host.lower().removeprefix("www.")


def is_tnode(site: Any) -> bool:
    return _host(site) in _TNODE_HOSTS


def _base(site: Any) -> str:
    raw = str(getattr(site, "url", "") or "")
    parts = urlsplit(raw)
    netloc = parts.netloc or parts.path
    return f"https://{netloc}/"


def _stamp(value: Any) -> str:
    try:
        number = float(value)
    except (TypeError, ValueError, OverflowError):
        return ""
    if number <= 0:
        return ""
    if number > 1_000_000_000_000:
        number /= 1000
    try:
        moment = datetime.fromtimestamp(number, plugin_now().tzinfo)
    except (OSError, OverflowError, ValueError):
        return ""
    return moment.strftime("%Y-%m-%d %H:%M:%S")


def _token(site: Any, use_system_proxy: bool) -> tuple[str, str]:
    cache_key = f"{_base(site)}|{getattr(site, 'cookie', '')}"
    with _TOKEN_LOCK:
        cached = _TOKENS.get(cache_key)
    if cached and monotonic() - cached[0] < _TOKEN_TTL:
        return cached[1], ""
    try:
        with closing(
            RequestUtils(
                cookies=getattr(site, "cookie", ""),
                ua=getattr(site, "ua", None) or settings.SITE_USER_AGENT,
                proxies=proxy_for(site, use_system_proxy),
                timeout=8,
                verify=True,
                accept_type="text/html",
            )
        ) as client:
            response = client.get_res(url=_base(site), allow_redirects=False)
        if response is None or getattr(response, "status_code", None) != 200:
            return "", "站点首页读取失败"
        html = RequestUtils.get_decoded_html_content(response) or ""
    except (OSError, ValueError, TypeError, RuntimeError):
        return "", "站点访问失败或超时"
    match = _CSRF.search(html)
    if not match:
        return "", "未获取到站点 CSRF 令牌，Cookie 可能已失效"
    token = match.group(1)
    with _TOKEN_LOCK:
        _TOKENS[cache_key] = (monotonic(), token)
    return token, ""


def _api(site: Any, path: str, token: str, use_system_proxy: bool) -> tuple[Any, str]:
    headers = {
        "X-CSRF-TOKEN": token,
        "Accept": "application/json",
        "Content-Type": "application/json; charset=utf-8",
    }
    try:
        with closing(
            RequestUtils(
                cookies=getattr(site, "cookie", ""),
                ua=getattr(site, "ua", None) or settings.SITE_USER_AGENT,
                proxies=proxy_for(site, use_system_proxy),
                timeout=10,
                verify=True,
                accept_type="application/json",
            )
        ) as client:
            response = client.get_res(
                url=_base(site) + path.lstrip("/"),
                headers=headers,
                allow_redirects=False,
            )
    except (OSError, ValueError, TypeError, RuntimeError):
        return None, "站点 API 访问失败或超时"
    if response is None:
        return None, "站点 API 访问失败或超时"
    status = getattr(response, "status_code", 0)
    if status in (401, 403):
        return None, "站点登录状态已失效，请更新 Cookie"
    if status != 200:
        return None, f"站点 API 返回 HTTP {status}"
    text = getattr(response, "text", "")
    if not isinstance(text, str):
        content = getattr(response, "content", b"")
        text = content.decode("utf-8", "replace") if isinstance(content, bytes) else ""
    try:
        payload = json.loads(text)
    except (TypeError, ValueError):
        return None, "站点 API 响应不是有效 JSON"
    if not isinstance(payload, dict):
        return None, "站点 API 响应结构无效"
    if str(payload.get("status")) not in ("200", "0"):
        message = str(payload.get("message") or payload.get("code") or "")
        return None, message or "站点 API 请求失败"
    return payload.get("data"), ""


def read_user(site: Any, use_system_proxy: bool = False) -> ApiUser | None:
    """读取 TNode 当前用户信息；无 Cookie 时返回 None。"""
    if not str(getattr(site, "cookie", "") or "").strip():
        return None
    token, error = _token(site, use_system_proxy)
    if not token:
        return ApiUser(source="TNode API", error=error)
    data, error = _api(site, "api/user/getInfo", token, use_system_proxy)
    if error or not isinstance(data, dict):
        return ApiUser(source="TNode API", error=error or "站点 API 响应结构无效")
    user_class = data.get("class") if isinstance(data.get("class"), dict) else {}
    upload = _number(data.get("upload"))
    download = _number(data.get("download"))
    ratio = round(upload / download, 3) if upload is not None and download else None
    return ApiUser(
        source="TNode API",
        userid=str(data.get("id") or ""),
        username=str(data.get("username") or ""),
        level=str(user_class.get("name") or ""),
        join_at=_stamp(data.get("regTime")),
        upload=upload,
        download=download,
        ratio=ratio,
        bonus=_number(data.get("bonus")),
        seeding=_integer(data.get("seeding")),
        seeding_size=_number(data.get("seedSize")),
        leeching=_integer(data.get("leeching")),
        last_active=_stamp(data.get("lastActivity")),
        email=str(data.get("email") or data.get("regEmail") or "").strip(),
        sign_message="TNode 站点 API 未提供签到状态",
        profile_message="已读取站点 API 最近活动时间。",
    )


def read_rules(
    site: Any, use_system_proxy: bool = False
) -> tuple[list[dict[str, str]], str]:
    """读取站点规则与 FAQ 分区文本。"""
    token, error = _token(site, use_system_proxy)
    if not token:
        return [], error
    data, error = _api(site, "api/site/ruleAndFaq", token, use_system_proxy)
    if error:
        return [], error
    sections: list[dict[str, str]] = []
    if isinstance(data, list):
        for item in data:
            if not isinstance(item, dict):
                continue
            title = str(item.get("title") or "").strip()
            content = str(item.get("content") or "").strip()
            if title or content:
                sections.append({"title": title, "content": content})
    return sections, ""


def _number(value: Any) -> float | None:
    if value is None or isinstance(value, bool):
        return None
    try:
        number = float(value)
    except (TypeError, ValueError, OverflowError):
        return None
    return number if math.isfinite(number) else None


def _integer(value: Any) -> int | None:
    number = _number(value)
    return int(number) if number is not None else None
