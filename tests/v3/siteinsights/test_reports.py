from datetime import date, datetime, timedelta
from unittest.mock import Mock

import pytest
from app.db.oper.site import SiteOper
from app.plugins import siteinsights as plugin
from app.plugins.siteinsights import SiteInsights, report
from app.plugins.siteinsights.reports import (
    TRAFFIC_SEPARATOR,
    alert_lines,
    previous,
    report_title,
    retention_notice,
    split_message,
    zero_notice,
)
from app.plugins.siteinsights.retention import Status
from app.plugins.siteinsights.statistics import (
    REPORT_ITEM_IDS,
    Point,
    Preferences,
    Site,
    Snapshot,
    access_records,
    default_report_items,
)


def test_daily_report():
    today = date(2026, 12, 14)
    yesterday = "2026-12-13"
    data = Snapshot(
        today=str(today),
        sites=[
            Site(
                id="1",
                name="甲",
                signed_today=True,
                reachable=False,
                checked_at=str(today) + " 15:00:00",
                history=[
                    Point(
                        day=yesterday,
                        up=10,
                        down=0,
                        bonus_delta=2,
                        seeding=12,
                        size=1024,
                    ),
                    Point(
                        day=str(today),
                        upload=100,
                        download=50,
                        ratio=2,
                        up=40,
                        down=5,
                        seeding=15,
                        size=2048,
                        bonus_delta=-10,
                    ),
                ],
            ),
            Site(
                id="2",
                name="乙",
                signed_today=False,
                reachable=True,
                checked_at=str(today) + " 15:00:00",
                history=[
                    Point(
                        day=yesterday,
                        up=20,
                        down=0,
                        bonus_delta=3,
                        seeding=12,
                        size=4096,
                    ),
                    Point(
                        day=str(today),
                        upload=200,
                        download=200,
                        ratio=1,
                        up=20,
                        down=5,
                        seeding=11,
                        size=2048,
                        bonus_delta=25,
                    ),
                ],
            ),
            Site(
                id="3", name="丙", reachable=False, checked_at=yesterday + " 23:59:59"
            ),
        ],
    )
    body = report(data, today, today, 1)
    for line in [
        "📅 12-14",
        "📤上传 300.0B",
        "📥下载 250.0B",
        "🌱做种 26个",
        "📦体积 4.0KiB",
        "📋 今日流量 2/3站",
        "• 甲",
        "上传：40.0B",
        "下载：5.0B",
        TRAFFIC_SEPARATOR,
        "• 乙",
        "上传：20.0B",
        "下载：5.0B",
        "✅ 签到 1/3",
        "⏳ 未确认 1",
        "⚠️ 未签到 乙",
        "🌐 在线 50.0%",
        "❔ 未知 1",
        "🚫 访问失败 甲",
        "💎 魔力排行：乙 +25",
    ]:
        assert line in body, body
    assert (
        "📋 今日流量 2/3站\n"
        "• 甲\n上传：40.0B\n下载：5.0B\n"
        f"{TRAFFIC_SEPARATOR}\n"
        "• 乙\n上传：20.0B\n下载：5.0B\n"
    ) in body
    assert "丙" not in body and "上传排行" not in body
    assert "净上传" not in body and "较昨日" not in body and "分享率" not in body
    assert "今日状态" not in body
    assert all(len(line) <= 14 for line in body.splitlines()), body


def test_daily_report_before_first_snapshot_uses_latest_previous_values():
    today = date(2026, 12, 19)
    body = report(
        Snapshot(
            today=str(today),
            sites=[
                Site(
                    id="1",
                    name="甲",
                    history=[
                        Point(
                            day="2026-12-18",
                            upload=400,
                            download=100,
                            seeding=12,
                            size=2048,
                        )
                    ],
                )
            ],
        ),
        today,
        today,
        1,
    )
    for line in [
        "📅 12-19",
        "📤上传 400.0B",
        "📥下载 100.0B",
        "🌱做种 12个",
        "📦体积 2.0KiB",
        "📋 今日流量 0/1站",
        "✅ 签到 0/1",
        "⏳ 未确认 1",
    ]:
        assert line in body, body
    assert all(len(line) <= 14 for line in body.splitlines())


