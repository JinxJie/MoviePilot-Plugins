"""站点 URL 模板校验、个人中心候选合并与首页链接发现。"""

from __future__ import annotations

import hashlib
import json
import re
from typing import Any, Literal
from urllib.parse import parse_qs, quote, unquote, urljoin, urlsplit

from app.sdk.network import RequestUtils
from lxml import etree
from pydantic import BaseModel, field_validator

from .field_rules import normalize_engine, parse_xpath_lines

_ACTION_WORDS = (
    "login",
    "signin",
    "logout",
    "signout",
    "register",
    "signup",
    "park",
    "unpark",
    "delete",
    "remove",
    "reset",
    "kill",
    "download",
    "take",
    "send",
    "mail",
    "message",
    "search",
    "invite",
    "claim",
)
_PLACEHOLDERS = ("uid", "userid", "username")
_PLACEHOLDER_RE = re.compile(r"\{([^{}]*)\}")
_UUID_RE = re.compile(
    r"^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$"
)
_PROFILE_TEXT = re.compile(
    r"个人中心|個人中心|控制面板|用户资料|用戶資料|我的资料|我的資料|我的账号|我的帳號|账户设置|帳戶設置|"
    r"\b(?:profile|my profile|account|control panel|user cp)\b",
    re.IGNORECASE,
)
_USER_AREA = re.compile(
    r"user-panel|user-info|user_info|myitem|user-menu|user_menu|usermenu|nav-user|account-menu",
    re.IGNORECASE,
)
_PROFILE_PATH = re.compile(
    r"^(?:userdetails\.php|user\.php|usercp\.php|control_panel\.php|control-panel)$|"
    r"^(?:users?|u|profile|member)/[^/]+/?$",
    re.IGNORECASE,
)
_PROFILE_QUERY_KEYS = {
    "id",
    "uid",
    "user_id",
    "userid",
    "uuid",
    "u",
    "user",
    "username",
    "name",
}
_ID_QUERY_KEYS = {"id", "uid", "user_id", "userid", "uuid", "u"}
_SAFE_QUERY_KEYS = {"action", "op", "do", "act", "task"}
_NETWORK_ERRORS = (OSError, ValueError, TypeError, RuntimeError, AttributeError)


class SiteAdapter(BaseModel):
    engine: str = ""
    profile_url: str = ""
    rules_url: str = ""
    levels_url: str = ""
    level_name_xpath: str = ""
    last_login_xpath: str = ""
    seed_points_xpath: str = ""
    join_time_xpath: str = ""
    bonus_per_hour_xpath: str = ""

    @field_validator("engine", mode="before")
    @classmethod
    def _engine(cls, value: Any) -> str:
        return normalize_engine(value)

    @field_validator("profile_url", "rules_url", "levels_url", mode="before")
    @classmethod
    def _text(cls, value: Any) -> str:
        return value.strip() if isinstance(value, str) else ""

    @field_validator(
        "level_name_xpath",
        "last_login_xpath",
        "seed_points_xpath",
        "join_time_xpath",
        "bonus_per_hour_xpath",
        mode="before",
    )
    @classmethod
    def _xpaths(cls, value: Any) -> str:
        return "\n".join(parse_xpath_lines(value))


def adapter_fingerprint(template: str) -> str:
    raw = template.strip() if isinstance(template, str) else ""
    return hashlib.sha256(raw.encode("utf-8")).hexdigest() if raw else ""


def adapter_signature(adapter: Any = None, domain: str = "") -> str:
    """Hash the full adapter configuration and site domain for cache validation."""
    payload: dict[str, Any] = {"domain": str(domain or "").strip().lower()}
    data: dict[str, Any] = {}
    if adapter is not None:
        dump = getattr(adapter, "model_dump", None)
        if callable(dump):
            raw = dump(mode="json")
            data = dict(raw) if isinstance(raw, dict) else {}
        elif isinstance(adapter, dict):
            data = dict(adapter)
    for key in sorted(data):
        value = data[key]
        payload[str(key)] = value if isinstance(value, str) else str(value or "")
    raw_payload = json.dumps(payload, sort_keys=True, ensure_ascii=False)
    return hashlib.sha256(raw_payload.encode("utf-8")).hexdigest()


def _action_in_path(path: str) -> bool:
    decoded = unquote(path).lower()
    for segment in decoded.split("/"):
        if not segment:
            continue
        if any(word in segment for word in _ACTION_WORDS):
            return True
    return False


