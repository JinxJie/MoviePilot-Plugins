"""Read-only projection of MoviePilot's daily station snapshots."""

import base64
import binascii
import re
from collections import deque
from collections.abc import Iterator
from contextlib import closing
from datetime import UTC, date, datetime, timedelta
from functools import lru_cache, partial
from inspect import iscoroutinefunction, signature
from io import BytesIO
from math import isfinite, ulp
from threading import Lock, Thread
from time import monotonic
from typing import Any, Literal
from urllib.parse import urljoin, urlsplit

from anyio import NoEventLoopError, from_thread, run
from app.db.oper.site import SiteOper
from app.sdk.config import settings
from app.sdk.logging import logger
from app.sdk.network import RequestUtils
from lxml import etree
from PIL import Image
from pydantic import (
    BaseModel,
    Field,
    PrivateAttr,
    ValidationError,
    field_validator,
    model_validator,
)
from sqlalchemy.exc import SQLAlchemyError

from .clock import plugin_now
from .monitor import MonitorMeta, MonitorSite, normalize_source_url
from .proxy import proxy_for
from .retention import Rule, Status, Suggestion, fingerprint, suggestion
from .site_requests import site_slot
from .site_routes import SiteAdapter

# 与官方站点数据统计 v1.9.7 保持一致：基准最多向前回溯 7 天。
BASELINE_DAYS = 7
# 按新到旧分页读取用户历史，避免一次性加载站点全部历史记录。
USERDATA_PAGE_SIZE = 200
USERDATA_MAX_PAGES = 50
USERDATA_TRUNCATED_ALERT = "历史记录超过读取上限，仅读取最近部分记录"
# 部分站点页面只显示三位小数的 PB 流量，最小步长 0.001 PiB（约 1.02 TiB）。
PB_STEP = 1024**5 / 1000
PB_MIN = 1000 * 1024**4
# 定时报告（日报 / 周报 / 月报）可独立勾选的汇报项目，顺序即通知中的展示顺序。
REPORT_KINDS = ("daily", "weekly", "monthly")
REPORT_ITEM_IDS = ("summary", "traffic", "signin", "online", "bonus")
ALERT_ITEM_IDS = ("ratio", "idle", "seed_drop", "stale", "unread", "collect")
ANNIVERSARY_ITEM_IDS = ("countdown", "date_years", "opened")
DIAGNOSE_ITEM_IDS = ("modules", "network")
RETENTION_NOTIFY_ITEM_IDS = ("overdue", "zero")
SIGNIN_NOTIFY_ITEM_IDS = (
    "summary",
    "login_retry",
    "failures",
    "unconfirmed",
    "done",
)


def default_report_items() -> dict[str, list[str]]:
    return {kind: list(REPORT_ITEM_IDS) for kind in REPORT_KINDS}


def _normalize_items(value: Any, allowed: tuple[str, ...]) -> list[str]:
    """校验通知内容/提醒项目：非列表回退全选，过滤未知项并按固定顺序。"""
    if not isinstance(value, list):
        return list(allowed)
    selected = {str(item) for item in value}
    return [item for item in allowed if item in selected]


def _legacy_alert_items(unread: bool) -> list[str]:
    """旧配置没有 alert_items 时，按 warn_unread 迁移「未读消息」项。"""
    return [item for item in ALERT_ITEM_IDS if item != "unread" or unread]


class LowPrivacySite(BaseModel):
    """「PT 档案」低隐私站点条目：站点、UID 与低隐私主页链接。"""

    id: str = ""
    name: str = ""
    uid: str = ""
    link: str = ""


