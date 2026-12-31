from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest
from app.plugins.siteinsights import SiteInsights
from app.plugins.siteinsights import monitor as mon
from app.plugins.siteinsights import statistics as stats

NOW = datetime(2026, 12, 30, 17, 0, 0, tzinfo=UTC)

CARD = """
<a class="card-link" href="https://www.colapt.com" data-year="2026" data-status="online"
   data-type="internal" data-anniversary="no" data-search="colapt可乐">
  <div class="card" data-opentime="2026-10-11" data-closetime="未知">
    <div class="status-strip" title="运行中"></div>
    <div class="card-title">ColaPT - 可乐</div>
    <div class="anniversary-badge">站庆 285 天</div>
    <div class="duration-badge">存活 80 天</div>
  </div>
</a>
<a class="card-link" href="https://pt.cdy.pics" data-year="2026" data-status="closed"
   data-type="internal" data-anniversary="no">
  <div class="card" data-opentime="2026-03-30" data-closetime="2026-08-17">
    <div class="status-strip" title="已关站"></div>
    <div class="card-title">CDY - 传道院</div>
    <div class="anniversary-badge">已死亡 135 天</div>
    <div class="duration-badge">存活 140 天</div>
  </div>
</a>
<a class="card-link" href="https://naturept.top/" data-year="2025" data-status="down"
   data-type="external" data-anniversary="yes">
  <div class="card" data-opentime="2025-09-03" data-closetime="未知">
    <div class="status-strip" title="故障中"></div>
    <div class="card-title">ZRPT - 自然</div>
    <div class="anniversary-badge">站庆 247 天</div>
    <div class="duration-badge">存活 1 年 118 天</div>
  </div>
</a>
"""


def test_parse_html_extracts_monitor_fields():
    snap = mon.parse_html(CARD, "https://savept.icu/", "2026-12-30 17:00:00")
    assert snap.fetched_at == "2026-12-30 17:00:00"
    assert [s.status for s in snap.sites] == ["healthy", "closed", "critical"]
    assert [s.status_text for s in snap.sites] == ["运行中", "已关站", "故障中"]
    cola, cdy, zrpt = snap.sites
    assert cola.name == "ColaPT - 可乐"
    assert cola.domain == "colapt.com" and cola.aliases == ["colapt.com"]
    assert cola.site_type == "内站" and cola.year == "2026"
    assert cola.open_time == "2026-10-11" and cola.close_time == ""
    assert cola.duration_text == "存活 80 天"
    assert cola.anniversary_text == "站庆 285 天"
    assert cdy.close_time == "2026-08-17" and cdy.anniversary_text == "已死亡 135 天"
    assert zrpt.site_type == "外站" and zrpt.domain == "naturept.top"
    assert zrpt.close_time == ""


def test_parse_html_rejects_unrecognized_page():
    with pytest.raises(mon.MonitorError):
        mon.parse_html("<html><body>changed</body></html>", "https://savept.icu/", "x")


def test_host_and_source_normalization():
    assert mon.normalize_host("https://www.PterClub.net/") == "pterclub.net"
    assert mon.normalize_host("kp.m-team.cc:443") == "kp.m-team.cc"
    assert mon.host_from_url("pt.cdy.pics") == "pt.cdy.pics"
    assert mon.normalize_source_url("") == mon.DEFAULT_SOURCE_URL
    assert mon.normalize_source_url("ftp://x") == mon.DEFAULT_SOURCE_URL
    assert (
        mon.normalize_source_url("https://mirror.example/") == "https://mirror.example/"
    )


def test_match_site_by_domain_suffix_and_name():
    snap = mon.parse_html(CARD, "https://savept.icu/", "2026-12-30 17:00:00")
    index = mon.build_index(snap.sites)
    by_name = mon.build_name_index(snap.sites)
    assert mon.match_site("colapt.com", "未知", index, by_name).name == "ColaPT - 可乐"
    assert (
        mon.match_site("www.colapt.com", "未知", index, by_name).name == "ColaPT - 可乐"
    )
    assert (
        mon.match_site("pt.naturept.top", "未知", index, by_name).name == "ZRPT - 自然"
    )
    assert (
        mon.match_site("unknown.example", "传道院", index, by_name).name
        == "CDY - 传道院"
    )
    assert mon.match_site("unknown.example", "不存在", index, by_name) is None