def _action_in_query(query: str) -> bool:
    if not query:
        return False
    try:
        params = parse_qs(query)
    except ValueError:
        return True
    for key, values in params.items():
        if key.lower() in _SAFE_QUERY_KEYS and any(
            any(word in value.lower() for word in _ACTION_WORDS) for value in values
        ):
            return True
    return False


def _template_error(template: str) -> str:
    if not isinstance(template, str):
        return "URL 模板格式无效。"
    raw = template.strip()
    if not raw:
        return ""
    if len(raw) > 512:
        return "URL 模板不能超过 512 个字符。"
    if not raw.startswith("/") or raw.startswith("//"):
        return "URL 模板必须以单个 / 开头。"
    if re.search(r"[\s\\\x00-\x1f\x7f]", raw):
        return "URL 模板不能包含空白、反斜杠或控制字符。"
    if re.search(r"(?i)https?://", raw):
        return "URL 模板不能包含协议或主机。"
    if "#" in raw:
        return "URL 模板不能包含 # 片段。"
    if re.search(r"(?i)%2f|%5c|%00", raw):
        return "URL 模板不能包含编码绕过路径。"
    path = raw.split("?", 1)[0]
    if any(part == ".." for part in unquote(path).split("/")):
        return "URL 模板不能包含 .. 路径段。"
    for placeholder in _PLACEHOLDER_RE.findall(raw):
        if placeholder not in _PLACEHOLDERS:
            return "URL 模板包含未知占位符。"
    remainder = _PLACEHOLDER_RE.sub("", raw)
    if "{" in remainder or "}" in remainder:
        return "URL 模板占位符格式无效。"
    if _action_in_path(path):
        return "URL 模板不能指向登录、退出、封存、删除、下载等动作路径。"
    if "?" in raw and _action_in_query(raw.split("?", 1)[1]):
        return "URL 模板查询参数不能包含动作。"
    return ""


def validate_template_for_frontend(template: str) -> str:
    return _template_error(template)


def safe_template_error(template: str) -> str:
    error = _template_error(template)
    return (
        "URL 模板仅支持站内相对路径，且不能包含动作路径、编码绕过或未知占位符。"
        if error
        else ""
    )


def _same_host(host: str, base_host: str) -> bool:
    if not host or not base_host:
        return False
    left = host.removeprefix("www.")
    right = base_host.removeprefix("www.")
    return left == right or host == base_host


def _same_origin(url: str, base: str) -> bool:
    try:
        left = urlsplit(url)
        right = urlsplit(base)
    except ValueError:
        return False
    return (
        left.scheme == "https"
        and right.scheme == "https"
        and (left.hostname or "") == (right.hostname or "")
        and left.port in (None, 443)
        and not left.username
        and not left.password
    )


def expand_template(
    template: str,
    base: str,
    *,
    userid: str = "",
    username: str = "",
    purpose: Literal["profile", "rules", "levels"] = "profile",
) -> str:
    if purpose not in ("profile", "rules", "levels"):
        return ""
    if _template_error(template):
        return ""
    raw = template.strip()
    if not raw:
        return ""
    base_parts = urlsplit(base)
    if base_parts.scheme != "https" or not base_parts.hostname:
        return ""
    values = {
        "uid": str(userid or "").strip(),
        "userid": str(userid or "").strip(),
        "username": str(username or "").strip(),
    }
    for placeholder in _PLACEHOLDER_RE.findall(raw):
        if not values.get(placeholder):
            return ""

    def replace(match: re.Match[str]) -> str:
        return quote(values[match[1]], safe="")

    rendered = _PLACEHOLDER_RE.sub(replace, raw)
    origin = f"https://{base_parts.netloc}"
    url = urljoin(origin, rendered)
    try:
        parts = urlsplit(url)
    except ValueError:
        return ""
    if (
        parts.scheme != "https"
        or (parts.hostname or "") != base_parts.hostname
        or parts.port not in (None, 443)
        or parts.username
        or parts.password
    ):
        return ""
    decoded_path = unquote(parts.path)
    if (
        "\\" in decoded_path
        or any(part == ".." for part in decoded_path.split("/"))
        or re.search(r"[\s\\\x00-\x1f\x7f]", parts.path)
        or re.search(r"[\x00-\x1f\x7f]", parts.query)
    ):
        return ""
    if _action_in_path(parts.path) or _action_in_query(parts.query):
        return ""
    return url


