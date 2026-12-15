"""只读读取站点个人中心明确标注的最近登录/最近动向日期与账号封存状态。"""

import re
from contextlib import closing
from dataclasses import dataclass
from datetime import date, timedelta
from typing import Any
from urllib.parse import quote, urljoin

from app.sdk.config import settings
from app.sdk.network import RequestUtils
from lxml import etree

from .clock import plugin_now
from .statistics import homepage

MESSAGE_OK = "已读取站点个人中心的最近登录/最近动向日期。"
MESSAGE_NO_COOKIE = "站点管理未配置 Cookie，无法读取个人中心，请手动补录实际登录日期。"
MESSAGE_NOT_SECURE = "站点必须使用 HTTPS 才能读取个人中心，请手动补录实际登录日期。"
MESSAGE_UNAVAILABLE = "暂时无法读取站点个人中心，请稍后重试或手动补录。"
MESSAGE_LOGGED_OUT = "站点登录状态已失效，请更新站点 Cookie 或手动补录。"
MESSAGE_NO_DATE = "个人中心未显示明确的最近登录或最近动向日期，请手动补录。"
MESSAGE_MISMATCH = "无法核实个人中心账号与当前快照一致，未更新。"
MESSAGE_NO_ACCOUNT = "缺少有效的站点账号标识，请先更新站点数据或手动补录。"

_LOGIN_LABEL = (
    r"(?:最近|上次|最后|最後)(?:登[录錄陆陸入])"
    r"|last\s+(?:log\s*in|login|logged\s+in|sign[\s-]*in|signed\s+in)"
)
# 多数 NexusPHP 个人中心只显示「最近动向」，没有单独的最近登录字段。
_ACTIVITY_LABEL = (
    r"(?:最近|上次|最后|最後|近期)(?:動向|动向|活动|活動|活跃|活躍|访问|訪問)"
    r"|last\s+(?:activit(?:y|ies)|seen|visit|online)"
)


def _label_patterns(label: str) -> tuple[re.Pattern[str], re.Pattern[str]]:
    return (
        re.compile(
            rf"^\s*(?P<label>{label})"
            r"(?:\s*(?:时间|時間|日期|time|date))?\s*[:：\-—|]?\s*(?P<rest>.*)$",
            re.IGNORECASE,
        ),
        re.compile(
            rf"(?P<label>{label})"
            r"(?:\s*(?:时间|時間|日期|time|date))?\s*[:：\-—|]?\s*",
            re.IGNORECASE,
        ),
    )


_LOGIN_LABEL_RE, _LOGIN_SEARCH_RE = _label_patterns(_LOGIN_LABEL)
_ACTIVITY_LABEL_RE, _ACTIVITY_SEARCH_RE = _label_patterns(_ACTIVITY_LABEL)
_USERNAME_LABEL_RE = re.compile(
    r"^\s*(?:用户名|用戶名|用户名称|用戶名稱|username|user\s*name)"
    r"\s*[:：\-—|]?\s*(?P<rest>.*)$",
    re.IGNORECASE,
)
_USERID_LABEL_RE = re.compile(
    r"^\s*(?:用户\s*id|用戶\s*id|user\s*id|uid|用户编号|用戶編號|用户号码|帳號\s*id)"
    r"\s*[:：\-—|]?\s*(?P<rest>.*)$",
    re.IGNORECASE,
)
_PARKED_LABEL = (
    r"(?:(?:[账帳帐][号號户戶])?(?:是否封存|封存(?:状态|狀態)?)"
    r"|(?:account )?(?:parked|parking status|parked status))"
)
_PARKED_LABEL_RE = re.compile(rf"{_PARKED_LABEL}\s*[:：]?", re.IGNORECASE)
_PARKED_INLINE_RE = re.compile(rf"{_PARKED_LABEL}\s*[:：]\s*(.+)", re.IGNORECASE)
_PARKED_TRUE = {"是", "已封存", "封存中", "封存", "yes", "true", "1", "parked"}
_PARKED_FALSE = {
    "否",
    "未封存",
    "未被封存",
    "no",
    "false",
    "0",
    "not parked",
    "unparked",
}
_NUMERIC_DATE_RE = re.compile(
    r"(?<!\d)(?P<y>(?:19|20)\d{2})\s*[-/.年]\s*(?P<m>\d{1,2})\s*[-/.月]\s*(?P<d>\d{1,2})(?:\s*日)?(?!\d)"
)
_MONTH_PATTERN = (
    r"(?:jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|jun(?:e)?|"
    r"jul(?:y)?|aug(?:ust)?|sep(?:t(?:ember)?)?|oct(?:ober)?|nov(?:ember)?|"
    r"dec(?:ember)?)"
)
_EN_MONTH_DAY_YEAR = re.compile(
    rf"(?<![A-Za-z])(?P<mon>{_MONTH_PATTERN})\.?\s+(?P<d>\d{{1,2}})(?:st|nd|rd|th)?,?\s+(?P<y>(?:19|20)\d{{2}})(?!\d)",
    re.IGNORECASE,
)
_EN_DAY_MONTH_YEAR = re.compile(
    rf"(?<!\d)(?P<d>\d{{1,2}})(?:st|nd|rd|th)?[\s\-]+(?P<mon>{_MONTH_PATTERN})\.?,?[\s\-]+(?P<y>(?:19|20)\d{{2}})(?!\d)",
    re.IGNORECASE,
)
_MONTHS = {
    "jan": 1,
    "feb": 2,
    "mar": 3,
    "apr": 4,
    "may": 5,
    "jun": 6,
    "jul": 7,
    "aug": 8,
    "sep": 9,
    "oct": 10,
    "nov": 11,
    "dec": 12,
}
_WEEKDAY_PREFIX = r"(?:(?:mon|tue|wed|thu|fri|sat|sun)[a-z]*,?\s+)?"
_UUID_RE = re.compile(
    r"^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$"
)
_NON_USERNAME = re.compile(r"勋章|徽章|獎章|奖章|称号|稱號|头衔|頭銜")
_SKIP_TAGS = {"script", "style", "template", "noscript", "head", "meta", "link"}


