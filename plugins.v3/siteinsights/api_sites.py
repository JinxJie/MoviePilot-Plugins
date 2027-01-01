"""API Key 站点的只读用户数据读取（不依赖网页 Cookie）。"""

from __future__ import annotations

import json
import math
from contextlib import closing
from datetime import datetime
from typing import Any
from urllib.parse import urlsplit

from app.sdk.config import settings
from app.sdk.network import RequestUtils
from pydantic import BaseModel

from .clock import plugin_now
from .proxy import proxy_for
from .statistics import homepage

_API_HOSTS = {
    "colapt.com",
    "m-team.cc",
    "hdarea.club",
    "sunnypt.top",
    "piggo.me",
    "uhddolby.com",
    "hddolby.com",
}
_API_ONLY_HOSTS = {"colapt.com", "sunnypt.top"}


def is_api_only_domain(domain: str) -> bool:
    host = str(domain or "").strip().lower().removeprefix("www.")
    return any(host == item or host.endswith("." + item) for item in _API_ONLY_HOSTS)


_MTEAM_ROLES = {
    "1": "User",
    "2": "Power User",
    "3": "Elite User",
    "4": "Crazy User",
    "5": "Insane User",
    "6": "Veteran User",
    "7": "Extreme User",
    "8": "Ultimate User",
    "9": "Nexus Master",
    "10": "VIP",
    "11": "Retiree",
    "12": "Uploader",
    "13": "Moderator",
    "14": "Administrator",
    "15": "Sysop",
    "16": "Staff",
    "17": "Offer memberStaff",
    "18": "Bet memberStaff",
}
_HDDOLBY_ROLES = {
    "0": "Peasant",
    "1": "User",
    "2": "Power User",
    "3": "Elite User",
    "4": "Crazy User",
    "5": "Insane User",
    "6": "Veteran User",
    "7": "Extreme User",
    "8": "Ultimate User",
    "9": "Nexus Master",
    "10": "VIP",
    "11": "Retiree",
    "12": "Helper",
    "13": "Seeder",
    "14": "Transferrer",
    "15": "Uploader",
    "16": "Torrent Manager",
    "17": "Forum Moderator",
    "18": "Coder",
    "19": "Moderator",
    "20": "Administrator",
    "21": "Sysop",
    "22": "Staff Leader",
}
_ERROR_HTTP = (OSError, ValueError, TypeError, RuntimeError)


class ApiUser(BaseModel):
    source: str = ""
    error: str = ""
    userid: str = ""
    username: str = ""
    level: str = ""
    join_at: str = ""
    upload: float | None = None
    download: float | None = None
    ratio: float | None = None
    bonus: float | None = None
    seeding: int | None = None
    seeding_size: float | None = None
    leeching: int | None = None
    unread: int | None = None
    last_active: str = ""
    signed_today: bool | None = None
    sign_message: str = ""
    profile_message: str = ""
    # 「PT 档案」汇总用：账号邮箱、发布数与每小时魔力（开放接口提供时填充）。
    email: str = ""
    releases: int | None = None
    hourly_bonus: float | None = None
    # 站点仅允许 API Key 接入且开放接口不提供网页个人中心数据。
    api_only: bool = False

    @property
    def ok(self) -> bool:
        return not self.error


def _domain(site: Any) -> str:
    raw = str(getattr(site, "url", "") or "")
    host = (urlsplit(raw).hostname or str(getattr(site, "domain", "") or "")).lower()
    return host.removeprefix("www.")


def _number(value: Any, default: float | None = None) -> float | None:
    if value is None or isinstance(value, bool):
        return default
    try:
        number = float(value)
    except (TypeError, ValueError, OverflowError):
        return default
    return number if math.isfinite(number) else default


def _integer(value: Any) -> int | None:
    number = _number(value)
    return int(number) if number is not None else None