class Preferences(BaseModel):
    low_privacy_sites: list[LowPrivacySite] = []
    retention: bool = False
    retention_notify: bool = False
    retention_notify_items: list[str] = Field(
        default_factory=lambda: list(RETENTION_NOTIFY_ITEM_IDS)
    )
    retention_notify_days: int = Field(default=20, ge=1, le=3650)
    retention_community: bool = False
    retention_time: str = Field(
        default="09:00", pattern=r"^(?:[01][0-9]|2[0-3]):[0-5][0-9]$"
    )
    retention_rules: dict[str, Rule] = {}
    enabled: bool = False
    diagnose_enabled: bool = False
    diagnose_notify: bool = False
    diagnose_interval_minutes: int = Field(default=60, ge=1, le=1440)
    diagnose_items: list[str] = Field(default_factory=lambda: list(DIAGNOSE_ITEM_IDS))
    monitor_enabled: bool = True
    monitor_url: str = "https://savept.icu/"
    monitor_interval_hours: int = Field(default=12, ge=1, le=168)
    refresh_interval_minutes: int = Field(default=60, ge=1, le=1440)
    use_system_proxy: bool = False
    excluded: list[str] = []
    privacy: bool = False
    hide_username: bool = False
    stale_hours: int = Field(default=24, ge=0)
    min_ratio: float = Field(default=1, ge=0)
    ratios: dict[str, float] = {}
    drop_percent: int = Field(default=30, ge=0, le=100)
    idle_days: int = Field(default=7, ge=0)
    daily: bool = True
    weekly: bool = False
    monthly: bool = False
    report_items: dict[str, list[str]] = Field(default_factory=default_report_items)
    alert_items: list[str] = Field(default_factory=lambda: list(ALERT_ITEM_IDS))
    anniversary_notify: bool = False
    anniversary_days: int = Field(default=7, ge=1, le=365)
    anniversary_cron: str = "0 9 * * *"
    anniversary_items: list[str] = Field(
        default_factory=lambda: list(ANNIVERSARY_ITEM_IDS)
    )
    cron: str = "0 */12 * * *"
    notify: bool = True
    top_n: int = Field(default=3, ge=1, le=20)
    warn: bool = False
    theme: Literal["auto", "light", "dark"] = "auto"
    days: Literal[1, 7, 30, 365] = 7
    view: Literal["cards", "list"] = "cards"
    favorites: list[str] = []
    groups: dict[str, str] = {}
    signin_enabled: bool = False
    signin_notify: bool = True
    signin_notify_items: list[str] = Field(
        default_factory=lambda: list(SIGNIN_NOTIFY_ITEM_IDS)
    )
    signin_cron: str = ""
    signin_sites: list[str] = Field(default_factory=list)
    signin_login_sites: list[str] = Field(default_factory=list)
    signin_retry_keyword: str = "错误|失败"
    signin_queue_cnt: int = Field(default=5, ge=1, le=20)
    signin_auto_cf: int = Field(default=0, ge=0, le=100)
    metrics: list[str] = ["upload", "download", "ratio", "seeding"]
    order: list[str] = []
    site_adapters: dict[str, SiteAdapter] = {}

    @model_validator(mode="before")
    @classmethod
    def _migrate_warn_unread(cls, value: Any) -> Any:
        if not isinstance(value, dict):
            return value
        if "alert_items" in value or "warn_unread" not in value:
            return value
        data = dict(value)
        data["alert_items"] = _legacy_alert_items(bool(data.get("warn_unread")))
        return data

    @field_validator("alert_items", mode="before")
    @classmethod
    def _alert_items(cls, value: Any) -> list[str]:
        return _normalize_items(value, ALERT_ITEM_IDS)

    @field_validator("anniversary_items", mode="before")
    @classmethod
    def _anniversary_items(cls, value: Any) -> list[str]:
        return _normalize_items(value, ANNIVERSARY_ITEM_IDS)

    @field_validator("diagnose_items", mode="before")
    @classmethod
    def _diagnose_items(cls, value: Any) -> list[str]:
        return _normalize_items(value, DIAGNOSE_ITEM_IDS)

    @field_validator("retention_notify_items", mode="before")
    @classmethod
    def _retention_notify_items(cls, value: Any) -> list[str]:
        return _normalize_items(value, RETENTION_NOTIFY_ITEM_IDS)

    @field_validator("signin_notify_items", mode="before")
    @classmethod
    def _signin_notify_items(cls, value: Any) -> list[str]:
        return _normalize_items(value, SIGNIN_NOTIFY_ITEM_IDS)

    @field_validator("report_items", mode="before")
    @classmethod
    def _report_items(cls, value: Any) -> dict[str, list[str]]:
        if not isinstance(value, dict):
            return default_report_items()
        result: dict[str, list[str]] = {}
        for kind in REPORT_KINDS:
            raw = value.get(kind)
            if not isinstance(raw, list):
                # 旧配置没有该字段或字段损坏时默认全选，保持原有输出不变。
                result[kind] = list(REPORT_ITEM_IDS)
                continue
            selected = {str(item) for item in raw}
            result[kind] = [item for item in REPORT_ITEM_IDS if item in selected]
        return result

    @field_validator("signin_sites", "signin_login_sites", mode="before")
    @classmethod
    def _signin_sites(cls, value: Any) -> list[str]:
        if not isinstance(value, list):
            return []
        return [str(item) for item in value if item is not None and str(item)]

    @field_validator("signin_retry_keyword")
    @classmethod
    def _retry_keyword(cls, value: str) -> str:
        text = str(value or "").strip()
        if text:
            try:
                re.compile(text)
            except re.error as error:
                raise ValueError("签到重试关键词不是有效的正则表达式") from error
        return text

    @field_validator("site_adapters", mode="before")
    @classmethod
    def _adapters(cls, value: Any) -> dict[str, SiteAdapter]:
        if not isinstance(value, dict):
            return {}
        result: dict[str, SiteAdapter] = {}
        for key, item in value.items():
            if not isinstance(item, dict):
                continue
            try:
                adapter = SiteAdapter.model_validate(item)
            except ValidationError:
                continue
            if adapter.model_dump(exclude_defaults=True):
                result[str(key)] = adapter
        return result

    @field_validator("low_privacy_sites", mode="before")
    @classmethod
    def _low_privacy_sites(cls, value: Any) -> list[dict[str, str]]:
        if not isinstance(value, list):
            return []
        result: list[dict[str, str]] = []
        seen: set[str] = set()
        for item in value:
            if not isinstance(item, dict):
                continue
            site_id = str(item.get("id") or "").strip()[:32]
            name = str(item.get("name") or "").strip()[:60]
            uid = str(item.get("uid") or "").strip()[:40]
            link = str(item.get("link") or "").strip()[:300]
            if (
                not site_id
                or not uid
                or not link.startswith("https://")
                or site_id in seen
            ):
                continue
            seen.add(site_id)
            result.append({"id": site_id, "name": name, "uid": uid, "link": link})
            if len(result) >= 3:
                break
        return result

    @field_validator("days", mode="before")
    @classmethod
    def _migrate_legacy_days(cls, value: Any) -> Any:
        return 30 if value in (90, "90") else value

    @field_validator("monitor_url", mode="before")
    @classmethod
    def _monitor_source(cls, value: Any) -> str:
        return normalize_source_url(value)


