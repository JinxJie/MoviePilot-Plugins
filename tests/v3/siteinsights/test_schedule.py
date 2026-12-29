from datetime import datetime
from unittest.mock import Mock

from app.plugins import siteinsights as plugin
from app.plugins.siteinsights import SiteInsights
from app.plugins.siteinsights.statistics import Site, Snapshot
from app.schemas.types import MessageType


def test_cron_trigger():
    instance = SiteInsights()
    cfg = {"enabled": True}
    instance.init_plugin(cfg)
    defaults = instance.preferences(None)
    assert defaults.cron == "0 */12 * * *"
    assert defaults.notify and defaults.daily
    assert not defaults.weekly and not defaults.monthly and not defaults.warn
    job = next(
        item for item in instance.get_service() if item["id"] == "SiteInsights.digest"
    )
    assert job["id"] == "SiteInsights.digest"
    now = datetime.fromisoformat("2026-12-14T08:01:00").replace(
        tzinfo=job["trigger"].timezone
    )
    noon = now.replace(hour=12, minute=0)
    midnight = noon.replace(day=15, hour=0)
    assert job["trigger"].get_next_fire_time(None, now) == noon
    assert job["trigger"].get_next_fire_time(noon, noon) == midnight
    assert job["trigger"].get_next_fire_time(midnight, midnight) == midnight.replace(
        hour=12
    )
    instance.init_plugin({**cfg, "cron": "*/15 8-18 * * mon-fri"})
    job = next(
        item for item in instance.get_service() if item["id"] == "SiteInsights.digest"
    )
    assert job["trigger"].get_next_fire_time(None, now) == now.replace(minute=15)
    for extra in [
        {"cron": ""},
        {"cron": "0 0 0 * * *"},
        {"cron": "60 23 * * *"},
        {"notify": False},
        {"daily": False},
    ]:
        instance.init_plugin({**cfg, **extra})
        assert not any(
            item["id"] == "SiteInsights.digest" for item in instance.get_service()
        )


def test_report_and_warning_use_host_routing(monkeypatch):
    instance = SiteInsights()
    cfg = {"enabled": True, "daily": True, "warn": True}
    instance.init_plugin(cfg)
    data = Snapshot(
        today="2026-12-14", sites=[Site(id="1", name="A", alerts=["数据过期"])]
    )
    collect = Mock(return_value=data)
    monkeypatch.setattr(plugin, "collect", collect)
    monkeypatch.setattr(instance, "_supplement_signins", Mock())
    send = Mock()
    monkeypatch.setattr(instance, "post_message", send)
    job = next(
        item for item in instance.get_service() if item["id"] == "SiteInsights.digest"
    )
    job["func"](**job["func_kwargs"])
    assert send.call_count == 2
    for call in send.call_args_list:
        assert set(call.kwargs) == {"mtype", "title", "text"}
        assert call.kwargs["mtype"] is MessageType.Plugin
    instance.init_plugin({**cfg, "notify": False})
    job["func"](**job["func_kwargs"])
    instance._digest(instance._generation)
    assert send.call_count == 2 and collect.call_count == 1


def test_background_refresh_service_interval_and_trigger(monkeypatch):
    instance = SiteInsights()
    instance.init_plugin({"enabled": True})
    jobs = instance.get_service()
    refresh = next(item for item in jobs if item["id"] == "SiteInsights.refresh")
    assert refresh["trigger"] == "interval"
    assert refresh["kwargs"]["minutes"] == 60
    assert refresh["kwargs"]["coalesce"] is True
    assert refresh["kwargs"]["max_instances"] == 1
    instance.init_plugin({"enabled": True, "refresh_interval_minutes": 15})
    refresh = next(
        item for item in instance.get_service() if item["id"] == "SiteInsights.refresh"
    )
    assert refresh["kwargs"]["minutes"] == 15

    calls = []
    monkeypatch.setattr(
        instance,
        "start_refresh",
        lambda body: (
            calls.append(body)
            or plugin.RefreshStatus(started=True, running=True, total=3)
        ),
    )
    refresh["func"](**refresh["func_kwargs"])
    assert len(calls) == 1 and calls[0].force is True

    # 仅开启保号（未开启定时报告）也应注册后台刷新；全部功能关闭时不注册。
    instance.init_plugin({"retention": True})
    assert any(item["id"] == "SiteInsights.refresh" for item in instance.get_service())
    instance.init_plugin({})
    assert not any(
        item["id"] == "SiteInsights.refresh" for item in instance.get_service()
    )
    instance.init_plugin({"enabled": True})
    stale = next(
        item for item in instance.get_service() if item["id"] == "SiteInsights.refresh"
    )
    instance.init_plugin({"enabled": True})
    stale["func"](**stale["func_kwargs"])
    assert len(calls) == 1
