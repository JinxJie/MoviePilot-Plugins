"""账号保号的日期口径与社区等级参考。访问统计不参与计算。"""

import json
from datetime import date, timedelta
from functools import lru_cache
from hashlib import sha256
from pathlib import Path
from typing import Annotated, Literal

from pydantic import BaseModel, Field

from .official import Official

Period = Annotated[int, Field(ge=1, le=3650)]


class Rule(BaseModel):
    enabled: bool = True
    days: Period | None = None
    exempt: list[str] = []
    periods: dict[str, Period] = {}
    no_community: bool = False


class Suggestion(BaseModel):
    definition: str
    levels: list[str]


@lru_cache(maxsize=1)
def references() -> dict[str, Suggestion]:
    try:
        raw = json.loads(
            Path(__file__)
            .with_name("retention_levels.json")
            .read_text(encoding="utf-8")
        )
        return {k: Suggestion.model_validate(v) for k, v in raw.items()}
    except (OSError, ValueError, AttributeError):
        # 缺少可选的社区参考库时仍然允许手工配置。
        return {}


def suggestion(domain: str) -> Suggestion | None:
    return references().get(domain.lower().rstrip(".").removeprefix("www."))


class Confirmation(BaseModel):
    site_id: str = Field(pattern=r"^[1-9]\d{0,18}$")
    day: date
    revision: str = Field(min_length=1, max_length=64)


class Saved(BaseModel):
    saved: bool = False
    message: str


class ProfileRefreshRequest(BaseModel):
    site_id: str = Field(pattern=r"^[1-9]\d{0,18}$")


class RuleRefreshRequest(ProfileRefreshRequest):
    automatic: bool = False


class ProfileRefresh(BaseModel):
    saved: bool = False
    last_login: str = ""
    last_at: str = ""
    parked: bool | None = None
    checked_at: str = ""
    message: str = ""


class ProfileInfo(BaseModel):
    site_id: str
    today: str
    ok: bool = False
    updated: bool = False
    last_login: str = ""
    last_at: str = ""
    parked: bool | None = None
    checked_at: str = ""
    message: str = ""


class Status(BaseModel):
    state: Literal[
        "unconfigured",
        "disabled",
        "pending",
        "exempt",
        "ok",
        "soon",
        "today",
        "overdue",
    ] = "unconfigured"
    days: int | None = None
    remaining: int | None = None
    last: str = ""
    last_at: str = ""
    due: str = ""
    source: str = ""
    reason: str = ""
    revision: str = ""
    label: str = "待配置"
    policy_source: str = ""
    parked: bool | None = None
    verified_at: str = ""
    profile_checked_at: str = ""
    policy_note: str = ""
    zero_warning: str = ""
    zero_due: str = ""
    official: Official | None = None

    def stage(self, thresholds: list[int]) -> str:
        if self.state in ("pending", "today", "overdue"):
            return self.state
        if self.state == "soon" and self.remaining is not None:
            return str(min(t for t in thresholds if t >= self.remaining))
        return ""


def fingerprint(*values: str) -> str:
    return sha256(json.dumps(values).encode()).hexdigest()


def normalized(text: str) -> str:
    return " ".join(text.casefold().split())


def evaluate(
    rule: Rule | None,
    today: date,
    thresholds: list[int],
    account: str,
    level: str,
    record: dict[str, str],
) -> Status:
    if not rule:
        return Status(reason="请在设置中填写该站的登录周期。")
    if not rule.enabled:
        return Status(state="disabled", label="已暂停", reason="该站保号监控已关闭。")
    name = normalized(level)
    periods = {normalized(k): v for k, v in rule.periods.items() if k.strip()}
    days = periods.get(name, rule.days)
    if not name and periods and days:
        days = min(days, *periods.values())
    status = Status(days=days)
    if account and name and name in {normalized(v) for v in rule.exempt}:
        return Status(
            state="exempt",
            label="免定期登录",
            reason="当前等级符合已确认的免登录规则。",
        )
    if not days:
        status.reason = "请先为当前等级设置登录周期。"
        return status
    if not account:
        return Status(
            state="pending",
            label="待确认",
            days=days,
            reason="缺少有效账号快照，请先更新站点数据。",
        )
    status.revision = fingerprint(
        account,
        record.get("profile", ""),
        record.get("manual", ""),
        rule.model_dump_json(),
        str(days),
    )
    if not name and (rule.exempt or periods):
        status.reason = "等级未知或快照已过期，暂不免登录，按最短适用周期提醒。"
    # 站点个人中心是首选依据；手动确认只作兜底。旧版签到日期永远不参与计算。
    last = None
    for field, source in (("profile", "站点个人中心"), ("manual", "手动确认")):
        try:
            candidate = date.fromisoformat(record.get(field, ""))
        except (ValueError, TypeError):
            continue
        if candidate <= today:
            last, status.source = candidate, source
            break
    if last is None:
        status.state, status.label = "pending", "待确认"
        status.reason += "请确认最近一次有效登录日期。"
        return status
    due = last + timedelta(days=days)
    left = (due - today).days
    status.last, status.due, status.remaining = last.isoformat(), due.isoformat(), left
    status.last_at = (
        record.get("profile_at", "") or last.isoformat()
        if status.source == "站点个人中心"
        else last.isoformat()
    )
    if left < 0:
        status.state, status.label = "overdue", f"已超期 {-left} 天"
    elif not left:
        status.state, status.label = "today", "今日到期"
    else:
        status.state = "soon" if left <= max(thresholds) else "ok"
        status.label = f"剩余 {left} 天"
    return status