class CronCheck(BaseModel):
    valid: bool


class Point(BaseModel):
    day: str
    upload: float | None = None
    download: float | None = None
    seeding: float | None = None
    size: float | None = None
    ratio: float | None = None
    bonus: float | None = None
    leeching: float | None = None
    unread: float | None = None
    up: float | None = None
    down: float | None = None
    up_approx: bool = False
    down_approx: bool = False
    seed_delta: float | None = None
    size_delta: float | None = None
    bonus_delta: float | None = None
    issue: str = ""


class Bucket(BaseModel):
    label: str
    count: int = 0
    size: float = 0


class Entry(BaseModel):
    suggestion: Suggestion | None = None
    id: str
    name: str
    icon: str = ""
    url: str = ""


class Directory(BaseModel):
    sites: list[Entry]


class Site(Entry):
    retention: Status | None = None
    _account: str = PrivateAttr(default="")
    _userid: str = PrivateAttr(default="")
    _username: str = PrivateAttr(default="")
    _policy_key: str = PrivateAttr(default="")
    _zero_since: str = PrivateAttr(default="")
    _retention_level: str = PrivateAttr(default="")
    _community_levels: list[str] = PrivateAttr(default_factory=list)
    _domain: str = PrivateAttr(default="")
    username: str = ""
    level: str = ""
    joined: str = ""
    updated: str = ""
    reachable: bool | None = None
    checked_at: str = ""
    signed_today: bool | None = None
    alerts: list[str] = []
    alert_kinds: list[str] = []
    scarcity: list[Bucket] = []
    history: list[Point] = []
    monitor: MonitorSite | None = None
    # 以下字段来自个人中心解析缓存（发布数、每小时魔力、邮箱、UID），供「PT 档案」展示。
    releases: int | None = None
    hourly_bonus: float | None = None
    email: str = ""
    uid: str = ""
    low_privacy: str = ""


def append_alert(site: Site, kind: str, text: str) -> None:
    """同步记录告警文案与稳定类型码，便于按通知勾选项过滤。"""
    site.alerts.append(text)
    site.alert_kinds.append(kind)


class Profile(BaseModel):
    name: str
    avatar: str
    email: str = ""


class Identity(BaseModel):
    value: str
    count: int = 0


class Identities(BaseModel):
    usernames: list[Identity] = []
    emails: list[Identity] = []


def viewer(
    user: Any, cfg: Preferences, *, hide_username: bool = True
) -> Profile | None:
    if cfg.privacy or (hide_username and cfg.hide_username):
        return None
    name = getattr(user, "name", None)
    settings = getattr(user, "settings", None)
    nickname = settings.get("nickname") if isinstance(settings, dict) else None
    if isinstance(nickname, str) and nickname.strip():
        name = nickname.strip()
    avatar = getattr(user, "avatar", None)
    if not (
        isinstance(avatar, str)
        and len(avatar) <= 1048576
        and re.fullmatch(
            r"data:image/(?:png|gif|webp|jpeg|ico|x-icon);base64,[A-Za-z0-9+/=]+",
            avatar,
        )
    ):
        avatar = ""
    email = getattr(user, "email", None)
    email = email.strip() if isinstance(email, str) else ""
    if "@" not in email or len(email) > 254:
        email = ""
    return Profile(
        name=name if isinstance(name, str) else "", avatar=avatar, email=email
    )


class Snapshot(BaseModel):
    today: str
    next_day_at: str = ""
    sites: list[Site]
    profile: Profile | None = None
    # 「PT 档案」展示用账号资料：不受「隐藏用户名」影响，隐私模式下仍为空。
    owner: Profile | None = None
    # 各站账号名与邮箱按使用次数汇总，供「PT 档案」展示最多使用的身份。
    identities: Identities | None = None
    revision: str = ""
    monitor: MonitorMeta | None = None


def number(value: Any) -> float | None:
    if (
        isinstance(value, bool)
        or not isinstance(value, (int, float))
        or not isfinite(value)
        or value < 0
    ):
        return None
    return float(value)