def _stamp(value: Any) -> str:
    if not isinstance(value, str) or not value.strip():
        return ""
    text = value.strip().replace("Z", "+00:00")
    try:
        parsed = datetime.fromisoformat(text)
    except ValueError:
        return value.strip()[:19]
    if parsed.tzinfo is not None:
        try:
            parsed = parsed.astimezone(plugin_now().tzinfo).replace(tzinfo=None)
        except (ValueError, OverflowError):
            parsed = parsed.replace(tzinfo=None)
    return (
        parsed.strftime("%Y-%m-%d %H:%M:%S")
        if parsed.hour or parsed.minute or parsed.second
        else parsed.strftime("%Y-%m-%d")
    )


def _safe_error(value: str, key: str) -> str:
    text = " ".join(str(value or "").split())[:160]
    if key:
        text = text.replace(key, "[已隐藏]")
    return text or "API 请求失败"


def _payload(response: Any, key: str) -> tuple[int, Any, str]:
    status = int(getattr(response, "status_code", 0) or 0)
    text = getattr(response, "text", None)
    if not isinstance(text, str):
        content = getattr(response, "content", b"")
        text = content.decode("utf-8", "replace") if isinstance(content, bytes) else ""
    if status in (401, 403):
        try:
            data = json.loads(text)
        except (TypeError, ValueError):
            data = None
        error = data.get("error") if isinstance(data, dict) else None
        message = ""
        if isinstance(error, dict):
            message = str(error.get("message") or error.get("code") or "")
        if not message and status == 403:
            message = (
                "API Key 无权限或未开通该接口权限，请检查 Key 权限或改用网页 Cookie"
            )
        elif not message:
            message = "API Key 无效或已失效"
        return status, None, _safe_error(message, key)
    if status != 200:
        return status, None, f"API 请求失败（HTTP {status}）"
    try:
        return status, json.loads(text), ""
    except (TypeError, ValueError):
        return status, None, "API 响应不是有效 JSON"


def _request(
    site: Any,
    method: str,
    url: str,
    headers: dict[str, str],
    use_system_proxy: bool,
    body: dict[str, Any] | None = None,
) -> tuple[int, Any, str]:
    ua = getattr(site, "ua", None) or settings.SITE_USER_AGENT
    request_headers = {"Accept": "application/json", "User-Agent": ua, **headers}
    try:
        with closing(
            RequestUtils(
                cookies=None,
                ua=ua,
                proxies=proxy_for(site, use_system_proxy),
                timeout=15,
                verify=True,
                accept_type="application/json",
            )
        ) as client:
            if method == "POST":
                response = client.post_res(
                    url=url,
                    cookies=None,
                    headers=request_headers,
                    json=body or {},
                    allow_redirects=False,
                )
            else:
                response = client.get_res(
                    url=url,
                    cookies=None,
                    headers=request_headers,
                    allow_redirects=False,
                )
    except _ERROR_HTTP as error:
        return (
            0,
            None,
            "无法连接站点 API" if isinstance(error, OSError) else "API 响应解析失败",
        )
    if response is None:
        return 0, None, "无法连接站点 API"
    return _payload(
        response, str(headers.get("X-API-Key") or headers.get("x-api-key") or "")
    )


def _read_colapt(site: Any, key: str, use_system_proxy: bool) -> ApiUser:
    base = homepage(getattr(site, "url", "")).rstrip("/")
    _status, data, error = _request(
        site,
        "GET",
        f"{base}/api/v1/me/stats",
        {"X-API-Key": key},
        use_system_proxy,
    )
    if error or not isinstance(data, dict):
        return ApiUser(source="ColaPT API", error=error or "API 响应结构无效")
    user = data.get("user") if isinstance(data.get("user"), dict) else {}
    return ApiUser(
        source="ColaPT API",
        userid=str(user.get("id") or ""),
        username=str(user.get("username") or ""),
        level=str(data.get("class_name") or ""),
        join_at=_stamp(data.get("joined_at")),
        upload=_number(data.get("billed_uploaded_bytes")),
        download=_number(data.get("billed_downloaded_bytes")),
        ratio=_number(data.get("ratio")),
        bonus=_number(data.get("points_balance")),
        seeding=_integer(data.get("seeding")),
        seeding_size=_number(data.get("seeding_bytes")),
        leeching=_integer(data.get("leeching")),
        unread=_integer(data.get("unread_messages")),
        sign_message="可乐PT 开放接口未提供最近活跃时间，无法判断自动签到状态",
        profile_message="可乐PT 仅支持 API Key，开放接口未提供最近活跃时间，无法读取最近动向。",
        api_only=True,
    )


