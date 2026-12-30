"""站点站庆倒计时计算与提醒文案。"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from typing import Any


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


def notice_lines(items: list[Anniversary], within: int) -> list[str]:
    """生成站庆倒计时通知正文行。"""
    lines = [f"🎉 {within} 天内 {len(items)} 站将迎来站庆"]
    for item in items:
        when = "今天站庆" if item.days == 0 else f"还有 {item.days} 天"
        lines.append(f"🎂 {item.name} · {when}")
        detail = f"   开站 {item.open_time}"
        if item.years > 0:
            detail = f"   第 {item.years} 周年 · {detail.strip()}"
        lines.append(detail)
    return lines
