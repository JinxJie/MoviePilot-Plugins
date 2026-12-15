"""站点数仓与 MoviePilot 调度器共用的日历。"""

from datetime import date, datetime
from zoneinfo import ZoneInfo

from app.sdk.config import settings


def plugin_now() -> datetime:
    return datetime.now(ZoneInfo(settings.TZ))


def checked_on(value: object, today: date) -> bool:
    # 旧记录可能带有进程时区的偏移，按同一时刻换算后再比较日期。
    if not isinstance(value, str) or not value:
        return False
    try:
        checked = datetime.fromisoformat(value)
        if checked.tzinfo is not None:
            checked = checked.astimezone(ZoneInfo(settings.TZ))
        return checked.date() == today
    except (ValueError, OverflowError):
        return False