def profile_candidates(
    base: str,
    userid: str,
    username: str,
    profile_template: str = "",
    preset_profile: str = "",
) -> list[str]:
    urls: list[str] = []

    def add(url: str) -> None:
        if url and url not in urls and _same_origin(url, base):
            urls.append(url)

    for template in (profile_template, preset_profile):
        add(
            expand_template(
                template,
                base,
                userid=userid,
                username=username,
                purpose="profile",
            )
        )
    if userid:
        quoted = quote(userid, safe="")
        if _UUID_RE.fullmatch(userid):
            add(urljoin(base, f"userdetails.php?uuid={quoted}"))
        add(urljoin(base, f"userdetails.php?id={quoted}"))
        add(urljoin(base, f"user.php?id={quoted}"))
        # IPTorrents 等站点使用 /u/<id> 或 user.php?u=<id> 的个人主页路径。
        add(urljoin(base, f"u/{quoted}"))
        add(urljoin(base, f"user.php?u={quoted}"))
        # 戏台之上等站点使用 /user/<uid> 的个人主页路径。
        add(urljoin(base, f"user/{quoted}"))
    if username:
        add(urljoin(base, f"users/{quote(username, safe='')}"))
    if userid and not username:
        add(urljoin(base, f"users/{quote(userid, safe='')}"))
    return urls


def _clean_discovery_root(html: str) -> Any:
    root = etree.HTML(html)
    if root is None:
        return None
    for hidden in list(
        root.xpath(
            "//script|//style|//template|//noscript|//*[@hidden]|"
            "//*[@aria-hidden='true']|//*[contains(@style,'display:none') or "
            "contains(@style,'display: none') or contains(@style,'visibility:hidden') or "
            "contains(@style,'visibility: hidden')]"
        )
    ):
        parent = hidden.getparent()
        if parent is not None:
            parent.remove(hidden)
    return root


def discover_profile_links(
    html: str,
    base: str,
    userid: str = "",
    username: str = "",
) -> list[str]:
    if not html or not html.strip():
        return []
    root = _clean_discovery_root(html)
    if root is None:
        return []
    base_host = urlsplit(base).hostname or ""
    userid = str(userid or "").strip()
    username = str(username or "").strip()
    uid_key = userid.casefold()
    name_key = username.casefold()
    found: dict[str, tuple[int, int]] = {}
    order = 0
    for anchor in root.xpath("//a[@href]"):
        if anchor.get("onclick") is not None or anchor.get("download") is not None:
            continue
        href = (anchor.get("href") or "").strip()
        if (
            not href
            or len(href) > 512
            or re.search(r"[\s\\\x00-\x1f]", href)
            or href.lower().startswith(("javascript:", "mailto:", "data:", "#"))
        ):
            continue
        try:
            url = urljoin(base, href).split("#", 1)[0]
            parts = urlsplit(url)
        except ValueError:
            continue
        if (
            parts.scheme != "https"
            or not _same_host(parts.hostname or "", base_host)
            or parts.port not in (None, 443)
            or parts.username
            or parts.password
        ):
            continue
        path = unquote(parts.path) or "/"
        if _action_in_path(path) or _action_in_query(parts.query):
            continue
        text = " ".join(
            (
                "".join(anchor.itertext())
                + " "
                + (anchor.get("title") or "")
                + " "
                + (anchor.get("aria-label") or "")
            ).split()
        )
        lower_text = text.casefold()
        score: int | None = None
        try:
            params = parse_qs(parts.query)
        except ValueError:
            params = {}
        query_matched = False
        for key, values in params.items():
            if key.lower() not in _PROFILE_QUERY_KEYS:
                continue
            for value in values:
                lowered = value.casefold()
                if (uid_key and lowered == uid_key) or (
                    name_key and lowered == name_key
                ):
                    score = 0
                    query_matched = True
                elif key.lower() in _ID_QUERY_KEYS and (uid_key or name_key):
                    # 明确指向其他用户 ID 的个人主页必须排除。
                    score = None
                    query_matched = True
                    break
                elif not uid_key and not name_key and value:
                    score = min(score if score is not None else 4, 4)
                    query_matched = True
            if score is None and query_matched:
                break
        if query_matched and score is None:
            continue
        segments = [segment for segment in path.split("/") if segment]
        last = segments[-1].casefold() if segments else ""
        path_is_profile = bool(_PROFILE_PATH.match(path.strip("/")))
        if (
            score is None
            and last
            and ((name_key and last == name_key) or (uid_key and last == uid_key))
        ):
            score = 1
        text_profile = bool(_PROFILE_TEXT.search(text))
        if (
            score is None
            and text_profile
            and (
                (name_key and name_key in lower_text)
                or (uid_key and uid_key in lower_text)
            )
        ):
            score = 1
        area = False
        parent = anchor.getparent()
        depth = 0
        while parent is not None and depth < 4:
            marker = f"{parent.get('class', '')} {parent.get('id', '')}"
            if _USER_AREA.search(marker):
                area = True
                break
            parent = parent.getparent()
            depth += 1
        if score is None and area and (path_is_profile or text_profile):
            score = 1
        if score is None and text_profile:
            score = 2 if area else 3
        if score is None and path_is_profile:
            score = 4
        if score is None:
            continue
        old = found.get(url)
        if old is None or (score, order) < old:
            found[url] = (score, order)
        order += 1
    ranked = sorted(found.items(), key=lambda item: (item[1][0], item[1][1]))
    return [url for url, _ in ranked[:6]]


