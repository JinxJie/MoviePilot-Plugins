"""按站点缓存官方规则，按账号和当天的有效快照判断保号条件。"""

import re
from datetime import date, datetime, timedelta
from typing import Self

from pydantic import BaseModel, ValidationError, field_validator

from .api_sites import is_api_only_domain
from .clock import plugin_now
from .official import Official, safe_failure_reason
from .retention import Rule, Status, evaluate, normalized
from .retention_profile import ProfileResult
from .statistics import Preferences, Site

# 个人中心读取本身会把站点的「最近动向」刷新为当前时间，以下窗口用于识别这类自访问。
SELF_WINDOW = timedelta(seconds=120)
SNAPSHOT_WINDOW = timedelta(minutes=10)
# 站规与限速条款统一在每周一自动刷新一次；缓存命中的核验结果在 7 天内视为有效。
RULE_REFRESH_WEEKDAY = 0
RULE_FRESH_DAYS = 7


class RuleCache(BaseModel):
    attempted: date | None = None
    verified: date | None = None
    rules: Official | None = None
    failed: bool = False
    failure_reason: str = ""
    changed: bool = False
    adapter: str = ""

    @field_validator("failure_reason", mode="before")
    @classmethod
    def _validate_reason(cls, value: object) -> str:
        return safe_failure_reason(value)

    @classmethod
    def load(cls, value: object) -> Self:
        try:
            return cls.model_validate(value)
        except ValidationError:
            return cls()

    def update(
        self,
        result: Official | None,
        today: date,
        reason: str = "",
        adapter: str | None = None,
    ) -> None:
        self.attempted = today
        self.failed = result is None
        self.failure_reason = safe_failure_reason(reason) if self.failed else ""
        if adapter is not None:
            self.adapter = adapter
        if result is not None:
            # 只在本次结果与已存规则不同时保留变更提示，后续核验一致即清除。
            self.changed = self.rules is not None and self.rules != result
            self.rules = result
            self.verified = today


def _local_naive(value: object) -> datetime | None:
    if not isinstance(value, str) or not value.strip():
        return None
    try:
        parsed = datetime.fromisoformat(value.strip().replace("Z", "+00:00"))
    except ValueError:
        return None
    if parsed.tzinfo is not None:
        parsed = parsed.astimezone(plugin_now().tzinfo).replace(tzinfo=None)
    return parsed


def _observed(result: ProfileResult) -> datetime | None:
    if result.day is None:
        return None
    parsed = _local_naive(result.at)
    if parsed is not None and parsed.date() == result.day:
        return parsed
    return datetime.combine(result.day, datetime.min.time())


def _self_induced(
    observed: datetime,
    checked: datetime,
    previous_checked: datetime | None,
    snapshot_updated: datetime | None,
) -> bool:
    if abs(observed - checked) <= SELF_WINDOW:
        return True
    if previous_checked is not None and abs(observed - previous_checked) <= SELF_WINDOW:
        return True
    return (
        snapshot_updated is not None
        and abs(observed - snapshot_updated) <= SNAPSHOT_WINDOW
    )


def save_profile(
    record: dict[str, str],
    result: ProfileResult,
    checked: str,
    *,
    site_updated: str = "",
) -> bool:
    """保存最近动向日期；识别并忽略插件或宿主访问造成的最近动向刷新。

    返回是否更新了最近动向基线。没有有效日期时不写入任何字段。
    """
    record.pop("signin", None)
    record.pop("manual", None)
    record.pop("parked", None)
    record.pop("parked_at", None)
    observed = _observed(result)
    if observed is None:
        return False
    previous = _local_naive(record.get("profile"))
    previous_day = previous.date() if previous is not None else None
    if previous_day is not None and observed.date() <= previous_day:
        record["profile_checked_at"] = checked
        if not record.get("profile_at"):
            record["profile_at"] = result.at or previous_day.isoformat()
        return False
    checked_at = _local_naive(checked) or plugin_now().replace(tzinfo=None)
    if previous_day is not None and _self_induced(
        observed,
        checked_at,
        _local_naive(record.get("profile_checked_at")),
        _local_naive(site_updated),
    ):
        # 站点会在任意带 Cookie 的访问后刷新最近动向；保留此前观测到的真实基线。
        record["profile_checked_at"] = checked
        return False
    record["profile"] = observed.date().isoformat()
    record["profile_at"] = result.at or observed.date().isoformat()
    record["profile_checked_at"] = checked
    return True