def test_missing_data_never_becomes_zero():
    day = date(2026, 12, 14)
    snapshot = Snapshot(
        today=str(day),
        sites=[
            Site(
                id="1",
                name="A",
                history=[
                    Point(day=str(day), upload=400, download=0),
                ],
            ),
            Site(id="2", name="B", history=[Point(day=str(day), download=800)]),
        ],
    )
    body = report(snapshot, day, day, 2)
    for line in [
        "📅 12-14",
        "📤上传 400.0B",
        "📥下载 800.0B",
        "🌱做种 —",
        "📦体积 —",
        "📋 今日流量 0/2站",
        "✅ 签到 0/2",
        "⏳ 未确认 2",
        "🌐 在线 —",
        "❔ 未知 2",
    ]:
        assert line in body
    assert "排行" not in body and "未签到" not in body and "访问失败" not in body
    assert all(len(line) <= 14 for line in body.splitlines())


def test_monthly_and_weekly_periods():
    start, end = date(2024, 3, 1), date(2024, 3, 31)
    assert previous(start, end) == ("上月", date(2024, 2, 1), date(2024, 2, 29))
    assert previous(date(2026, 1, 1), date(2026, 1, 31)) == (
        "上月",
        date(2025, 12, 1),
        date(2025, 12, 31),
    )
    assert previous(date(2024, 3, 25), end) == (
        "上周",
        date(2024, 3, 18),
        date(2024, 3, 24),
    )
    history = [
        Point(
            day=str(date(2024, 2, 1) + timedelta(days=i)),
            up=1,
            down=1,
            bonus_delta=1,
            seeding=i,
            size=i * 1024,
            upload=200,
            download=50,
        )
        for i in range(60)
    ]
    history.append(
        Point(
            day="2024-04-01",
            up=100000,
            upload=1000,
            download=1,
            seeding=2000,
            bonus_delta=30000,
        )
    )
    data = Snapshot(
        today="2024-04-01", sites=[Site(id="1", name="甲", history=history)]
    )
    body = report(data, start, end, 2)
    for line in [
        "📅 03-01~03-31",
        "📤上传 200.0B",
        "📥下载 50.0B",
        "🌱做种 59个",
        "📦体积 59.0KiB",
        "📋 本期流量 1/1站",
        "• 甲",
        "上传：31.0B",
        "下载：31.0B",
        "📅 今日状态",
        "✅ 签到 0/1",
        "⏳ 未确认 1",
        "💎 魔力排行：甲 +31",
    ]:
        assert line in body
    assert all(len(line) <= 14 for line in body.splitlines())
    weekly = report(data, date(2024, 3, 25), end, 2)
    assert "📋 本期流量 1/1站" in weekly
    assert "• 甲\n上传：7.0B\n下载：7.0B" in weekly
    assert "📅 今日状态" in weekly


def test_digest_splits_long_messages(monkeypatch):
    instance = SiteInsights()
    instance.init_plugin({"enabled": True, "daily": True})
    now = datetime.fromisoformat("2024-04-01T06:00:00+08:00")
    monkeypatch.setattr(plugin, "plugin_now", lambda: now)
    data = Snapshot(today="2024-04-01", sites=[Site(id="1", name="A")])
    monkeypatch.setattr(plugin, "collect", Mock(return_value=data))
    long_body = "\n".join(f"记录{i:04d}" for i in range(900))
    monkeypatch.setattr(plugin, "report", lambda *_args: long_body)
    monkeypatch.setattr(plugin, "split_message", split_message)
    monkeypatch.setattr(instance, "_supplement_signins", Mock())
    send = Mock()
    monkeypatch.setattr(instance, "post_message", send)
    instance._digest(instance._generation)
    assert send.call_count > 1
    titles = [call.kwargs["title"] for call in send.call_args_list]
    total = len(send.call_args_list)
    assert titles[0] == f"📊 站点数仓·日报 (1/{total})"
    assert all(len(call.kwargs["text"]) <= 1800 for call in send.call_args_list)
    joined = "\n".join(call.kwargs["text"] for call in send.call_args_list)
    assert joined.splitlines() == long_body.splitlines()