def _read_mteam(site: Any, key: str, use_system_proxy: bool) -> ApiUser:
    _status, data, error = _request(
        site,
        "POST",
        "https://api.m-team.cc/api/member/profile",
        {"x-api-key": key},
        use_system_proxy,
        {},
    )
    if error or not isinstance(data, dict):
        return ApiUser(source="M-Team API", error=error or "API 响应结构无效")
    if str(data.get("code")) != "0":
        return ApiUser(
            source="M-Team API",
            error=_safe_error(str(data.get("message") or "API 返回失败"), key),
        )
    info = data.get("data") if isinstance(data.get("data"), dict) else {}
    counts = (
        info.get("memberCount") if isinstance(info.get("memberCount"), dict) else {}
    )
    member = (
        info.get("memberStatus") if isinstance(info.get("memberStatus"), dict) else {}
    )
    stamps = [
        _stamp(member.get("lastLogin")),
        _stamp(member.get("lastBrowse")),
    ]
    last_active = max((stamp for stamp in stamps if stamp), default="")
    role = str(info.get("role") or "")
    hourly_bonus = None
    _status, bonus_data, bonus_error = _request(
        site,
        "POST",
        "https://api.m-team.cc/api/tracker/mybonus",
        {"x-api-key": key},
        use_system_proxy,
        {},
    )
    if (
        not bonus_error
        and isinstance(bonus_data, dict)
        and str(bonus_data.get("code")) == "0"
    ):
        bonus_payload = (
            bonus_data.get("data") if isinstance(bonus_data.get("data"), dict) else {}
        )
        params = (
            bonus_payload.get("formulaParams")
            if isinstance(bonus_payload.get("formulaParams"), dict)
            else {}
        )
        hourly_bonus = _number(params.get("finalBs"))
    releases = None
    _status, peer_data, peer_error = _request(
        site,
        "POST",
        "https://api.m-team.cc/api/tracker/myPeerStatistics",
        {"x-api-key": key},
        use_system_proxy,
        {},
    )
    if (
        not peer_error
        and isinstance(peer_data, dict)
        and str(peer_data.get("code")) == "0"
    ):
        peer_payload = (
            peer_data.get("data") if isinstance(peer_data.get("data"), dict) else {}
        )
        releases = _integer(peer_payload.get("uploadCount"))
    return ApiUser(
        source="M-Team API",
        userid=str(info.get("id") or ""),
        username=str(info.get("username") or ""),
        level=str(info.get("roleName") or _MTEAM_ROLES.get(role, "")),
        join_at=_stamp(info.get("createdDate")),
        upload=_number(counts.get("uploaded")),
        download=_number(counts.get("downloaded")),
        ratio=_number(counts.get("shareRate")),
        bonus=_number(counts.get("bonus")),
        unread=None,
        last_active=last_active,
        email=str(info.get("email") or "").strip(),
        releases=releases,
        hourly_bonus=hourly_bonus,
        sign_message="M-Team 开放接口未提供签到状态",
        profile_message="已读取站点 API 最近登录时间。",
    )