def scarcity(items: Any) -> list[Bucket]:
    if not isinstance(items, list):
        return []
    buckets = [
        Bucket(label=name)
        for name in (
            "0 人",
            "孤种 · 1 人",
            "极稀有 · 2–3 人",
            "稀有 · 4–10 人",
            "普通 · 11–50 人",
            "热门 · 51 人及以上",
        )
    ]
    for item in items:
        if not isinstance(item, (list, tuple)) or len(item) != 2:
            continue
        peers, size = map(number, item)
        if peers is None or not peers.is_integer() or size is None:
            continue
        bucket = buckets[sum(peers > cap for cap in (0, 1, 3, 10, 50))]
        bucket.count += 1
        bucket.size += size
    return [b for b in buckets if b.count]


def approximate(previous: float, current: float) -> bool:
    """两期有效读数均位于 0.001 PiB 格点且未回退，疑似 PB 三位小数量化。"""
    if previous <= 0 or current < previous:
        return False
    return all(
        isfinite(value)
        and value >= PB_MIN
        and abs(value - round(value / PB_STEP) * PB_STEP) <= max(1.0, 2 * ulp(value))
        for value in (previous, current)
    )


def point(row: Any, previous: Point | None, day: str | None = None) -> Point:
    p = Point(
        day=day or row.updated_day,
        upload=number(row.upload),
        download=number(row.download),
        ratio=number(row.ratio),
        seeding=number(row.seeding),
        size=number(row.seeding_size),
        bonus=number(row.bonus),
        leeching=number(row.leeching),
        unread=number(row.message_unread),
    )
    if not previous:
        p.issue = "首次记录"
        return p
    gap = (date.fromisoformat(p.day) - date.fromisoformat(previous.day)).days
    if gap > BASELINE_DAYS:
        p.issue = "跨日缺失"
        return p
    if gap != 1:
        p.issue = "跨日缺失"
    for field, delta in [
        ("upload", "up"),
        ("download", "down"),
        ("seeding", "seed_delta"),
        ("size", "size_delta"),
        ("bonus", "bonus_delta"),
    ]:
        a, b = getattr(previous, field), getattr(p, field)
        if a is None or b is None:
            continue
        if field not in ("upload", "download"):
            setattr(p, delta, b - a)
            continue
        # 上传与下载独立计算：基线为零时只跳过该方向，避免把首次累计值当作增量。
        if a <= 0:
            continue
        if b < a:
            p.issue = p.issue or "累计流量回退"
            setattr(p, delta, 0.0)
            continue
        setattr(p, delta, b - a)
        if approximate(a, b):
            setattr(p, f"{delta}_approx", True)
    return p


def alerts(
    site: Site,
    cfg: Preferences,
    now: datetime,
    history: list[Point],
    *,
    age: timedelta | None = None,
) -> None:
    if age is None:
        age = now - datetime.fromisoformat(site.updated)
    p = history[-1]
    limit = cfg.ratios.get(site.id, cfg.min_ratio)
    if limit > 0 and p.ratio is not None and p.ratio < limit and p.download != 0:
        append_alert(site, "ratio", "分享率偏低")
    if "unread" in cfg.alert_items and p.unread:
        append_alert(site, "unread", f"{int(p.unread)} 条未读消息")
    if cfg.stale_hours and age.total_seconds() >= cfg.stale_hours * 3600:
        append_alert(site, "stale", "数据过期")
    if (
        cfg.idle_days
        and len(history) >= cfg.idle_days
        and all(r.up == 0 for r in history[-cfg.idle_days :])
    ):
        append_alert(site, "idle", f"连续 {cfg.idle_days} 天上传无增长")
    for label, total, change in [
        ("做种数", p.seeding, p.seed_delta),
        ("做种体积", p.size, p.size_delta),
    ]:
        if (
            cfg.drop_percent
            and total is not None
            and change is not None
            and change < 0
            and -change * 100 >= cfg.drop_percent * (total - change)
        ):
            append_alert(
                site, "seed_drop", f"{label}下降 {-change / (total - change):.0%}"
            )


def _row_time(row: Any, now: datetime) -> datetime | None:
    try:
        timestamp = datetime.fromisoformat(f"{row.updated_day} {row.updated_time}")
        # SiteOper 保存进程本地时间，先换算再按调度时区归并。
        if now.tzinfo is not None:
            timestamp = timestamp.astimezone(now.tzinfo)
    except (ValueError, OverflowError, OSError):
        return None
    if timestamp.date() > now.date():
        return None
    return timestamp