def test_digest_once_with_fallback_and_private_names(monkeypatch):
    instance = SiteInsights()
    instance.init_plugin(
        {
            "enabled": True,
            "privacy": True,
            "daily": True,
            "weekly": True,
            "monthly": True,
        }
    )
    # 上海周一、月首的凌晨，UTC 仍是三月的周日。
    now = datetime.fromisoformat("2024-04-01T00:30:00+08:00")
    monkeypatch.setattr(plugin, "plugin_now", lambda: now)
    data = Snapshot(
        today="2024-04-01",
        sites=[Site(id=str(i), name=f"站点 {i}") for i in range(1, 4)],
    )
    collect = Mock(return_value=data)
    monkeypatch.setattr(plugin, "collect", collect)
    read = Mock(
        return_value={
            "results": {
                "1": {"success": False, "message": "未签到"},
                "2": {"success": True},
                "3": {"success": True, "message": "机密站名 已签到"},
            }
        }
    )
    monkeypatch.setattr(instance, "get_data", read)
    send = Mock()
    monkeypatch.setattr(instance, "post_message", send)
    job = next(
        item for item in instance.get_service() if item["id"] == "SiteInsights.digest"
    )
    job["func"](**job["func_kwargs"])
    assert collect.call_args.args[1:] == (61, now)
    assert read.call_args_list[-1] == (
        (),
        {"key": "签到-2024-04-01", "plugin_id": "AutoSignIn"},
    )
    assert send.call_count == 3
    for call, label in zip(send.call_args_list, ["昨日", "上周", "上月"], strict=True):
        body = call.kwargs["text"]
        assert "📤上传 —" in body and "✅ 签到 2/3" in body
        assert "⚠️ 未签到 站点 1" in body and "机密站名" not in body
    assert [call.kwargs["title"] for call in send.call_args_list] == [
        "📊 站点数仓·日报",
        "📊 站点数仓·周报",
        "📊 站点数仓·月报",
    ]
    instance.init_plugin({"enabled": True, "daily": False, "warn": True})
    job = next(
        item for item in instance.get_service() if item["id"] == "SiteInsights.digest"
    )
    job["func"](**job["func_kwargs"])
    assert send.call_count == 3


def test_notice_lines_fit_mobile_width_and_split_long_values():
    today = date(2026, 12, 14)
    names = [f"站点{i}" for i in range(1, 9)]
    history = [
        Point(
            day=str(today),
            upload=1,
            download=1,
            ratio=1,
            seeding=1,
            size=1,
            up=999.99 * 1024**3,
            down=999.99 * 1024**3,
            bonus_delta=1234567,
        )
    ]
    sites = [
        Site(
            id=str(i),
            name=name,
            signed_today=not i % 2,
            reachable=i != 1,
            checked_at=str(today) + " 10:00:00",
            alerts=["分享率偏低", "连续 7 天上传无增长"] if i == 1 else [],
            history=history,
        )
        for i, name in enumerate(names, 1)
    ]
    data = Snapshot(today=str(today), sites=sites)
    body = report(data, today, today, 3)
    lines = body.splitlines()
    assert all(len(line) <= 14 for line in lines), body
    assert "上传：999.99GiB" in lines and "下载：999.99GiB" in lines
    assert sum(line == TRAFFIC_SEPARATOR for line in lines) == 7
    assert not any("↑" in line or "↓" in line for line in lines)
    assert "⚠️ 未签到 " in body and "\n   " in body
    alerts = alert_lines([s for s in sites if s.alerts])
    assert alerts == ["🔴 站点1 · 分享率偏低", "   上传停滞7天"]
    assert all(len(line) <= 14 for line in alerts)