def _read_hdarea(site: Any, key: str, use_system_proxy: bool) -> ApiUser:
    base = homepage(getattr(site, "url", "")).rstrip("/")
    _status, data, error = _request(
        site,
        "GET",
        f"{base}/api/v1/user/profile",
        {"X-API-Key": key},
        use_system_proxy,
    )
    if error or not isinstance(data, dict):
        return ApiUser(source="HDArea API", error=error or "API 响应结构无效")
    if data.get("success") is False:
        return ApiUser(
            source="HDArea API",
            error=_safe_error(str(data.get("message") or "API 返回失败"), key),
        )
    info = data.get("data") if isinstance(data.get("data"), dict) else {}
    signed = info.get("signed_in_today")
    signed_today = signed if isinstance(signed, bool) else None
    sign_message = ""
    if signed_today is True:
        sign_message = "站点 API 显示今日已签到"
    elif signed_today is False:
        sign_message = "站点 API 显示今日未签到"
    return ApiUser(
        source="HDArea API",
        userid=str(info.get("id") or ""),
        username=str(info.get("username") or ""),
        level=str(info.get("class_name") or ""),
        join_at=_stamp(info.get("added")),
        upload=_number(info.get("uploaded")),
        download=_number(info.get("downloaded")),
        ratio=_number(info.get("share_ratio")),
        bonus=_number(info.get("seedbonus")),
        seeding=_integer(info.get("seeding_count")),
        seeding_size=_number(info.get("seeding_size")),
        leeching=_integer(info.get("leeching_count")),
        unread=_integer(info.get("unread_messages_count")),
        last_active=_stamp(info.get("last_access")),
        signed_today=signed_today,
        sign_message=sign_message,
        profile_message="已读取站点 API 最近活跃时间。",
        email=str(info.get("email") or "").strip(),
        releases=_integer(info.get("uploaded_torrents_count")),
        hourly_bonus=_number(info.get("hourly_bonus")),
    )


def _read_sunnypt(site: Any, key: str, use_system_proxy: bool) -> ApiUser:
    _status, data, error = _request(
        site,
        "GET",
        "https://api.sunnypt.top/api/v1/mp/profile",
        {"X-API-Key": key},
        use_system_proxy,
    )
    if error or not isinstance(data, dict):
        return ApiUser(source="SunnyPT API", error=error or "API 响应结构无效")
    if str(data.get("code")) != "0":
        return ApiUser(
            source="SunnyPT API",
            error=_safe_error(str(data.get("msg") or "API 返回失败"), key),
        )
    info = data.get("data") if isinstance(data.get("data"), dict) else {}
    return ApiUser(
        source="SunnyPT API",
        userid=str(info.get("id") or ""),
        username=str(info.get("username") or ""),
        level=str(info.get("level") or ""),
        join_at=_stamp(info.get("registered_at")),
        upload=_number(info.get("uploaded")),
        download=_number(info.get("downloaded")),
        ratio=_number(info.get("ratio")),
        bonus=_number(info.get("bonus")),
        seeding=_integer(info.get("seeding_count")),
        seeding_size=_number(info.get("seeding_size")),
        leeching=_integer(info.get("leeching_count")),
        unread=_integer(info.get("unread_messages")),
        sign_message="SunnyPT 开放接口未提供签到状态",
        profile_message="SunnyPT 仅支持 API Key，开放接口未提供最近活跃时间，无法读取最近动向。",
        api_only=True,
    )


