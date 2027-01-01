"""读取站点等级规则、个人中心做种积分与等级进度。"""

import copy
import re
from contextlib import closing
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from functools import lru_cache
from typing import Any
from urllib.parse import urljoin, urlsplit

from app.sdk.config import settings
from app.sdk.network import RequestUtils
from lxml import etree
from pydantic import BaseModel, Field

from . import field_rules, official, site_routes, tnode
from .clock import plugin_now
from .proxy import proxy_for
from .retention_profile import (
    MESSAGE_NO_DATE,
    MESSAGE_OK,
    _clean_root,
    _identity_matches,
    _looks_logged_in,
    _text,
    parse_date,
    read_profile_page,
)
from .site_presets import get_preset, normalize_domain
from .statistics import homepage

CACHE_VERSION = 4
CACHE_DAYS = 7
FAIL_CACHE_MINUTES = 30
PARTIAL_CACHE_HOURS = 6
_MAX_PRIVILEGES = 12
_MAX_DOC_REQUESTS = 8
_READ_EXCEPTIONS = (OSError, ValueError, TypeError, RuntimeError, etree.LxmlError)

_TRAD_LEVEL = str.maketrans(
    "週載傳積種達於過時間註冊級從無為須連續會僅錄陸號帳戶刪長瀏覽凍結",
    "周载传积种达于过时间注册级从无为须连续会仅录陆号账户删长浏览冻结",
)
_UNIT = {
    "k": 1024,
    "kb": 1024,
    "kib": 1024,
    "m": 1024**2,
    "mb": 1024**2,
    "mib": 1024**2,
    "g": 1024**3,
    "gb": 1024**3,
    "gib": 1024**3,
    "t": 1024**4,
    "tb": 1024**4,
    "tib": 1024**4,
    "p": 1024**5,
    "pb": 1024**5,
    "pib": 1024**5,
}
_SPECIAL_GROUP = re.compile(
    r"vip|贵宾|貴賓|retiree|养老|養老|donor|捐赠|捐贈", re.IGNORECASE
)
_MANAGER_GROUP = re.compile(
    r"uploader|发布员|發佈員|moderator|版主|admin|管理|staff|sysop|team leader|组长|組長|总版主|總版主",
    re.IGNORECASE,
)
_POINTS_LABEL = re.compile(
    r"^(?:做种积分|做種積分|种子积分|種子積分|保种积分|保種積分|seeding\s*points?|seed\s*points?|bonus\s*points?)\s*[:：]?$",
    re.IGNORECASE,
)
_POINTS_INLINE = re.compile(
    r"(?:做种积分|做種積分|种子积分|種子積分|保种积分|保種積分|seeding\s*points?|seed\s*points?|bonus\s*points?)\s*[:：]?\s*(-?[\d,]+(?:\.\d+)?)\s*(万|萬|w)?",
    re.IGNORECASE,
)
_HEADER_LEVEL = re.compile(
    r"等级|等級|级别|級別|用户组|用戶組|level|rank|class", re.IGNORECASE
)
_HEADER_REQ = re.compile(r"条件|條件|要求|升级|升級|requirement", re.IGNORECASE)
_HEADER_PRIV = re.compile(r"权限|權限|权益|權益|privilege", re.IGNORECASE)
_HEADER_DOWN = re.compile(r"降级|降級|降级条件", re.IGNORECASE)
_KEEP_RE = re.compile(
    r"永久保留|永远保留|永遠保留|不会被删除|不會被刪除|不被删除|免登录|免登入|永不(?:被)?删除"
)
_ALT_HINT = re.compile(
    r"任意一组|任意一個|任意一个|满足以下任|滿足以下任|one of the following|any one of",
    re.IGNORECASE,
)
_THRESHOLD_FIELDS = (
    "weeks",
    "upload",
    "download",
    "ratio",
    "seed_points",
    "seeding",
    "seeding_size",
    "seeding_time",
    "average_seeding_time",
    "bonus",
    "bonus_per_hour",
    "uploads",
    "leeching",
    "snatches",
    "posts",
    "adoptions",
    "hnr_unsatisfied",
)


class LevelEntry(BaseModel):
    name: str = ""
    weeks: float | None = None
    upload: float | None = None
    download: float | None = None
    ratio: float | None = None
    seed_points: float | None = None
    downgrade_ratio: float | None = None
    privileges: list[str] = []
    requirement: str = ""
    seeding: float | None = None
    seeding_size: float | None = None
    seeding_time: float | None = None
    average_seeding_time: float | None = None
    bonus: float | None = None
    bonus_per_hour: float | None = None
    seeding_bonus_per_hour: float | None = None
    uploads: float | None = None
    leeching: float | None = None
    snatches: float | None = None
    posts: float | None = None
    adoptions: float | None = None
    hnr_unsatisfied: float | None = None
    alternatives: list[dict[str, Any]] = Field(default_factory=list)
    group_type: str = "user"
    name_aka: list[str] = Field(default_factory=list)
    is_kept: bool | None = None


class LevelProgress(BaseModel):
    next_level: str = ""
    met: bool = False
    unmet: dict[str, float | str | None] = Field(default_factory=dict)
    alternative_unmet: list[dict[str, float | str | None]] = Field(default_factory=list)
    estimated_days: float | None = None
    message: str = ""


class LevelInfo(BaseModel):
    site_id: str = ""
    site_name: str = ""
    current_level: str = ""
    current_index: int | None = None
    levels: list[LevelEntry] = []
    parsed: bool = False
    source_title: str = ""
    source_url: str = ""
    fetched_at: str = ""
    seed_points: float | None = None
    seed_points_at: str = ""
    message: str = ""
    join_time: str = ""
    bonus_per_hour: float | None = None
    seeding_bonus_per_hour: float | None = None
    progress: LevelProgress | None = None


@dataclass
class _Parsed:
    levels: list[LevelEntry] = field(default_factory=list)
    source_title: str = ""
    source_url: str = ""

    def score(self) -> tuple[int, int]:
        with_privileges = sum(1 for level in self.levels if level.privileges)
        thresholds = sum(1 for level in self.levels if _has_threshold(level))
        return with_privileges, thresholds


def _clean(value: str) -> str:
    return " ".join(value.split())


def _has_threshold(level: LevelEntry) -> bool:
    return any(
        getattr(level, name) is not None
        for name in (
            "weeks",
            "upload",
            "download",
            "ratio",
            "seed_points",
            "seeding",
            "seeding_size",
            "seeding_time",
            "average_seeding_time",
            "bonus",
            "bonus_per_hour",
            "uploads",
            "leeching",
            "snatches",
            "posts",
            "adoptions",
            "hnr_unsatisfied",
        )
    ) or bool(level.alternatives)


def _threshold_count(level: LevelEntry) -> int:
    return sum(1 for name in _THRESHOLD_FIELDS if getattr(level, name) is not None)


def _norm_level(name: str) -> str:
    latin = re.findall(r"[A-Za-z][A-Za-z0-9 ]*", name)
    if latin:
        return re.sub(r"[^a-z0-9]", "", " ".join(latin).lower())
    return re.sub(r"[\s()（）]", "", name).lower()


def _cell_text(node: Any) -> str:
    text = _clean(_text(node))
    if not text:
        alts = [
            _clean(value)
            for value in node.xpath(".//img/@alt | .//img/@title")
            if _clean(value)
        ]
        text = " ".join(dict.fromkeys(alts))
    return text


def _level_name(text: str) -> str:
    name = _clean(text)
    if not name or len(name) > 40:
        return ""
    if re.search(
        r"\d+\s*(?:周|天|日)|分享率|积分|下载|上传|权限|可以|必须|注册|升级|降级|默认|邀请|免费|考核|做种|保留|封禁|条件|说明|规则",
        name,
    ):
        return ""
    if name in {
        "等级名称",
        "等级",
        "用户等级",
        "用户等級",
        "级别",
        "等级名",
        "权限",
        "权益",
        "说明",
        "图标",
    }:
        return ""
    latin = r"[A-Za-z][A-Za-z0-9 .'_&+-]{0,34}"
    cjk = r"[\u4e00-\u9fff]{1,10}"
    if re.fullmatch(latin, name):
        return name
    # 兼容中文括注前后缀、中文前缀括注英文等站点自定义等级名，
    # 例如 (感冒)Power User、Power User(甲龙)、感冒(Power User)。
    if re.fullmatch(
        rf"(?:[（(]\s*{cjk}\s*[）)]\s*)?{latin}(?:\s*[（(]\s*{cjk}\s*[）)])?",
        name,
    ):
        return name
    if re.fullmatch(
        rf"{cjk}\s*[（(]\s*{latin}\s*[）)](?:\s*[（(]\s*{cjk}\s*[）)])?",
        name,
    ):
        return name
    if re.fullmatch(rf"{cjk}(?:\s*[（(]\s*[A-Za-z0-9 ._-]{{1,16}}\s*[）)])?", name):
        return name
    if re.fullmatch(rf"{cjk}\s+{latin}(?:\s+{cjk})?|{latin}\s+{cjk}", name):
        return name
    return ""


def classify_group(name: str) -> str:
    if _MANAGER_GROUP.search(name):
        return "manager"
    if _SPECIAL_GROUP.search(name):
        return "vip"
    return "user"


def _aliases(name: str) -> list[str]:
    aliases: list[str] = []

    def add(value: str) -> None:
        cleaned = value.strip()
        if cleaned and cleaned != name and cleaned not in aliases:
            aliases.append(cleaned)

    for value in re.findall(r"[（(]([^）)]{1,20})[）)]", name):
        add(value)
    latin = re.findall(r"[A-Za-z][A-Za-z0-9 .'_&+-]*", name)
    if latin:
        add(" ".join(latin).strip())
    # 提取不在括号或英文段中的中文别名，例如“感冒(Power User)”。
    outside = re.sub(r"[（(][^）)]{1,20}[）)]", " ", name)
    outside = re.sub(r"[A-Za-z][A-Za-z0-9 .'_&+-]*", " ", outside)
    for value in re.findall(r"[\u4e00-\u9fff]{1,10}", outside):
        add(value)
    return aliases[:4]


_CANONICAL_LEVELS = {
    "peasant": "Peasant",
    "user": "User",
    "poweruser": "Power User",
    "eliteuser": "Elite User",
    "crazyuser": "Crazy User",
    "insaneuser": "Insane User",
    "veteranuser": "Veteran User",
    "extremeuser": "Extreme User",
    "ultimateuser": "Ultimate User",
    "nexusmaster": "Nexus Master",
}
_CLASS_LEVEL = re.compile(r"([A-Za-z]+)_Name")