def test_traffic_blocks_with_separator_and_compact_alerts():
    day = date(2026, 12, 16)
    history = [
        Point(
            day=str(day),
            upload=10,
            download=5,
            ratio=2,
            seeding=1,
            size=1,
            up=400 * 1024**3,
            down=200 * 1024**3,
            bonus_delta=1,
        )
    ]
    longpt = Site(id="1", name="LongPT", signed_today=True, history=history)
    panda = Site(
        id="2",
        name="熊猫高清",
        signed_today=True,
        history=[
            Point(
                day=str(day),
                upload=10,
                download=5,
                ratio=2,
                seeding=1,
                size=1,
                up=int(40.96 * 1024**3),
                down=0,
            )
        ],
    )
    body = report(Snapshot(today=str(day), sites=[longpt, panda]), day, day, 3)
    lines = body.splitlines()
    assert "• LongPT" in lines and "• 熊猫高清" in lines
    assert "上传：400.0GiB" in lines and "下载：200.0GiB" in lines
    assert "上传：40.96GiB" in lines and "下载：0.0B" in lines
    assert TRAFFIC_SEPARATOR in lines
    assert all(len(line) <= 14 for line in lines)
    assert "400.00GiB" not in body and "0.00B" not in body
    alerts = alert_lines(
        [
            Site(
                id="3",
                name="高清视界",
                alerts=["做种体积下降 78%", "连续 7 天上传无增长"],
            )
        ]
    )
    assert alerts == ["🔴 高清视界", "   做种体积↓78%", "   上传停滞7天"]
    assert all(len(line) <= 14 for line in alerts)
    long_alert = alert_lines(
        [Site(id="4", name="HD-Torrents", alerts=["暂无有效快照"])]
    )
    assert long_alert == ["🔴 HD-Torrents", "   暂无有效快照"]
    assert all(len(line) <= 14 for line in long_alert)


def test_split_message_keeps_lines_and_limits_chunks():
    text = "\n".join(f"站点{i} 记录" for i in range(12))
    assert split_message(text, 10000) == [text]
    chunks = split_message(text, 30)
    assert len(chunks) > 1
    assert all(len(chunk) <= 30 for chunk in chunks)
    assert "\n".join(chunks).splitlines() == text.splitlines()
    long_line = "x" * 75
    pieces = split_message(long_line, 30)
    assert "".join(pieces) == long_line and all(len(piece) <= 30 for piece in pieces)


def test_notice_icons_titles_and_zero_notice():
    assert (
        report_title("日报", date(2026, 12, 14), date(2026, 12, 14))
        == "📊 站点数仓·日报"
    )
    assert (
        report_title("周报", date(2026, 12, 8), date(2026, 12, 14))
        == "📊 站点数仓·周报"
    )
    overdue = Status(
        state="overdue",
        label="未保号 · 距上次动向已过 25 天",
        elapsed=25,
        threshold=20,
    )
    assert retention_notice("猫站", overdue) == ["🔴 猫站", "未保号 · 已过25天"]
    ok = Status(
        state="ok",
        label="未保号 · 距上次动向已过 3 天",
        elapsed=3,
        threshold=20,
    )
    assert retention_notice("学校", ok) == ["🟡 学校", "未保号 · 已过3天"]
    long_name = "很长的站点名称很长"
    assert retention_notice(long_name, overdue) == [
        f"🔴 {long_name}",
        "未保号 · 已过25天",
    ]
    assert zero_notice("包子", "2026-12-20") == [
        "🌱 包子",
        "新户流量 0",
        "12-20 前核实",
    ]
    assert all(
        len(line) <= 14
        for line in [
            *retention_notice("猫站", overdue),
            *retention_notice("学校", ok),
            *retention_notice(long_name, overdue),
            *zero_notice("包子", "2026-12-20"),
        ]
    )


