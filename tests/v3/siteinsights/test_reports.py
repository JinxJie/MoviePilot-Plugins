from datetime import date, datetime, timedelta
from unittest.mock import Mock

from app.db.oper.site import SiteOper
from app.plugins import siteinsights as plugin
from app.plugins.siteinsights import SiteInsights, report
from app.plugins.siteinsights.attendance import Attendance
from app.plugins.siteinsights.reports import (
    LINE_WIDTH,
    alert_lines,
    cell_width,
    previous,
    report_title,
    retention_notice,
    zero_notice,
)
from app.plugins.siteinsights.retention import Status
from app.plugins.siteinsights.statistics import Point, Site, Snapshot, access_records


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
        "📤 60.00B|📥 10.00B",
        "⚖️ 50.00B|🧩 有效 2/3站日",
        "🌱 26 个 (+2)|📈 1.20",
        "📦 4.00KiB (-1.00KiB)",
        "✨ 魔力 +15",
        "🔁 较昨日（2站）",
        "上传 +100.0%|下载 +10.00B",
        "净上传 +20.00B|魔力 +10",
        "📋 今日流量 2/3 站",
        "• 甲",
        "上传:40.00B 下载:5.00B",
        "• 乙",
        "上传:20.00B 下载:5.00B",
        "✅ 签到 1/3|未确认 1",
        "⚠️ 未签到 乙",
        "🌐 在线 50.0%|未知 1",
        "🚫 访问失败 甲",
        "💎 魔力排行：乙 +25",
    ]:
        assert line in body, body
    assert "丙" not in body and "上传排行" not in body
    assert all(cell_width(line) <= LINE_WIDTH for line in body.splitlines())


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
        "📤 —|📥 —",
        "⚖️ —|🧩 有效 0/2站日",
        "🌱 —|📈 —",
        "📦 —",
        "✨ 魔力 —",
        "🔁 较昨日",
        "上传 —|下载 —",
        "净上传 —|魔力 —",
        "📋 今日流量 0/2 站",
        "✅ 签到 0/2|未确认 2",
        "🌐 在线 —|未知 2",
    ]:
        assert line in body
    assert "排行" not in body and "未签到" not in body and "访问失败" not in body
    assert all(cell_width(line) <= LINE_WIDTH for line in body.splitlines())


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
    assert "🔁 较上月（1站）" in body and "上传 +6.9%|下载 +6.9%" in body
    assert "✨ 魔力 +31" in body and "🌱 59 个 (+31)|📈 4.00" in body
    assert "📦 59.00KiB (+31.00KiB)" in body
    assert "📋 本期流量 1/1 站" in body and "上传:31.00B 下载:31.00B" in body
    assert "✅ 签到 0/1|未确认 1" in body and "💎 魔力排行：甲 +31" in body
    assert all(cell_width(line) <= LINE_WIDTH for line in body.splitlines())
    weekly = report(data, date(2024, 3, 25), end, 2)
    assert "🔁 较上周（1站）" in weekly and "上传 +0.0%|下载 +0.0%" in weekly
    data.sites[0].history.pop(5)
    assert "🔁 较上月\n上传 —|下载 —" in report(data, start, end, 2)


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
    check = Mock(
        side_effect=lambda _, sid: Attendance(
            site_id=str(sid),
            today=data.today,
            signed_today={1: True, 2: False, 3: None}[sid],
        )
    )
    monkeypatch.setattr(instance, "attendance", check)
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
    (job,) = instance.get_service()
    job["func"](**job["func_kwargs"])
    assert collect.call_args.args[1:] == (61, now)
    assert check.call_count == 3
    read.assert_called_once_with(key="签到-2024-04-01", plugin_id="AutoSignIn")
    assert send.call_count == 3
    for call, label in zip(send.call_args_list, ["昨日", "上周", "上月"], strict=True):
        body = call.kwargs["text"]
        assert f"🔁 较{label}" in body and "✅ 签到 2/3" in body
        assert "⚠️ 未签到 站点 2" in body and "机密站名" not in body
    assert [call.kwargs["title"] for call in send.call_args_list] == [
        "📊 站点日报 04-01",
        "📊 站点周报 03-25~03-31",
        "📊 站点月报 03-01~03-31",
    ]
    instance.init_plugin({"enabled": True, "daily": False, "warn": True})
    (job,) = instance.get_service()
    job["func"](**job["func_kwargs"])
    assert check.call_count == 3 and send.call_count == 3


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
    assert all(cell_width(line) <= LINE_WIDTH for line in lines), body
    assert "上传:999.99GiB" in lines and "下载:999.99GiB" in lines
    assert "⚠️ 未签到 " in body and "\n   " in body
    alerts = alert_lines([s for s in sites if s.alerts])
    assert alerts == ["🔴 站点1 · 分享率偏低", "   连续 7 天上传无增长"]
    assert all(cell_width(line) <= LINE_WIDTH for line in alerts)


def test_notice_icons_titles_and_zero_notice():
    assert (
        report_title("日报", date(2026, 12, 14), date(2026, 12, 14))
        == "📊 站点日报 12-14"
    )
    assert (
        report_title("周报", date(2026, 12, 8), date(2026, 12, 14))
        == "📊 站点周报 12-08~12-14"
    )
    overdue = Status(
        state="overdue", label="已超期 2 天", due="2026-12-13", remaining=-2
    )
    assert retention_notice("猫站", overdue) == ["🔴 猫站 已超期 2 天（12-13）"]
    today_status = Status(
        state="today", label="今日到期", due="2026-12-15", remaining=0
    )
    assert retention_notice("家园", today_status) == ["🟠 家园 今日到期（12-15）"]
    soon = Status(state="soon", label="剩余 3 天", due="2026-12-18", remaining=3)
    assert retention_notice("学校", soon) == ["🟡 学校 剩余 3 天（12-18）"]
    pending = Status(
        state="pending", label="待确认", reason="请确认最近一次有效登录日期。"
    )
    assert retention_notice("观众", pending) == [
        "❓ 观众 待确认",
        "   请确认最近登录日期",
    ]
    long_name = "很长的站点名称很长"
    assert retention_notice(long_name, today_status) == [
        f"🟠 {long_name}",
        "   今日到期（12-15）",
    ]
    assert zero_notice("包子", "2026-12-20") == [
        "🌱 包子 新户流量 0",
        "   12-20 前核实分享率流量",
    ]


def test_access_in_scheduler_thread():
    oper = SiteOper()
    domain = "report-test.invalid"
    oper.success(domain, 1)
    assert access_records(oper)[domain][0] is True
    oper.fail(domain)
    assert access_records(oper)[domain][0] is False
