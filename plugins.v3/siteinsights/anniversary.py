"""站点站庆倒计时计算与提醒文案。"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from datetime import date
from typing import Any

from .reports import NOTICE_WIDTH, TRAFFIC_SEPARATOR, clip, notice_len
from .statistics import ANNIVERSARY_ITEM_IDS


@dataclass(frozen=True)
class Anniversary:
    site_id: str
    name: str
    open_time: str
    date: str
    days: int
    years: int


def _open_date(value: Any) -> date | None:
    text = str(value or "").strip()[:10]
    if not text:
        return None
    try:
        return date.fromisoformat(text)
    except ValueError:
        return None


def _anniversary_date(opened: date, year: int) -> date:
    day = opened.day
    if (
        opened.month == 2
        and day == 29
        and not (year % 4 == 0 and (year % 100 != 0 or year % 400 == 0))
    ):
        # 闰日开站的站点在平年按 2 月 28 日庆祝。
        day = 28
    return date(year, opened.month, day)


def next_anniversary(open_time: Any, today: date) -> tuple[date, int] | None:
    """返回下一次站庆日期与周年数；开站日期缺失、无效或晚于今天时返回 None。"""
    opened = _open_date(open_time)
    if opened is None or opened > today:
        return None
    target = _anniversary_date(opened, today.year)
    if target < today:
        target = _anniversary_date(opened, today.year + 1)
    return target, target.year - opened.year


def upcoming(sites: list[Any], today: date, within: int) -> list[Anniversary]:
    """筛选未关站、且距下次站庆不超过 within 天（含当天）的站点。"""
    limit = max(0, int(within or 0))
    items: list[Anniversary] = []
    for site in sites:
        monitor = getattr(site, "monitor", None)
        if monitor is None or getattr(monitor, "status", "") == "closed":
            continue
        open_time = str(getattr(monitor, "open_time", "") or "").strip()
        target = next_anniversary(open_time, today)
        if target is None:
            continue
        when, years = target
        days = (when - today).days
        if days > limit:
            continue
        items.append(
            Anniversary(
                site_id=str(getattr(site, "id", "") or ""),
                name=str(getattr(site, "name", "") or ""),
                open_time=open_time[:10],
                date=when.isoformat(),
                days=days,
                years=years,
            )
        )
    items.sort(key=lambda item: (item.days, item.name))
    return items


def notice_lines(
    items: list[Anniversary],
    within: int,
    selected: Iterable[str] | None = None,
) -> list[str]:
    """生成站庆倒计时通知正文：每行不超过 14 个字符，按站分组展示。"""
    chosen = (
        set(ANNIVERSARY_ITEM_IDS)
        if selected is None
        else {str(item) for item in selected}
    )
    lines = [f"🎉 未来{within}天·{len(items)}站站庆"]
    for index, item in enumerate(items):
        if index:
            lines.append(TRAFFIC_SEPARATOR)
        name = clip(item.name, 12)
        if "countdown" in chosen:
            if item.days == 0:
                when = "今天站庆"
            elif item.days == 1:
                when = "明天站庆"
            else:
                when = f"还有{item.days}天"
            head = f"🎂{name} · {when}"
            if notice_len(head) <= NOTICE_WIDTH:
                lines.append(head)
            else:
                lines.append(f"🎂{name}")
                lines.append(f"   {when}")
        else:
            lines.append(f"🎂{name}")
        if "date_years" in chosen:
            date = item.date[5:] if len(item.date) >= 10 else item.date
            detail = f"{date} · 第{item.years}周年" if item.years > 0 else date
            lines.append(detail)
        if "opened" in chosen and item.open_time:
            lines.append(f"开站 {item.open_time}")
    return lines