def project(
    site: Site, rows: list[Any], cfg: Preferences, now: datetime, days: int
) -> Site:
    # 日内多条记录只使用最后一次成功采集，不越过账号切换边界。
    cutoff = now.date() - timedelta(days=max(days, cfg.idle_days))
    visible = (now.date() - timedelta(days=days - 1)).isoformat()
    prev = None
    history: list[Point] = []
    last = None
    last_time = now
    last_error = ""
    by_date: dict[str, Any] = {}
    cutoff_text = cutoff.isoformat()
    recent_rows = [
        row for row in rows if str(getattr(row, "updated_day", "") or "") >= cutoff_text
    ]
    fallback_success = None
    if not recent_rows:
        # 全部记录都早于窗口时仍需保留最新一条用于账号、等级与最近更新提示。
        recent_rows = list(rows)
    elif not any(
        not row.err_msg and row.userid and _row_time(row, now) is not None
        for row in recent_rows
    ):
        # 窗口内只有失败记录（或时间戳无效、位于未来）时，
        # 补回窗口外最近一次时间戳有效的成功记录，避免丢失账号与历史。
        older_success = []
        for row in rows:
            if (
                str(getattr(row, "updated_day", "") or "") < cutoff_text
                and not row.err_msg
                and row.userid
            ):
                stamp = _row_time(row, now)
                if stamp is not None:
                    older_success.append((stamp, row))
        if older_success:
            fallback_success = max(
                older_success, key=lambda item: (item[0], item[1].id or 0)
            )[1]
            recent_rows = [*recent_rows, fallback_success]
    for row in sorted(
        recent_rows,
        key=lambda r: (r.updated_day or "", r.updated_time or "", r.id or 0),
    ):
        timestamp = _row_time(row, now)
        if timestamp is None:
            continue
        if row.err_msg or not row.userid:
            last_error = "最近采集失败"
            continue
        if row is not fallback_success:
            last_error = ""
        if last and row.userid != last.userid:
            by_date.clear()
        last = row
        last_time = timestamp
        if timestamp.date() >= cutoff:
            by_date[timestamp.date().isoformat()] = row
    if last_error:
        append_alert(site, "collect", last_error)
    if not last:
        append_alert(site, "collect", "暂无有效快照")
        return site
    if not by_date:
        by_date[last_time.date().isoformat()] = last
    for day, row in by_date.items():
        prev = point(row, prev, day)
        history.append(prev)
    site.history = [p for p in history if p.day >= visible] or history[-1:]
    site.updated = last_time.strftime("%Y-%m-%d %H:%M:%S")
    age = now.astimezone(UTC) - last_time.astimezone(UTC)
    if cfg.retention:
        site._userid = str(last.userid)
        site._username = str(last.username or "")
        if not last_error and timedelta(0) <= age <= timedelta(
            hours=cfg.stale_hours or 24
        ):
            site._retention_level = last.user_level or ""
            if number(last.upload) == 0 and number(last.download) == 0:
                site._zero_since = str(last.join_at or "")[:10]
    if not cfg.privacy:
        site.username = "" if cfg.hide_username else last.username or ""
        site.level = last.user_level or ""
        site.joined = last.join_at or ""
    site.scarcity = scarcity(last.seeding_info)
    alerts(site, cfg, now, history, age=age)
    return site


@lru_cache(maxsize=256)
def _compact_icon(icon: str) -> str:
    """宿主缓存的 ICO/PNG 站标通常有几十 KB；工作台只展示小图标，压缩后再下发。"""
    if len(icon) <= 2048:
        return icon
    try:
        _, payload = icon.split(",", 1)
        raw = base64.b64decode(payload, validate=True)
        with Image.open(BytesIO(raw)) as source:
            image = source.convert("RGBA")
            image.thumbnail((48, 48), Image.Resampling.LANCZOS)
            output = BytesIO()
            image.save(output, format="WEBP", quality=82, method=4)
        compact = base64.b64encode(output.getvalue()).decode("ascii")
        result = f"data:image/webp;base64,{compact}"
        return result if len(result) < len(icon) else icon
    except (
        OSError,
        ValueError,
        TypeError,
        AttributeError,
        binascii.Error,
    ):
        return icon


_ICON_FETCH_TTL = 6 * 3600
_ICON_FETCH_TIMEOUT = 4
_ICON_FETCH_WORKERS = 2
_icon_fetch_lock = Lock()
_icon_fallback: dict[str, tuple[str, float]] = {}
_icon_failed: dict[str, float] = {}
_icon_queue: deque[tuple[str, bool]] = deque()
_icon_pending: set[tuple[str, bool]] = set()
_icon_workers = 0


def _valid_cached_icon(raw: Any) -> str:
    if not isinstance(raw, str) or not raw or len(raw) > 1048576:
        return ""
    icon = "".join(raw.split())
    if not icon.startswith("data:"):
        icon = f"data:image/png;base64,{icon}"
    # MoviePilot 保存的站标通常为 image/ico，也兼容旧记录中的裸 Base64。
    if not re.fullmatch(
        r"data:image/(?:png|gif|webp|jpeg|jpg|ico|x-icon|vnd\.microsoft\.icon);base64,[A-Za-z0-9+/]+={0,2}",
        icon,
        re.IGNORECASE,
    ):
        return ""
    return _compact_icon(icon.replace("data:image/ico;", "data:image/x-icon;"))


def _icon_data_url(content: bytes) -> str:
    if not content or len(content) > 1048576:
        return ""
    if content.startswith(b"\x89PNG\r\n\x1a\n"):
        mime = "image/png"
    elif content.startswith((b"GIF87a", b"GIF89a")):
        mime = "image/gif"
    elif content.startswith(b"\xff\xd8\xff"):
        mime = "image/jpeg"
    elif content[:4] == b"RIFF" and content[8:12] == b"WEBP":
        mime = "image/webp"
    elif content.startswith(b"\x00\x00\x01\x00"):
        mime = "image/x-icon"
    else:
        return ""
    try:
        with Image.open(BytesIO(content)) as image:
            image.verify()
    except (OSError, ValueError, TypeError, AttributeError):
        return ""
    encoded = base64.b64encode(content).decode("ascii")
    return _valid_cached_icon(f"data:{mime};base64,{encoded}")


