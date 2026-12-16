"""按站点缓存官方规则，按账号和当天的有效快照判断保号条件。"""

from datetime import date, datetime, timedelta
from typing import Self

from pydantic import BaseModel, ValidationError, field_validator

from .clock import plugin_now
from .official import Official, safe_failure_reason
from .retention import Rule, Status, evaluate, normalized
from .retention_profile import ProfileResult
from .statistics import Preferences, Site

# 个人中心读取本身会把站点的「最近动向」刷新为当前时间，以下窗口用于识别这类自访问。
SELF_WINDOW = timedelta(seconds=120)
SNAPSHOT_WINDOW = timedelta(minutes=10)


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
            if self.rules is not None and self.rules != result:
                self.changed = True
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


def _qualifies(level: str, minimum: str, levels: list[str]) -> bool:
    target = normalized(minimum)
    if not level or not target:
        return False
    if level == target:
        return True
    order = [normalized(v) for v in levels]
    return (
        len(order) == len(set(order))
        and level in order
        and target in order
        and order.index(level) > order.index(target)
    )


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
    site: Site, today: date, cfg: Preferences, record: dict[str, str], cache: RuleCache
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
            or not 0 <= (today - cache.verified).days <= 1
        )
        if stale:
            notes.append("站规未及时核验，暂不自动判定已保号。")
        if official.conflict:
            notes.append("站规存在冲突，暂不自动判定已保号，请核对原文。")
        if not (stale or official.conflict or custom):
            if _qualifies(level, official.exempt_min_level, official.levels):
                exempt = [level]
            elif level and not official.levels and official.exempt_min_level:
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