def _class_aliases(node: Any) -> list[str]:
    """从 NexusPHP 等级单元的 *_Name class 提取标准等级名作为别名。"""
    aliases: list[str] = []
    try:
        nodes = node.xpath("descendant-or-self::*[@class]")
    except (AttributeError, etree.LxmlError):
        return aliases
    for item in nodes:
        for token in str(item.get("class") or "").split():
            match = _CLASS_LEVEL.fullmatch(token)
            if not match:
                continue
            canonical = _CANONICAL_LEVELS.get(match[1].lower())
            if canonical and canonical not in aliases:
                aliases.append(canonical)
    return aliases


def _number_value(text: str) -> float | None:
    match = re.search(r"(\d[\d,]*(?:\.\d+)?)\s*(万|萬|w)?", text, re.IGNORECASE)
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
    return number


def _parse_traffic_value(text: str) -> float | None:
    match = re.search(
        r"(\d[\d,]*(?:\.\d+)?)\s*(PiB|PB|TiB|TB|GiB|GB|MiB|MB|KiB|KB|[TPGMK]B?|B)(?![A-Za-z])",
        text,
        re.IGNORECASE,
    )
    if not match:
        return None
    try:
        number = float(match[1].replace(",", ""))
    except ValueError:
        return None
    unit = match[2].lower()
    if number < 0 or unit not in _UNIT:
        return None
    return number * _UNIT[unit]


def _parse_traffic(text: str, label: str) -> float | None:
    match = re.search(
        rf"{label}(?:量)?\s*(?:至少|大于|超过|达到|需|须|不低于|不少于|>=|≥|at\s+least|above|over)?\s*"
        r"(\d[\d,]*(?:\.\d+)?)\s*(PiB|PB|TiB|TB|GiB|GB|MiB|MB|KiB|KB|[TPGMK]B?)(?![A-Za-z])",
        text,
        re.IGNORECASE,
    )
    if not match:
        return None
    try:
        number = float(match[1].replace(",", ""))
    except ValueError:
        return None
    unit = match[2].lower()
    if number < 0 or unit not in _UNIT:
        return None
    return number * _UNIT[unit]


def _duration_seconds(text: str) -> float | None:
    match = re.search(
        r"(\d+(?:\.\d+)?)\s*(天|日|days?|d|小时|小時|hours?|h|分钟|分鐘|minutes?|min|秒|seconds?|s)",
        text,
        re.IGNORECASE,
    )
    if not match:
        return None
    number = float(match[1])
    unit = match[2].lower()
    if unit in ("天", "日", "day", "days", "d"):
        return number * 86400
    if unit in ("小时", "小時", "hour", "hours", "h"):
        return number * 3600
    if unit in ("分钟", "分鐘", "minute", "minutes", "min"):
        return number * 60
    return number


def _parse_alternatives(text: str) -> list[dict[str, Any]]:
    if not _ALT_HINT.search(text):
        return []
    parts = re.split(r"[\n；;]+|(?:^|\s)\d+[.、)]\s*", text)
    groups: list[dict[str, Any]] = []
    for part in parts:
        cleaned = _clean(part)
        if not cleaned:
            continue
        entry = _parse_requirement(cleaned, _allow_alternatives=False)
        if entry is None:
            continue
        group = {
            name: getattr(entry, name)
            for name in _THRESHOLD_FIELDS
            if getattr(entry, name) is not None
        }
        if group:
            groups.append(group)
    return groups if len(groups) >= 2 else []


def _parse_requirement(
    text: str, *, _allow_alternatives: bool = True
) -> LevelEntry | None:
    raw = _clean(text)
    translated = raw.translate(_TRAD_LEVEL)
    weeks: float | None = None
    match = re.search(
        r"注册(?:时间)?\s*(?:已|需|须)?\s*(?:至少|超过|满|大于|达到|不少于|不低于)?\s*(\d+(?:\.\d+)?)\s*周",
        translated,
    )
    if match:
        weeks = float(match[1])
    else:
        days_match = re.search(
            r"注册(?:时间)?\s*(?:已|需|须)?\s*(?:至少|超过|满|大于|达到|不少于|不低于)?\s*(\d+)\s*天",
            translated,
        )
        if days_match:
            weeks = round(int(days_match[1]) / 7, 2)
        else:
            en_weeks = re.search(
                r"(?:registered|registration)[^.\n]{0,24}?(?:at\s+least|>=|≥|over|above)?\s*"
                r"(\d+(?:\.\d+)?)\s*weeks?",
                translated,
                re.IGNORECASE,
            )
            if en_weeks:
                weeks = float(en_weeks[1])
            else:
                en_days = re.search(
                    r"(?:registered|registration)[^.\n]{0,24}?(?:at\s+least|>=|≥|over|above)?\s*"
                    r"(\d+)\s*days?",
                    translated,
                    re.IGNORECASE,
                )
                if en_days:
                    weeks = round(int(en_days[1]) / 7, 2)
    if weeks is not None and (weeks <= 0 or weeks > 1000):
        weeks = None
    upload = _parse_traffic(translated, r"上传量?")
    if upload is None:
        match = re.search(
            r"upload(?:ed)?(?:\s+amount)?\s*(?:at\s+least|>=|≥|above|over)?\s*"
            r"(\d[\d,]*(?:\.\d+)?)\s*(PiB|PB|TiB|TB|GiB|GB|MiB|MB|KiB|KB|[TPGMK]B?)(?![A-Za-z])",
            translated,
            re.IGNORECASE,
        )
        if match:
            unit = match[2].lower()
            if unit in _UNIT:
                upload = float(match[1].replace(",", "")) * _UNIT[unit]
    download = _parse_traffic(translated, r"下载量?")
    if download is None:
        match = re.search(
            r"download(?:ed)?(?:\s+amount)?\s*(?:at\s+least|>=|≥|above|over)?\s*"
            r"(\d[\d,]*(?:\.\d+)?)\s*(PiB|PB|TiB|TB|GiB|GB|MiB|MB|KiB|KB|[TPGMK]B?)(?![A-Za-z])",
            translated,
            re.IGNORECASE,
        )
        if match:
            unit = match[2].lower()
            if unit in _UNIT:
                download = float(match[1].replace(",", "")) * _UNIT[unit]
    ratio: float | None = None
    ratio_match = re.search(
        r"分享率\s*(?:在|大于|至少|达到|不低于|不少于|高于|>=|≥)?\s*([\d.]+)",
        translated,
    )
    if not ratio_match:
        ratio_match = re.search(
            r"\bratio\s*(?:above|at\s+least|over|>=|≥|greater\s+than)?\s*([\d.]+)",
            translated,
            re.IGNORECASE,
        )
    if ratio_match:
        try:
            ratio = float(ratio_match[1])
        except ValueError:
            ratio = None
    if ratio is not None and (ratio <= 0 or ratio > 1000):
        ratio = None
    points: float | None = None
    points_match = re.search(
        r"(?:做种积分|种子积分)\s*(?:达到|大于|至少|超过|不低于|不少于|需|须|>=|≥)?\s*"
        r"([\d,]+(?:\.\d+)?)\s*(万|w)?",
        translated,
        re.IGNORECASE,
    )
    if not points_match:
        points_match = re.search(
            r"(?:seed(?:ing)?\s*points?|bonus\s*points?|seed\s*bonus(?:\s*points)?)\s*"
            r"(?:at\s+least|>=|≥|above|over)?\s*([\d,]+(?:\.\d+)?)\s*(万|w|k)?",
            translated,
            re.IGNORECASE,
        )
    if points_match:
        try:
            points = float(points_match[1].replace(",", ""))
            if points_match[2]:
                suffix = points_match[2].lower()
                points *= 10000 if suffix in ("万", "w") else 1000
        except ValueError:
            points = None
    if points is not None and (points < 0 or points > 10**13):
        points = None
    downgrade: float | None = None
    downgrade_match = re.search(
        r"分享率\s*(?:低于|小于|<)\s*([\d.]+)[^。；;]*?(?:降级)", translated
    ) or re.search(
        r"ratio\s*(?:below|under|<)\s*([\d.]+)[^.\n]*?demot",
        translated,
        re.IGNORECASE,
    )
    if not downgrade_match:
        downgrade_match = re.search(
            r"(?:低于|小于)\s*([\d.]+)[^。；;]*?(?:自动)?降级", translated
        )
    if downgrade_match:
        try:
            downgrade = float(downgrade_match[1])
        except ValueError:
            downgrade = None
    extra: dict[str, Any] = {}
    seeding_match = re.search(
        r"做种数(?:量)?\s*(?:达到|至少|大于|>=|≥)?\s*(\d+)", translated
    ) or re.search(
        r"\bseeding\s*(?:at\s+least|>=|≥)?\s*(\d+)", translated, re.IGNORECASE
    )
    if seeding_match:
        extra["seeding"] = float(seeding_match[1])
    seeding_size_match = re.search(
        r"做种(?:体积|容量|量)\s*(?:达到|至少|大于|>=|≥)?\s*"
        r"(\d[\d,]*(?:\.\d+)?)\s*(PiB|PB|TiB|TB|GiB|GB|MiB|MB|KiB|KB|[TPGMK]B?)",
        translated,
        re.IGNORECASE,
    ) or re.search(
        r"seeding\s*size\s*(?:at\s+least|>=|≥)?\s*"
        r"(\d[\d,]*(?:\.\d+)?)\s*(PiB|PB|TiB|TB|GiB|GB|MiB|MB|KiB|KB|[TPGMK]B?)",
        translated,
        re.IGNORECASE,
    )
    if seeding_size_match and seeding_size_match[2].lower() in _UNIT:
        extra["seeding_size"] = (
            float(seeding_size_match[1].replace(",", ""))
            * _UNIT[seeding_size_match[2].lower()]
        )
    avg_time = re.search(
        r"平均做种时间\s*(?:达到|至少|大于|>=|≥)?\s*([^，,。；;]+)",
        translated,
    )
    if avg_time:
        value = _duration_seconds(avg_time[1])
        if value is not None:
            extra["average_seeding_time"] = value
    seeding_time = re.search(
        r"(?<!平均)做种时间\s*(?:达到|至少|大于|>=|≥)?\s*([^，,。；;]+)", translated
    )
    if seeding_time:
        value = _duration_seconds(seeding_time[1])
        if value is not None:
            extra["seeding_time"] = value
    bonus_match = re.search(
        r"(?:魔力值|bonus(?!\s*points?))\s*(?:达到|至少|大于|>=|≥|at\s+least)?\s*"
        r"([\d,]+(?:\.\d+)?)\s*(万|w)?",
        translated,
        re.IGNORECASE,
    )
    if bonus_match:
        value = float(bonus_match[1].replace(",", ""))
        if bonus_match[2]:
            value *= 10000
        if value >= 0:
            extra["bonus"] = value
    hour_match = re.search(
        r"(?:每小时魔力|魔力(?:值)?每小时|bonus\s*(?:points?\s*)?per\s*hour|per\s*hour)"
        r"\s*(?:达到|至少|大于|>=|≥|at\s+least)?\s*([\d,]+(?:\.\d+)?)",
        translated,
        re.IGNORECASE,
    )
    if hour_match:
        extra["bonus_per_hour"] = float(hour_match[1].replace(",", ""))
    for name, pattern in (
        (
            "uploads",
            r"(?:发布数|发布种子数|uploads?)\s*(?:达到|至少|>=|≥|at\s+least)?\s*(\d+)",
        ),
        (
            "leeching",
            r"(?:下载中数量|做种中数量|leeching)\s*(?:达到|至少|>=|≥)?\s*(\d+)",
        ),
        ("snatches", r"(?:完成数|snatches)\s*(?:达到|至少|>=|≥)?\s*(\d+)"),
        ("posts", r"(?:帖子数|posts)\s*(?:达到|至少|>=|≥)?\s*(\d+)"),
        ("adoptions", r"(?:认领数|adoptions)\s*(?:达到|至少|>=|≥)?\s*(\d+)"),
    ):
        found = re.search(pattern, translated, re.IGNORECASE)
        if found:
            extra[name] = float(found[1])
    hnr = re.search(
        r"(?:H&R|H&R\s*未满足|未满足\s*H&R)[^。；;\n]{0,24}?(\d+)",
        translated,
        re.IGNORECASE,
    )
    if hnr:
        extra["hnr_unsatisfied"] = float(hnr[1])
    alternatives = _parse_alternatives(raw) if _allow_alternatives else []
    if alternatives:
        return LevelEntry(requirement=raw[:200], alternatives=alternatives)
    if (
        all(value is None for value in (weeks, upload, download, ratio, points))
        and not extra
    ):
        return None
    entry = LevelEntry(
        weeks=weeks,
        upload=upload,
        download=download,
        ratio=ratio,
        seed_points=points,
        downgrade_ratio=downgrade,
        requirement=raw[:200],
        **extra,
    )
    return entry