def test_match_site_by_core_domain_label():
    agsv = mon.MonitorSite(
        name="AGSV - 末日",
        domain="pt.agsvpt.cn",
        aliases=["pt.agsvpt.cn"],
        status="healthy",
        status_text="运行中",
    )
    other = mon.MonitorSite(
        name="Other - 其他",
        domain="pt.example.org",
        aliases=["pt.example.org"],
        status="healthy",
        status_text="运行中",
    )
    sites = [agsv, other]
    index = mon.build_index(sites)
    by_name = mon.build_name_index(sites)
    # agsvpt.com 与 pt.agsvpt.cn 子域与后缀不同，按主域标签兜底匹配。
    assert mon.match_site("www.agsvpt.com", "AGSVPT", index, by_name) is agsv
    assert mon.match_site("agsvpt.com", "AGSVPT", index, by_name) is agsv
    assert mon.match_site("pt.agsvpt.cn", "AGSVPT", index, by_name) is agsv
    # 主域标签过短或不同时不误匹配。
    assert mon.match_site("ab.com", "未知", index, by_name) is None
    assert mon.match_site("agsvptx.com", "未知", index, by_name) is None


def test_snapshot_due_respects_interval():
    snap = mon.MonitorSnapshot(fetched_at="2026-12-30 08:00:00")
    assert not mon.snapshot_due(snap, 12, NOW)
    assert mon.snapshot_due(snap, 12, NOW + timedelta(hours=4))
    assert mon.snapshot_due(None, 12, NOW)
    assert mon.snapshot_due(mon.MonitorSnapshot(fetched_at="bad"), 12, NOW)


def test_fetch_snapshot_success_and_errors(monkeypatch):
    class Fake:
        def __init__(self, **kwargs):
            self.kwargs = kwargs

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def close(self):
            return None

        def get_res(self, **kwargs):
            return SimpleNamespace(status_code=200)

    monkeypatch.setattr(mon, "RequestUtils", Fake)
    monkeypatch.setattr(
        mon.RequestUtils,
        "get_decoded_html_content",
        staticmethod(lambda res: CARD),
        raising=False,
    )
    snap = mon.fetch_snapshot("https://savept.icu/", now=NOW)
    assert len(snap.sites) == 3 and snap.fetched_at == "2026-12-30 17:00:00"

    class Bad(Fake):
        def get_res(self, **kwargs):
            return SimpleNamespace(status_code=403)

    monkeypatch.setattr(mon, "RequestUtils", Bad)
    with pytest.raises(mon.MonitorError, match="HTTP 403"):
        mon.fetch_snapshot("https://savept.icu/", now=NOW)

    class Boom(Fake):
        def get_res(self, **kwargs):
            raise RuntimeError("secret-proxy-token")

    monkeypatch.setattr(mon, "RequestUtils", Boom)
    with pytest.raises(mon.MonitorError) as excinfo:
        mon.fetch_snapshot("https://savept.icu/", now=NOW)
    assert "secret-proxy-token" not in str(excinfo.value)


def test_preferences_monitor_defaults_and_url():
    cfg = stats.Preferences()
    assert cfg.monitor_enabled is True
    assert cfg.monitor_url == "https://savept.icu/"
    assert cfg.monitor_interval_hours == 12
    assert stats.Preferences(monitor_url="bad").monitor_url == "https://savept.icu/"
    assert (
        stats.Preferences(monitor_url=" https://mirror.example/ ").monitor_url
        == "https://mirror.example/"
    )