def _read_hddolby(site: Any, key: str, use_system_proxy: bool) -> ApiUser:
    last_error = "无法连接站点 API"
    for host in ("api.uhddolby.com", "api.hddolby.com"):
        _status, data, error = _request(
            site,
            "GET",
            f"https://{host}/api/v1/user/data",
            {"x-api-key": key},
            use_system_proxy,
        )
        if error:
            last_error = error
            continue
        if not isinstance(data, dict):
            last_error = "API 响应结构无效"
            continue
        if str(data.get("status")) != "0":
            error_info = data.get("error")
            message = (
                error_info.get("message")
                if isinstance(error_info, dict)
                else data.get("message")
            )
            return ApiUser(
                source="HDDolby API",
                error=_safe_error(str(message or "API 返回失败"), key),
            )
        rows = data.get("data")
        info = (
            rows[0]
            if isinstance(rows, list) and rows and isinstance(rows[0], dict)
            else {}
        )
        if not info:
            return ApiUser(source="HDDolby API", error="API 未返回有效用户数据")
        return ApiUser(
            source="HDDolby API",
            userid=str(info.get("id") or ""),
            username=str(info.get("username") or ""),
            level=_HDDOLBY_ROLES.get(str(info.get("class") or "1"), ""),
            join_at=_stamp(info.get("added")),
            upload=_number(info.get("uploaded")),
            download=_number(info.get("downloaded")),
            ratio=None,
            bonus=_number(info.get("seedbonus")),
            unread=_integer(info.get("unread_messages")),
            last_active=_stamp(info.get("last_access")),
            sign_message="HDDolby 开放接口未提供签到状态",
            profile_message="已读取站点 API 最近活跃时间。",
        )
    return ApiUser(source="HDDolby API", error=last_error)


def _read_piggo(site: Any, key: str, use_system_proxy: bool) -> ApiUser:
    _status, data, error = _request(
        site,
        "POST",
        "https://api.piggo.me/v1/api/me",
        {"Authorization": f"Bearer {key}"},
        use_system_proxy,
        {},
    )
    if error or not isinstance(data, dict):
        return ApiUser(source="Piggo API", error=error or "API 响应结构无效")
    info = data.get("data") if isinstance(data.get("data"), dict) else {}
    user = info.get("user") if isinstance(info.get("user"), dict) else info
    stats = user.get("stats") if isinstance(user.get("stats"), dict) else {}
    level = user.get("class") if isinstance(user.get("class"), dict) else {}
    last_active = _stamp(str(user.get("last_access") or "").split(" (")[0])
    hourly_bonus = _number(stats.get("seedbonus_per_hour"))
    if hourly_bonus is None:
        hourly_bonus = _number(stats.get("seed_points_per_hour"))
    return ApiUser(
        source="Piggo API",
        userid=str(user.get("id") or ""),
        username=str(user.get("username") or ""),
        level=str(level.get("name") or ""),
        join_at=_stamp(user.get("created_at")),
        upload=_number(stats.get("uploaded")),
        download=_number(stats.get("downloaded")),
        bonus=_number(stats.get("bonus")),
        last_active=last_active,
        email=str(user.get("email") or "").strip(),
        releases=_integer(stats.get("uploads")),
        hourly_bonus=hourly_bonus,
        sign_message="猪猪实验室开放接口未提供签到状态",
        profile_message=(
            "已读取站点 API 最近活跃时间。"
            if last_active
            else "API Key 已连接，但猪猪实验室开放接口未提供最近活跃时间；如需计算保号天数，请配置有效网页 Cookie。"
        ),
    )


_READERS = {
    "colapt.com": _read_colapt,
    "m-team.cc": _read_mteam,
    "hdarea.club": _read_hdarea,
    "sunnypt.top": _read_sunnypt,
    "piggo.me": _read_piggo,
    "uhddolby.com": _read_hddolby,
    "hddolby.com": _read_hddolby,
}


def read_api_user(site: Any, use_system_proxy: bool = False) -> ApiUser | None:
    """读取已知 API Key 站点的用户数据；无密钥或站点不支持时返回 None。"""
    domain = _domain(site)
    reader = None
    for host, candidate in _READERS.items():
        if domain == host or domain.endswith("." + host):
            reader = candidate
            break
    key = str(getattr(site, "apikey", "") or getattr(site, "token", "") or "").strip()
    if reader is None or not key:
        return None
    try:
        return reader(site, key, use_system_proxy)
    except _ERROR_HTTP as error:
        return ApiUser(
            source=domain,
            error="API 请求失败" if isinstance(error, OSError) else "API 响应解析失败",
        )