_STANDARD_LEVELS = (
    "peasant",
    "user",
    "power user",
    "elite user",
    "crazy user",
    "insane user",
    "veteran user",
    "extreme user",
    "ultimate user",
    "nexus master",
)


def _level_parts(text: str) -> set[str]:
    parts: set[str] = set()
    if not text:
        return parts
    parts.add(text)
    parts.add(re.sub(r"[\s()（）_\-]", "", text))
    latin = " ".join(re.findall(r"[a-z][a-z0-9 ]*", text)).strip()
    if latin:
        parts.add(re.sub(r"\s+", " ", latin))
        parts.add(re.sub(r"[^a-z0-9]", "", latin))
    cjk = "".join(re.findall(r"[\u4e00-\u9fff]+", text))
    if cjk:
        parts.add(cjk)
    return {part for part in parts if part}


def _level_matches(value: str, candidate: str) -> bool:
    left = normalized(value)
    right = normalized(candidate)
    if not left or not right:
        return False
    if left == right:
        return True
    return bool(_level_parts(left) & _level_parts(right))


def _level_rank(value: str, order: list[list[str]] | None) -> int | None:
    target = normalized(value)
    if not target or not order:
        return None
    for index, names in enumerate(order):
        if any(_level_matches(target, name) for name in names if name):
            return index
    return None


def _exempt_conflict(official: Official, level_order: list[list[str]] | None) -> bool:
    if not official.conflict:
        return False
    fields = official.conflict_fields or []
    if fields and not any(field in ("exempt_min_level", "levels") for field in fields):
        return False
    candidates = official.exempt_levels or (
        [official.exempt_min_level] if official.exempt_min_level else []
    )
    if len(candidates) < 2:
        return True
    ranks: set[int | None] = set()
    listed = [normalized(value) for value in official.levels]
    for candidate in candidates:
        rank = _level_rank(candidate, level_order)
        if rank is None and len(listed) == len(set(listed)):
            for index, value in enumerate(listed):
                if _level_matches(candidate, value):
                    rank = index
                    break
        if rank is None:
            target = normalized(candidate)
            if target in _STANDARD_LEVELS:
                rank = _STANDARD_LEVELS.index(target)
        ranks.add(rank)
    return not (len(ranks) == 1 and None not in ranks)


def _qualifies(
    level: str,
    minimum: str,
    levels: list[str],
    level_order: list[list[str]] | None = None,
) -> bool:
    target = normalized(minimum)
    if not level or not target:
        return False
    if level == target:
        return True
    order = [normalized(v) for v in levels]
    if len(order) == len(set(order)) and order:
        left = next(
            (
                index
                for index, value in enumerate(order)
                if _level_matches(level, value)
            ),
            None,
        )
        right = next(
            (
                index
                for index, value in enumerate(order)
                if _level_matches(target, value)
            ),
            None,
        )
        if left is not None and right is not None:
            return left >= right
    left = _level_rank(level, level_order)
    right = _level_rank(target, level_order)
    if left is not None and right is not None:
        return left >= right
    if level in _STANDARD_LEVELS and target in _STANDARD_LEVELS:
        return _STANDARD_LEVELS.index(level) >= _STANDARD_LEVELS.index(target)
    return False