@dataclass(frozen=True)
class ProfileResult:
    day: date | None = None
    message: str = ""
    parked: bool | None = None
    at: str = ""


def _text(node: Any) -> str:
    return " ".join(" ".join(node.itertext()).split())


def _direct_text(node: Any) -> str:
    parts = [node.text or ""]
    for child in node:
        parts.append(child.tail or "")
    return " ".join(" ".join(parts).split())


def _clean_root(html: str) -> Any:
    root = etree.HTML(html)
    if root is None:
        return None
    for hidden in root.xpath(
        "//*[@hidden or @aria-hidden='true' or self::template or self::script or self::style or @style]"
    ):
        if hidden.tag not in ("template", "script", "style"):
            style = hidden.get("style", "")
            if not (
                "hidden" in hidden.attrib
                or hidden.get("aria-hidden") == "true"
                or re.search(
                    r"(?:display:\s*none|visibility:\s*hidden)",
                    style,
                    re.IGNORECASE,
                )
            ):
                continue
        parent = hidden.getparent()
        if parent is not None:
            # 移除图标/隐藏元素时保留其后的文本，避免丢失紧跟图标的字段名。
            tail = hidden.tail
            if tail:
                previous = hidden.getprevious()
                if previous is not None:
                    previous.tail = (previous.tail or "") + tail
                else:
                    parent.text = (parent.text or "") + tail
            parent.remove(hidden)
    return root


def _node_values(node: Any) -> list[str]:
    values: list[str] = []
    for element in node.iter():
        if not isinstance(element.tag, str):
            continue
        for name in ("datetime", "data-datetime", "data-time", "title"):
            value = element.get(name)
            if value and len(value) <= 160:
                values.append(value)
    text = _text(node)
    if text:
        values.append(text)
    return values


def _following_values(node: Any) -> list[str]:
    values: list[str] = []
    tag = node.tag if isinstance(node.tag, str) else ""
    cell = node if tag in ("td", "th") else None
    if cell is None:
        parent = node.getparent()
        if parent is not None and parent.tag in ("td", "th"):
            cell = parent
    if cell is not None:
        row = cell.getparent()
        if row is not None and row.tag == "tr":
            cells = [item for item in row if item.tag in ("td", "th")]
            if cell in cells:
                index = cells.index(cell)
                for item in cells[index + 1 : index + 3]:
                    values.extend(_node_values(item))
    dt = node if tag == "dt" else None
    if dt is None:
        parent = node.getparent()
        if parent is not None and parent.tag == "dt":
            dt = parent
    if dt is not None:
        sibling = dt.getnext()
        while sibling is not None and not isinstance(sibling.tag, str):
            sibling = sibling.getnext()
        if sibling is not None and sibling.tag == "dd":
            values.extend(_node_values(sibling))
    values.extend(_node_values(node))
    sibling = node.getnext()
    for _ in range(2):
        if sibling is None:
            break
        if isinstance(sibling.tag, str):
            values.extend(_node_values(sibling))
        sibling = sibling.getnext()
    parent = node.getparent()
    if (
        parent is not None
        and isinstance(parent.tag, str)
        and parent.tag
        not in (
            "tr",
            "table",
            "tbody",
            "thead",
            "body",
            "html",
        )
    ):
        parent_text = _text(parent)
        if parent_text and len(parent_text) <= 240:
            values.append(parent_text)
        next_parent = parent.getnext()
        if next_parent is not None and isinstance(next_parent.tag, str):
            values.extend(_node_values(next_parent))
    return values


