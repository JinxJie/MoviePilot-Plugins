"""按站点缓存官方规则，按账号和当天的有效快照判断保号条件。"""

from datetime import date, timedelta
from typing import Self

from pydantic import BaseModel, ValidationError, field_validator

from .official import Official, safe_failure_reason
from .retention import Rule, Status, evaluate, normalized
from .retention_profile import ProfileResult
from .statistics import Preferences, Site


class RuleCache(BaseModel):
    attempted: date | None = None
    verified: date | None = None
    rules: Official | None = None
    failed: bool = False
    failure_reason: str = ""
    changed: bool = False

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

    def update(self, result: Official | None, today: date, reason: str = "") -> None:
        self.attempted = today
        self.failed = result is None
        self.failure_reason = safe_failure_reason(reason) if self.failed else ""
        if result is not None:
            if self.rules is not None and self.rules != result:
                self.changed = True
            self.rules = result
            self.verified = today


def save_profile(record: dict[str, str], result: ProfileResult, checked: str) -> None:
    record.pop("signin", None)
    if result.day is not None:
        record["profile"] = result.day.isoformat()
        record["profile_at"] = result.at or result.day.isoformat()
        record["profile_checked_at"] = checked
    # 封存与登录是两个独立事实，不能从登录日期推断封存状态。
    record.pop("parked", None)
    record.pop("parked_at", None)
    if result.parked is not None:
        record["parked"] = "yes" if result.parked else "no"
        record["parked_at"] = checked[:10]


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
    rule = cfg.retention_rules.get(site.id) or Rule()
    if not rule.enabled:
        return evaluate(rule, today, cfg.retention_days, "", "", {})
    level = normalized(site._retention_level)
    parked = None
    if record.get("parked_at") == today.isoformat():
        parked = {"yes": True, "no": False}.get(record.get("parked", ""))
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
    days = cfg.retention_period
    source = "全局周期"
    exempt = rule.exempt
    custom = rule.days is not None or level in {normalized(k) for k in rule.periods}
    if official:
        stale = (
            cache.failed
            or not cache.verified
            or not 0 <= (today - cache.verified).days <= 1
        )
        if stale:
            notes.append("站规未及时核验，暂不自动豁免，按较短周期提醒。")
        if official.conflict:
            notes.append("站规存在冲突，暂不自动豁免，请核对原文。")
        if parked is None and (
            official.parked_days or official.parked_exempt_min_level
        ):
            notes.append("封存状态未知，暂不享受封存保护。")
        period = official.normal_days
        if parked and official.parked_days and not stale:
            period = official.parked_days
        elif parked is None and period and official.parked_days:
            period = min(period, official.parked_days)
        if period:
            days = min(days, period) if stale else period
            source = "保守周期" if stale else "站点官方规则"
        if not (stale or official.conflict or custom or exempt):
            if _qualifies(level, official.exempt_min_level, official.levels) or (
                parked
                and _qualifies(level, official.parked_exempt_min_level, official.levels)
            ):
                exempt = [level]
            elif (
                level
                and not official.levels
                and (
                    official.exempt_min_level
                    or (parked and official.parked_exempt_min_level)
                )
            ):
                notes.append("缺少等级顺序，只匹配明确的豁免等级。")
    elif (
        cfg.retention_community and not rule.no_community and not exempt and not custom
    ):
        exempt = site._community_levels
    if custom:
        source = "自定义周期"
    effective = rule.model_copy(update={"days": rule.days or days, "exempt": exempt})
    status = evaluate(
        effective, today, cfg.retention_days, site._account, level, record
    )
    if status.state == "exempt":
        if rule.exempt:
            source = "自定义豁免"
        elif official:
            source = "站点官方规则"
            status.reason = "符合站点官方免登录条件。"
        else:
            source = "社区等级建议"
            status.reason = "当前等级符合社区免登录建议，请以站点现行规则为准。"
    elif not level and rule.periods and status.days != effective.days:
        source = "保守周期"
    status.policy_source = source
    status.policy_note = "".join(notes)
    status.verified_at = cache.verified.isoformat() if cache.verified else ""
    status.profile_checked_at = record.get("profile_checked_at", "")
    if not cfg.privacy:
        status.official = official
        status.parked = parked
    if official:
        status.zero_warning, status.zero_due = _zero_warning(
            site, official.zero_days, today
        )
    return status