@pytest.mark.parametrize(
    ("items", "present", "absent"),
    [
        (
            ["summary"],
            [
                "📅 12-14",
                "📤上传 300.0B",
                "📥下载 250.0B",
                "🌱做种 26个",
                "📦体积 4.0KiB",
            ],
            ["📋", "✅", "🌐", "💎"],
        ),
        (
            ["traffic"],
            ["📅 12-14", "📋 今日流量 2/3站", "• 甲", "上传：40.0B", "下载：5.0B"],
            ["📤上传", "✅", "🌐", "💎"],
        ),
        (
            ["signin"],
            ["📅 12-14", "✅ 签到 1/3", "⏳ 未确认 1", "⚠️ 未签到 乙"],
            ["📅 今日状态", "🌐 在线", "❔ 未知", "🚫 访问失败", "📋"],
        ),
        (
            ["online"],
            ["📅 12-14", "🌐 在线 50.0%", "❔ 未知 1", "🚫 访问失败 甲"],
            ["✅ 签到", "⏳ 未确认", "⚠️ 未签到", "📅 今日状态", "📋"],
        ),
        (
            ["bonus"],
            ["📅 12-14", "💎 魔力排行", "1. 乙 +25", "2. 甲 -10"],
            ["📤上传", "📋", "✅", "🌐"],
        ),
    ],
)
def test_report_items_filter_sections(items, present, absent):
    today = date(2026, 12, 14)
    data = Snapshot(
        today=str(today),
        sites=[
            Site(
                id="1",
                name="甲",
                signed_today=True,
                reachable=False,
                checked_at=str(today) + " 15:00:00",
                history=[
                    Point(
                        day=str(today),
                        upload=100,
                        download=50,
                        ratio=2,
                        up=40,
                        down=5,
                        seeding=15,
                        size=2048,
                        bonus_delta=-10,
                    )
                ],
            ),
            Site(
                id="2",
                name="乙",
                signed_today=False,
                reachable=True,
                checked_at=str(today) + " 15:00:00",
                history=[
                    Point(
                        day=str(today),
                        upload=200,
                        download=200,
                        ratio=1,
                        up=20,
                        down=5,
                        seeding=11,
                        size=2048,
                        bonus_delta=25,
                    )
                ],
            ),
            Site(id="3", name="丙", reachable=False, checked_at="2026-12-13 23:59:59"),
        ],
    )
    body = report(data, today, today, 3, items)
    for line in present:
        assert line in body, body
    for text in absent:
        assert text not in body, body
    assert all(len(line) <= 14 for line in body.splitlines()), body


def test_report_items_empty_or_unknown_returns_nothing():
    today = date(2026, 12, 14)
    data = Snapshot(today=str(today), sites=[Site(id="1", name="甲")])
    assert report(data, today, today, 3, []) == ""
    assert report(data, today, today, 3, ["unknown"]) == ""
    only_summary = report(data, today, today, 3, ["summary"])
    assert report(data, today, today, 3, ["summary", "unknown"]) == only_summary
    assert "📅 12-14\n📤上传 —" in only_summary
    assert report(data, today, today, 3, None) == report(data, today, today, 3)


def test_report_items_weekly_and_monthly_status_heading():
    today = date(2026, 12, 14)
    data = Snapshot(
        today=str(today),
        sites=[
            Site(
                id="1",
                name="甲",
                signed_today=False,
                reachable=False,
                checked_at=str(today) + " 15:00:00",
            )
        ],
    )
    start = date(2026, 12, 8)
    both = report(data, start, today, 3, ["signin", "online"])
    assert (
        "📅 12-08~12-14\n\n📅 今日状态\n✅ 签到 0/1\n⚠️ 未签到 甲\n"
        "🌐 在线 0.0%\n🚫 访问失败 甲"
    ) in both
    signin_only = report(data, start, today, 3, ["signin"])
    assert "📅 今日状态" in signin_only and "✅ 签到 0/1" in signin_only
    assert "🌐 在线" not in signin_only and "🚫 访问失败" not in signin_only
    online_only = report(data, start, today, 3, ["online"])
    assert "📅 今日状态" in online_only and "🌐 在线" in online_only
    assert "✅ 签到" not in online_only