def _valid_date(year: str, month: str, day: str, today: date) -> date | None:
    try:
        value = date(int(year), int(month), int(day))
    except (ValueError, TypeError):
        return None
    if value.year < 1970 or value > today + timedelta(days=1):
        return None
    return value


def parse_date(text: str, today: date | None = None) -> date | None:
    """只解析明确的绝对日期，或今天/昨天这种明确相对日期。"""
    today = today or plugin_now().date()
    if not isinstance(text, str) or not text.strip():
        return None
    cleaned = " ".join(text.translate(str.maketrans("／－．", "/-.")).split())
    for match in _NUMERIC_DATE_RE.finditer(cleaned):
        value = _valid_date(match["y"], match["m"], match["d"], today)
        if value:
            return value
    for pattern in (_EN_MONTH_DAY_YEAR, _EN_DAY_MONTH_YEAR):
        for match in pattern.finditer(cleaned):
            month = _MONTHS[match["mon"].lower()[:3]]
            value = _valid_date(match["y"], str(month), match["d"], today)
            if value:
                return value
    if re.search(
        r"(?<![A-Za-z])(?:今天|今日|today)(?![A-Za-z])", cleaned, re.IGNORECASE
    ):
        return today
    if re.search(
        r"(?<![A-Za-z])(?:昨天|昨日|yesterday)(?![A-Za-z])", cleaned, re.IGNORECASE
    ):
        return today - timedelta(days=1)
    return None


_TIME_RE = re.compile(
    r"(?<!\d)(?P<h>[01]?\d|2[0-3])\s*[:：]\s*(?P<m>[0-5]\d)(?:\s*[:：]\s*(?P<s>[0-5]\d))?(?!\d)"
)


def _time_suffix(text: str) -> str:
    match = _TIME_RE.search(text)
    if not match:
        return ""
    hour = int(match["h"])
    meridiem = text[match.end() : match.end() + 4].lstrip().lower()
    if meridiem.startswith("pm") and hour < 12:
        hour += 12
    elif meridiem.startswith("am") and hour == 12:
        hour = 0
    return f"{hour:02d}:{int(match['m']):02d}:{int(match['s'] or 0):02d}"


def _stamp(value: date, text: str = "") -> str:
    suffix = _time_suffix(text)
    return f"{value.isoformat()} {suffix}" if suffix else value.isoformat()


def _parse_value_text(text: str, today: date) -> tuple[date, str] | None:
    if not isinstance(text, str):
        return None
    value = text.strip().lstrip(":：-—| ").strip()
    if not value:
        return None
    match = _LOGIN_LABEL_RE.match(value) or _ACTIVITY_LABEL_RE.match(value)
    if match:
        value = match.group("rest").strip().lstrip(":：-—| ").strip()
        if not value:
            return None
    # 只接受值开头的明确日期，避免把容器里另一个字段的日期误认成登录日期。
    head = value[:64]
    if re.match(
        rf"^{_WEEKDAY_PREFIX}(?:(?:19|20)\d{{2}}\s*[-/.年]|(?:{_MONTH_PATTERN})\.?\s+\d{{1,2}}|"
        rf"\d{{1,2}}(?:st|nd|rd|th)?[\s\-]+(?:{_MONTH_PATTERN})\.?\s)",
        head,
        re.IGNORECASE,
    ):
        parsed = parse_date(head, today)
        return (parsed, _stamp(parsed, head)) if parsed else None
    if re.match(r"^(?:今天|今日|today)(?![A-Za-z])", head, re.IGNORECASE):
        return today, _stamp(today, head)
    if re.match(r"^(?:昨天|昨日|yesterday)(?![A-Za-z])", head, re.IGNORECASE):
        yesterday = today - timedelta(days=1)
        return yesterday, _stamp(yesterday, head)
    return None


