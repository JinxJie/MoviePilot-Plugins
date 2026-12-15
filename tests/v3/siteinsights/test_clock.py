from datetime import UTC, date, datetime
from types import SimpleNamespace
from unittest.mock import Mock
from zoneinfo import ZoneInfo

from app.plugins import siteinsights as plugin
from app.plugins.siteinsights import clock, retention_profile
from app.plugins.siteinsights import statistics as stats


def test_shanghai_midnight_uses_scheduler_calendar(monkeypatch):
    instant = datetime(2024, 3, 31, 16, 30, tzinfo=UTC)
    monkeypatch.setattr(clock, "settings", SimpleNamespace(TZ="Asia/Shanghai"))

    class FixedTime(datetime):
        @classmethod
        def now(cls, tz=None):
            return instant.astimezone(tz)

    monkeypatch.setattr(clock, "datetime", FixedTime)
    today = date(2024, 4, 1)
    assert clock.plugin_now().date() == today
    assert clock.checked_on("2024-03-31T16:01:00+00:00", today)
    assert not clock.checked_on("2024-04-01T17:00:00+00:00", today)
    assert not clock.checked_on("invalid", today)
    assert retention_profile.parse_date("昨天") == date(2024, 3, 31)
    assert retention_profile.parse_date("今天") == today
    instance = plugin.SiteInsights()
    instance.init_plugin({"excluded": ["1"]})
    assert instance.attendance(None, 1).today == "2024-04-01"


def test_collection_converts_process_local_rows_before_grouping(monkeypatch):
    # 无论测试机器在哪个时区，构造相同物理时刻的宿主无偏移时间。
    def row(hour, upload):
        stamp = datetime(2024, 3, 31, hour, 15, tzinfo=UTC).astimezone()
        return SimpleNamespace(
            id=hour,
            updated_day=stamp.strftime("%Y-%m-%d"),
            updated_time=stamp.strftime("%H:%M:%S"),
            userid="1",
            username="alice",
            upload=upload,
            user_level="VIP",
            err_msg=None,
            download=10,
            ratio=2,
            seeding=0,
            seeding_size=0,
            bonus=0,
            leeching=0,
            message_unread=0,
            seeding_info=[],
        )

    oper = Mock()
    oper.list_active.return_value = [SimpleNamespace(id=1, domain="one.invalid")]
    oper.get_userdata_by_domain.return_value = [row(15, 100), row(16, 150)]
    monkeypatch.setattr(stats, "SiteOper", lambda: oper)
    now = datetime(2024, 4, 1, 0, 30, tzinfo=ZoneInfo("Asia/Shanghai"))
    result = stats.collect(
        stats.Preferences(privacy=True, retention=True, stale_hours=1), 2, now
    )
    assert result.today == "2024-04-01"
    assert result.next_day_at == "2024-04-02T00:00:00+08:00"
    site = result.sites[0]
    assert site.updated == "2024-04-01 00:15:00"
    assert site._retention_level == "VIP" and not site.alerts
    assert [point.day for point in site.history] == ["2024-03-31", "2024-04-01"]
    assert site.history[-1].up == 50


def test_next_midnight_uses_dst_offset(monkeypatch):
    oper = Mock()
    oper.list_active.return_value = []
    monkeypatch.setattr(stats, "SiteOper", lambda: oper)
    now = datetime(2026, 3, 8, 1, tzinfo=ZoneInfo("America/New_York"))
    result = stats.collect(stats.Preferences(), 1, now)
    assert result.next_day_at == "2026-03-09T00:00:00-04:00"