def test_preferences_report_items_defaults_and_normalization():
    all_items = {
        "daily": list(REPORT_ITEM_IDS),
        "weekly": list(REPORT_ITEM_IDS),
        "monthly": list(REPORT_ITEM_IDS),
    }
    assert Preferences().report_items == all_items
    assert default_report_items() == all_items
    legacy = Preferences.model_validate({"enabled": True, "daily": True})
    assert legacy.report_items == all_items
    partial = Preferences.model_validate(
        {"report_items": {"daily": ["bonus", "summary", "unknown"]}}
    )
    assert partial.report_items == {
        "daily": ["summary", "bonus"],
        "weekly": list(REPORT_ITEM_IDS),
        "monthly": list(REPORT_ITEM_IDS),
    }
    cleared = Preferences.model_validate(
        {
            "daily": False,
            "report_items": {"daily": [], "weekly": ["online", "signin"]},
        }
    )
    assert cleared.report_items == {
        "daily": [],
        "weekly": ["signin", "online"],
        "monthly": list(REPORT_ITEM_IDS),
    }
    malformed = Preferences.model_validate(
        {"report_items": {"daily": "summary", "weekly": None, "monthly": 1}}
    )
    assert malformed.report_items == all_items


def test_digest_respects_report_items_and_skips_empty(monkeypatch):
    instance = SiteInsights()
    instance.init_plugin(
        {
            "enabled": True,
            "daily": True,
            "weekly": True,
            "monthly": True,
            "report_items": {
                "daily": ["summary"],
                "weekly": ["traffic"],
                "monthly": ["signin"],
            },
        }
    )
    now = datetime.fromisoformat("2024-04-01T06:00:00+08:00")
    monkeypatch.setattr(plugin, "plugin_now", lambda: now)
    data = Snapshot(
        today="2024-04-01",
        sites=[
            Site(
                id="1",
                name="A",
                signed_today=False,
                history=[
                    Point(
                        day="2024-03-31",
                        upload=10,
                        download=5,
                        seeding=1,
                        size=1024,
                        up=100,
                        down=50,
                        bonus_delta=3,
                    )
                ],
            )
        ],
    )
    monkeypatch.setattr(plugin, "collect", Mock(return_value=data))
    monkeypatch.setattr(instance, "_supplement_signins", Mock())
    send = Mock()
    monkeypatch.setattr(instance, "post_message", send)
    instance._digest(instance._generation)
    assert [call.kwargs["title"] for call in send.call_args_list] == [
        "📊 站点数仓·日报",
        "📊 站点数仓·周报",
        "📊 站点数仓·月报",
    ]
    daily, weekly, monthly = [call.kwargs["text"] for call in send.call_args_list]
    assert daily.startswith("📅 04-01\n📤上传") and "📋" not in daily
    assert "✅" not in daily and "💎" not in daily
    assert weekly.startswith("📅 03-25~03-31\n\n📋 本期流量") and "📤上传" not in weekly
    assert "✅" not in weekly and "💎" not in weekly
    assert monthly.startswith("📅 03-01~03-31\n\n📅 今日状态\n✅ 签到")
    assert "📋" not in monthly and "🌐 在线" not in monthly and "💎" not in monthly

    send.reset_mock()
    instance.init_plugin(
        {
            "enabled": True,
            "daily": True,
            "report_items": {"daily": []},
        }
    )
    job = next(
        item for item in instance.get_service() if item["id"] == "SiteInsights.digest"
    )
    job["func"](**job["func_kwargs"])
    assert send.call_count == 0


def test_access_in_scheduler_thread():
    oper = SiteOper()
    domain = "report-test.invalid"
    oper.success(domain, 1)
    assert access_records(oper)[domain][0] is True
    oper.fail(domain)
    assert access_records(oper)[domain][0] is False