def _is_upgrade_requirement(text: str) -> bool:
    translated = text.translate(_TRAD_LEVEL)
    return bool(
        re.search(
            r"注册(?:时间|已|需|须)?\s*(?:至少|超过|满|大于|达到|不少于|不低于)?\s*\d+(?:\.\d+)?\s*(?:周|天)"
            r"|升级(?:至|到|为)|晉升|晋升|晋级|晉級|必须注册|注册至少|"
            r"registered[^.\n]{0,24}?(?:weeks?|days?)",
            translated,
            re.IGNORECASE,
        )
    )


def _looks_like_requirement(text: str) -> bool:
    return bool(
        re.search(
            r"必须注册|注册至少|注册时间|升级至|分享率大于|做种积分达到|注册超过|下载至少|上传至少|"
            r"registered|ratio\s+(?:above|at\s+least)|uploaded\s+at\s+least",
            text,
            re.IGNORECASE,
        )
    )


def _split_privileges(text: str) -> list[str]:
    items: list[str] = []
    for part in re.split(r"[；;。]", _clean(text)):
        item = part.strip(" ，,、:：")
        if (
            len(item) < 2
            or len(item) > 120
            or _looks_like_requirement(item)
            or item in items
        ):
            continue
        items.append(item)
        if len(items) >= _MAX_PRIVILEGES:
            break
    return items


def _merge_entry(
    old: LevelEntry, new: LevelEntry, priority: int, old_priority: int
) -> None:
    for name in (*_THRESHOLD_FIELDS, "downgrade_ratio"):
        new_value = getattr(new, name)
        old_value = getattr(old, name)
        if new_value is not None and (old_value is None or priority < old_priority):
            setattr(old, name, new_value)
    for item in new.privileges:
        if item not in old.privileges and len(old.privileges) < _MAX_PRIVILEGES:
            old.privileges.append(item)
    if new.alternatives and not old.alternatives:
        old.alternatives = new.alternatives
    for alias in new.name_aka:
        if alias not in old.name_aka:
            old.name_aka.append(alias)
    if old.group_type == "user" and new.group_type != "user":
        old.group_type = new.group_type
    if old.is_kept is None and new.is_kept is not None:
        old.is_kept = new.is_kept
    if not old.requirement and new.requirement:
        old.requirement = new.requirement


def _finalize_level(entry: LevelEntry) -> LevelEntry:
    entry.group_type = classify_group(entry.name)
    aliases: list[str] = []
    for alias in (*entry.name_aka, *_aliases(entry.name)):
        cleaned = str(alias).strip()
        if cleaned and cleaned != entry.name and cleaned not in aliases:
            aliases.append(cleaned)
    entry.name_aka = aliases[:8]
    text = " ".join([entry.requirement, *entry.privileges])
    entry.is_kept = True if _KEEP_RE.search(text) else None
    return entry


def _merge_levels(
    groups: list[tuple[list[LevelEntry], int]],
) -> list[LevelEntry]:
    merged: list[LevelEntry] = []
    index: dict[str, int] = {}
    priorities: dict[str, int] = {}
    for levels, priority in groups:
        for raw in levels:
            entry = raw.model_copy(deep=True)
            entry.name = _level_name(entry.name) or entry.name
            if not entry.name:
                continue
            _finalize_level(entry)
            key = _norm_level(entry.name)
            if key in index:
                idx = index[key]
                _merge_entry(merged[idx], entry, priority, priorities[key])
                priorities[key] = min(priorities[key], priority)
            else:
                index[key] = len(merged)
                priorities[key] = priority
                merged.append(entry)
    return [
        level
        for level in merged
        if _has_threshold(level)
        or level.group_type == "user"
        and _norm_level(level.name) in {"peasant", "user"}
    ]


def _table_entries(
    root: Any,
) -> tuple[list[str], dict[str, LevelEntry], dict[str, tuple[str, list[str]]]]:
    order: list[str] = []
    requirements: dict[str, LevelEntry] = {}
    privileges: dict[str, tuple[str, list[str]]] = {}
    for row in root.xpath("//tr"):
        cells: list[tuple[str, Any]] = []
        for cell in row.xpath("./td|./th"):
            text = _cell_text(cell)
            if text:
                cells.append((text, cell))
        if len(cells) < 2:
            continue
        name = _level_name(cells[0][0])
        if not name:
            continue
        aliases = _class_aliases(cells[0][1])
        rest = " ".join(text for text, _ in cells[1:])
        key = _norm_level(name)
        if not key:
            continue
        requirement = _parse_requirement(rest)
        if requirement is not None and (
            _is_upgrade_requirement(rest) or requirement.alternatives
        ):
            requirement.name = name
            requirement.name_aka = list(aliases)
            if key not in requirements:
                order.append(key)
            requirements[key] = requirement
            continue
        if _looks_like_requirement(rest):
            continue
        items = _split_privileges(rest)
        if items:
            privileges[key] = (name, items, aliases)
    return order, requirements, privileges


def _header_table_entries(root: Any) -> list[LevelEntry]:
    entries: list[LevelEntry] = []
    for table in root.xpath("//table"):
        rows = table.xpath("./tr | ./thead/tr | ./tbody/tr")
        if len(rows) < 2:
            continue
        header = [_clean(_text(cell)) for cell in rows[0].xpath("./td|./th")]
        if not header:
            continue
        level_col = req_col = priv_col = down_col = None
        for idx, text in enumerate(header):
            if level_col is None and _HEADER_LEVEL.search(text):
                level_col = idx
            elif req_col is None and _HEADER_REQ.search(text):
                req_col = idx
            elif priv_col is None and _HEADER_PRIV.search(text):
                priv_col = idx
            elif down_col is None and _HEADER_DOWN.search(text):
                down_col = idx
        if level_col is None or (req_col is None and priv_col is None):
            continue
        for row in rows[1:]:
            raw_cells = row.xpath("./td|./th")
            if len(raw_cells) <= level_col:
                continue
            name = _level_name(_cell_text(raw_cells[level_col]))
            if not name:
                continue
            aliases = _class_aliases(raw_cells[level_col])
            cells = [_cell_text(cell) for cell in raw_cells]
            req_text = ""
            if req_col is not None and req_col < len(cells):
                req_text = cells[req_col]
            if down_col is not None and down_col < len(cells):
                req_text = f"{req_text} {cells[down_col]}".strip()
            entry = _parse_requirement(req_text) if req_text else None
            if entry is not None and not (
                _is_upgrade_requirement(req_text) or entry.alternatives
            ):
                entry = None
            priv_text = (
                cells[priv_col]
                if priv_col is not None and priv_col < len(cells)
                else ""
            )
            if entry is None:
                if not priv_text:
                    continue
                entry = LevelEntry(name=name, privileges=_split_privileges(priv_text))
            else:
                entry.name = name
                if priv_text:
                    entry.privileges = _split_privileges(priv_text)
            entry.name_aka = aliases
            entries.append(entry)
    return entries


def _flatten_lines(root: Any) -> list[str]:
    clone = copy.deepcopy(root)
    for node in clone.xpath("//script|//style|//noscript|//template"):
        parent = node.getparent()
        if parent is not None:
            parent.remove(node)
    for node in clone.xpath(
        "//br|//li|//p|//div|//td|//th|//tr|//h1|//h2|//h3|//h4|//dt|//dd"
    ):
        node.text = "\n" + (node.text or "")
        node.tail = "\n" + (node.tail or "")
    return [
        _clean(line)
        for line in re.split(r"[\r\n]+", "".join(clone.itertext()))
        if _clean(line)
    ]


def _paragraph_entries(root: Any) -> tuple[list[str], dict[str, LevelEntry]]:
    order: list[str] = []
    requirements: dict[str, LevelEntry] = {}
    lines = _flatten_lines(root)
    pattern = re.compile(
        r"^(?:升级|升級|晋升|晉升|晋级|晉級)\s*(?:至|到|为|為)\s*"
        r"([A-Za-z][A-Za-z0-9 .'_+-]{1,30}|[\u4e00-\u9fff]{2,10})\s*(.*)$"
    )
    for index, line in enumerate(lines):
        match = pattern.match(line)
        if not match:
            continue
        name = match[1].strip()
        key = _norm_level(name)
        if not key or key in requirements:
            continue
        candidate = _parse_requirement(match[2]) if match[2] else None
        if candidate is None:
            for following in lines[index + 1 : index + 4]:
                if pattern.match(following):
                    break
                candidate = _parse_requirement(following)
                if candidate is not None:
                    break
        if candidate is not None:
            candidate.name = name
            order.append(key)
            requirements[key] = candidate
    return order, requirements


