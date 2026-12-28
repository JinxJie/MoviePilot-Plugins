"""账号保号的日期口径与社区等级参考。访问统计不参与计算。"""

import json
from datetime import date
from functools import lru_cache
from hashlib import sha256
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, Field

from .official import Evidence, Official


class Rule(BaseModel):
    enabled: bool = True
    exempt: list[str] = []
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


class Saved(BaseModel):
    saved: bool = False
    message: str


class LimitRuleFields(BaseModel):
    box: str = ""
    user: str = ""
    vip: str = ""
    limit72h: str = ""
    upload: str = ""
    home: str = ""
    box_upload: str = ""
    note: str = ""


class LimitRuleEntry(BaseModel):
    site_id: str = ""
    site_name: str = ""
    domain: str = ""
    verified_at: str = ""
    checked_at: str = ""
    sources: list[Evidence] = []
    safety_sources: list[Evidence] = []
    parsed: LimitRuleFields = LimitRuleFields()


class LimitRules(BaseModel):
    entries: list[LimitRuleEntry] = []


class ProfileRefreshRequest(BaseModel):
    site_id: str = Field(pattern=r"^[1-9]\d{0,18}$")


class RuleRefreshRequest(ProfileRefreshRequest):
    automatic: bool = False


class LimitRuleRefreshRequest(BaseModel):
    site_id: str = Field(default="", pattern=r"^(?:[1-9]\d{0,18})?$")
    site: str = Field(default="", max_length=100)


class RefreshRequest(BaseModel):
    site_id: str | None = Field(default=None, pattern=r"^[1-9]\d{0,18}$")
    force: bool = True


class RefreshStatus(BaseModel):
    started: bool = False
    running: bool = False
    total: int = 0
    done: int = 0
    failed: int = 0
    site_id: str = ""
    current: str = ""
    started_at: str = ""
    finished_at: str = ""
    message: str = ""
    revision: str = ""


class ProfileRefresh(BaseModel):
    saved: bool = False
    last_login: str = ""
    last_at: str = ""
    checked_at: str = ""
    message: str = ""


class ProfileInfo(BaseModel):
    site_id: str
    today: str
    ok: bool = False
    updated: bool = False
    last_login: str = ""
    last_at: str = ""
    checked_at: str = ""
    message: str = ""


class Status(BaseModel):
    state: Literal[
        "unconfigured",
        "disabled",
        "pending",
        "exempt",
        "ok",
        "overdue",
    ] = "unconfigured"
    elapsed: int | None = None
    threshold: int = 20
    last: str = ""
    last_at: str = ""
    source: str = ""
    reason: str = ""
    label: str = "待配置"
    policy_source: str = ""
    verified_at: str = ""
    profile_checked_at: str = ""
    policy_note: str = ""
    zero_warning: str = ""
    zero_due: str = ""
    official: Official | None = None


def fingerprint(*values: str) -> str:
    return sha256(json.dumps(values).encode()).hexdigest()


def normalized(text: str) -> str:
    return " ".join(text.casefold().split())


def evaluate(
    rule: Rule | None,
    today: date,
    threshold: int,
    account: str,
    level: str,
    record: dict[str, str],
) -> Status:
    """达到保留账号等级即已保号；否则只按个人中心最近动向日期计算已过天数。"""
    if not rule:
        return Status(
            threshold=threshold,
            reason="请在设置中填写该站保留账号等级。",
        )
    if not rule.enabled:
        return Status(
            state="disabled",
            label="已暂停",
            threshold=threshold,
            reason="该站保号监控已关闭。",
        )
    name = normalized(level)
    if account and name and name in {normalized(v) for v in rule.exempt}:
        return Status(
            state="exempt",
            label="已保号",
            threshold=threshold,
            reason="当前等级达到站点保留账号等级，账号已保号。",
        )
    if not account:
        return Status(
            state="pending",
            label="待确认",
            threshold=threshold,
            reason="缺少有效账号快照，请先刷新站点数据。",
        )
    last = None
    try:
        candidate = date.fromisoformat(record.get("profile", ""))
    except (ValueError, TypeError):
        candidate = None
    if candidate is not None and candidate <= today:
        last = candidate
    if last is None:
        return Status(
            state="pending",
            label="待确认",
            threshold=threshold,
            reason="尚未读取到站点最近动向时间，请刷新站点数据。",
        )
    elapsed = (today - last).days
    status = Status(
        state="overdue" if elapsed >= threshold else "ok",
        elapsed=elapsed,
        threshold=threshold,
        last=last.isoformat(),
        last_at=record.get("profile_at", "") or last.isoformat(),
        source="站点个人中心",
        label=f"未保号 · 距上次动向已过 {elapsed} 天",
        reason=(
            f"距上次动向已过 {elapsed} 天，已达到 {threshold} 天提醒阈值。"
            if elapsed >= threshold
            else "当前等级未达到站点保留账号等级。"
        ),
    )
    return status