def _fallback_favicon(
    oper: SiteOper, domain: str, use_system_proxy: bool = False
) -> str:
    """宿主未缓存站标时，读取站点 favicon 作为兜底，失败结果短暂缓存。"""
    now = monotonic()
    with _icon_fetch_lock:
        cached = _icon_fallback.get(domain)
        if cached and now - cached[1] < _ICON_FETCH_TTL:
            return cached[0]
        failed_at = _icon_failed.get(domain, 0.0)
        if failed_at and now - failed_at < _ICON_FETCH_TTL:
            return ""
    try:
        site = oper.get_by_domain(domain)
    except (SQLAlchemyError, RuntimeError, ValueError, TypeError, AttributeError):
        site = None
    base = homepage(getattr(site, "url", None)) if site is not None else ""
    if not base:
        base = f"https://{domain}/"
    elif base.startswith("http://"):
        base = "https://" + base[len("http://") :]
    cookie = str(getattr(site, "cookie", "") or "")
    ua = str(getattr(site, "ua", "") or "") or settings.SITE_USER_AGENT
    proxies = proxy_for(site, use_system_proxy) if site is not None else None
    content = b""
    try:
        with (
            closing(
                RequestUtils(
                    cookies=cookie,
                    ua=ua,
                    proxies=proxies,
                    timeout=_ICON_FETCH_TIMEOUT,
                    verify=True,
                )
            ) as client,
            site_slot(),
        ):
            response = client.get_res(
                url=urljoin(base, "favicon.ico"), allow_redirects=True
            )
            if response is not None and getattr(response, "status_code", None) == 200:
                content = getattr(response, "content", b"") or b""
            if not content:
                page = client.get_res(url=base, allow_redirects=True)
                if page is not None and getattr(page, "status_code", None) == 200:
                    html = RequestUtils.get_decoded_html_content(page)
                    root = etree.HTML(html) if isinstance(html, str) and html else None
                    links = (
                        root.xpath('//head/link[contains(@rel, "icon")]/@href')
                        if root is not None
                        else []
                    )
                    host = urlsplit(base).netloc.lower()
                    for href in links[:1]:
                        target = urljoin(base, str(href).strip())
                        parts = urlsplit(target)
                        if parts.scheme != "https" or parts.netloc.lower() != host:
                            continue
                        favicon = client.get_res(url=target, allow_redirects=True)
                        if (
                            favicon is not None
                            and getattr(favicon, "status_code", None) == 200
                        ):
                            content = getattr(favicon, "content", b"") or b""
                            break
    except (
        OSError,
        ValueError,
        TypeError,
        RuntimeError,
        AttributeError,
        etree.LxmlError,
    ):
        content = b""
    icon = _icon_data_url(content)
    with _icon_fetch_lock:
        if icon:
            if len(_icon_fallback) >= 256:
                _icon_fallback.pop(next(iter(_icon_fallback)))
            _icon_fallback[domain] = (icon, monotonic())
            _icon_failed.pop(domain, None)
        else:
            if len(_icon_failed) >= 256:
                _icon_failed.pop(next(iter(_icon_failed)))
            _icon_failed[domain] = monotonic()
    return icon


def _host_icon(oper: SiteOper, domain: str) -> tuple[str, bool]:
    try:
        record = oper.get_icon_by_domain(domain)
        raw = getattr(record, "base64", None)
    except (
        SQLAlchemyError,
        RuntimeError,
        ValueError,
        TypeError,
        OverflowError,
        AttributeError,
    ):
        return "", False
    missing = record is None or (isinstance(raw, str) and not raw.strip())
    if not missing:
        icon = _valid_cached_icon(raw)
        if icon:
            return icon, False
        missing = isinstance(raw, str)
    return "", missing


def _remembered_icon(domain: str) -> str:
    now = monotonic()
    with _icon_fetch_lock:
        cached = _icon_fallback.get(domain)
        if cached and now - cached[1] < _ICON_FETCH_TTL:
            return cached[0]
        failed_at = _icon_failed.get(domain, 0.0)
        if failed_at and now - failed_at < _ICON_FETCH_TTL:
            return ""
    return ""


def _icon_worker() -> None:
    global _icon_workers
    while True:
        with _icon_fetch_lock:
            if not _icon_queue:
                _icon_workers -= 1
                return
            domain, use_system_proxy = _icon_queue.popleft()
        try:
            _fallback_favicon(SiteOper(), domain, use_system_proxy)
        except (
            SQLAlchemyError,
            RuntimeError,
            ValueError,
            TypeError,
            OSError,
            AttributeError,
        ):
            pass
        finally:
            with _icon_fetch_lock:
                _icon_pending.discard((domain, use_system_proxy))