def _heading_entries(root: Any) -> list[LevelEntry]:
    entries: list[LevelEntry] = []
    lines = _flatten_lines(root)
    for index, line in enumerate(lines):
        name = _level_name(line)
        if not name:
            continue
        for following in lines[index + 1 : index + 5]:
            if _level_name(following):
                break
            if _looks_like_requirement(following) or _ALT_HINT.search(following):
                candidate = _parse_requirement(following)
                if candidate is not None and (
                    _is_upgrade_requirement(following) or candidate.alternatives
                ):
                    candidate.name = name
                    entries.append(candidate)
                break
    return entries


def _parse_page(root: Any) -> list[LevelEntry]:
    order, requirements, privileges = _table_entries(root)
    table_levels: list[LevelEntry] = []
    for key in ("peasant", "user"):
        if key in privileges and key not in requirements:
            name, items, aliases = privileges[key]
            table_levels.append(
                LevelEntry(name=name, privileges=items, name_aka=list(aliases))
            )
    for key in order:
        entry = requirements[key]
        if key in privileges:
            entry.privileges = privileges[key][1]
            for alias in privileges[key][2]:
                if alias not in entry.name_aka:
                    entry.name_aka.append(alias)
        table_levels.append(entry)
    header_levels = _header_table_entries(root)
    line_order, line_requirements = _paragraph_entries(root)
    paragraph_levels: list[LevelEntry] = []
    for key in line_order:
        if key not in requirements:
            paragraph_levels.append(line_requirements[key])
    heading_levels = _heading_entries(root)
    groups: list[tuple[list[LevelEntry], int]] = []
    for levels in (table_levels, header_levels, paragraph_levels, heading_levels):
        if levels:
            groups.append((levels, 1))
    return _merge_levels(groups) if groups else []


def _fetch_rank(
    url: str, info: tuple[int, str, int, bool]
) -> tuple[int, int, int, int, str]:
    kind = info[0]
    return (
        info[2],
        0 if kind in (2, 3) else 1,
        kind,
        len(urlsplit(url).path),
        url,
    )


def _page_priority(kind: int) -> int:
    return 1 if kind in (2, 3) else 2


_TNODE_LEVEL_HEAD = re.compile(
    r"升级为\s*([^\s：:]+)\s*[：:]\s*(.*?)(?=升级为\s*[^\s：:]+|$)", re.DOTALL
)


def _parse_tnode_levels(sections: list[dict[str, str]]) -> list[LevelEntry]:
    for section in sections:
        title = str(section.get("title") or "")
        content = str(section.get("content") or "")
        if "等级" not in title and "升级为" not in content:
            continue
        text = re.sub(r"<[^>]+>", "", content).replace("\r", "")
        entries: list[LevelEntry] = []
        if "走火入魔" in text:
            entries.append(
                LevelEntry(
                    name="走火入魔",
                    requirement=(
                        "下载量 50–100 GiB 分享率低于 0.6、100–200 GiB 低于 0.7、"
                        "200 GiB 以上低于 0.9 自动降级；30 天内未改善分享率将被封禁。"
                    ),
                )
            )
        for match in _TNODE_LEVEL_HEAD.finditer(text):
            name = match.group(1).strip()
            body = match.group(2).strip()
            weeks = download = ratio = downgrade = None
            week_match = re.search(r"注册时间大于\s*(\d+)\s*周", body)
            if week_match:
                weeks = float(week_match.group(1))
            down_match = re.search(
                r"下载量大于\s*(\d+(?:\.\d+)?)\s*(TiB|GiB|MiB|TB|GB|MB)",
                body,
                re.IGNORECASE,
            )
            if down_match:
                value = float(down_match.group(1))
                unit = down_match.group(2).lower()
                factor = {
                    "tib": 1024**4,
                    "tb": 1024**4,
                    "gib": 1024**3,
                    "gb": 1024**3,
                    "mib": 1024**2,
                    "mb": 1024**2,
                }[unit]
                download = value * factor
            ratio_match = re.search(r"分享率大于\s*(\d+(?:\.\d+)?)", body)
            if ratio_match:
                ratio = float(ratio_match.group(1))
            downgrade_match = re.search(r"分享率低于\s*(\d+(?:\.\d+)?)", body)
            if downgrade_match:
                downgrade = float(downgrade_match.group(1))
            requirement = re.sub(r"^[+*>\-\s]+", "", " ".join(body.split()))[:180]
            if name == "筑基" and not (weeks or download or ratio):
                requirement = requirement or "欢迎进入朱雀。"
            entries.append(
                LevelEntry(
                    name=name,
                    weeks=weeks,
                    download=download,
                    ratio=ratio,
                    downgrade_ratio=downgrade,
                    requirement=requirement,
                )
            )
        if entries:
            return entries
    return []


def _read_rules(
    host_site: Any,
    levels_url: str = "",
    userid: str = "",
    username: str = "",
    use_system_proxy: bool = False,
) -> tuple[list[LevelEntry], str, str, str]:
    base = homepage(getattr(host_site, "url", ""))
    if base.startswith("http://"):
        base = "https://" + base[len("http://") :]
    if not base.startswith("https://"):
        return [], "", "", "站点缺少有效的 HTTPS 地址"
    if not levels_url:
        preset = _preset_levels(urlsplit(base).hostname or "")
        if preset:
            entries, title, url = preset
            return (
                [entry.model_copy(deep=True) for entry in entries],
                title,
                url,
                "",
            )
    if tnode.is_tnode(host_site):
        sections, error = tnode.read_rules(host_site, use_system_proxy)
        entries = _parse_tnode_levels(sections)
        if entries:
            return entries, "等级及分享率规则", base.rstrip("/") + "/rules", ""
        return [], "", "", error or "未解析到本站等级规则"
    if not str(getattr(host_site, "cookie", "") or "").strip():
        if str(getattr(host_site, "apikey", "") or "").strip():
            return (
                [],
                "",
                "",
                "该站使用 API Key，等级规则 Wiki 需网页登录，暂未内置等级预设。",
            )
        return [], "", "", "缺少站点登录信息"
    base_host = urlsplit(base).hostname or ""
    ua = host_site.ua or settings.SITE_USER_AGENT
    proxies = proxy_for(host_site, use_system_proxy)
    merged: list[LevelEntry] = []
    merged_index: dict[str, int] = {}
    merged_priority: dict[str, int] = {}
    main_priority = 99
    main_score = -1
    source_url = ""
    source_title = ""
    template_url = (
        site_routes.expand_template(
            levels_url,
            base,
            userid=userid,
            username=username,
            purpose="levels",
        )
        if levels_url
        else ""
    )

    def merge(levels: list[LevelEntry], priority: int, title: str, url: str) -> None:
        nonlocal main_priority, main_score, source_url, source_title
        if not levels:
            return
        for entry in levels:
            _finalize_level(entry)
            key = _norm_level(entry.name)
            if not key:
                continue
            if key in merged_index:
                idx = merged_index[key]
                _merge_entry(merged[idx], entry, priority, merged_priority[key])
                merged_priority[key] = min(merged_priority[key], priority)
            else:
                merged_index[key] = len(merged)
                merged_priority[key] = priority
                merged.append(entry.model_copy(deep=True))
        score = sum(_threshold_count(level) for level in levels)
        if score > 0 and (
            priority < main_priority
            or (priority == main_priority and score > main_score)
        ):
            main_priority = priority
            main_score = score
            source_url = url
            source_title = title

    def complete() -> bool:
        has_privileges = any(level.privileges for level in merged)
        thresholds = sum(_threshold_count(level) for level in merged)
        return has_privileges and thresholds >= 2

    used = 0
    tried_urls: set[str] = set()
    try:
        with closing(
            RequestUtils(
                cookies=host_site.cookie,
                ua=ua,
                proxies=proxies,
                timeout=8,
                verify=True,
                accept_type="text/html",
            )
        ) as client:

            def probe_common() -> None:
                nonlocal used
                if complete() or sum(_threshold_count(level) for level in merged) >= 2:
                    return
                for path, priority, title in (
                    ("faq.php", 1, "FAQ"),
                    ("faqauto.php?content=user_crit", 1, "FAQ"),
                    ("rules.php", 2, "站规"),
                    ("faq.php?action=classes", 1, "FAQ"),
                ):
                    if used >= _MAX_DOC_REQUESTS:
                        break
                    url = urljoin(base, path)
                    if url in tried_urls or url == template_url:
                        continue
                    tried_urls.add(url)
                    used += 1
                    root, issue = official._get(client, url)
                    if issue is not None or root is None:
                        continue
                    merge(_parse_page(root), priority, title, url)
                    if (
                        complete()
                        or sum(_threshold_count(level) for level in merged) >= 2
                    ):
                        break

            if template_url:
                used += 1
                tried_urls.add(template_url)
                root, issue = official._get(client, template_url)
                if issue is None and root is not None:
                    merge(_parse_page(root), 0, "用户等级", template_url)
            home, issue = official._get(client, base)
            used += 1
            if issue is not None:
                # 首页跳转登录或不可达时，仍探测站点公开的 FAQ/规则页。
                probe_common()
                if merged:
                    return merged, source_title or "用户等级", source_url, ""
                return [], "", "", f"首页读取失败（{issue}）"
            merge(_parse_page(home), 1, "FAQ", base)
            if not complete():
                links = official._links(home, base, base)
                has_local_docs = any(
                    info[0] != 0
                    and official._same_site(urlsplit(url).hostname or "", base_host)
                    and not official._is_doc_host(
                        urlsplit(url).hostname or "", base_host
                    )
                    for url, info in links.items()
                )
                if not has_local_docs:
                    # 首页只链接站外 wiki 时，先回退探测常见站内入口，避免预算被占满。
                    probe_common()
                done: set[str] = set()
                while not complete() and used < _MAX_DOC_REQUESTS:
                    pending = [
                        url
                        for url in links
                        if url not in done
                        and links[url][0] != 0
                        and url != template_url
                    ]
                    if not pending:
                        break
                    url = min(pending, key=lambda item: _fetch_rank(item, links[item]))
                    done.add(url)
                    tried_urls.add(url)
                    used += 1
                    root, issue = official._get(client, url)
                    if issue is not None or root is None:
                        continue
                    kind = links[url][0]
                    merge(
                        _parse_page(root),
                        _page_priority(kind),
                        official._TITLES[kind],
                        url,
                    )
                    if complete():
                        break
                    if official._crawl(url, kind, base_host):
                        for found, info in official._links(root, url, base).items():
                            old = links.get(found)
                            if old is None or _fetch_rank(found, info) < _fetch_rank(
                                found, old
                            ):
                                links[found] = info
                probe_common()
    except _READ_EXCEPTIONS:
        return [], "", source_url, "站规核验异常"
    if merged:
        return merged, source_title or "站点等级规则", source_url, ""
    return [], "", "", "未解析到本站等级规则"