def _zero_warning(site: Site, days: int | None, today: date) -> tuple[str, str]:
    if not days or not site._zero_since:
        return "", ""
    try:
        joined = date.fromisoformat(site._zero_since)
    except ValueError:
        return "", ""
    if not 0 <= (today - joined).days <= days:
        return "", ""
    due = joined + timedelta(days=days)
    return (
        f"新用户上传、下载均为零，请在 {due} 前核实站点计入分享率的流量。",
        due.isoformat(),
    )


def assess(
    site: Site,
    today: date,
    cfg: Preferences,
    record: dict[str, str],
    cache: RuleCache,
    *,
    level_order: list[list[str]] | None = None,
) -> Status:
    threshold = cfg.retention_notify_days
    rule = cfg.retention_rules.get(site.id) or Rule()
    if not rule.enabled:
        return evaluate(rule, today, threshold, "", "", {})
    level = normalized(site._retention_level)
    official = cache.rules
    notes: list[str] = []
    if cache.failed:
        reason = "" if cfg.privacy else safe_failure_reason(cache.failure_reason)
        if official:
            notes.append(f"{reason or '站规读取失败'}，已保留上次核验结果。")
        else:
            notes.append(f"{reason or '未读到有效站规'}，请核对站点规则。")
    if cache.changed:
        notes.append("站规有变更，请核对原文。")
    custom = bool(rule.exempt)
    exempt = rule.exempt
    if official:
        stale = (
            cache.failed
            or not cache.verified
            or not 0 <= (today - cache.verified).days <= RULE_FRESH_DAYS
        )
        if stale:
            notes.append("站规未及时核验，暂不自动判定已保号。")
        conflict = _exempt_conflict(official, level_order)
        if conflict:
            notes.append("站规存在冲突，暂不自动判定已保号，请核对原文。")
        elif official.conflict and any(
            field not in ("exempt_min_level", "levels")
            for field in (official.conflict_fields or ["unknown"])
        ):
            notes.append("站规其他条款存在冲突，请核对原文。")
        if not (stale or conflict or custom):
            if _qualifies(
                level, official.exempt_min_level, official.levels, level_order
            ):
                exempt = [level]
            elif level and not official.levels and official.exempt_min_level:
                resolved = (
                    _level_rank(level, level_order) is not None
                    or level in _STANDARD_LEVELS
                )
                if not resolved:
                    notes.append("缺少等级顺序，只匹配明确的保留等级。")
    elif (
        cfg.retention_community and not rule.no_community and not exempt and not custom
    ):
        exempt = site._community_levels
    if rule.exempt:
        source = "自定义豁免"
    elif official:
        source = "站点官方规则"
    elif cfg.retention_community and not rule.no_community and site._community_levels:
        source = "社区等级建议"
    else:
        source = "全局设置"
    if not exempt and not official and not custom and not site._community_levels:
        notes.append("未读取到站点保留账号等级，请核对站规或填写保留等级。")
    effective = rule.model_copy(update={"exempt": exempt})
    status = evaluate(effective, today, threshold, site._account, level, record)
    if (
        status.state == "pending"
        and site._account
        and not record.get("profile")
        and is_api_only_domain(site._domain)
    ):
        status.reason = (
            "站点仅支持 API Key，开放接口未提供最近活跃时间，无法自动判断最近动向。"
        )
    if status.state == "exempt":
        if rule.exempt:
            status.reason = "当前等级在自定义保留等级列表中，账号已保号。"
        elif official and exempt:
            status.reason = "当前等级达到站点官方保留账号等级，账号已保号。"
        elif exempt:
            status.reason = "当前等级符合社区保留等级建议，请以站点现行规则为准。"
    elif not level and (rule.exempt or official):
        notes.append("等级未知或快照已过期，暂不判定已保号。")
    status.policy_source = source
    status.policy_note = "".join(notes)
    status.verified_at = cache.verified.isoformat() if cache.verified else ""
    status.profile_checked_at = record.get("profile_checked_at", "")
    if not cfg.privacy:
        status.official = official
    if official:
        status.zero_warning, status.zero_due = _zero_warning(
            site, official.zero_days, today
        )
    return status
