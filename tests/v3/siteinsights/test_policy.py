from datetime import date, timedelta
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from app.plugins import siteinsights as plugin
from app.plugins.siteinsights.clock import plugin_now
from app.plugins.siteinsights.official import Evidence, Official
from app.plugins.siteinsights.policy import RuleCache, assess
from app.plugins.siteinsights.retention import RuleRefreshRequest, fingerprint
from app.plugins.siteinsights.retention_profile import ProfileResult
from app.plugins.siteinsights.statistics import Preferences, Site, Snapshot

TODAY = date(2026, 12, 15)
REQUEST = RuleRefreshRequest(site_id="1")


def rules(**changes):
    return Official(
        normal_days=60,
        parked_days=200,
        exempt_min_level="Nexus Master",
        parked_exempt_min_level="Extreme User",
        zero_days=7,
        sources=[Evidence(title="站规", url="https://one.invalid/rules.php")],
        **changes,
    )


def station(level="User"):
    site = Site(id="1", name="一站")
    site._policy_key = fingerprint(site.id, "one.invalid")
    site._account = "account-1"
    site._userid = "42"
    site._retention_level = level
    site._community_levels = ["User"]
    return site


@pytest.mark.parametrize(
    "level,parked,expected",
    [
        ("User", "no", 60),
        ("User", "yes", 200),
        ("Extreme User", "", 60),
        ("Extreme User", "no", 60),
        ("Extreme User", "yes", None),
        ("Nexus Master", "", None),
        ("", "no", 60),
        ("Unknown Rank", "yes", 200),
    ],
)
def test_condition_matrix(level, parked, expected):
    cache = RuleCache(rules=rules(), verified=TODAY)
    record = {
        "manual": TODAY.isoformat(),
        "parked": parked,
        "parked_at": TODAY.isoformat(),
    }
    status = assess(
        station(level), TODAY, Preferences(retention_community=True), record, cache
    )
    assert status.remaining == expected
    assert (status.state == "exempt") == (expected is None)
    assert status.policy_source == "站点官方规则"


def test_conservative_precedence_freshness_and_privacy():
    official = rules(levels=["User", "Extreme User", "Insane User", "Nexus Master"])
    cache = RuleCache(rules=official, verified=TODAY)
    site = station("Insane User")
    record = {
        "profile": TODAY.isoformat(),
        "parked": "yes",
        "parked_at": TODAY.isoformat(),
    }

    def status(**cfg):
        return assess(site, TODAY, Preferences(**cfg), record, cache)

    assert status().state == "exempt"
    assert status(retention_rules={"1": {"days": 15}}).days == 15
    assert (
        status(retention_rules={"1": {"days": 15, "periods": {"Insane User": 9}}}).days
        == 9
    )
    official.conflict = True
    assert status().state != "exempt" and "冲突" in status().policy_note
    assert status(retention_rules={"1": {"exempt": ["Insane User"]}}).state == "exempt"
    official.conflict = False
    record["parked_at"] = (TODAY - timedelta(days=1)).isoformat()
    assert status().days == 60 and status().parked is None
    assert "one.invalid" not in status(privacy=True).model_dump_json()
    cache.update(None, TODAY)
    assert status().days == 30 and status().official == official
    assert "读取失败" in status().policy_note
    cache.update(Official(normal_days=12), TODAY)
    assert status().days == 12 and "变更" in status().policy_note


def test_failed_check_preserves_old_rules_and_hides_diagnostic_in_privacy():
    previous = TODAY - timedelta(days=1)
    old = rules()
    cache = RuleCache.load({"rules": old.model_dump(), "verified": previous})
    assert cache.failure_reason == ""
    reason = "保号公告读取失败（HTTP 403，访问被拒绝）"
    cache.update(None, TODAY, reason=reason)
    cache = RuleCache.load(cache.model_dump(mode="json"))
    assert cache.failed and cache.failure_reason == reason
    assert (
        cache.rules == old and cache.verified == previous and cache.attempted == TODAY
    )
    site = station("Nexus Master")
    site._community_levels = ["Nexus Master"]

    def status(**cfg):
        return assess(
            site, TODAY, Preferences(retention_community=True, **cfg), {}, cache
        )

    assert status().state != "exempt" and status().days == 30
    assert reason in status().policy_note and "已保留" in status().policy_note
    private = status(privacy=True)
    assert "读取失败" in private.policy_note and "403" not in private.model_dump_json()
    assert status(retention_rules={"1": {"exempt": ["Nexus Master"]}}).state == "exempt"
    cache.update(old, TODAY)
    assert not cache.failed and not cache.failure_reason and cache.verified == TODAY
    assert status().state == "exempt" and reason not in status().policy_note


@pytest.mark.parametrize(
    "value", [None, ["private"], "站规读取失败（https://private.invalid/）"]
)
def test_untrusted_reason_cannot_drop_rules_or_leak(value):
    cache = RuleCache.load(
        {"rules": rules().model_dump(), "failed": True, "failure_reason": value}
    )
    assert cache.rules == rules() and not cache.failure_reason
    cache.update(None, TODAY, reason=value)
    assert (
        cache.failed
        and not cache.failure_reason
        and "private" not in cache.model_dump_json()
    )