@lru_cache(maxsize=8)
def _preset_levels(
    domain: str,
) -> tuple[list[LevelEntry], str, str] | None:
    data = get_preset(normalize_domain(domain))
    if not isinstance(data, dict):
        return None
    raw_levels = data.get("levels")
    if not isinstance(raw_levels, list):
        return None
    entries: list[LevelEntry] = []
    for raw in raw_levels:
        if not isinstance(raw, dict):
            continue
        try:
            entry = LevelEntry.model_validate(raw)
        except (ValueError, TypeError):
            continue
        _finalize_level(entry)
        if entry.name:
            entries.append(entry)
    if not entries:
        return None
    return (
        entries,
        str(data.get("source_title") or "站点等级规则"),
        str(data.get("source_url") or ""),
    )


def preset_levels(domain: str) -> list[LevelEntry] | None:
    preset = _preset_levels(normalize_domain(domain))
    if not preset:
        return None
    return [entry.model_copy(deep=True) for entry in preset[0]]


def preset_level_order(domain: str) -> list[list[str]] | None:
    entries = preset_levels(domain)
    if not entries:
        return None
    return [[entry.name, *entry.name_aka] for entry in entries]


def read_level_rules(
    host_site: Any,
    levels_url: str = "",
    userid: str = "",
    username: str = "",
    use_system_proxy: bool = False,
) -> tuple[list[LevelEntry], str, str, str]:
    """读取站点 FAQ/规则/Wiki 中的等级门槛与权限，并合并多个文档。"""
    return _read_rules(host_site, levels_url, userid, username, use_system_proxy)


def match_current(levels: list[LevelEntry], current: str) -> int | None:
    key = _norm_level(current)
    if not key:
        return None
    for index, level in enumerate(levels):
        if _norm_level(level.name) == key:
            return index
    for index, level in enumerate(levels):
        if any(_norm_level(alias) == key for alias in level.name_aka):
            return index
    for index, level in enumerate(levels):
        name = _norm_level(level.name)
        if name and len(key) >= 3 and (name.startswith(key) or key.startswith(name)):
            return index
    return None


def _points_number(text: str) -> float | None:
    match = re.search(r"(-?[\d,]+(?:\.\d+)?)\s*(万|萬|w)?", text, re.IGNORECASE)
    if not match:
        return None
    try:
        number = float(match[1].replace(",", ""))
    except ValueError:
        return None
    if match[2]:
        number *= 10000
    return number if number >= 0 else None


def _parse_seed_points(
    root: Any, adapter: Any = None, engine: str = ""
) -> float | None:
    if root is None:
        return None
    if adapter is not None:
        lines = field_rules.parse_xpath_lines(adapter.seed_points_xpath)
        if lines:
            rule = field_rules.FieldRule(
                "seed_points", lines, filters=("normalize_space",)
            )
            for value in field_rules.rule_values(root, rule):
                number = _points_number(value)
                if number is not None:
                    return number
    if engine:
        values = [
            _points_number(value)
            for value in field_rules.all_values(
                root, field_rules.preset_rules(engine, "seed_points")
            )
        ]
        numbers = {value for value in values if value is not None}
        if len(numbers) == 1:
            return next(iter(numbers))
        if len(numbers) > 1:
            return None
    numbers: set[float] = set()
    for node in root.xpath(
        "//td | //th | //dt | //div | //span | //strong | //b | //label | //p"
    ):
        if node.xpath(
            "ancestor-or-self::a | ancestor::button | ancestor::noscript | ancestor::nav"
            " | .//a | .//button | .//select | .//input | .//noscript"
        ):
            continue
        text = _clean(_text(node))
        if not text or len(text) > 160:
            continue
        inline = _POINTS_LABEL.match(text)
        if inline:
            value_node = node.getnext()
            while value_node is not None and not isinstance(value_node.tag, str):
                value_node = value_node.getnext()
            value = (
                _points_number(_text(value_node)) if value_node is not None else None
            )
            if value is not None:
                numbers.add(value)
            continue
        inline_match = re.match(
            r"^(?:做种积分|做種積分|种子积分|種子積分|保种积分|保種積分|seeding\s*points?|seed\s*points?|bonus\s*points?)\s*[:：]\s*(.+)$",
            text,
            re.IGNORECASE,
        )
        if inline_match:
            value = _points_number(inline_match[1])
            if value is not None:
                numbers.add(value)
    for match in _POINTS_INLINE.finditer(_clean(_text(root))):
        value = _points_number(match[0])
        if value is not None:
            numbers.add(value)
    if len(numbers) == 1:
        return next(iter(numbers))
    return None


def _extract_xpath_field(
    root: Any,
    field: str,
    xpath_text: str,
    preset_engine: str,
    filters: tuple[str, ...] = ("normalize_space",),
) -> str:
    if root is None:
        return ""
    lines = field_rules.parse_xpath_lines(xpath_text)
    if lines:
        rule = field_rules.FieldRule(field, lines, filters=filters)
        for value in field_rules.rule_values(root, rule):
            return value
    if preset_engine:
        value = field_rules.first_value(
            root, field_rules.preset_rules(preset_engine, field)
        )
        if value:
            return value
    return ""


def _read_bonus_page(
    host_site: Any,
    base: str,
    engine: str,
    userid: str,
    username: str,
    adapter: Any,
    today: date,
    use_system_proxy: bool = False,
) -> float | None:
    template = field_rules.bonus_page_template(engine)
    if not template:
        return None
    url = site_routes.expand_template(
        template, base, userid=userid, username=username, purpose="profile"
    )
    if not url:
        return None
    try:
        with closing(
            RequestUtils(
                cookies=host_site.cookie,
                ua=host_site.ua or settings.SITE_USER_AGENT,
                proxies=proxy_for(host_site, use_system_proxy),
                timeout=6,
                verify=True,
                accept_type="text/html",
            )
        ) as client:
            response = client.get_res(url=url, allow_redirects=False)
            if response is None or getattr(response, "status_code", 0) != 200:
                return None
            html = RequestUtils.get_decoded_html_content(response)
            if not isinstance(html, str) or not html.strip():
                return None
            root = _clean_root(html)
            if root is None:
                return None
            if not _looks_logged_in(root, userid, username):
                return None
            if not _identity_matches(root, userid, username):
                return None
            value = _extract_xpath_field(
                root,
                "bonus_per_hour",
                adapter.bonus_per_hour_xpath if adapter else "",
                engine,
                filters=("normalize_space",),
            )
            number = _points_number(value) if value else None
            if number is not None:
                return number
            text = _clean(_text(root))
            match = re.search(
                r"(?:每小时能获取|每小時能獲取|You are currently getting)[^0-9]{0,16}"
                r"([\d,]+(?:\.\d+)?)",
                text,
                re.IGNORECASE,
            )
            return _points_number(match[1]) if match else None
    except _READ_EXCEPTIONS:
        return None


def read_level_profile(
    host_site: Any,
    adapter: Any = None,
    userid: str = "",
    username: str = "",
    today: date | None = None,
    need_bonus: bool = False,
    use_system_proxy: bool = False,
) -> dict[str, Any]:
    """单站按需读取等级相关字段：做种积分、等级名、加入日期与每小时魔力。"""
    now = today or plugin_now().date()
    profile_template = getattr(adapter, "profile_url", "") if adapter else ""
    page = read_profile_page(
        host_site,
        userid=userid,
        username=username,
        today=now,
        profile_template=profile_template,
        adapter=adapter,
        need_gazelle=True,
        max_requests=8 if need_bonus else 9,
        use_system_proxy=use_system_proxy,
    )
    engine = page.engine or (
        getattr(adapter, "engine", "") if adapter is not None else ""
    )
    gazelle = page.gazelle or {}
    root = page.root
    seed_points: float | None = None
    if root is not None:
        seed_points = _parse_seed_points(root, adapter, engine)
    if seed_points is None and gazelle.get("seed_points") is not None:
        seed_points = float(gazelle["seed_points"])
    level_name = ""
    if root is not None:
        level_name = _extract_xpath_field(
            root,
            "level_name",
            adapter.level_name_xpath if adapter else "",
            engine,
        )
    if not level_name:
        level_name = str(gazelle.get("level_name") or "")
    join_raw = ""
    if root is not None:
        join_raw = _extract_xpath_field(
            root,
            "join_time",
            adapter.join_time_xpath if adapter else "",
            engine,
        )
    if not join_raw:
        join_raw = str(gazelle.get("join_time") or "")
    join_time = ""
    if join_raw:
        parsed_join = parse_date(join_raw, now)
        join_time = parsed_join.isoformat() if parsed_join else ""
    bonus_per_hour: float | None = None
    if root is not None:
        raw_hour = _extract_xpath_field(
            root,
            "bonus_per_hour",
            adapter.bonus_per_hour_xpath if adapter else "",
            engine,
        )
        if raw_hour:
            bonus_per_hour = _points_number(raw_hour)
    if bonus_per_hour is None and gazelle.get("bonus_per_hour") is not None:
        bonus_per_hour = float(gazelle["bonus_per_hour"])
    if bonus_per_hour is None and need_bonus and root is not None:
        base = homepage(getattr(host_site, "url", ""))
        if base.startswith("http://"):
            base = "https://" + base[len("http://") :]
        if base.startswith("https://"):
            bonus_per_hour = _read_bonus_page(
                host_site,
                base,
                engine,
                userid,
                username,
                adapter,
                now,
                use_system_proxy,
            )
    seeding_bonus_per_hour = None
    if gazelle.get("seeding_bonus_per_hour") is not None:
        seeding_bonus_per_hour = float(gazelle["seeding_bonus_per_hour"])
    message = page.message
    if (
        seed_points is None
        and root is not None
        and message
        in (
            MESSAGE_OK,
            MESSAGE_NO_DATE,
        )
    ):
        message = "个人中心未显示做种积分"
    return {
        "seed_points": seed_points,
        "seed_points_at": now.isoformat() if seed_points is not None else "",
        "level_name": level_name,
        "join_time": join_time,
        "bonus_per_hour": bonus_per_hour,
        "seeding_bonus_per_hour": seeding_bonus_per_hour,
        "message": message,
    }


