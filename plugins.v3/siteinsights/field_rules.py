"""共享字段解析管道：XPath 多候选、白名单过滤器、内置引擎预设与 JSON 字段提取。"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date
from typing import Any
from urllib.parse import parse_qs, urlsplit

from lxml import etree

MAX_XPATHS = 5
MAX_XPATH_LENGTH = 512
ENGINES = ("nexusphp", "unit3d", "gazelle_json", "custom")
ENGINE_LABELS = {
    "": "自动识别",
    "nexusphp": "NexusPHP",
    "unit3d": "Unit3D",
    "gazelle_json": "Gazelle JSON API",
    "custom": "通用（不套引擎预设）",
}
_SIZE_UNITS = {
    "b": 1,
    "kb": 1024,
    "kib": 1024,
    "mb": 1024**2,
    "mib": 1024**2,
    "gb": 1024**3,
    "gib": 1024**3,
    "tb": 1024**4,
    "tib": 1024**4,
    "pb": 1024**5,
    "pib": 1024**5,
    "k": 1024,
    "m": 1024**2,
    "g": 1024**3,
    "t": 1024**4,
    "p": 1024**5,
}
_DATE_RE = re.compile(
    r"(?<!\d)(?P<y>(?:19|20)\d{2})\s*[-/.年]\s*(?P<m>\d{1,2})\s*[-/.月]\s*(?P<d>\d{1,2})(?:\s*日)?(?!\d)"
)
_TIME_RE = re.compile(
    r"(?<!\d)(?P<h>[01]?\d|2[0-3])\s*[:：]\s*(?P<m>[0-5]\d)(?:\s*[:：]\s*(?P<s>[0-5]\d))?(?!\d)"
)
_NUMBER_RE = re.compile(r"(-?\d[\d,]*(?:\.\d+)?)\s*(万|萬|w)?", re.IGNORECASE)
_SIZE_RE = re.compile(
    r"(\d[\d,]*(?:\.\d+)?)\s*(PiB|PB|TiB|TB|GiB|GB|MiB|MB|KiB|KB|[TPGMK]B?|B)(?![A-Za-z])",
    re.IGNORECASE,
)


def normalize_engine(value: Any) -> str:
    if not isinstance(value, str):
        return ""
    cleaned = value.strip().lower()
    return cleaned if cleaned in ENGINES else ""


def parse_xpath_lines(value: Any) -> tuple[str, ...]:
    if not isinstance(value, str):
        return ()
    items: list[str] = []
    for line in value.splitlines():
        item = line.strip()
        if (
            not item
            or len(item) > MAX_XPATH_LENGTH
            or re.search(r"[\x00-\x1f\x7f]", item)
            or item in items
        ):
            continue
        items.append(item)
        if len(items) >= MAX_XPATHS:
            break
    return tuple(items)


@dataclass(frozen=True)
class FieldRule:
    field: str
    xpaths: tuple[str, ...] = ()
    extract: str = "text"
    attr: str = ""
    filters: tuple[str, ...] = ()
    source_kind: str = ""


def _node_text(node: Any) -> str:
    if isinstance(node, str):
        return " ".join(str(node).split())
    if not isinstance(node.tag, str):
        return ""
    return " ".join("".join(node.itertext()).split())


def _extract(node: Any, rule: FieldRule) -> str:
    if isinstance(node, str):
        return " ".join(node.split())
    if not isinstance(node.tag, str):
        return ""
    if rule.extract == "attr":
        value = node.get(rule.attr or "title") or ""
        return " ".join(value.split())
    if rule.extract == "href":
        value = node.get("href") or ""
        return value.strip()
    if rule.extract == "data":
        name = rule.attr or "data-value"
        return " ".join((node.get(name) or "").split())
    return _node_text(node)


def _parse_number(value: str) -> str | None:
    match = _NUMBER_RE.search(value)
    if not match:
        return None
    try:
        number = float(match[1].replace(",", ""))
    except ValueError:
        return None
    if match[2]:
        number *= 10000
    if number < 0:
        return None
    return str(int(number)) if number.is_integer() else str(number)


def _parse_size(value: str) -> str | None:
    match = _SIZE_RE.search(value)
    if not match:
        return None
    try:
        number = float(match[1].replace(",", ""))
    except ValueError:
        return None
    unit = match[2].lower()
    if number < 0 or unit not in _SIZE_UNITS:
        return None
    value = number * _SIZE_UNITS[unit]
    return str(int(value)) if value.is_integer() else str(value)


def _parse_date(value: str) -> str | None:
    match = _DATE_RE.search(value)
    if not match:
        return None
    try:
        parsed = date(int(match["y"]), int(match["m"]), int(match["d"]))
    except ValueError:
        return None
    if parsed.year < 1970:
        return None
    return parsed.isoformat()


def _parse_time(value: str) -> str | None:
    day = _parse_date(value)
    match = _TIME_RE.search(value)
    if not day or not match:
        return None
    return (
        f"{day} {int(match['h']):02d}:{int(match['m']):02d}:{int(match['s'] or 0):02d}"
    )


def _parse_duration(value: str) -> str | None:
    total = 0.0
    matched = False
    for amount, unit in re.findall(
        r"(\d+(?:\.\d+)?)\s*(天|日|days?|d|小时|小時|hours?|h|分钟|分鐘|minutes?|min|秒|seconds?|s)",
        value,
        re.IGNORECASE,
    ):
        matched = True
        number = float(amount)
        lowered = unit.lower()
        if lowered in ("天", "日", "day", "days", "d"):
            total += number * 86400
        elif lowered in ("小时", "小時", "hour", "hours", "h"):
            total += number * 3600
        elif lowered in ("分钟", "分鐘", "minute", "minutes", "min"):
            total += number * 60
        else:
            total += number
    return str(total) if matched else None


def _apply_filter(value: str, spec: str) -> str | None:
    parts = spec.split(":")
    name = parts[0].strip().lower()
    if name == "strip":
        return value.strip()
    if name == "normalize_space":
        return " ".join(value.split())
    if name == "lower":
        return value.lower()
    if name == "split_text":
        delimiter = parts[1] if len(parts) > 1 and parts[1] else " "
        index = 0
        if len(parts) > 2:
            try:
                index = int(parts[2])
            except ValueError:
                return None
        pieces = value.split(delimiter)
        if index < 0 or index >= len(pieces):
            return None
        return pieces[index].strip()
    if name == "parse_number":
        return _parse_number(value)
    if name == "parse_size":
        return _parse_size(value)
    if name == "parse_date":
        return _parse_date(value)
    if name == "parse_time":
        return _parse_time(value)
    if name == "parse_duration":
        return _parse_duration(value)
    if name == "query_param":
        param = parts[1] if len(parts) > 1 else ""
        if not param:
            return None
        try:
            values = parse_qs(urlsplit(value).query).get(param) or []
        except ValueError:
            return None
        return values[0] if values else None
    if name == "level_class":
        matches = re.findall(r"([A-Za-z][A-Za-z0-9_-]{1,40})_Name", value)
        if not matches:
            return None
        result = " ".join(max(matches, key=len).replace("_", " ").split())
        if result.casefold() in {"user", "username", "user name", "name"}:
            return None
        return result
    return None


def apply_filters(value: str, filters: tuple[str, ...]) -> str:
    current: str | None = value
    for spec in filters:
        if current is None:
            return ""
        current = _apply_filter(current, spec)
        if current is None:
            return ""
    return current.strip() if current else ""


def _xpath_value(root: Any, xpath: str, rule: FieldRule) -> str:
    try:
        result = root.xpath(xpath)
    except (etree.XPathError, ValueError, TypeError, AttributeError):
        return ""
    nodes = result if isinstance(result, list) else [result]
    for node in nodes:
        raw = _extract(node, rule)
        if not raw:
            continue
        value = apply_filters(raw, rule.filters)
        if value:
            return value
    return ""


def rule_values(root: Any, rule: FieldRule) -> list[str]:
    """按 XPath 顺序返回每条候选的首个非空值。"""
    values: list[str] = []
    for xpath in rule.xpaths[:MAX_XPATHS]:
        if len(xpath) > MAX_XPATH_LENGTH:
            continue
        value = _xpath_value(root, xpath, rule)
        if value and value not in values:
            values.append(value)
    return values


def first_value(root: Any, rules: tuple[FieldRule, ...]) -> str:
    """显式覆盖或单值场景：按顺序返回第一条合法值。"""
    for rule in rules:
        for value in rule_values(root, rule):
            return value
    return ""


def all_values(root: Any, rules: tuple[FieldRule, ...]) -> list[str]:
    values: list[str] = []
    for rule in rules:
        for value in rule_values(root, rule):
            if value not in values:
                values.append(value)
    return values


def _label_row_xpath(labels: tuple[str, ...], cell_class: str = "") -> str:
    conditions = " or ".join(
        f"contains(normalize-space(.), '{label}')" for label in labels
    )
    head = (
        f"td[contains(@class, '{cell_class}') and ({conditions})]"
        if cell_class
        else f"td[({conditions})]"
    )
    return f"//tr[{head}]/td[not(contains(@class, 'rowhead'))]"


def _label_sibling_xpath(labels: tuple[str, ...]) -> str:
    conditions = " or ".join(
        f"contains(normalize-space(.), '{label}')" for label in labels
    )
    return (
        f"//*[self::td or self::th or self::dt or self::span or self::strong or "
        f"self::b or self::label][({conditions})]/following-sibling::*[1]"
    )


NEXUS_LEVEL_LABELS = ("等级", "等級", "Class")
NEXUS_LOGIN_LABELS = (
    "最近登录",
    "最近登入",
    "上次登录",
    "上次登入",
    "最后登录",
    "Last Login",
)
NEXUS_ACTIVITY_LABELS = (
    "最近动向",
    "最近動向",
    "最近活动",
    "最近活動",
    "最近活跃",
    "最近活躍",
    "Last Action",
    "Last Activity",
)
NEXUS_SEED_LABELS = (
    "做种积分",
    "做種積分",
    "种子积分",
    "種子積分",
    "保种积分",
    "Seeding Points",
    "Bonus Points",
)
NEXUS_JOIN_LABELS = (
    "加入日期",
    "加入時間",
    "加入时间",
    "Join date",
    "Registration date",
)

UNIT3D_LOGIN_LABELS = ("Last login", "Last Login", "上次登录", "上次登入")


def _preset_rules() -> dict[str, dict[str, tuple[FieldRule, ...]]]:
    nexus: dict[str, tuple[FieldRule, ...]] = {
        "level_name": (
            FieldRule(
                "level_name",
                (
                    _label_row_xpath(NEXUS_LEVEL_LABELS, "rowhead") + "//img/@title",
                    _label_row_xpath(NEXUS_LEVEL_LABELS, "rowhead"),
                    _label_sibling_xpath(NEXUS_LEVEL_LABELS) + "//img/@title",
                    _label_sibling_xpath(NEXUS_LEVEL_LABELS),
                ),
                filters=("normalize_space",),
            ),
            FieldRule(
                "level_name",
                ("//*[@class and contains(@class, '_Name')]/@class",),
                filters=("level_class",),
            ),
        ),
        "last_login": tuple(
            FieldRule(
                "last_login",
                (
                    _label_row_xpath((label,), "rowhead"),
                    _label_sibling_xpath((label,)),
                ),
                filters=("normalize_space",),
                source_kind="login",
            )
            for label in NEXUS_LOGIN_LABELS
        ),
        "last_activity": tuple(
            FieldRule(
                "last_activity",
                (
                    _label_row_xpath((label,), "rowhead"),
                    _label_sibling_xpath((label,)),
                ),
                filters=("normalize_space",),
                source_kind="activity",
            )
            for label in NEXUS_ACTIVITY_LABELS
        ),
        "seed_points": tuple(
            FieldRule(
                "seed_points",
                (
                    _label_row_xpath((label,), "rowhead"),
                    _label_sibling_xpath((label,)),
                ),
                filters=("parse_number",),
                source_kind="seed_points",
            )
            for label in NEXUS_SEED_LABELS
        ),
        "join_time": (
            *(
                FieldRule(
                    "join_time",
                    (
                        _label_row_xpath((label,), "rowhead"),
                        _label_sibling_xpath((label,)),
                    ),
                    filters=("normalize_space",),
                    source_kind="join",
                )
                for label in NEXUS_JOIN_LABELS
            ),
            # IPT 等站点在个人资料页直接显示「Joined 12 Nov 2025 · 1 year ago」。
            FieldRule(
                "join_time",
                (
                    (
                        "//*[self::span or self::td]["
                        "starts-with(normalize-space(.), 'Joined') and "
                        "contains(normalize-space(.), ' 20')]"
                    ),
                ),
                filters=("normalize_space",),
                source_kind="join",
            ),
        ),
        "bonus_per_hour": (
            FieldRule(
                "bonus_per_hour",
                (
                    (
                        "//*[contains(normalize-space(.), '每小时能获取') or "
                        "contains(normalize-space(.), '每小時能獲取') or "
                        "contains(normalize-space(.), 'You are currently getting')]"
                    ),
                ),
                filters=("parse_number",),
                source_kind="bonus_per_hour",
            ),
        ),
    }
    unit3d: dict[str, tuple[FieldRule, ...]] = {
        "level_name": (
            FieldRule(
                "level_name",
                (
                    "//div[contains(@class, 'content')]//span[contains(@class, 'badge-user')]/@title",
                    "//div[contains(@class, 'content')]//span[contains(@class, 'badge-user')]",
                    "//a[contains(@class, 'user-tag__link')]/@title",
                ),
                filters=("normalize_space",),
            ),
        ),
        "last_login": tuple(
            FieldRule(
                "last_login",
                (
                    f"//dt[contains(normalize-space(.), '{label}')]/following-sibling::dd[1]//time/@title",
                    f"//dt[contains(normalize-space(.), '{label}')]/following-sibling::dd[1]//time/@datetime",
                    f"//dt[contains(normalize-space(.), '{label}')]/following-sibling::dd[1]",
                    f"//tr[td[contains(normalize-space(.), '{label}')]]/td[2]",
                ),
                filters=("normalize_space",),
                source_kind="login",
            )
            for label in UNIT3D_LOGIN_LABELS
        ),
        "join_time": (
            FieldRule(
                "join_time",
                (
                    "//time[contains(@class, 'profile__registration')]/@datetime",
                    "//time[contains(@class, 'profile__registration')]",
                    (
                        "//div[contains(@class, 'content')]//h4["
                        "contains(normalize-space(.), '注册日期') or "
                        "contains(normalize-space(.), 'Registration date')]"
                    ),
                ),
                filters=("normalize_space",),
                source_kind="join",
            ),
        ),
        "bonus_per_hour": (
            FieldRule(
                "bonus_per_hour",
                (
                    "//*[contains(normalize-space(.), 'per hour') or contains(normalize-space(.), '每小时')]",
                ),
                filters=("parse_number",),
                source_kind="bonus_per_hour",
            ),
        ),
    }
    return {"nexusphp": nexus, "unit3d": unit3d}


PRESET_RULES = _preset_rules()


def preset_rules(engine: str, field: str) -> tuple[FieldRule, ...]:
    return PRESET_RULES.get(normalize_engine(engine), {}).get(field, ())


def detect_engine(root: Any, html: str = "", url: str = "", explicit: str = "") -> str:
    """保守识别引擎；Gazelle JSON 只在显式配置时启用，避免额外请求。"""
    configured = normalize_engine(explicit)
    if configured == "custom":
        return ""
    if configured:
        return configured
    if root is not None:
        try:
            if root.xpath(
                "//span[contains(concat(' ', normalize-space(@class), ' '), ' badge-user ')] | "
                "//a[contains(concat(' ', normalize-space(@class), ' '), ' user-tag__link ')] | "
                "//li[contains(@class, 'ratio-bar__')]"
            ):
                return "unit3d"
            if root.xpath(
                "//td[contains(concat(' ', normalize-space(@class), ' '), ' rowhead ')] | "
                "//table[contains(@class, 'torrents')]"
            ):
                return "nexusphp"
        except (etree.XPathError, ValueError, TypeError, AttributeError):
            pass
    if html and (
        "userdetails.php?id=" in html
        or "mybonus.php" in html
        or "getusertorrentlistajax.php" in html
    ):
        return "nexusphp"
    return ""


def profile_preset_url(engine: str, userid: str = "", username: str = "") -> str:
    name = normalize_engine(engine)
    if name == "nexusphp":
        return "/userdetails.php?id={uid}"
    if name == "unit3d":
        return "/users/{username}" if username else ""
    if name == "gazelle_json":
        return "/user.php?id={uid}"
    return ""


def bonus_page_template(engine: str) -> str:
    name = normalize_engine(engine)
    if name == "nexusphp":
        return "/mybonus.php"
    if name == "unit3d":
        return "/users/{username}/earnings"
    return ""


def _gazelle_number(value: Any) -> float | None:
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        return float(value) if value >= 0 else None
    if isinstance(value, str):
        match = _NUMBER_RE.search(value)
        if not match:
            return None
        try:
            number = float(match[1].replace(",", ""))
        except ValueError:
            return None
        if match[2]:
            number *= 10000
        return number if number >= 0 else None
    return None


def _dig(source: Any, *keys: str) -> Any:
    current = source
    for key in keys:
        if not isinstance(current, dict):
            return None
        current = current.get(key)
    return current


def gazelle_fields(payload: Any) -> dict[str, Any]:
    """解析 Gazelle JSON 的一层 response/data 信封。"""
    if not isinstance(payload, dict):
        return {}
    body = payload.get("response")
    if not isinstance(body, dict):
        body = payload.get("data")
    if not isinstance(body, dict):
        return {}
    stats = body.get("stats") if isinstance(body.get("stats"), dict) else {}
    userstats = body.get("userstats") if isinstance(body.get("userstats"), dict) else {}
    community = body.get("community") if isinstance(body.get("community"), dict) else {}
    result: dict[str, Any] = {}
    for key, value in (
        ("id", body.get("id")),
        ("username", body.get("username")),
        ("level_name", userstats.get("class")),
        ("join_time", stats.get("joinedDate")),
        ("last_activity", stats.get("lastAccess")),
    ):
        if value not in (None, ""):
            result[key] = str(value)
    seed_raw = next(
        (
            userstats[key]
            for key in ("seedingBonusPoints", "seedingBonus", "seedPoints")
            if userstats.get(key) is not None
        ),
        None,
    )
    for key, value in (
        ("bonus", userstats.get("bonusPoints")),
        ("seeding_size", userstats.get("seedingSize")),
        ("seeding", community.get("seeding")),
        ("uploaded", community.get("uploaded")),
        ("downloaded", community.get("downloaded")),
        ("seed_points", seed_raw),
    ):
        number = _gazelle_number(value)
        if number is not None:
            result[key] = number
    bonus_hour = _gazelle_number(userstats.get("bonusPointsPerHour"))
    if bonus_hour is None:
        bonus_hour = _gazelle_number(userstats.get("seedingBonusPointsPerHour"))
    if bonus_hour is not None:
        result["bonus_per_hour"] = bonus_hour
    seeding_hour = _gazelle_number(userstats.get("seedingBonusPointsPerHour"))
    if seeding_hour is not None:
        result["seeding_bonus_per_hour"] = seeding_hour
    return result