def test_preferences_notification_items_defaults_and_migration():
    from app.plugins.siteinsights.statistics import (
        ALERT_ITEM_IDS,
        ANNIVERSARY_ITEM_IDS,
        DIAGNOSE_ITEM_IDS,
        RETENTION_NOTIFY_ITEM_IDS,
        SIGNIN_NOTIFY_ITEM_IDS,
    )

    cfg = Preferences()
    assert cfg.alert_items == list(ALERT_ITEM_IDS)
    assert cfg.anniversary_items == list(ANNIVERSARY_ITEM_IDS)
    assert cfg.diagnose_items == list(DIAGNOSE_ITEM_IDS)
    assert cfg.retention_notify_items == list(RETENTION_NOTIFY_ITEM_IDS)
    assert cfg.signin_notify_items == list(SIGNIN_NOTIFY_ITEM_IDS)

    legacy_off = Preferences.model_validate({"warn_unread": False})
    assert legacy_off.alert_items == [
        item for item in ALERT_ITEM_IDS if item != "unread"
    ]
    legacy_on = Preferences.model_validate({"warn_unread": True})
    assert legacy_on.alert_items == list(ALERT_ITEM_IDS)
    explicit = Preferences.model_validate(
        {"alert_items": ["collect", "ratio", "unknown"], "warn_unread": True}
    )
    assert explicit.alert_items == ["ratio", "collect"]
    empty = Preferences.model_validate(
        {
            "alert_items": [],
            "signin_notify_items": ["done", "summary", "bad"],
        }
    )
    assert empty.alert_items == []
    assert empty.signin_notify_items == ["summary", "done"]
    assert Preferences.model_validate({"diagnose_items": "bad"}).diagnose_items == list(
        DIAGNOSE_ITEM_IDS
    )


def test_alert_lines_filter_by_items_and_fallback_kind():
    sites = [
        Site(
            id="1",
            name="甲",
            alerts=["分享率偏低", "连续 7 天上传无增长"],
            alert_kinds=["ratio", "idle"],
        ),
        Site(
            id="2",
            name="乙",
            alerts=["暂无有效快照"],
            alert_kinds=["collect"],
        ),
        Site(id="3", name="丙", alerts=["数据过期"]),
    ]
    all_lines = alert_lines(sites)
    assert any("分享率偏低" in line for line in all_lines)
    assert any("上传停滞7天" in line for line in all_lines)
    assert any("甲" in line for line in alert_lines(sites, ["ratio"])) or any(
        "甲" in line for line in alert_lines(sites, ["idle"])
    )
    ratio_only = alert_lines(sites, ["ratio"])
    assert ratio_only and "甲" in ratio_only[0] and "分享率偏低" in ratio_only[0]
    assert "上传停滞" not in "\n".join(ratio_only)
    idle_only = alert_lines(sites, ["idle"])
    assert idle_only == ["🔴 甲 · 上传停滞7天"]
    stale_only = alert_lines(sites, ["stale"])
    assert stale_only and "丙" in stale_only[0] and "数据过期" in stale_only[0]
    assert alert_lines(sites, []) == []
    collect_only = alert_lines(sites, ["collect"])
    assert collect_only and "乙" in collect_only[0]


def test_digest_alert_items_filter_and_skip_empty(monkeypatch):
    instance = SiteInsights()
    instance.init_plugin(
        {
            "enabled": True,
            "daily": False,
            "warn": True,
            "alert_items": ["ratio"],
        }
    )
    now = datetime.fromisoformat("2024-04-01T06:00:00+08:00")
    monkeypatch.setattr(plugin, "plugin_now", lambda: now)
    data = Snapshot(
        today="2024-04-01",
        sites=[
            Site(
                id="1",
                name="A",
                alerts=["分享率偏低", "连续 7 天上传无增长"],
                alert_kinds=["ratio", "idle"],
            )
        ],
    )
    monkeypatch.setattr(plugin, "collect", Mock(return_value=data))
    send = Mock()
    monkeypatch.setattr(instance, "post_message", send)
    instance._digest(instance._generation)
    assert send.call_count == 1
    kwargs = send.call_args.kwargs
    assert kwargs["title"] == "⚠️ 站点数仓·站点异常"
    assert "共 1 站异常" in kwargs["text"]
    assert "分享率偏低" in kwargs["text"]
    assert "上传停滞" not in kwargs["text"]

    # 勾选项无匹配告警时不发送
    send.reset_mock()
    instance.init_plugin(
        {
            "enabled": True,
            "daily": False,
            "warn": True,
            "alert_items": ["stale"],
        }
    )
    instance._digest(instance._generation)
    assert send.call_count == 0

    # 异常提醒勾选为空时跳过
    instance.init_plugin(
        {"enabled": True, "daily": False, "warn": True, "alert_items": []}
    )
    instance._digest(instance._generation)
    assert send.call_count == 0