_HOURLY_BONUS_PATTERNS = (
    re.compile(
        r"(\d[\d,]*(?:\.\d+)?)\s*(?:魔力\s*/\s*(?:小时|小時)|魔力每小时|每小时魔力)"
    ),
    re.compile(
        r"(?:你当前每小时能获取|你當前每小時能獲取|You are currently getting)"
        r"[^0-9]{0,16}(\d[\d,]*(?:\.\d+)?)",
        re.IGNORECASE,
    ),
    re.compile(
        r"(?:bonus|magic)\s*(?:/|per)\s*hour\s*[:：]?\s*(\d[\d,]*(?:\.\d+)?)",
        re.IGNORECASE,
    ),
)
_RELEASE_PATTERNS = (
    re.compile(r"发布资源\s*(\d[\d,]*)\s*个"),
    re.compile(r"发布种子\s*共有\s*(\d[\d,]*)\s*记录"),
    re.compile(r"(?:总)?发布(?:数|量|种子)?\s*[:：]\s*(\d[\d,]*)"),
    re.compile(r"(?:^|\s)发布(?:数|量)\s+(\d[\d,]*)"),
    re.compile(
        r"\b(?:uploads?|torrents?\s+uploaded|total\s+uploads)\s*[:：]?\s*(\d[\d,]*)\b",
        re.IGNORECASE,
    ),
)
_EMAIL_TEXT = re.compile(
    r"(?:邮箱地址|邮箱|郵箱地址|郵箱|电子邮箱地址|电子邮箱|電子郵件|电子邮件地址|电子邮件|"
    r"(?<![A-Za-z])(?:e-?mail(?:\s*address)?|mail)(?![A-Za-z]))"
    r"\s*(?:地址)?\s*[:：]?\s*([A-Za-z0-9._%+-]+@[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)+)",
    re.IGNORECASE,
)
_EMAIL_PATTERN = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)+")
_EMAIL_LABEL_PREFIX = re.compile(
    r"^\s*(?:邮箱|郵箱|电子邮箱|電子郵件|电子邮件|e-?mail|mail)\s*(?:地址)?\s*[:：]?\s*",
    re.IGNORECASE,
)
# 站点客服/系统类邮箱不当作账号邮箱，避免页脚或公告中的联系方式污染身份汇总。
_EMAIL_ROLE_LOCALS = frozenset(
    {
        "admin",
        "administrator",
        "root",
        "webmaster",
        "support",
        "contact",
        "service",
        "info",
        "sales",
        "help",
        "helpdesk",
        "noreply",
        "no-reply",
        "postmaster",
        "abuse",
        "security",
        "privacy",
        "billing",
        "marketing",
        "staff",
        "team",
        "mail",
        "email",
        "hr",
        "pr",
        "cs",
        "kf",
        "system",
        "sysadmin",
    }
)
# 页面资源/图片文件名偶尔会被邮箱正则误匹配（如 logo@2x.png）。
_EMAIL_BAD_SUFFIXES = (
    ".png",
    ".jpg",
    ".jpeg",
    ".gif",
    ".webp",
    ".svg",
    ".bmp",
    ".ico",
    ".css",
    ".js",
    ".json",
    ".woff",
    ".woff2",
    ".ttf",
    ".eot",
)
_USERNAME_LABEL = re.compile(
    r"^\s*(?:用户名|用戶名|账号|帳號|帐号|登录名|登錄名|username|user\s*name|login\s*name)"
    r"\s*[:：]?\s*",
    re.IGNORECASE,
)
_USERNAME_NOISE = re.compile(
    r"个人中心|個人中心|控制面板|用户控制|用戶控制|我的|首页|首頁|退出|登录|登錄|注册|註冊|"
    r"发送|發送|邀请|邀請|详情|詳情|这里|這裡|历史|歷史|编辑|編輯|修改|设置|設置|管理|搜索|"
    r"论坛|論壇|短消息|消息|积分|積分|魔力|上传|上傳|下载|下載|分享率|做种|做種|种子|種子|"
    r"发布|發佈|候选|候選|收藏|密码|密碼|邮箱|郵箱|清除|冗余|冗餘|统计|統計|公告|群聊|"
    r"收缩|擴大|扩大|保存",
    re.IGNORECASE,
)
_USERNAME_NOISE_EXACT = re.compile(
    r"^(?:login|logout|register|sign\s*in|sign\s*up|profile|settings?|invite|upload|"
    r"download|home|forums?|search|users?|details?|edit|history|reset|messages?|send|claim)$",
    re.IGNORECASE,
)
_USERNAME_TRAFFIC = re.compile(
    r"^(?:\d[\d.,]*\s*(?:[KMGTPE]i?B|B)|\d[\d.,]*)$", re.IGNORECASE
)
_UID_LABEL = re.compile(
    r"(?:用户\s*ID|用戶\s*ID|User\s*ID|UID)\s*[:：=]?\s*(\d{1,20})", re.IGNORECASE
)
_UID_LINK = re.compile(r"userdetails\.php\?[^\"'\s>]*?\bid=(\d{1,20})")
_UPLOAD_COUNT_TEXT = re.compile(
    r"<b>\s*(\d[\d,]*)\s*</b>\s*(?:条记录|條記錄|records)", re.IGNORECASE
)
_UPLOAD_NONE_TEXT = re.compile(r"No record\.?|没有记录|沒有記錄", re.IGNORECASE)


def _first_number(text: str) -> float | None:
    match = re.search(r"\d[\d,]*(?:\.\d+)?", text or "")
    if not match:
        return None
    try:
        return float(match.group().replace(",", ""))
    except ValueError:
        return None


def _parse_hourly_bonus(text: str) -> float | None:
    for pattern in _HOURLY_BONUS_PATTERNS:
        for match in pattern.finditer(text):
            raw = match.group(1)
            if not raw:
                continue
            try:
                value = float(raw.replace(",", ""))
            except ValueError:
                continue
            if value >= 0:
                return value
    return None


def _parse_releases(text: str) -> int | None:
    for pattern in _RELEASE_PATTERNS:
        match = pattern.search(text)
        if not match:
            continue
        try:
            return int(match.group(1).replace(",", ""))
        except ValueError:
            continue
    return None


def _valid_email(value: str) -> str:
    email = str(value or "").strip().strip("<>\"'").rstrip(".,;")
    if not email or len(email) > 254 or not _EMAIL_PATTERN.fullmatch(email):
        return ""
    return email


def _decode_cf_email(value: str) -> str:
    raw = str(value or "").strip()
    if len(raw) < 4 or len(raw) % 2:
        return ""
    try:
        data = bytes.fromhex(raw)
        return "".join(chr(byte ^ data[0]) for byte in data[1:])
    except ValueError:
        return ""


def _label_value_nodes(node: Any) -> list[Any]:
    """标签节点后的值节点：下一个兄弟节点，或标签所在单元格的下一个兄弟。"""
    out: list[Any] = []
    try:
        nxt = node.getnext()
        if nxt is not None:
            out.append(nxt)
        parent = node.getparent()
        if parent is not None and isinstance(parent.tag, str):
            p_next = parent.getnext()
            if p_next is not None:
                out.append(p_next)
    except (AttributeError, TypeError, ValueError):
        pass
    return out


def _emails_in_node(node: Any) -> list[str]:
    """收集节点子树中的邮箱：文本、mailto、Cloudflare cfemail 与 email-protection 链接。"""
    found: list[str] = []
    if node is None:
        return found
    try:
        found.extend(_EMAIL_PATTERN.findall(_text(node)))
        for attr in node.xpath(
            "self::*[@data-cfemail]/@data-cfemail | .//*[@data-cfemail]/@data-cfemail"
        ):
            decoded = _decode_cf_email(str(attr))
            if decoded:
                found.append(decoded)
        for href in node.xpath("self::a/@href | .//a/@href"):
            value = str(href)
            lower = value.lower()
            if lower.startswith("mailto:"):
                found.append(value[len("mailto:") :].split("?", 1)[0])
            elif "/cdn-cgi/l/email-protection#" in value:
                decoded = _decode_cf_email(value.split("#", 1)[-1])
                if decoded:
                    found.append(decoded)
    except (AttributeError, TypeError, ValueError):
        pass
    return found


def _email_allowed(raw: str, domain: str) -> str:
    for match in _EMAIL_PATTERN.findall(str(raw or "")):
        email = _valid_email(match)
        if not email:
            continue
        local, _, host = email.rpartition("@")
        host_lower = host.lower()
        if any(host_lower.endswith(suffix) for suffix in _EMAIL_BAD_SUFFIXES):
            continue
        if local.lower() in _EMAIL_ROLE_LOCALS:
            continue
        if domain and (host_lower == domain or host_lower.endswith("." + domain)):
            continue
        return email
    return ""


def _parse_email(root: Any, text: str, site_url: str = "") -> str:
    host = (urlsplit(site_url).hostname or "").lower() if site_url else ""
    domain = host.removeprefix("www.")
    candidates: list[str] = []
    # 1) 资料表标签字段：<td>邮箱</td><td>xxx@yyy</td> 或 <td>邮箱地址 xxx@yyy</td>（冒号可省略）。
    try:
        for node in root.xpath(
            "//*[self::td or self::th or self::dt or self::dd or self::span or "
            "self::label or self::div or self::p or self::li]"
        ):
            direct = str(node.text or "").strip()
            if not direct:
                continue
            match = _EMAIL_LABEL_PREFIX.match(direct)
            if not match:
                continue
            rest = direct[match.end() :].strip()
            if rest:
                candidates.append(rest)
            for sibling in _label_value_nodes(node):
                candidates.extend(_emails_in_node(sibling))
            candidates.extend(_emails_in_node(node))
    except (AttributeError, TypeError, ValueError):
        pass
    if text:
        candidates.extend(match.group(1) for match in _EMAIL_TEXT.finditer(text))
    try:
        for href in root.xpath(
            "//a[starts-with(translate(@href,'MAILTO','mailto'),'mailto:')]/@href"
        ):
            candidates.append(str(href)[len("mailto:") :].split("?", 1)[0])
        for attr in root.xpath("//*[@data-cfemail]/@data-cfemail"):
            candidates.append(_decode_cf_email(str(attr)))
        for href in root.xpath(
            "//a[contains(@href,'/cdn-cgi/l/email-protection#')]/@href"
        ):
            candidates.append(_decode_cf_email(str(href).split("#", 1)[-1]))
    except (AttributeError, TypeError, ValueError):
        pass
    for raw in candidates:
        email = _email_allowed(raw, domain)
        if email:
            return email
    return ""


def _valid_username(value: str) -> str:
    name = " ".join(str(value or "").split()).strip(" -·|:：")
    if not name or len(name) > 40:
        return ""
    if any(ch in name for ch in ("@", ":", "：", "/", "\\", "<", ">", "|")):
        return ""
    if _USERNAME_TRAFFIC.match(name) or re.fullmatch(r"[\d\s()/.,%+_-]+", name):
        return ""
    if _USERNAME_NOISE.search(name) or _USERNAME_NOISE_EXACT.match(name):
        return ""
    return name


