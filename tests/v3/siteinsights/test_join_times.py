from datetime import UTC, datetime
from types import SimpleNamespace
from unittest.mock import Mock

from app.plugins import siteinsights as plugin
from app.plugins.siteinsights import SiteInsights
from app.plugins.siteinsights import statistics as stats

NOW = datetime(2026, 12, 23, 14, tzinfo=UTC).replace(tzinfo=None)


def _host(**kwargs):
    fields = {
        "id": 901,
        "url": "https://example.invalid/",
        "domain": "example.invalid",
        "cookie": "c=1",
        "apikey": "",
        "token": "",
        "ua": "agent",
        "proxy": False,
        "is_active": True,
    }
    return SimpleNamespace(**{**fields, **kwargs})


def test_apply_join_times_fills_missing_and_respects_privacy():
    instance = SiteInsights()
    instance.init_plugin({})
    try:
        instance.save_data(
            key="join-times",
            value={
                "901": {
                    "join_at": "2025-05-02",
                    "username": "alice",
                    "checked_at": NOW.isoformat(),
                }
            },
        )
        snapshot = stats.Snapshot(
            today="2026-12-23",
            sites=[
                stats.Site(id="901", name="A", joined="", username="alice"),
                stats.Site(id="902", name="B", joined=""),
            ],
        )
        cfg = stats.Preferences()
        instance._apply_join_times(snapshot, cfg)
        assert snapshot.sites[0].joined == "2025-05-02"
        assert snapshot.sites[1].joined == ""
        existing = stats.Site(id="901", name="A", joined="2024-01-01")
        instance._apply_join_times(existing, cfg)
        assert existing.joined == "2024-01-01"
        other = stats.Site(id="901", name="A", username="bob")
        instance._apply_join_times(other, cfg)
        assert other.joined == ""
        hidden = stats.Site(id="901", name="A")
        instance._apply_join_times(hidden, stats.Preferences(privacy=True))
        assert hidden.joined == ""
    finally:
        instance.del_data(key="join-times")


def test_backfill_prefers_api_and_reuses_cache(monkeypatch):
    instance = SiteInsights()
    instance.init_plugin({})
    try:
        api = SimpleNamespace(ok=True, join_at="2025-11-24 22:40:31")
        monkeypatch.setattr(plugin, "read_api_user", lambda *a, **k: api)
        profile = Mock()
        monkeypatch.setattr(plugin, "read_level_profile", profile)
        site = stats.Site(id="901", name="猪猪", username="alice")
        host = _host(apikey="key")
        assert (
            instance._backfill_join_time("901", host, stats.Preferences(), NOW, site)
            == "2025-11-24 22:40:31"
        )
        profile.assert_not_called()
        again = Mock()
        monkeypatch.setattr(plugin, "read_api_user", again)
        assert (
            instance._backfill_join_time("901", host, stats.Preferences(), NOW, site)
            == "2025-11-24 22:40:31"
        )
        again.assert_not_called()
        again.return_value = SimpleNamespace(ok=True, join_at="2025-11-25 00:00:00")
        assert (
            instance._backfill_join_time(
                "901", host, stats.Preferences(), NOW, site, force=True
            )
            == "2025-11-25 00:00:00"
        )
        again.assert_called_once()
    finally:
        instance.del_data(key="join-times")


def test_backfill_uses_profile_when_api_missing_and_caches_failure(monkeypatch):
    instance = SiteInsights()
    instance.init_plugin({})
    try:
        monkeypatch.setattr(plugin, "read_api_user", lambda *a, **k: None)
        profile = Mock(return_value={"join_time": "2025-11-12"})
        monkeypatch.setattr(plugin, "read_level_profile", profile)
        site = stats.Site(id="901", name="IPT", username="alice")
        host = _host(cookie="c=1")
        assert (
            instance._backfill_join_time("901", host, stats.Preferences(), NOW, site)
            == "2025-11-12"
        )
        profile.assert_called_once()
        profile.reset_mock()
        profile.return_value = {"join_time": ""}
        assert (
            instance._backfill_join_time("902", host, stats.Preferences(), NOW, site)
            == ""
        )
        profile.assert_called_once()
        profile.reset_mock()
        assert (
            instance._backfill_join_time("902", host, stats.Preferences(), NOW, site)
            == ""
        )
        profile.assert_not_called()
    finally:
        instance.del_data(key="join-times")


def test_snapshot_applies_cached_join_time(monkeypatch):
    instance = SiteInsights()
    instance.init_plugin({})
    try:
        data = stats.Snapshot(
            today="2026-12-23", sites=[stats.Site(id="901", name="A")]
        )
        monkeypatch.setattr(plugin, "collect", lambda *_args, **_kwargs: data)
        instance.save_data(
            key="join-times",
            value={
                "901": {
                    "join_at": "2025-05-02",
                    "username": "",
                    "checked_at": NOW.isoformat(),
                }
            },
        )
        result = instance.snapshot(None, days=7)
        assert result.sites[0].joined == "2025-05-02"
    finally:
        instance.del_data(key="join-times")