def _snapshot_with_sites():
    site = stats.Site(id="1", name="可乐PT", url="https://www.colapt.com/")
    site._domain = "colapt.com"
    other = stats.Site(id="2", name="未知站", url="https://unknown.example/")
    other._domain = "unknown.example"
    return stats.Snapshot(today="2026-12-30", sites=[site, other])


def test_plugin_applies_cached_monitor_and_meta(monkeypatch):
    instance = SiteInsights()
    instance.init_plugin({})
    try:
        snap = mon.parse_html(CARD, "https://savept.icu/", "2026-12-30 16:00:00")
        instance.save_data(key=mon.MONITOR_CACHE_KEY, value=snap.model_dump())
        instance._monitor_loaded = False
        data = _snapshot_with_sites()
        cfg = stats.Preferences(monitor_interval_hours=12)
        instance._apply_monitor(data, cfg)
        assert data.sites[0].monitor is not None
        assert data.sites[0].monitor.status == "healthy"
        assert data.sites[0].monitor.open_time == "2026-10-11"
        assert data.sites[1].monitor is None
        assert data.monitor is not None
        assert data.monitor.enabled and data.monitor.matched == 1
        assert (
            data.monitor.total == 3 and data.monitor.fetched_at == "2026-12-30 16:00:00"
        )

        disabled = _snapshot_with_sites()
        instance._apply_monitor(disabled, stats.Preferences(monitor_enabled=False))
        assert disabled.monitor is not None and disabled.monitor.enabled is False
        assert all(site.monitor is None for site in disabled.sites)
    finally:
        instance.del_data(key=mon.MONITOR_CACHE_KEY)


def test_plugin_refresh_monitor_caches_and_falls_back(monkeypatch):
    instance = SiteInsights()
    instance.init_plugin({"enabled": True})
    snap = mon.parse_html(CARD, "https://savept.icu/", "2026-12-30 16:00:00")
    calls = {"n": 0}

    def fake_fetch(url, use_proxy=False, now=None):
        calls["n"] += 1
        return snap

    monkeypatch.setattr("app.plugins.siteinsights.fetch_snapshot", fake_fetch)
    try:
        result = instance.refresh_monitor(None)
        assert result.saved is True and calls["n"] == 1
        assert (
            result.meta is not None and result.meta.fetched_at == "2026-12-30 16:00:00"
        )
        assert instance.monitor_meta(None).total == 3

        def fail(*args, **kwargs):
            raise mon.MonitorError("HTTP 503")

        monkeypatch.setattr("app.plugins.siteinsights.fetch_snapshot", fail)
        failed = instance.refresh_monitor(None)
        assert failed.saved is False and "HTTP 503" in failed.message
        assert (
            failed.meta is not None and failed.meta.fetched_at == "2026-12-30 16:00:00"
        )
        assert "失败" in failed.meta.warning
    finally:
        instance.del_data(key=mon.MONITOR_CACHE_KEY)


def test_plugin_registers_monitor_service_when_enabled(monkeypatch):
    instance = SiteInsights()
    instance.init_plugin({"enabled": True, "monitor_interval_hours": 6})
    services = instance.get_service()
    ids = [item["id"] for item in services]
    assert "SiteInsights.monitor" in ids
    monitor_service = next(
        item for item in services if item["id"] == "SiteInsights.monitor"
    )
    assert monitor_service["kwargs"]["hours"] == 6

    off = SiteInsights()
    off.init_plugin({"enabled": True, "monitor_enabled": False})
    assert "SiteInsights.monitor" not in [item["id"] for item in off.get_service()]


def test_plugin_scheduled_refresh_checks_monitor(monkeypatch):
    instance = SiteInsights()
    instance.init_plugin({"enabled": True})
    kicked = []
    monkeypatch.setattr(
        instance, "_maybe_refresh_monitor", lambda cfg, gen: kicked.append((cfg, gen))
    )
    monkeypatch.setattr(
        instance, "start_refresh", lambda body: SimpleNamespace(started=False, total=0)
    )
    instance._scheduled_refresh(instance._generation)
    assert kicked and kicked[0][1] == instance._generation