def _parse_username(root: Any, userid: str = "", username: str = "") -> str:
    """从个人中心页解析真实用户名（优先页面用户名元素与指向本人账号的链接）。"""
    if root is None:
        return ""
    uid = str(userid or "").strip()
    expected = str(username or "").strip()
    candidates: list[str] = []
    try:
        # 1) 站点用户名元素：NexusPHP 的 PowerUser_Name / User_Name 等、Unit3D 的 username 类。
        for el in root.xpath(
            "//*[@class and (contains(@class,'username') or contains(@class,'user-name') or "
            "contains(@class,'user_name') or contains(@class,'User_Name') or contains(@class,'_Name'))]"
        ):
            candidates.append(_text(el))
        # 2) 指向本人 UID / 用户名主页的链接文本。
        if uid:
            uid_href = re.compile(
                rf"(?:userdetails\.php|user\.php)\?(?:[^\"']*&(?:amp;)?)?"
                rf"(?:id|u|uid|user_id|userid)={re.escape(uid)}(?:\D|$)"
            )
            for anchor in root.xpath("//a[@href]"):
                if uid_href.search(str(anchor.get("href") or "")):
                    candidates.append(_text(anchor))
        if expected:
            name_href = re.compile(
                rf"(?:^|/)(?:u|users?)/(?:{re.escape(expected)})(?:[/?#]|$)",
                re.IGNORECASE,
            )
            for anchor in root.xpath("//a[@href]"):
                if name_href.search(str(anchor.get("href") or "")):
                    candidates.append(_text(anchor))
        # 3) 标签字段：<td>用户名</td><td>xxx</td> 或 用户名：xxx。
        for node in root.xpath(
            "//*[self::td or self::th or self::dt or self::dd or self::span or "
            "self::label or self::div or self::p or self::li]"
        ):
            direct = str(node.text or "").strip()
            if not direct:
                continue
            match = _USERNAME_LABEL.match(direct)
            if not match:
                continue
            rest = direct[match.end() :].strip()
            if rest:
                candidates.append(rest)
            for sibling in _label_value_nodes(node):
                candidates.append(_text(sibling))
        # 4) 标题里的用户名链接。
        for heading in root.xpath("//h1//a | //h2//a"):
            candidates.append(_text(heading))
    except (AttributeError, TypeError, ValueError):
        pass
    for raw in candidates:
        name = _valid_username(raw)
        if name:
            return name
    return ""


def _parse_uid(root: Any, text: str) -> str:
    """从个人中心读取账号数字 UID（优先标签，其次个人中心链接后缀）。"""
    match = _UID_LABEL.search(text or "")
    if match:
        return match.group(1)
    try:
        for href in root.xpath("//a[contains(@href,'userdetails.php')]/@href"):
            found = _UID_LINK.search(str(href))
            if found:
                return found.group(1)
    except (AttributeError, TypeError, ValueError):
        pass
    match = _UID_LINK.search(text or "")
    return match.group(1) if match else ""


def _parse_upload_list(html: str) -> int | None:
    """解析 NexusPHP 发布列表 AJAX（type=uploaded）响应中的发布数。"""
    if not html or not html.strip():
        return None
    match = _UPLOAD_COUNT_TEXT.search(html)
    if match:
        return int(match.group(1).replace(",", ""))
    if _UPLOAD_NONE_TEXT.search(html):
        return 0
    if "<table" not in html.lower():
        return None
    root = _clean_root(html)
    if root is None:
        return None
    tables = root.xpath("//table")
    if not tables:
        return None
    table = tables[-1]
    # 列表上方汇总行（如「12 | 1.23 TB」）优先，其次按表格行数计数（去掉表头）。
    for node in table.xpath("preceding-sibling::div[contains(., ' | ')][1]"):
        text = _text(node)
        if not text or len(text) > 80:
            continue
        number = _first_number(text.split("|", 1)[0])
        if number is not None:
            return int(number)
    rows = table.xpath(".//tr")
    return max(len(rows) - 1, 0) if rows else None


def _parse_unit3d_uploads(root: Any) -> int | None:
    """Unit3D 个人资料页：发布数位于指向 /uploads 的统计项或徽章旁。"""
    try:
        total = 0
        found = False
        for dd in root.xpath(
            "//dl[contains(@class,'key-value')][.//a[contains(@href,'/uploads')]]//dd"
        ):
            number = _first_number(_text(dd))
            if number is not None:
                total += int(number)
                found = True
        if found:
            return total
        for span in root.xpath(
            "//*[contains(@class,'badge-user')]//*[contains(@class,'fa-upload')]"
            "/following-sibling::span[1]"
        ):
            number = _first_number(_text(span))
            if number is not None:
                return int(number)
    except (AttributeError, TypeError, ValueError):
        pass
    return None


def _fetch_profile_aux(
    host_site: Any,
    url: str,
    *,
    params: dict[str, str] | None = None,
    referer: str = "",
    use_system_proxy: bool = False,
) -> str:
    """只读 GET 个人中心附属页面（mybonus / earnings / 发布列表 AJAX）。"""
    try:
        kwargs: dict[str, Any] = {"allow_redirects": False}
        if params:
            kwargs["params"] = params
        if referer:
            kwargs["headers"] = {"Referer": referer}
        with closing(
            RequestUtils(
                cookies=host_site.cookie,
                ua=getattr(host_site, "ua", "") or settings.SITE_USER_AGENT,
                proxies=proxy_for(host_site, use_system_proxy),
                timeout=6,
                verify=True,
                accept_type="text/html",
            )
        ) as client:
            response = client.get_res(url=url, **kwargs)
            if response is None or getattr(response, "status_code", 0) != 200:
                return ""
            html = RequestUtils.get_decoded_html_content(response)
            return html if isinstance(html, str) else ""
    except _READ_EXCEPTIONS:
        return ""


def _is_donor(root: Any) -> bool:
    """NexusPHP 个人中心页上的捐赠者（黄星）标识，捐赠者时魔为默认值的 2 倍。"""
    try:
        return bool(
            root.xpath(
                "//h1//img[starts-with(@src,'pic/flag') "
                "and translate(@alt,'DONOR','donor')='donor']"
            )
        )
    except (AttributeError, TypeError, ValueError):
        return False


def _read_bonus_hourly(
    host_site: Any,
    base: str,
    engine: str,
    userid: str,
    username: str,
    use_system_proxy: bool = False,
    *,
    donor: bool = False,
) -> float | None:
    """读取 mybonus.php / earnings 页面上的每小时魔力（标准 NexusPHP 时魔不在个人中心页）。"""
    template = field_rules.bonus_page_template(engine)
    if not template or not base:
        return None
    url = site_routes.expand_template(
        template, base, userid=userid, username=username, purpose="profile"
    )
    if not url:
        return None
    html = _fetch_profile_aux(host_site, url, use_system_proxy=use_system_proxy)
    if not html:
        return None
    root = _clean_root(html)
    if root is None or not _looks_logged_in(root, userid, username):
        return None

    def scaled(value: float | None) -> float | None:
        if value is None:
            return None
        return value * 2 if donor else value

    hourly = _parse_hourly_bonus(_text(root))
    if hourly is not None:
        return scaled(hourly)
    if engine == "unit3d":
        for node in root.xpath(
            "//*[contains(@class,'panelV2')]//dl[contains(@class,'key-value')]//dd[2]"
        ):
            number = _first_number(_text(node))
            if number is not None:
                return scaled(number)
    for node in root.xpath("//*[@id='outer']//td[@rowspan]"):
        text = _text(node)
        if not any(word in text.lower() for word in ("小时", "小時", "hour")):
            continue
        number = _first_number(text)
        if number is not None:
            return scaled(number)
    return None


def _read_usercp_email(
    host_site: Any,
    base: str,
    userid: str,
    username: str,
    use_system_proxy: bool = False,
) -> str:
    """NexusPHP 个人中心不展示邮箱时，从控制面板首页（usercp.php）只读补充。"""
    html = _fetch_profile_aux(
        host_site, urljoin(base, "usercp.php"), use_system_proxy=use_system_proxy
    )
    if not html:
        return ""
    root = _clean_root(html)
    if root is None or not _looks_logged_in(root, userid, username):
        return ""
    return _parse_email(root, _text(root), str(getattr(host_site, "url", "") or ""))


def read_profile_stats(
    host_site: Any,
    adapter: Any = None,
    userid: str = "",
    username: str = "",
    today: date | None = None,
    use_system_proxy: bool = False,
) -> dict[str, Any]:
    """读取个人中心的发布数、邮箱与每小时魔力，供「PT 档案」汇总（不依赖等级规则）。"""
    now = today or plugin_now().date()
    userid = str(userid or "").strip()
    username = str(username or "").strip()
    profile_template = getattr(adapter, "profile_url", "") if adapter else ""
    page = read_profile_page(
        host_site,
        userid=userid,
        username=username,
        today=now,
        profile_template=profile_template,
        adapter=adapter,
        need_gazelle=True,
        max_requests=8,
        use_system_proxy=use_system_proxy,
    )
    root = page.root
    text = _text(root) if root is not None else ""
    hourly = _parse_hourly_bonus(text) if text else None
    if hourly is None and isinstance(page.gazelle.get("bonus_per_hour"), (int, float)):
        hourly = float(page.gazelle["bonus_per_hour"])
    releases = _parse_releases(text) if text else None
    email = ""
    uid = ""
    if root is not None:
        email = _parse_email(root, text, str(getattr(host_site, "url", "") or ""))
        uid = _parse_uid(root, text)
        if releases is None:
            releases = _parse_unit3d_uploads(root)
    base = homepage(getattr(host_site, "url", "") or "")
    if base.startswith("http://"):
        base = "https://" + base[len("http://") :]
    engine = page.engine or (getattr(adapter, "engine", "") if adapter else "")
    if root is not None and base.startswith("https://"):
        # 标准 NexusPHP 的时魔在 mybonus.php、发布数在发布列表 AJAX 中，个人中心页本身不展示。
        if hourly is None:
            hourly = _read_bonus_hourly(
                host_site,
                base,
                engine,
                userid,
                username,
                use_system_proxy,
                donor=_is_donor(root),
            )
        if releases is None and engine == "nexusphp" and userid:
            html = _fetch_profile_aux(
                host_site,
                urljoin(base, "getusertorrentlistajax.php"),
                params={"userid": userid, "type": "uploaded"},
                referer=urljoin(base, "userdetails.php"),
                use_system_proxy=use_system_proxy,
            )
            releases = _parse_upload_list(html)
    # 个人中心不展示邮箱（或未读到邮箱）时，回退读取站点控制面板首页。
    if (
        not email
        and base.startswith("https://")
        and engine != "unit3d"
        and str(getattr(host_site, "cookie", "") or "").strip()
    ):
        email = _read_usercp_email(host_site, base, userid, username, use_system_proxy)
    parsed_username = (
        _parse_username(root, userid, username) if root is not None else ""
    )
    return {
        "releases": releases,
        "email": email,
        "bonus_per_hour": hourly,
        "uid": uid,
        "username": parsed_username,
        "engine": engine,
        "message": page.message,
    }