def _parse_labeled_date(
    root: Any,
    today: date,
    label_re: re.Pattern[str],
    search_re: re.Pattern[str],
) -> tuple[bool, date | None, str]:
    seen = False
    for node in root.iter():
        if not isinstance(node.tag, str) or node.tag in _SKIP_TAGS:
            continue
        direct = _direct_text(node)
        if not direct:
            continue
        match = label_re.match(direct)
        if not match:
            continue
        seen = True
        remainder = match.group("rest").strip()
        if remainder:
            parsed = _parse_value_text(remainder, today)
            if parsed:
                return True, parsed[0], parsed[1]
            # 同一字段文本后面还有别的内容（如 Last Login IP），不能转而读取后面的单元格。
            continue
        for value in _following_values(node):
            parsed = _parse_value_text(value, today)
            if parsed:
                return True, parsed[0], parsed[1]
    raw_text = _text(root)
    for match in search_re.finditer(raw_text):
        seen = True
        remainder = raw_text[match.end() : match.end() + 72]
        parsed = _parse_value_text(remainder, today)
        if parsed:
            return True, parsed[0], parsed[1]
    return seen, None, ""


def _parse_login_date(root: Any, today: date) -> tuple[date | None, str]:
    seen, day, at = _parse_labeled_date(root, today, _LOGIN_LABEL_RE, _LOGIN_SEARCH_RE)
    if day is not None:
        return day, at
    # 页面明确给出最近登录字段但值为 Never 等不可用内容时，不拿最近动向顶替。
    if seen:
        return None, ""
    _, day, at = _parse_labeled_date(
        root, today, _ACTIVITY_LABEL_RE, _ACTIVITY_SEARCH_RE
    )
    return day, at


def _normalized(text: str) -> str:
    return " ".join(text.casefold().split())


def _parked_values(root: Any) -> set[bool]:
    """只认完整字段和紧邻的值，不沿用日期解析的跨字段、属性及全文回退。"""
    states: set[bool] = set()
    identities: dict[str, set[str]] = {"uid": set(), "name": set()}
    for node in root.xpath(
        "//td | //th | //dt | //li | //div | //p | //span | //strong | //b | //label"
    ):
        # 原日期逻辑取第一个身份字段。封存状态不能归给混有多个账号的页面。
        direct = _direct_text(node)
        for key, pattern in (("uid", _USERID_LABEL_RE), ("name", _USERNAME_LABEL_RE)):
            match = pattern.match(direct)
            if not match:
                continue
            identity = match["rest"].strip()
            if not identity and node.getnext() is not None:
                identity = _text(node.getnext())
            if identity:
                identities[key].add(_normalized(identity))
                if len(identities[key]) > 1:
                    return set()
        text = _normalized(_text(node))
        if not text or len(text) > 64:
            continue
        inline = _PARKED_INLINE_RE.fullmatch(text)
        if not inline and not _PARKED_LABEL_RE.fullmatch(text):
            continue
        if node.xpath(
            "ancestor-or-self::a | ancestor::button | ancestor::noscript | ancestor::nav"
            " | .//a | .//button | .//select | .//input | .//noscript"
        ):
            continue
        if inline:
            value = inline[1]
        else:
            sibling = node.getnext()
            if sibling is None or (node.tail or "").strip():
                continue
            if node.tag in ("th", "td"):
                if sibling.tag != "td":
                    continue
            elif node.tag == "dt":
                if sibling.tag != "dd":
                    continue
            elif node.tag not in (
                "span",
                "strong",
                "b",
                "label",
            ) or sibling.tag not in ("span", "strong", "b", "em"):
                continue
            if sibling.xpath(".//a | .//button | .//select | .//input | .//noscript"):
                continue
            value = _normalized(_text(sibling))
        if value in _PARKED_TRUE:
            states.add(True)
        elif value in _PARKED_FALSE:
            states.add(False)
    return states


def _matches_username(value: str, expected: str) -> bool:
    normalized_value = _normalized(value)
    normalized_expected = _normalized(expected)
    if not normalized_value or not normalized_expected:
        return False
    if normalized_value == normalized_expected:
        return True
    for suffix in (" (", " [", " ·", " -", " "):
        if normalized_value.startswith(normalized_expected + suffix):
            return True
    return False