def response_text(response: Any) -> str:
    try:
        html = RequestUtils.get_decoded_html_content(response)
    except (AttributeError, TypeError, ValueError):
        html = getattr(response, "text", "")
    return html if isinstance(html, str) else ""


def _location(response: Any) -> str:
    headers = getattr(response, "headers", None)
    if headers is None:
        return ""
    try:
        return str(headers.get("Location") or headers.get("location") or "")
    except (AttributeError, TypeError):
        return ""


def _login_location(location: str) -> bool:
    return bool(
        re.search(
            r"(?:login|takelogin|signin|sign[\s_-]?in|auth)", location, re.IGNORECASE
        )
    )


def fetch_discovered_profiles(
    client: Any,
    base: str,
    userid: str = "",
    username: str = "",
    seen: set[str] | None = None,
    with_reason: bool = False,
) -> tuple[list[str], int] | tuple[list[str], int, str]:
    """读取站点首页并发现当前账号个人中心链接，最多跟随 2 次同站 HTTPS 跳转。"""
    base_host = urlsplit(base).hostname or ""
    current = base
    requests = 0

    def result(
        links: list[str], count: int, reason: str
    ) -> tuple[list[str], int] | tuple[list[str], int, str]:
        return (links, count, reason) if with_reason else (links, count)

    if seen and base in seen:
        return result([], 0, "unavailable")
    for _ in range(3):
        if seen:
            seen.add(current)
        try:
            response = client.get_res(url=current, allow_redirects=False)
        except _NETWORK_ERRORS:
            return result([], requests + 1, "unavailable")
        requests += 1
        if response is None:
            return result([], requests, "unavailable")
        status = getattr(response, "status_code", 0)
        if status in (301, 302, 303, 307, 308):
            target = _location(response)
            if not target:
                return result([], requests, "unavailable")
            try:
                next_url = urljoin(current, target).split("#", 1)[0]
                parts = urlsplit(next_url)
            except ValueError:
                return result([], requests, "unavailable")
            if _login_location(parts.path) or _login_location(target):
                return result([], requests, "logged_out")
            if (
                parts.scheme != "https"
                or not _same_host(parts.hostname or "", base_host)
                or parts.port not in (None, 443)
                or parts.username
                or parts.password
            ):
                return result([], requests, "unavailable")
            current = next_url
            continue
        if status != 200:
            return result([], requests, "unavailable")
        html = response_text(response)
        links = discover_profile_links(html, base, userid, username)
        return result(links, requests, "" if links else "no_profile")
    return result([], requests, "unavailable")


def fetch_gazelle_user(
    client: Any, base: str, uid: str = ""
) -> tuple[dict[str, Any], int]:
    """只读 Gazelle JSON 端点；最多 2 次 GET，返回原始 JSON 对象。"""
    base_parts = urlsplit(base)
    if base_parts.scheme != "https" or not base_parts.hostname:
        return {}, 0
    origin = f"https://{base_parts.netloc}"
    endpoints = [urljoin(origin + "/", "ajax.php?action=index")]
    if uid:
        endpoints.append(
            urljoin(origin + "/", f"ajax.php?action=user&id={quote(str(uid), safe='')}")
        )
    requests = 0
    for index, url in enumerate(endpoints[:2]):
        try:
            response = client.get_res(url=url, allow_redirects=False)
        except _NETWORK_ERRORS:
            requests += 1
            continue
        requests += 1
        if response is None or getattr(response, "status_code", 0) != 200:
            continue
        text = response_text(response)
        if not text or len(text) > 2_000_000:
            continue
        try:
            payload = json.loads(text)
        except (ValueError, TypeError):
            continue
        if not isinstance(payload, dict):
            continue
        body = payload.get("response")
        if not isinstance(body, dict):
            body = payload.get("data")
        if not isinstance(body, dict):
            continue
        if index == 0 and isinstance(body.get("userstats"), dict):
            return payload, requests
        if index == 1:
            return payload, requests
        if isinstance(body.get("userstats"), dict):
            return payload, requests
    return {}, requests
