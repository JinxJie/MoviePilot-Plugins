from datetime import date, datetime, timedelta
from unittest.mock import Mock

from app.db.oper.site import SiteOper
from app.plugins import siteinsights as plugin
from app.plugins.siteinsights import SiteInsights, report
from app.plugins.siteinsights.attendance import Attendance
from app.plugins.siteinsights.reports import previous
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
        "今日签到 1/3 站 · 未确认 1 站",
        "未签到 · 乙",
        "在线率 50.0%（1/2）· 未知 1 站",
        "访问失败 · 甲",
        "综合分享率  1.20",
        "做种数量  26（+2）",
        "做种体积  4.00 KiB（-1.00 KiB）",
        "魔力值净收益  +15",
        "较昨日 · 上传 +100.0%（2站） · 下载 +10.00 B（2站）",
        "净上传 +20.00 B（2站） · 魔力值 +10（2站）",
        "上传排行\n1. 甲  40.00 B",
        "魔力值净收益排行\n1. 乙  +25",
    ]:
        assert line in body, body
    assert "丙" not in body and "2. 乙" not in body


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
        "综合分享率  —",
        "较昨日 · 上传 — · 下载 —",
        "做种数量  —",
        "魔力值净收益  —",
        "在线率 —",
        "未确认 2 站",
    ]:
        assert line in body
    assert "排行" not in body and "未签到 ·" not in body and "访问失败 ·" not in body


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
    assert "较上月 · 上传 +6.9%" in body
    assert "魔力值净收益  +31" in body and "综合分享率  4.00" in body
    assert "做种数量  59（+31）" in body and "今日状态 · 2024-04-01" in body
    assert "较上周 · 上传 +0.0%" in report(data, date(2024, 3, 25), end, 2)
    data.sites[0].history.pop(5)
    assert "较上月 · 上传 —" in report(data, start, end, 2)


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
    clock = Mock()
    clock.now.return_value.astimezone.return_value = datetime.fromisoformat(
        "2024-04-01T23:30:00+08:00"
    )
    monkeypatch.setattr(plugin, "datetime", clock)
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
    assert collect.call_args.args[1] == 61
    assert check.call_count == 3
    read.assert_called_once_with(key="签到-2024-04-01", plugin_id="AutoSignIn")
    assert send.call_count == 3
    for call, label in zip(send.call_args_list, ["昨日", "上周", "上月"], strict=True):
        body = call.kwargs["text"]
        assert f"较{label}" in body and "今日签到 2/3 站" in body
        assert "未签到 · 站点 2" in body and "机密站名" not in body
    instance.init_plugin({"enabled": True, "daily": False, "warn": True})
    (job,) = instance.get_service()
    job["func"](**job["func_kwargs"])
    assert check.call_count == 3 and send.call_count == 3


def test_access_in_scheduler_thread():
    oper = SiteOper()
    domain = "report-test.invalid"
    oper.success(domain, 1)
    assert access_records(oper)[domain][0] is True
    oper.fail(domain)
    assert access_records(oper)[domain][0] is False