def _identity_matches(root: Any, expected_userid: str, expected_username: str) -> bool:
    """只有当页面给出与当前快照一致的身份证据时才接受。"""
    usernames: list[str] = []
    userids: list[str] = []
    for node in root.iter():
        if not isinstance(node.tag, str) or node.tag in _SKIP_TAGS:
            continue
        direct = _direct_text(node)
        if not direct:
            continue
        username_match = _USERNAME_LABEL_RE.match(direct)
        if username_match:
            remainder = username_match.group("rest").strip()
            values = [remainder] if remainder else _following_values(node)
            for value in values:
                cleaned = value.strip()
                match_value = _USERNAME_LABEL_RE.match(cleaned)
                if match_value:
                    cleaned = match_value.group("rest").strip()
                # 用户名字段旁常跟勋章、用户组等带冒号的字段，不能当作账号名。
                if (
                    not cleaned
                    or _NON_USERNAME.search(cleaned)
                    or (re.search(r"[:：]", cleaned) and not match_value)
                ):
                    continue
                usernames.append(cleaned)
        userid_match = _USERID_LABEL_RE.match(direct)
        if userid_match:
            remainder = userid_match.group("rest").strip()
            values = [remainder] if remainder else _following_values(node)
            for value in values:
                cleaned = value.strip()
                match_value = _USERID_LABEL_RE.match(cleaned)
                if match_value:
                    cleaned = match_value.group("rest").strip()
                digits = re.search(r"(?<!\d)\d{1,19}(?!\d)", cleaned)
                if digits:
                    userids.append(digits.group())
    if (
        expected_userid
        and userids
        and expected_userid.isdigit()
        and expected_userid not in userids
    ):
        return False
    username_ok = bool(
        expected_username
        and any(_matches_username(value, expected_username) for value in usernames)
    )
    if expected_username and usernames and not username_ok:
        return False
    if expected_userid.isdigit() and expected_userid in userids:
        return True
    if username_ok:
        return True
    headings = root.xpath(
        "//h1 | //h2 | //h3 | //*[@itemprop='name'] | "
        "//*[contains(@class,'username') or contains(@class,'user-name') or "
        "contains(@class,'user_name') or contains(@class,'User_Name') or "
        "contains(@class,'user-info')]"
    )
    for heading in headings:
        text = _text(heading)
        if expected_username and _matches_username(text, expected_username):
            return True
        digits = re.search(r"\d+", text)
        if (
            expected_userid
            and digits
            and re.fullmatch(r"(?:#|id\s*[:：]?\s*)?\d+", text, re.IGNORECASE)
            and digits.group() == expected_userid
        ):
            return True
    if expected_username:
        title = root.xpath("string(//title)")
        if re.search(
            rf"(?:用户详情|用戶詳情|个人中心|個人中心|user\s+details?|profile)"
            rf"\s*[-–—|:：]\s*{re.escape(expected_username)}(?:\s|$|[-–—|])",
            title,
            re.IGNORECASE,
        ) or re.search(
            rf"^\s*{re.escape(expected_username)}\s*(?:[-–—|·:]|的\s*(?:个人)?(?:资料|資料|空间|空間|主页|主頁))",
            title,
            re.IGNORECASE,
        ):
            return True
    if expected_userid:
        # 顶栏、侧栏或用户面板中的个人中心链接都算同一账号证据。
        for href in root.xpath("//a/@href"):
            if re.search(
                rf"(?:userdetails\.php|user\.php)\?(?:[^\"']*&(?:amp;)?)?(?:id|uuid)={re.escape(expected_userid)}(?:\D|$)",
                href,
            ):
                return True
    return False


def _looks_logged_in(root: Any, expected_userid: str, expected_username: str) -> bool:
    if root.xpath(
        "//a[contains(@href,'logout') or contains(@onclick,'logout') or contains(@data-url,'logout')] "
        "| //form[contains(@action,'logout')]"
    ):
        return True
    if root.xpath("//input[@type='password']") and root.xpath(
        "//form[contains(@action,'login') or contains(@action,'takelogin') or contains(@id,'login')]"
    ):
        return False
    if root.xpath(
        "//*[contains(@class,'user-info') or @id='myitem' or contains(@class,'user-panel')]//a"
    ):
        return True
    return _identity_matches(root, expected_userid, expected_username)