def _queue_icon_fetch(domain: str, use_system_proxy: bool) -> None:
    global _icon_workers
    key = (domain, bool(use_system_proxy))
    with _icon_fetch_lock:
        if key in _icon_pending:
            return
        _icon_pending.add(key)
        _icon_queue.append(key)
        if _icon_workers >= _ICON_FETCH_WORKERS:
            return
        _icon_workers += 1
    try:
        Thread(target=_icon_worker, name="siteinsights-icon", daemon=True).start()
    except RuntimeError:
        with _icon_fetch_lock:
            _icon_workers -= 1
            _icon_pending.discard(key)
            try:
                _icon_queue.remove(key)
            except ValueError:
                pass


def stored_icon(oper: SiteOper, domain: str, use_system_proxy: bool = False) -> str:
    """快照路径只读取已有站标；缺失时登记后台补取，不在请求线程访问站点。"""
    icon, missing = _host_icon(oper, domain)
    if icon:
        return icon
    if not missing:
        return ""
    remembered = _remembered_icon(domain)
    if remembered:
        return remembered
    _queue_icon_fetch(domain, use_system_proxy)
    return ""


def cached_icon(oper: SiteOper, domain: str, use_system_proxy: bool = False) -> str:
    icon, missing = _host_icon(oper, domain)
    if icon:
        return icon
    if missing:
        return _fallback_favicon(oper, domain, use_system_proxy)
    return ""


def homepage(raw: Any) -> str:
    """只向工作台提供站点首页，不透传路径、查询参数或登录信息。"""
    if not isinstance(raw, str) or "\\" in raw:
        return ""
    try:
        url = urlsplit(raw.strip())
        host = url.hostname
        port = url.port
    except ValueError:
        return ""
    if (
        url.scheme not in ("http", "https")
        or not host
        or url.username is not None
        or any(c.isspace() for c in host)
    ):
        return ""
    if ":" in host:
        host = f"[{host}]"
    return f"{url.scheme}://{host}{f':{port}' if port is not None else ''}/"


def entries(oper: SiteOper, cfg: Preferences) -> Iterator[tuple[Entry, str]]:
    for i, s in enumerate(sorted(oper.list_active(), key=lambda s: s.id), 1):
        if s.domain and s.id is not None:
            yield (
                Entry(
                    id=str(s.id),
                    name=f"站点 {i}" if cfg.privacy else s.name or s.domain,
                    url="" if cfg.privacy else homepage(getattr(s, "url", None)),
                ),
                s.domain,
            )


def access_records(
    oper: SiteOper, now: datetime | None = None
) -> dict[str, tuple[bool, str]]:
    zone = (now or plugin_now()).tzinfo
    # API 工作线程复用宿主事件循环。后台调度线程没有 AnyIO 令牌。
    try:
        try:
            records = from_thread.run(oper.async_list_statistics)
        except NoEventLoopError:
            records = run(oper.async_list_statistics)
    except (RuntimeError, SQLAlchemyError, AttributeError, TypeError):
        return {}
    result = {}
    for record in records:
        if (
            not record.domain
            or record.lst_state not in (0, 1)
            or not record.lst_mod_date
        ):
            continue
        try:
            checked = datetime.fromisoformat(record.lst_mod_date).astimezone(zone)
        except (ValueError, TypeError, OverflowError, OSError):
            continue
        result[record.domain] = (
            record.lst_state == 0,
            checked.strftime("%Y-%m-%d %H:%M:%S"),
        )
    return result


def _row_day(row: Any) -> str:
    return str(getattr(row, "updated_day", "") or "")


def _valid_success(row: Any, now: datetime) -> bool:
    return (
        not getattr(row, "err_msg", None)
        and bool(getattr(row, "userid", None))
        and _row_time(row, now) is not None
    )


def _history_enough(rows: list[Any], cutoff_text: str, now: datetime) -> bool:
    """按新到旧读取时判断已覆盖窗口与最近成功基线。"""
    recent = [row for row in rows if _row_day(row) >= cutoff_text]
    if recent:
        if any(_valid_success(row, now) for row in recent):
            # 窗口内已有成功记录，读到窗口边界即可停止。
            return _row_day(rows[-1]) < cutoff_text
        # 窗口内只有失败记录时，继续找到窗口外最近一次有效成功记录。
        return any(
            _row_day(row) < cutoff_text and _valid_success(row, now) for row in rows
        )
    # 全部记录都早于窗口：最新一条有效成功记录即可作为基线。
    return any(_valid_success(row, now) for row in rows)


async def _async_userdata_window(
    oper: SiteOper,
    domain: str,
    cutoff_text: str,
    now: datetime,
) -> tuple[list[Any], bool]:
    rows: list[Any] = []
    for page in range(1, USERDATA_MAX_PAGES + 1):
        batch = await oper.async_get_userdata_by_domain(
            domain, page=page, count=USERDATA_PAGE_SIZE
        )
        if not batch:
            return rows, False
        rows.extend(batch)
        if len(batch) < USERDATA_PAGE_SIZE or _history_enough(rows, cutoff_text, now):
            return rows, False
    return rows, True


