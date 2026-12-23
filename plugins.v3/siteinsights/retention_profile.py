"""只读读取站点个人中心明确标注的最近登录/最近动向日期。"""

import re
from contextlib import closing
from dataclasses import dataclass, field
from datetime import date, timedelta
from typing import Any
from urllib.parse import parse_qs, unquote, urljoin, urlsplit

from app.sdk.config import settings
from app.sdk.network import RequestUtils
from lxml import etree

from . import field_rules, site_routes
from .clock import plugin_now
from .proxy import proxy_for
from .statistics import homepage

MESSAGE_OK = "已读取站点个人中心的最近登录/最近动向日期。"
MESSAGE_NO_COOKIE = "站点管理未配置 Cookie，无法读取个人中心。"
MESSAGE_NOT_SECURE = "站点必须使用 HTTPS 才能读取个人中心。"
MESSAGE_UNAVAILABLE = "暂时无法读取站点个人中心，请稍后重试。"
MESSAGE_LOGGED_OUT = "站点登录状态已失效，请更新站点 Cookie 后刷新站点数据。"
MESSAGE_NO_DATE = "个人中心未显示明确的最近登录或最近动向日期。"
MESSAGE_MISMATCH = "无法核实个人中心账号与当前快照一致，未更新。"
MESSAGE_NO_ACCOUNT = "缺少有效的站点账号标识，请先刷新站点数据。"
MESSAGE_DYNAMIC = "站点个人中心由前端动态渲染，静态页面未包含最近动向。"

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
            rf"^\s*(?P<label>{label})(?!\s*[（(])"
            r"(?:\s*(?:时间|時間|日期|time|date))?\s*[:：\-—|]?\s*(?P<rest>.*)$",
            re.IGNORECASE,
        ),
        re.compile(
            rf"(?P<label>{label})(?!\s*[（(])"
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
    if re.match(r"^(?:刚刚|剛剛|just\s+now)(?![A-Za-z])", head, re.IGNORECASE):
        return today, today.isoformat()
    relative_en = _RELATIVE_EN_RE.match(head)
    if relative_en:
        raw_amount = relative_en["n"].lower()
        amount = 1 if raw_amount in ("a", "an") else int(raw_amount)
        unit = relative_en["unit"].lower()
        if 0 <= amount <= 3650:
            if unit in ("second", "minute", "hour"):
                days = 0
            elif unit == "day":
                days = amount
            elif unit == "week":
                days = amount * 7
            elif unit == "month":
                days = amount * 30
            else:
                days = amount * 365
            value = today - timedelta(days=days)
            return value, value.isoformat()
    relative = _RELATIVE_RE.match(head)
    if relative:
        amount = int(relative["n"])
        unit = relative["unit"].lower()
        if 0 <= amount <= 3650:
            if unit in (
                "秒",
                "秒钟",
                "秒鐘",
                "分钟",
                "分鐘",
                "分",
                "小时",
                "小時",
                "时",
                "時",
            ):
                days = 0
            elif unit in ("天", "日"):
                days = amount
            elif unit in ("周", "週", "星期"):
                days = amount * 7
            elif unit in ("个月", "個月", "月"):
                days = amount * 30
            else:
                days = amount * 365
            value = today - timedelta(days=days)
            return value, value.isoformat()
    return None


_RELATIVE_RE = re.compile(
    r"^(?P<n>\d{1,4})\s*(?P<unit>秒钟?|秒鐘?|分钟|分鐘|分|小时|小時|时|時|天|日|周|週|星期|个月|個月|月|年)\s*前"
)
_RELATIVE_EN_RE = re.compile(
    r"^(?P<n>a|an|\d{1,4})\s*"
    r"(?P<unit>second|minute|hour|day|week|month|year)s?\s+ago(?![A-Za-z])",
    re.IGNORECASE,
)


def _is_date_like(text: str) -> bool:
    if not isinstance(text, str):
        return False
    value = text.strip()
    if not value:
        return False
    if parse_date(value, date(2100, 1, 1)) is not None:
        return True
    return bool(
        re.search(
            r"never|从未|從未|未登录|未登入|无记录|無記錄|刚刚|剛剛|just\s+now|ago|"
            r"\d+\s*(?:秒|分钟|分鐘|分|小时|小時|天|日|周|个月|個月|月|年)\s*前|"
            r"今天|今日|today|昨天|昨日|yesterday|"
            r"(?:19|20)\d{2}\s*[-/.年]\s*\d{1,2}",
            value,
            re.IGNORECASE,
        )
    )


def _collect_labeled(
    root: Any,
    today: date,
    label_re: re.Pattern[str],
    search_re: re.Pattern[str],
) -> tuple[bool, dict[date, str]]:
    seen = False
    dates: dict[date, str] = {}

    def add(text: str) -> None:
        parsed = _parse_value_text(text, today)
        if parsed and parsed[0] not in dates:
            dates[parsed[0]] = parsed[1]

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
            add(remainder)
            continue
        for value in _following_values(node):
            parsed = _parse_value_text(value, today)
            if parsed:
                if parsed[0] not in dates:
                    dates[parsed[0]] = parsed[1]
                break
    if not dates:
        raw_text = _text(root)
        for match in search_re.finditer(raw_text):
            seen = True
            remainder = raw_text[match.end() : match.end() + 72]
            add(remainder)
    return seen, dates


def _extract_login(
    root: Any, today: date, adapter: Any = None, engine: str = ""
) -> tuple[bool, date | None, str]:
    """按 显式XPath -> 引擎预设 -> 通用标签 的顺序提取登录/动向日期。"""
    if adapter is not None:
        lines = field_rules.parse_xpath_lines(adapter.last_login_xpath)
        if lines:
            rule = field_rules.FieldRule(
                "last_login", lines, filters=("normalize_space",)
            )
            for value in field_rules.rule_values(root, rule):
                parsed = _parse_value_text(value, today)
                if parsed:
                    return True, parsed[0], parsed[1]
    preset_login_seen = False
    preset_login: dict[date, str] = {}
    preset_activity_seen = False
    preset_activity: dict[date, str] = {}
    if engine:
        for value in field_rules.all_values(
            root, field_rules.preset_rules(engine, "last_login")
        ):
            if not _is_date_like(value):
                continue
            preset_login_seen = True
            parsed = _parse_value_text(value, today)
            if parsed and parsed[0] not in preset_login:
                preset_login[parsed[0]] = parsed[1]
        for value in field_rules.all_values(
            root, field_rules.preset_rules(engine, "last_activity")
        ):
            if not _is_date_like(value):
                continue
            preset_activity_seen = True
            parsed = _parse_value_text(value, today)
            if parsed and parsed[0] not in preset_activity:
                preset_activity[parsed[0]] = parsed[1]
    generic_login_seen, generic_login = _collect_labeled(
        root, today, _LOGIN_LABEL_RE, _LOGIN_SEARCH_RE
    )
    login_seen = preset_login_seen or generic_login_seen
    login_dates = {**generic_login, **preset_login}
    if login_seen and login_dates:
        if len(login_dates) == 1:
            day = next(iter(login_dates))
            return True, day, login_dates[day]
        return True, None, ""
    generic_activity_seen, generic_activity = _collect_labeled(
        root, today, _ACTIVITY_LABEL_RE, _ACTIVITY_SEARCH_RE
    )
    activity_dates = {**generic_activity, **preset_activity}
    if preset_activity_seen or generic_activity_seen:
        if len(activity_dates) == 1:
            day = next(iter(activity_dates))
            return False, day, activity_dates[day]
        return False, None, ""
    return False, None, ""


def _parse_login_date(root: Any, today: date) -> tuple[date | None, str]:
    _, day, at = _extract_login(root, today)
    return day, at


def _normalized(text: str) -> str:
    return " ".join(text.casefold().split())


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
        uid = re.escape(expected_userid)
        for href in root.xpath("//a/@href"):
            if re.search(
                rf"(?:userdetails\.php|user\.php)\?(?:[^\"']*&(?:amp;)?)?"
                rf"(?:id|u|uid|user_id|userid|uuid)={uid}(?:\D|$)"
                rf"|(?:^|/)(?:u|users?)/{uid}(?:[/?#]|$)",
                href,
            ):
                return True
    return False


def _identity_from_profile_url(url: str) -> tuple[str, str]:
    """从发现到的个人主页链接反推账号 ID 或用户名。"""
    try:
        parts = urlsplit(url)
    except ValueError:
        return "", ""
    path = unquote(parts.path or "")
    params = parse_qs(parts.query or "")
    if re.search(
        r"/(?:userdetails\.php|user\.php|usercp\.php|control_panel|profile)(?:/|$)",
        path,
        re.IGNORECASE,
    ):
        for key in ("id", "uid", "user_id", "userid", "uuid", "u"):
            values = params.get(key) or []
            if values and values[0].strip():
                return values[0].strip(), ""
        return "", ""
    match = re.fullmatch(r"/(?:u|user|users|profile|member)/([^/]+)/?", path)
    if match:
        value = match.group(1).strip()
        if not value:
            return "", ""
        if value.isdigit() or _UUID_RE.fullmatch(value):
            return value, ""
        return "", value
    return "", ""


def _profile_alias(url: str, base: str) -> str:
    """部分站点 /u/<id> 会跳转到 user.php?u=<id>，只读路径直接尝试后者。"""
    try:
        path = unquote(urlsplit(url).path or "")
    except ValueError:
        return ""
    match = re.fullmatch(r"/u/(\d+)/?", path)
    if not match:
        return ""
    alias = urljoin(base, f"user.php?u={match.group(1)}")
    return alias if alias != url else ""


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


@dataclass
class ProfilePage:
    root: Any = None
    message: str = ""
    day: date | None = None
    at: str = ""
    login_seen: bool = False
    engine: str = ""
    gazelle: dict[str, Any] = field(default_factory=dict)


def _candidate_urls(base: str, userid: str, username: str) -> list[str]:
    return site_routes.profile_candidates(base, userid, username)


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


def _gazelle_identity(fields: dict[str, Any], userid: str, username: str) -> bool:
    gid = str(fields.get("id") or "")
    gname = str(fields.get("username") or "")
    matched = False
    if userid and gid:
        if gid != str(userid):
            return False
        matched = True
    if username and gname:
        if _normalized(gname) != _normalized(username):
            return False
        matched = True
    return matched if (userid or username) else True


def read_profile_page(
    site: Any,
    *,
    userid: str = "",
    username: str = "",
    today: date | None = None,
    profile_template: str = "",
    adapter: Any = None,
    need_gazelle: bool = False,
    max_requests: int = 9,
    use_system_proxy: bool = False,
) -> ProfilePage:
    """读取个人中心页面并提取最近登录/最近动向日期。"""
    base = homepage(getattr(site, "url", ""))
    insecure = base.startswith("http://")
    if insecure:
        base = "https://" + base[len("http://") :]
    if not base.startswith("https://"):
        return ProfilePage(message=MESSAGE_NOT_SECURE)
    cookie = str(getattr(site, "cookie", "") or "").strip()
    if not cookie:
        return ProfilePage(message=MESSAGE_NO_COOKIE)
    userid = str(userid or "").strip()
    username = str(username or "").strip()
    engine_explicit = getattr(adapter, "engine", "") if adapter is not None else ""
    preset_profile = field_rules.profile_preset_url(engine_explicit, userid, username)
    candidates = site_routes.profile_candidates(
        base,
        userid,
        username,
        profile_template or (getattr(adapter, "profile_url", "") if adapter else ""),
        preset_profile,
    )
    now = today or plugin_now().date()
    last_message = MESSAGE_NOT_SECURE if insecure else MESSAGE_UNAVAILABLE
    day: date | None = None
    at = ""
    login_seen = False
    root_result = None
    engine_result = ""
    gazelle: dict[str, Any] = {}
    tried: set[str] = set()
    total = 0
    discover_reason = ""
    max_requests = max(1, min(int(max_requests), 9))

    try:
        with closing(
            RequestUtils(
                cookies=site.cookie,
                ua=site.ua or settings.SITE_USER_AGENT,
                proxies=proxy_for(site, use_system_proxy),
                timeout=6,
                verify=True,
                accept_type="text/html",
            )
        ) as client:

            def inspect(url: str) -> bool:
                nonlocal last_message, day, at, login_seen, root_result
                nonlocal engine_result, total
                if url in tried or total >= max_requests:
                    return False
                tried.add(url)
                total += 1
                response = client.get_res(url=url, allow_redirects=False)
                if response is None:
                    return False
                status = getattr(response, "status_code", 0)
                if status in (301, 302, 303, 307, 308):
                    if _redirects_to_login(response):
                        last_message = MESSAGE_LOGGED_OUT
                    else:
                        last_message = MESSAGE_UNAVAILABLE
                    return False
                if status != 200:
                    last_message = MESSAGE_UNAVAILABLE
                    return False
                html = RequestUtils.get_decoded_html_content(response)
                if not isinstance(html, str) or not html.strip():
                    return False
                root = _clean_root(html)
                if root is None:
                    return False
                if not _looks_logged_in(root, userid, username):
                    last_message = MESSAGE_LOGGED_OUT
                    return False
                if not _identity_matches(root, userid, username):
                    last_message = MESSAGE_MISMATCH
                    return False
                page_engine = field_rules.detect_engine(
                    root, html, url, explicit=engine_explicit
                )
                page_login_seen, page_day, page_at = _extract_login(
                    root, now, adapter, page_engine
                )
                login_seen = login_seen or page_login_seen
                root_result = root
                engine_result = page_engine
                if page_day is None:
                    text = _text(root)
                    dynamic = len(text) < 120 and root.xpath(
                        "//script | //div[@id='app' or @id='root']"
                    )
                    last_message = MESSAGE_DYNAMIC if dynamic else MESSAGE_NO_DATE
                    return False
                day = page_day
                at = page_at
                last_message = MESSAGE_OK
                return True

            for url in candidates:
                if inspect(url):
                    break
            if day is None and total < max_requests:
                discovered, used, discover_reason = (
                    site_routes.fetch_discovered_profiles(
                        client,
                        base,
                        userid,
                        username,
                        seen=tried,
                        with_reason=True,
                    )
                )
                total += used
                for url in discovered:
                    if total >= max_requests:
                        break
                    if not userid and not username:
                        found_uid, found_name = _identity_from_profile_url(url)
                        if not found_uid and not found_name:
                            continue
                        userid, username = found_uid, found_name
                    if inspect(url):
                        break
                    alias = _profile_alias(url, base)
                    if (
                        alias
                        and total < max_requests
                        and alias not in tried
                        and inspect(alias)
                    ):
                        break
            if (
                day is None
                and not login_seen
                and engine_explicit == "gazelle_json"
                and total < max_requests
            ):
                payload, used = site_routes.fetch_gazelle_user(client, base, userid)
                total += used
                fields = field_rules.gazelle_fields(payload)
                if fields and _gazelle_identity(fields, userid, username):
                    gazelle = fields
                    activity = str(fields.get("last_activity") or "")
                    parsed = _parse_value_text(activity, now) if activity else None
                    if parsed is None and activity:
                        parsed_day = parse_date(activity, now)
                        if parsed_day is not None:
                            parsed = (parsed_day, _stamp(parsed_day, activity))
                    if parsed is not None:
                        day, at = parsed
                        last_message = MESSAGE_OK
                        engine_result = engine_result or "gazelle_json"
    except (OSError, ValueError, TypeError, RuntimeError, etree.LxmlError):
        return ProfilePage(
            message=MESSAGE_NOT_SECURE if insecure else MESSAGE_UNAVAILABLE
        )
    if day is None and not (userid or username):
        if discover_reason == "logged_out":
            last_message = MESSAGE_LOGGED_OUT
        elif discover_reason == "unavailable":
            last_message = MESSAGE_UNAVAILABLE
        else:
            last_message = MESSAGE_NO_ACCOUNT
    return ProfilePage(
        root=root_result,
        message=last_message,
        day=day,
        at=at,
        login_seen=login_seen,
        engine=engine_result,
        gazelle=gazelle,
    )


def read_last_login(
    site: Any,
    userid: str = "",
    username: str = "",
    today: date | None = None,
    profile_template: str = "",
    adapter: Any = None,
    use_system_proxy: bool = False,
) -> ProfileResult:
    """只读 GET 个人中心，失败不更新任何保号记录。"""
    page = read_profile_page(
        site,
        userid=userid,
        username=username,
        today=today,
        profile_template=profile_template,
        adapter=adapter,
        need_gazelle=False,
        use_system_proxy=use_system_proxy,
    )
    return ProfileResult(day=page.day, message=page.message, at=page.at)