@pytest.mark.parametrize("source", ["官方", "社区", "首次失败回退社区"])
def test_unmatched_custom_exemption_blocks_fallback_without_custom_period(source):
    cache = RuleCache()
    if source == "官方":
        cache.update(Official(exempt_min_level="User"), TODAY)
    elif source == "首次失败回退社区":
        cache.update(None, TODAY, reason="未识别到有效保号条款")

    def status(exempt):
        cfg = Preferences(
            retention_community=True, retention_rules={"1": {"exempt": exempt}}
        )
        return assess(station(), TODAY, cfg, {}, cache)

    automatic = status([])
    assert automatic.state == "exempt"
    assert automatic.policy_source == (
        "站点官方规则" if source == "官方" else "社区等级建议"
    )
    assert status(["VIP"]).state != "exempt"
    assert status(["User"]).policy_source == "自定义豁免"


@pytest.fixture
def runtime(monkeypatch):
    instance = plugin.SiteInsights()
    instance.init_plugin({"retention": True})
    store = {}
    site = station()
    data = Snapshot(today=TODAY.isoformat(), sites=[site])
    host = SimpleNamespace(is_active=True, domain="one.invalid")
    read = Mock(return_value=rules())
    monkeypatch.setattr(plugin, "SiteOper", lambda: SimpleNamespace(get=lambda _: host))
    monkeypatch.setattr(plugin, "read_official", read)
    monkeypatch.setattr(plugin, "collect", lambda *_: data)
    monkeypatch.setattr(
        instance, "get_data", lambda key, plugin_id=None: store.get(key)
    )
    monkeypatch.setattr(
        instance, "save_data", lambda key, value: store.__setitem__(key, value)
    )
    monkeypatch.setattr(instance, "post_message", Mock())
    monkeypatch.setattr(
        instance, "_read_site_profile", Mock(return_value=ProfileResult())
    )
    return instance, data, read, store


def run(instance):
    (job,) = instance.get_service()
    job["func"](**job["func_kwargs"])


def test_default_collection_without_notifications_and_manual_refresh(runtime):
    instance, data, read, store = runtime
    assert instance.get_state() and "retention_official" not in instance.get_form()[1]
    instance.snapshot(None)
    read.assert_not_called()
    run(instance)
    run(instance)
    read.assert_called_once()
    assert instance.snapshot(None).sites[0].retention.days == 60
    assert not instance.refresh_login(None, REQUEST).saved
    read.assert_called_once()
    read.return_value = None
    assert not instance.refresh_rules(None, REQUEST).saved
    assert instance.snapshot(None).sites[0].retention.official.normal_days == 60
    assert "retention-dates" not in store
    data.today = (TODAY + timedelta(days=1)).isoformat()
    read.return_value = Official(normal_days=14)
    run(instance)
    assert instance.snapshot(None).sites[0].retention.days == 14
    instance.post_message.assert_not_called()
    assert read.call_count == 3


def test_account_isolated_parking_and_zero_notice(runtime):
    instance, data, _, _ = runtime
    instance.init_plugin({"retention": True, "retention_notify": True})
    today = plugin_now().date()
    data.today = today.isoformat()
    site = data.sites[0]
    site._retention_level = "Extreme User"
    site._zero_since = data.today
    instance._read_site_profile.return_value = ProfileResult(day=today, parked=True)
    assert instance.refresh_login(None, REQUEST).saved
    assert instance.snapshot(None).sites[0].retention.state == "exempt"
    run(instance)
    run(instance)
    instance.post_message.assert_called_once()
    assert "新户流量 0" in instance.post_message.call_args.kwargs["text"]
    due = (today + timedelta(days=7)).strftime("%m-%d")
    assert f"{due} 前核实分享率流量" in instance.post_message.call_args.kwargs["text"]
    site._account = "changed"
    status = instance.snapshot(None).sites[0].retention
    assert status.parked is None and status.days == 60 and not status.last
    site._policy_key = fingerprint(site.id, "other.invalid")
    assert instance.snapshot(None).sites[0].retention.official is None


def test_auto_refresh_without_account_respects_daily_cache(runtime):
    instance, data, read, _ = runtime
    data.sites[0]._account = ""
    auto = RuleRefreshRequest(site_id="1", automatic=True)
    assert instance.refresh_rules(None, auto).saved
    instance.refresh_rules(None, auto)
    run(instance)
    read.assert_called_once()
    assert instance.refresh_rules(None, REQUEST).saved
    assert read.call_count == 2
    status = instance.snapshot(None).sites[0].retention
    assert status.state == "pending" and status.days == 60


def test_paused_reload_and_stop_do_not_write(runtime):
    instance, _, read, store = runtime
    for cfg in ({"excluded": ["1"]}, {"retention_rules": {"1": {"enabled": False}}}):
        instance.init_plugin({"retention": True, **cfg})
        run(instance)
        assert not instance.refresh_rules(None, REQUEST).saved
    read.assert_not_called()
    instance.init_plugin({"retention": True})
    read.side_effect = lambda _: instance.init_plugin({"retention": True}) or rules()
    assert not instance.refresh_rules(None, REQUEST).saved
    instance.stop_service()
    assert not instance.refresh_rules(None, REQUEST).saved
    assert not store