def userdata_window(
    oper: SiteOper, domain: str, cfg: Preferences, now: datetime, days: int
) -> tuple[list[Any], bool]:
    """优先按宿主分页接口读取所需窗口；返回 (rows, 是否达到分页上限被截断)。"""
    cutoff_text = (now.date() - timedelta(days=max(days, cfg.idle_days))).isoformat()
    fetch = getattr(oper, "async_get_userdata_by_domain", None)
    if iscoroutinefunction(fetch):
        try:
            params = signature(fetch).parameters
        except (TypeError, ValueError):
            params = {}
        if "page" in params and "count" in params:
            task = partial(_async_userdata_window, oper, domain, cutoff_text, now)
            sync_fetch = getattr(oper, "get_userdata_by_domain", None)
            if callable(sync_fetch):
                try:
                    return from_thread.run(task)
                except NoEventLoopError:
                    # 普通刷新线程没有宿主事件循环；逐站新建事件循环会反复重建连接，
                    # 反而比同步查询慢很多，因此回退同步读取，分页仅用于请求线程。
                    return sync_fetch(domain), False
            return run(task)
    return oper.get_userdata_by_domain(domain), False


def userdata_rows(
    oper: SiteOper, domain: str, cfg: Preferences, now: datetime, days: int
) -> list[Any]:
    return userdata_window(oper, domain, cfg, now, days)[0]


def _mark_truncated(site: Site) -> None:
    if USERDATA_TRUNCATED_ALERT in site.alerts:
        return
    append_alert(site, "collect", USERDATA_TRUNCATED_ALERT)
    logger.warning(
        f"站点数仓：{site.name} 历史记录超过读取上限"
        f"（{USERDATA_PAGE_SIZE * USERDATA_MAX_PAGES} 条），仅使用最近部分记录"
    )


def collect_site(
    cfg: Preferences,
    site_id: int,
    days: int = 1,
    now: datetime | None = None,
    *,
    active: list[Any] | None = None,
) -> Site | None:
    """只构建单个站点的快照，供个人中心按需核验使用，避免读取全部站点数据。"""
    now = now or plugin_now()
    oper = SiteOper()
    active_sites = (
        active if active is not None else sorted(oper.list_active(), key=lambda s: s.id)
    )
    target = next((s for s in active_sites if s.id == site_id), None)
    if target is None or not target.domain or target.id is None:
        return None
    index = next((i for i, s in enumerate(active_sites, 1) if s.id == site_id), 1)
    entry = Entry(
        id=str(target.id),
        name=f"站点 {index}" if cfg.privacy else target.name or target.domain,
        url="" if cfg.privacy else homepage(getattr(target, "url", None)),
    )
    site = Site(**entry.model_dump())
    truncated = False
    try:
        rows, truncated = userdata_window(oper, target.domain, cfg, now, days)
        project(site, rows, cfg, now, days)
    except (
        SQLAlchemyError,
        RuntimeError,
        ValueError,
        TypeError,
        OverflowError,
        AttributeError,
    ):
        return Site(**entry.model_dump(), alerts=["读取站点快照失败"])
    if truncated:
        _mark_truncated(site)
    site._domain = str(target.domain or "").lower()
    if cfg.retention:
        site._policy_key = fingerprint(site.id, target.domain.lower())
    if site._userid:
        site._account = fingerprint(site.id, target.domain.lower(), site._userid)
    if not cfg.privacy:
        site.icon = stored_icon(oper, target.domain, cfg.use_system_proxy)
    return site


def collect(cfg: Preferences, days: int = 365, now: datetime | None = None) -> Snapshot:
    now = now or plugin_now()
    sites = []
    oper = SiteOper()
    access = access_records(oper, now)
    # 按站释放历史中的做种明细，避免把全站所有历史明细同时留在内存中。
    for entry, domain in entries(oper, cfg):
        if entry.id in cfg.excluded:
            continue
        site = Site(**entry.model_dump())
        truncated = False
        try:
            rows, truncated = userdata_window(oper, domain, cfg, now, days)
            project(site, rows, cfg, now, days)
        except (
            SQLAlchemyError,
            RuntimeError,
            ValueError,
            TypeError,
            OverflowError,
            AttributeError,
        ):
            site = Site(**entry.model_dump(), alerts=["读取站点快照失败"])
            truncated = False
        if truncated:
            _mark_truncated(site)
        site._domain = str(domain or "").lower()
        if cfg.retention:
            site._policy_key = fingerprint(site.id, domain.lower())
        if site._userid:
            site._account = fingerprint(site.id, domain.lower(), site._userid)
        if cfg.retention and cfg.retention_community:
            reference = suggestion(domain)
            if reference:
                site._community_levels = reference.levels
        if domain in access:
            site.reachable, site.checked_at = access[domain]
        if not cfg.privacy:
            site.icon = stored_icon(oper, domain, cfg.use_system_proxy)
        sites.append(site)
    midnight = (now + timedelta(days=1)).replace(
        hour=0, minute=0, second=0, microsecond=0
    )
    return Snapshot(
        today=now.date().isoformat(), next_day_at=midnight.isoformat(), sites=sites
    )