def read_seed_points(
    host_site: Any,
    userid: str = "",
    username: str = "",
    today: date | None = None,
    profile_template: str = "",
    adapter: Any = None,
    use_system_proxy: bool = False,
) -> tuple[float | None, str, str]:
    """只读个人中心页面中的做种积分。"""
    base = homepage(getattr(host_site, "url", ""))
    if base.startswith("http://"):
        base = "https://" + base[len("http://") :]
    if not base.startswith("https://"):
        return None, "", "站点缺少有效的 HTTPS 地址"
    if not str(getattr(host_site, "cookie", "") or "").strip():
        return None, "", "缺少站点登录信息"
    userid = str(userid or "").strip()
    username = str(username or "").strip()
    engine_explicit = getattr(adapter, "engine", "") if adapter is not None else ""
    if adapter is None and profile_template:
        adapter = site_routes.SiteAdapter(profile_url=profile_template)
    elif adapter is not None and profile_template and not adapter.profile_url:
        adapter = adapter.model_copy(update={"profile_url": profile_template})
    preset = field_rules.profile_preset_url(engine_explicit, userid, username)
    candidates = site_routes.profile_candidates(
        base,
        userid,
        username,
        profile_template or (getattr(adapter, "profile_url", "") if adapter else ""),
        preset,
    )
    if not candidates or (not userid and not username):
        return None, "", "缺少有效账号快照"
    now = today or plugin_now().date()
    message = "暂时无法读取站点个人中心"
    seen_root = False
    tried: set[str] = set()
    total = 0
    max_requests = 9
    try:
        with closing(
            RequestUtils(
                cookies=host_site.cookie,
                ua=host_site.ua or settings.SITE_USER_AGENT,
                proxies=proxy_for(host_site, use_system_proxy),
                timeout=8,
                verify=True,
                accept_type="text/html",
            )
        ) as client:

            def inspect(url: str) -> float | None:
                nonlocal message, seen_root, total
                if url in tried or total >= max_requests:
                    return None
                tried.add(url)
                total += 1
                try:
                    response = client.get_res(url=url, allow_redirects=False)
                except _READ_EXCEPTIONS:
                    return None
                if response is None:
                    return None
                status = getattr(response, "status_code", 0)
                if status in (301, 302, 303, 307, 308):
                    location = ""
                    headers = getattr(response, "headers", None)
                    if headers is not None:
                        location = str(headers.get("Location") or "")
                    message = (
                        "站点登录状态已失效，请更新站点 Cookie"
                        if re.search(r"(?:login|signin|auth)", location, re.IGNORECASE)
                        else message
                    )
                    return None
                if status != 200:
                    return None
                html = RequestUtils.get_decoded_html_content(response)
                if not isinstance(html, str) or not html.strip():
                    return None
                root = _clean_root(html)
                if root is None:
                    return None
                if not _looks_logged_in(root, userid, username):
                    message = "站点登录状态已失效，请更新站点 Cookie"
                    return None
                if not _identity_matches(root, userid, username):
                    message = "无法核实个人中心账号与当前快照一致"
                    return None
                seen_root = True
                engine = field_rules.detect_engine(
                    root, html, url, explicit=engine_explicit
                )
                value = _parse_seed_points(root, adapter, engine)
                if value is not None:
                    message = ""
                return value

            for url in candidates:
                value = inspect(url)
                if value is not None:
                    return value, now.isoformat(), ""
            if not seen_root and total < max_requests:
                discovered, used = site_routes.fetch_discovered_profiles(
                    client, base, userid, username, seen=tried
                )
                total += used
                for url in discovered:
                    if total >= max_requests:
                        break
                    value = inspect(url)
                    if value is not None:
                        return value, now.isoformat(), ""
            if engine_explicit == "gazelle_json" and total < max_requests:
                payload, used = site_routes.fetch_gazelle_user(client, base, userid)
                total += used
                fields = field_rules.gazelle_fields(payload)
                gid = str(fields.get("id") or "")
                gname = str(fields.get("username") or "")
                identity = (bool(userid) and gid == str(userid)) or (
                    bool(username) and gname.casefold() == username.casefold()
                )
                if identity and fields.get("seed_points") is not None:
                    return float(fields["seed_points"]), now.isoformat(), ""
    except _READ_EXCEPTIONS:
        return None, "", "读取站点个人中心失败"
    if seen_root and not message:
        message = "个人中心未显示做种积分"
    return None, "", message


def _requirement_gap(
    requirements: dict[str, Any],
    values: dict[str, Any],
    today: date,
) -> dict[str, float | str | None]:
    unmet: dict[str, float | str | None] = {}
    if requirements.get("weeks") is not None:
        join_at = values.get("join_at")
        required = float(requirements["weeks"])
        if join_at is None:
            unmet["weeks"] = "unknown"
        else:
            current = max(0.0, (today - join_at).days / 7)
            if current < required:
                unmet["weeks"] = required - current
    for key in (
        "upload",
        "download",
        "seeding_size",
        "seeding",
        "leeching",
        "snatches",
        "uploads",
        "posts",
        "adoptions",
        "seeding_time",
        "average_seeding_time",
        "bonus",
        "bonus_per_hour",
        "seed_points",
    ):
        required = requirements.get(key)
        if required is None:
            continue
        actual = values.get(key)
        if actual is None:
            unmet[key] = "unknown"
            continue
        gap = max(0.0, float(required) - float(actual))
        if gap > 0:
            unmet[key] = gap
    required_ratio = requirements.get("ratio")
    if required_ratio is not None:
        actual_ratio = values.get("ratio")
        if actual_ratio is None:
            unmet["ratio"] = "unknown"
        else:
            gap = max(0.0, float(required_ratio) - float(actual_ratio))
            if gap > 0:
                unmet["ratio"] = gap
                uploaded = values.get("uploaded")
                downloaded = values.get("downloaded")
                if uploaded is not None and downloaded is not None and downloaded > 0:
                    needed = float(required_ratio) * float(downloaded) - float(uploaded)
                    if needed > 0:
                        unmet["required_upload"] = needed
    required_hnr = requirements.get("hnr_unsatisfied")
    if required_hnr is not None:
        actual_hnr = values.get("hnr_unsatisfied")
        if actual_hnr is None:
            unmet["hnr_unsatisfied"] = "unknown"
        elif float(actual_hnr) > float(required_hnr):
            unmet["hnr_unsatisfied"] = float(actual_hnr) - float(required_hnr)
    return unmet


def _group_requirements(group: dict[str, Any]) -> dict[str, Any]:
    return {
        key: value
        for key, value in group.items()
        if key in _THRESHOLD_FIELDS and value is not None
    }


def level_progress(
    levels: list[LevelEntry],
    current_index: int | None,
    values: dict[str, Any],
    today: date,
) -> LevelProgress | None:
    """只读计算下一普通等级缺口，不参与保号判定。"""
    if current_index is None or current_index < 0 or current_index >= len(levels):
        return LevelProgress(message="当前等级未匹配到等级列表。")
    current = levels[current_index]
    if current.group_type != "user":
        return LevelProgress(message="当前等级不是普通用户等级，暂不计算下一级缺口。")
    next_index = current_index + 1
    if next_index >= len(levels) or levels[next_index].group_type != "user":
        return LevelProgress(message="已是最高普通等级或没有下一普通等级。")
    target = levels[next_index]
    requirements = {
        name: getattr(target, name)
        for name in _THRESHOLD_FIELDS
        if getattr(target, name) is not None
    }
    primary = _requirement_gap(requirements, values, today)
    alternative_unmet: list[dict[str, float | str | None]] = []
    met = False
    if target.alternatives:
        satisfied = False
        for group in target.alternatives:
            gaps = _requirement_gap(_group_requirements(group), values, today)
            if not gaps:
                satisfied = True
            else:
                alternative_unmet.append(gaps)
        met = satisfied and not primary
        if satisfied:
            primary = {}
        if not satisfied and not alternative_unmet:
            alternative_unmet.append({"alternatives": "unknown"})
    else:
        met = not primary
    estimated_days: float | None = None
    if not met and len(primary) == 1:
        key, gap = next(iter(primary.items()))
        if (
            key in ("bonus", "seed_points")
            and isinstance(gap, (int, float))
            and gap > 0
        ):
            rate_key = "bonus_per_hour" if key == "bonus" else "seeding_bonus_per_hour"
            rate = values.get(rate_key)
            if rate is not None and float(rate) > 0:
                estimated_days = round(float(gap) / float(rate) / 24, 1)
    message = ""
    if any(value == "unknown" for value in primary.values()) or any(
        any(value == "unknown" for value in gaps.values()) for gaps in alternative_unmet
    ):
        message = "部分条件缺少数据，暂无法完整计算。"
    return LevelProgress(
        next_level=target.name,
        met=met,
        unmet=primary,
        alternative_unmet=alternative_unmet,
        estimated_days=estimated_days,
        message=message,
    )


def latest_account(rows: Any) -> tuple[str, str]:
    """从站点历史快照行中取最近一次有效账号标识。"""
    try:
        ordered = sorted(
            rows or [],
            key=lambda row: (
                getattr(row, "updated_day", "") or "",
                getattr(row, "updated_time", "") or "",
                getattr(row, "id", 0) or 0,
            ),
            reverse=True,
        )
    except (TypeError, ValueError, AttributeError):
        return "", ""
    for row in ordered:
        if getattr(row, "err_msg", None) or not getattr(row, "userid", None):
            continue
        return str(row.userid), str(getattr(row, "username", "") or "")
    return "", ""


def _has_any_threshold(levels: list[Any]) -> bool:
    for item in levels:
        if isinstance(item, dict):
            if any(item.get(name) is not None for name in _THRESHOLD_FIELDS) or bool(
                item.get("alternatives")
            ):
                return True
        elif _has_threshold(item):
            return True
    return False


def has_level_thresholds(levels: list[Any]) -> bool:
    """判断解析结果是否包含至少一个可用的等级门槛或替代条件。"""
    return _has_any_threshold(levels)


def cache_fresh(fetched_at: str, levels: list[Any], now: datetime) -> bool:
    try:
        saved = datetime.fromisoformat(fetched_at)
    except (ValueError, TypeError):
        return False
    if not levels:
        ttl = timedelta(minutes=FAIL_CACHE_MINUTES)
    elif not _has_any_threshold(levels):
        ttl = timedelta(hours=PARTIAL_CACHE_HOURS)
    else:
        ttl = timedelta(days=CACHE_DAYS)
    try:
        age = (now - saved).total_seconds()
    except TypeError:
        return False
    return 0 <= age < ttl.total_seconds()