def parse_last_login(
    html: str,
    today: date | None = None,
    expected_userid: str = "",
    expected_username: str = "",
) -> date | None:
    """解析个人中心 HTML；需要登录页面和一致/可核实的身份。"""
    if not html or not html.strip():
        return None
    root = _clean_root(html)
    if root is None:
        return None
    if not _looks_logged_in(root, expected_userid, expected_username):
        return None
    if not _identity_matches(root, expected_userid, expected_username):
        return None
    day, _ = _parse_login_date(root, today or plugin_now().date())
    return day


def _candidate_urls(base: str, userid: str, username: str) -> list[str]:
    urls: list[str] = []
    if userid:
        quoted = quote(userid, safe="")
        if _UUID_RE.fullmatch(userid):
            urls.append(urljoin(base, f"userdetails.php?uuid={quoted}"))
        urls.append(urljoin(base, f"userdetails.php?id={quoted}"))
        urls.append(urljoin(base, f"user.php?id={quoted}"))
    if username:
        urls.append(urljoin(base, f"users/{quote(username, safe='')}"))
    if userid and not username:
        urls.append(urljoin(base, f"users/{quote(userid, safe='')}"))
    return list(dict.fromkeys(urls))


def _redirects_to_login(response: Any) -> bool:
    headers = getattr(response, "headers", None)
    location = ""
    if headers is not None:
        try:
            location = str(headers.get("Location") or headers.get("location") or "")
        except (AttributeError, TypeError):
            location = ""
    return bool(
        re.search(r"(?:login|takelogin|sign[\s-]?in|auth)", location, re.IGNORECASE)
    )


def read_last_login(
    site: Any,
    userid: str = "",
    username: str = "",
    today: date | None = None,
) -> ProfileResult:
    """只读 GET 个人中心，失败不更新任何保号记录。"""
    base = homepage(getattr(site, "url", ""))
    insecure = base.startswith("http://")
    if insecure:
        # 站点配置仍为 HTTP 时，只读核验尝试同主机 HTTPS，Cookie 不经过明文连接。
        base = "https://" + base[len("http://") :]
    if not base.startswith("https://"):
        return ProfileResult(message=MESSAGE_NOT_SECURE)
    cookie = str(getattr(site, "cookie", "") or "").strip()
    if not cookie:
        return ProfileResult(message=MESSAGE_NO_COOKIE)
    userid = str(userid or "").strip()
    username = str(username or "").strip()
    candidates = _candidate_urls(base, userid, username)
    if not candidates or (not userid and not username):
        return ProfileResult(message=MESSAGE_NO_ACCOUNT)
    now = today or plugin_now().date()
    last_message = MESSAGE_NOT_SECURE if insecure else MESSAGE_UNAVAILABLE
    states: set[bool] = set()
    day = None
    at = ""
    try:
        with closing(
            RequestUtils(
                cookies=site.cookie,
                ua=site.ua or settings.SITE_USER_AGENT,
                proxies=settings.PROXY if site.proxy else None,
                timeout=6,
                verify=True,
                accept_type="text/html",
            )
        ) as client:
            for url in candidates:
                response = client.get_res(url=url, allow_redirects=False)
                if response is None:
                    continue
                status = getattr(response, "status_code", 0)
                if status in (301, 302, 303, 307, 308):
                    if _redirects_to_login(response):
                        last_message = MESSAGE_LOGGED_OUT
                    else:
                        last_message = MESSAGE_UNAVAILABLE
                    continue
                if status != 200:
                    last_message = MESSAGE_UNAVAILABLE
                    continue
                html = RequestUtils.get_decoded_html_content(response)
                if not isinstance(html, str) or not html.strip():
                    continue
                root = _clean_root(html)
                if root is None:
                    continue
                if not _looks_logged_in(root, userid, username):
                    last_message = MESSAGE_LOGGED_OUT
                    continue
                if not _identity_matches(root, userid, username):
                    last_message = MESSAGE_MISMATCH
                    continue
                states.update(_parked_values(root))
                day, at = _parse_login_date(root, now)
                if day is None:
                    last_message = MESSAGE_NO_DATE
                    continue
                last_message = MESSAGE_OK
                break
    except (OSError, ValueError, TypeError, RuntimeError, etree.LxmlError):
        return ProfileResult(
            message=MESSAGE_NOT_SECURE if insecure else MESSAGE_UNAVAILABLE
        )
    parked = next(iter(states)) if len(states) == 1 else None
    return ProfileResult(day=day, message=last_message, parked=parked, at=at)
