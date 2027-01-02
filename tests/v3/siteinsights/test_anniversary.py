from datetime import date, datetime, timedelta, timezone
from unittest.mock import Mock

import app.plugins.siteinsights as plugin
from app.plugins.siteinsights import SiteInsights, anniversary
from app.plugins.siteinsights import monitor as mon
from app.plugins.siteinsights.reports import notice_len
from app.plugins.siteinsights.statistics import Site, Snapshot


def site(site_id: str, name: str, open_time: str = "", status: str = "healthy"):
    return Site(
        id=site_id,
        name=name,
        url=f"https://{site_id}.example/",
        monitor=mon.MonitorSite(name=name, status=status, open_time=open_time),
    )


def test_next_anniversary_handles_today_rollover_and_leap_day():
    today = date(2026, 12, 30)
    assert anniversary.next_anniversary("2018-12-30", today) == (
        date(2026, 12, 30),
        8,
    )
    assert anniversary.next_anniversary("2019-01-01", today) == (
        date(2027, 1, 1),
        8,
    )
    assert anniversary.next_anniversary("2020-02-29", date(2026, 2, 28)) == (
        date(2026, 2, 28),
        6,
    )
    assert anniversary.next_anniversary("2020-02-29", date(2027, 2, 27)) == (
        date(2027, 2, 28),
        7,
    )
    assert anniversary.next_anniversary("2028-02-29", date(2026, 1, 1)) is None
    assert anniversary.next_anniversary("", today) is None
    assert anniversary.next_anniversary("not-a-date", today) is None


def test_upcoming_filters_closed_and_applies_threshold():
    sites = [
        site("1", "猫站", "2019-01-01"),
        site("2", "熊猫高清", "2018-12-30"),
        site("3", "关站", "2015-01-01", status="closed"),
        site("4", "远站", "2019-06-01"),
        site("5", "无日期"),
    ]
    today = date(2026, 12, 30)
    items = anniversary.upcoming(sites, today, 7)
    assert [(item.name, item.days, item.years) for item in items] == [
        ("熊猫高清", 0, 8),
        ("猫站", 2, 8),
    ]
    assert [item.name for item in anniversary.upcoming(sites, today, 1)] == ["熊猫高清"]
    assert anniversary.upcoming(sites, today, 0)[0].date == "2026-12-30"


def test_notice_lines_format_countdown_and_detail():
    items = anniversary.upcoming(
        [site("2", "熊猫高清", "2018-12-30"), site("1", "猫站", "2019-01-01")],
        date(2026, 12, 30),
        7,
    )
    lines = anniversary.notice_lines(items, 7)
    assert lines == [
        "🎉 未来7天·2站站庆",
        "🎂熊猫高清 · 今天站庆",
        "12-30 · 第8周年",
        "开站 2018-12-30",
        "────────────",
        "🎂猫站 · 还有2天",
        "01-01 · 第8周年",
        "开站 2019-01-01",
    ]
    single = anniversary.notice_lines([items[1]], 7)
    assert single == [
        "🎉 未来7天·1站站庆",
        "🎂猫站 · 还有2天",
        "01-01 · 第8周年",
        "开站 2019-01-01",
    ]
    long_name = anniversary.notice_lines(
        [
            anniversary.Anniversary(
                site_id="9",
                name="超长名称测试站点",
                open_time="2019-01-01",
                date="2027-01-01",
                days=1,
                years=8,
            )
        ],
        7,
    )
    assert long_name == [
        "🎉 未来7天·1站站庆",
        "🎂超长名称测试站点",
        "   明天站庆",
        "01-01 · 第8周年",
        "开站 2019-01-01",
    ]
    assert all(notice_len(line) <= 14 for line in lines + single + long_name)


def test_service_registration_requires_toggle_and_monitor():
    enabled = SiteInsights()
    enabled.init_plugin(
        {"enabled": True, "anniversary_notify": True, "anniversary_days": 7}
    )
    ids = [item["id"] for item in enabled.get_service()]
    assert "SiteInsights.anniversary" in ids
    service = next(
        item
        for item in enabled.get_service()
        if item["id"] == "SiteInsights.anniversary"
    )
    assert "hour='9'" in str(service["trigger"])
    assert "minute='0'" in str(service["trigger"])
    assert service["func"] == enabled._anniversary_remind
    assert enabled._cfg.anniversary_cron == "0 9 * * *"

    custom = SiteInsights()
    custom.init_plugin(
        {
            "enabled": True,
            "anniversary_notify": True,
            "anniversary_cron": " 30 20 * * 1-5 ",
        }
    )
    custom_service = next(
        item
        for item in custom.get_service()
        if item["id"] == "SiteInsights.anniversary"
    )
    assert "hour='20'" in str(custom_service["trigger"])
    assert "minute='30'" in str(custom_service["trigger"])

    invalid = SiteInsights()
    invalid.init_plugin(
        {"enabled": True, "anniversary_notify": True, "anniversary_cron": "bad"}
    )
    assert "SiteInsights.anniversary" not in [
        item["id"] for item in invalid.get_service()
    ]

    default = SiteInsights()
    default.init_plugin({"enabled": True})
    assert "SiteInsights.anniversary" not in [
        item["id"] for item in default.get_service()
    ]

    without_monitor = SiteInsights()
    without_monitor.init_plugin(
        {"enabled": True, "anniversary_notify": True, "monitor_enabled": False}
    )
    assert "SiteInsights.anniversary" not in [
        item["id"] for item in without_monitor.get_service()
    ]

    only_anniversary = SiteInsights()
    only_anniversary.init_plugin(
        {"enabled": False, "anniversary_notify": True, "anniversary_days": 7}
    )
    assert only_anniversary.get_state()
    assert "SiteInsights.anniversary" in [
        item["id"] for item in only_anniversary.get_service()
    ]


def _reminder_instance(monkeypatch, now: datetime):
    instance = SiteInsights()
    instance.init_plugin(
        {
            "enabled": True,
            "anniversary_notify": True,
            "anniversary_days": 7,
            "monitor_enabled": True,
        }
    )
    snapshot = mon.MonitorSnapshot(
        source_url="https://savept.icu/",
        fetched_at=now.strftime("%Y-%m-%d %H:%M:%S"),
        sites=[
            mon.MonitorSite(
                name="熊猫高清",
                domain="panda.example",
                status="healthy",
                open_time="2018-12-30",
            ),
            mon.MonitorSite(
                name="猫站",
                domain="pterclub.net",
                status="healthy",
                open_time="2019-01-01",
            ),
            mon.MonitorSite(
                name="远站",
                domain="far.example",
                status="healthy",
                open_time="2019-06-01",
            ),
        ],
    )
    sites = [
        Site(id="1", name="熊猫高清", url="https://panda.example/"),
        Site(id="2", name="猫站", url="https://pterclub.net/"),
        Site(id="3", name="远站", url="https://far.example/"),
    ]
    monkeypatch.setattr(instance, "_monitor_cache_snapshot", lambda cfg: snapshot)
    monkeypatch.setattr(instance, "_kick_monitor_refresh", Mock())
    monkeypatch.setattr(
        plugin,
        "collect",
        lambda cfg, days=1, now=None: Snapshot(today="2026-12-30", sites=sites),
    )
    monkeypatch.setattr(plugin, "plugin_now", lambda: now)
    deliver = Mock()
    monkeypatch.setattr(instance, "_deliver_notice", deliver)
    return instance, snapshot, deliver


def test_reminder_sends_once_per_day_with_anniversary_type(monkeypatch):
    now = datetime(2026, 12, 30, 9, 0, 0, tzinfo=timezone(timedelta(hours=8)))
    instance, snapshot, deliver = _reminder_instance(monkeypatch, now)
    try:
        instance._anniversary_remind(instance._generation)
        assert deliver.call_count == 1
        args = deliver.call_args.args
        assert args[0] == "🎂 站点数仓·站庆倒计时"
        assert "熊猫高清" in args[1] and "今天站庆" in args[1]
        assert "猫站" in args[1] and "还有2天" in args[1]
        assert "远站" not in args[1]
        assert args[3] == "siteinsights_anniversary"
        assert args[2].startswith("siteinsights:anniversary:2026-12-30")

        instance._anniversary_remind(instance._generation)
        assert deliver.call_count == 1

        next_day = datetime(2026, 12, 31, 9, 0, 0, tzinfo=timezone(timedelta(hours=8)))
        monkeypatch.setattr(plugin, "plugin_now", lambda: next_day)
        monkeypatch.setattr(
            instance, "_run_monitor_refresh", Mock(return_value=(snapshot, ""))
        )
        instance._anniversary_remind(instance._generation)
        assert deliver.call_count == 2
        assert "猫站" in deliver.call_args.args[1]
        assert "明天站庆" in deliver.call_args.args[1]
    finally:
        instance.del_data(key="anniversary-notice")


def test_reminder_skips_when_no_site_in_window_or_stopped(monkeypatch):
    now = datetime(2026, 8, 1, 9, 0, 0, tzinfo=timezone(timedelta(hours=8)))
    instance, _snapshot, deliver = _reminder_instance(monkeypatch, now)
    try:
        instance._anniversary_remind(instance._generation)
        deliver.assert_not_called()
        assert instance.get_data(key="anniversary-notice") is None

        stopped = SiteInsights()
        stopped.init_plugin({"enabled": True, "anniversary_notify": True})
        stopped._stopped = True
        stopped._anniversary_remind(stopped._generation)
    finally:
        instance.del_data(key="anniversary-notice")


def test_notice_lines_item_filtering():
    items = anniversary.upcoming(
        [site("2", "熊猫高清", "2018-12-30"), site("1", "猫站", "2019-01-01")],
        date(2026, 12, 30),
        7,
    )
    opened_only = anniversary.notice_lines(items, 7, ["opened"])
    assert opened_only == [
        "🎉 未来7天·2站站庆",
        "🎂熊猫高清",
        "开站 2018-12-30",
        "────────────",
        "🎂猫站",
        "开站 2019-01-01",
    ]
    detail_only = anniversary.notice_lines(items, 7, ["countdown", "date_years"])
    assert "开站" not in "\n".join(detail_only)
    assert "🎂熊猫高清 · 今天站庆" in detail_only
    assert "12-30 · 第8周年" in detail_only
    countdown_only = anniversary.notice_lines(items, 7, ["countdown"])
    assert "第8周年" not in "\n".join(countdown_only)
    assert "🎂猫站 · 还有2天" in countdown_only
    none_selected = anniversary.notice_lines(items, 7, [])
    assert none_selected == [
        "🎉 未来7天·2站站庆",
        "🎂熊猫高清",
        "────────────",
        "🎂猫站",
    ]
    assert all(
        notice_len(line) <= 14
        for line in opened_only + detail_only + countdown_only + none_selected
    )


def test_anniversary_service_skips_empty_items(monkeypatch):
    instance = SiteInsights()
    instance.init_plugin(
        {
            "enabled": True,
            "anniversary_notify": True,
            "anniversary_items": [],
        }
    )
    assert not any(
        item["id"].endswith(".anniversary") for item in instance.get_service()
    )
