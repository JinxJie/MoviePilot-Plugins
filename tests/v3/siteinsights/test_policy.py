from datetime import date, timedelta
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from app.plugins import siteinsights as plugin
from app.plugins.siteinsights.clock import plugin_now
from app.plugins.siteinsights.official import Evidence, Official
from app.plugins.siteinsights.policy import RuleCache, assess, save_profile
from app.plugins.siteinsights.retention import RuleRefreshRequest, fingerprint
from app.plugins.siteinsights.retention_profile import ProfileResult
from app.plugins.siteinsights.statistics import Preferences, Site, Snapshot

TODAY = date(2026, 12, 15)
REQUEST = RuleRefreshRequest(site_id="1")


def rules(**changes):
    return Official(
        normal_days=60,
        exempt_min_level="Nexus Master",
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


def profile(days_ago: int) -> dict[str, str]:
    return {"profile": (TODAY - timedelta(days=days_ago)).isoformat()}


@pytest.mark.parametrize(
    "level,expected_state,expected_elapsed",
    [
        ("User", "overdue", 25),
        ("Extreme User", "overdue", 25),
        ("Nexus Master", "exempt", None),
        ("", "overdue", 25),
        ("Unknown Rank", "overdue", 25),
    ],
)
def test_condition_matrix(level, expected_state, expected_elapsed):
    cache = RuleCache(rules=rules(), verified=TODAY)
    record = {**profile(25), "parked": "yes", "parked_at": TODAY.isoformat()}
    status = assess(
        station(level), TODAY, Preferences(retention_community=True), record, cache
    )
    assert status.state == expected_state
    assert status.elapsed == expected_elapsed
    assert status.policy_source == "站点官方规则"


def test_api_only_site_pending_reason_mentions_api_limit():
    cache = RuleCache(rules=rules(), verified=TODAY)
    site = station()
    site._domain = "sunnypt.top"
    status = assess(site, TODAY, Preferences(retention_community=True), {}, cache)
    assert status.state == "pending"
    assert "仅支持 API Key" in status.reason


@pytest.mark.parametrize(
    "days_ago,threshold,expected",
    [(19, 20, "ok"), (20, 20, "overdue"), (25, 30, "ok"), (30, 30, "overdue")],
)
def test_notify_threshold_boundary(days_ago, threshold, expected):
    cache = RuleCache(rules=rules(), verified=TODAY)
    cfg = Preferences(retention_notify_days=threshold)
    status = assess(station(), TODAY, cfg, profile(days_ago), cache)
    assert status.state == expected
    assert status.elapsed == days_ago and status.threshold == threshold
    assert status.label == f"未保号 · 距上次动向已过 {days_ago} 天"


def test_missing_profile_date_is_pending_and_ignores_manual_override():
    cache = RuleCache(rules=rules(), verified=TODAY)
    record = {"manual": TODAY.isoformat(), "profile_at": TODAY.isoformat()}
    status = assess(station(), TODAY, Preferences(), record, cache)
    assert status.state == "pending" and status.elapsed is None
    assert "最近动向" in status.reason


def test_conservative_precedence_freshness_and_privacy():
    official = rules(levels=["User", "Extreme User", "Insane User", "Nexus Master"])
    cache = RuleCache(rules=official, verified=TODAY)
    site = station("Nexus Master")
    site._community_levels = ["Insane User"]
    record = profile(25)

    def status(**cfg):
        return assess(site, TODAY, Preferences(**cfg), record, cache)

    assert status().state == "exempt"
    assert status(retention_notify_days=30).threshold == 30
    site._retention_level = "Insane User"
    assert status().state == "overdue"
    assert status(retention_notify_days=30).state == "ok"
    assert status(retention_rules={"1": {"exempt": ["Insane User"]}}).state == "exempt"
    assert status(retention_rules={"1": {"exempt": ["User"]}}).state == "overdue"
    official.conflict = True
    assert status().state != "exempt" and "冲突" in status().policy_note
    assert status(retention_rules={"1": {"exempt": ["Insane User"]}}).state == "exempt"
    official.conflict = False
    assert "one.invalid" not in status(privacy=True).model_dump_json()
    cache.update(None, TODAY, reason="读取失败")
    assert status().state != "exempt" and "读取失败" in status().policy_note
    assert "已保留" in status().policy_note
    assert status(privacy=True).official is None
    assert "读取失败" in status(privacy=True).policy_note
    cache.update(Official(normal_days=12), TODAY)
    assert "变更" in status().policy_note


def test_save_profile_keeps_baseline_for_self_induced_refresh():
    record = {"profile": "2026-12-10", "profile_at": "2026-12-10 08:00:00"}
    checked = "2026-12-15T13:00:00+08:00"
    # 站点在插件读取个人中心时把最近动向刷新为当前时间，应保留此前真实基线。
    result = ProfileResult(day=TODAY, at="2026-12-15 13:00:01")
    assert save_profile(record, result, checked) is False
    assert record["profile"] == "2026-12-10"
    assert record["profile_checked_at"] == checked
    # 更早的日期不会覆盖基线。
    older = ProfileResult(day=date(2026, 12, 9), at="2026-12-09 08:00:00")
    assert save_profile(record, older, checked) is False
    assert record["profile"] == "2026-12-10"
    # 与上次核验时间相邻的最近动向同样视为自访问。
    record = {"profile": "2026-12-10", "profile_checked_at": "2026-12-15 12:00:00"}
    adjacent = ProfileResult(day=TODAY, at="2026-12-15 12:00:30")
    assert save_profile(record, adjacent, checked) is False
    assert record["profile"] == "2026-12-10"
    # 真实的更晚日期会推进基线。
    real = ProfileResult(day=date(2026, 12, 14), at="2026-12-14 20:00:00")
    record = {"profile": "2026-12-10", "profile_checked_at": "2026-12-15 09:00:00"}
    assert save_profile(record, real, checked) is True
    assert record["profile"] == "2026-12-14"
    assert record["profile_at"] == "2026-12-14 20:00:00"
    assert "manual" not in record and "signin" not in record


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
    record = profile(10)

    def status(**cfg):
        return assess(
            site, TODAY, Preferences(retention_community=True, **cfg), record, cache
        )

    assert status().state == "ok" and status().elapsed == 10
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
    monkeypatch.setattr(instance, "chain", None)
    store = {}
    site = station()
    data = Snapshot(today=TODAY.isoformat(), sites=[site])
    host = SimpleNamespace(
        id=1,
        is_active=True,
        domain="one.invalid",
        name="一站",
        url="https://one.invalid/",
    )
    read = Mock(return_value=rules())
    fixed = plugin_now().replace(
        year=2026, month=12, day=15, hour=13, minute=0, second=0, microsecond=0
    )
    monkeypatch.setattr(plugin, "plugin_now", lambda: fixed)
    monkeypatch.setattr(
        plugin,
        "SiteOper",
        lambda: SimpleNamespace(get=lambda _: host, list_active=lambda: [host]),
    )
    monkeypatch.setattr(plugin, "read_official", read)
    monkeypatch.setattr(plugin, "collect", lambda *_: data)
    monkeypatch.setattr(
        plugin,
        "collect_site",
        lambda cfg, sid, days=1, now=None: (
            data.sites[0] if str(sid) == data.sites[0].id else None
        ),
    )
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
    monkeypatch.setattr(instance, "_refresh_host_userdata", Mock(return_value=True))
    return instance, data, read, store


def run(instance):
    (job,) = instance.get_service()
    job["func"](**job["func_kwargs"])


def test_limit_rules_endpoint_and_cache(runtime):
    instance, _, read, store = runtime
    read.return_value = Official(
        normal_days=30,
        sources=[],
        limit_sources=[
            Evidence(
                title="站规",
                url="https://one.invalid/rules.php",
                quotes=["盒子限速 100 MiB/s，72小时内上传量不超过3倍种子体积。"],
            )
        ],
    )
    assert instance.refresh_rules(None, REQUEST).saved
    stored = store["limit-rules"]["1"]
    assert stored["site_name"] == "一站"
    assert stored["domain"] == "one.invalid"
    assert stored["sources"][0]["quotes"] == [
        "盒子限速 100 MiB/s，72小时内上传量不超过3倍种子体积。"
    ]
    assert stored["parsed"]["limit72h"] == "3倍种子体积限制"
    assert stored["parsed"]["user"] == ""
    result = instance.limit_rules(None)
    assert [entry.site_name for entry in result.entries] == ["一站"]
    assert result.entries[0].sources[0].url.endswith("rules.php")
    assert result.entries[0].parsed.limit72h == "3倍种子体积限制"
    assert stored["safety_sources"] == []
    read.return_value = Official(
        normal_days=30,
        safety_sources=[
            Evidence(
                title="站规",
                url="https://one.invalid/rules.php",
                quotes=["本站全站开启 H&R，下载完成后需做种满足指定小时数。"],
            )
        ],
    )
    assert instance.refresh_rules(None, REQUEST).saved
    result = instance.limit_rules(None)
    assert result.entries[0].safety_sources[0].quotes == [
        "本站全站开启 H&R，下载完成后需做种满足指定小时数。"
    ]
    instance.init_plugin({"retention": True, "privacy": True})
    assert instance.limit_rules(None).entries == []


def test_default_collection_without_notifications_and_manual_refresh(
    runtime, monkeypatch
):
    instance, data, read, store = runtime
    assert instance.get_state() and "retention_official" not in instance.get_form()[1]
    instance.snapshot(None)
    read.assert_not_called()
    run(instance)
    run(instance)
    read.assert_called_once()
    instance._snapshot_cache = None
    status = instance.snapshot(None).sites[0].retention
    assert status.state == "pending" and status.official.normal_days == 60
    assert not instance.refresh_login(None, REQUEST).saved
    read.assert_called_once()
    read.return_value = None
    assert not instance.refresh_rules(None, REQUEST).saved
    instance._snapshot_cache = None
    status = instance.snapshot(None).sites[0].retention
    assert status.official.normal_days == 60 and "读取失败" in status.policy_note
    assert "retention-dates" not in store
    next_day = TODAY + timedelta(days=1)
    data.today = next_day.isoformat()
    monkeypatch.setattr(
        plugin, "plugin_now", lambda: plugin_now().replace(year=2026, month=12, day=16)
    )
    read.return_value = Official(normal_days=14)
    run(instance)
    instance._snapshot_cache = None
    status = instance.snapshot(None).sites[0].retention
    assert status.official.normal_days == 14 and "变更" in status.policy_note
    instance.post_message.assert_not_called()
    assert read.call_count == 3


def test_account_isolated_profile_and_zero_notice(runtime):
    instance, data, _, _ = runtime
    instance.init_plugin({"retention": True, "retention_notify": True})
    today = plugin.plugin_now().date()
    data.today = today.isoformat()
    site = data.sites[0]
    site._retention_level = "User"
    site._zero_since = data.today
    last = today - timedelta(days=25)
    instance._read_site_profile.return_value = ProfileResult(
        day=last, at=f"{last.isoformat()} 10:00:00"
    )
    run(instance)
    run(instance)
    instance.post_message.assert_called_once()
    text = instance.post_message.call_args.kwargs["text"]
    assert "新户流量 0" in text and "未保号" in text
    assert "距上次动向已过 25 天" in text
    due = (today + timedelta(days=7)).strftime("%m-%d")
    assert f"{due} 前核实分享率流量" in text
    assert instance._read_site_profile.call_count == 2
    assert instance.snapshot(None).sites[0].retention.state == "overdue"
    site._account = "changed"
    instance._snapshot_cache = None
    status = instance.snapshot(None).sites[0].retention
    assert status.state == "pending" and status.elapsed is None and not status.last
    site._policy_key = fingerprint(site.id, "other.invalid")
    instance._snapshot_cache = None
    assert instance.snapshot(None).sites[0].retention.official is None


def test_exempt_site_is_not_notified(runtime):
    instance, data, _, _ = runtime
    instance.init_plugin({"retention": True, "retention_notify": True})
    today = plugin.plugin_now().date()
    data.today = today.isoformat()
    site = data.sites[0]
    site._retention_level = "Nexus Master"
    last = today - timedelta(days=40)
    instance._read_site_profile.return_value = ProfileResult(
        day=last, at=f"{last.isoformat()} 10:00:00"
    )
    run(instance)
    instance.post_message.assert_not_called()
    status = instance.snapshot(None).sites[0].retention
    assert status.state == "exempt" and status.label == "已保号"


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
    assert status.state == "pending" and status.official.normal_days == 60


def test_failed_rule_check_is_not_retried_same_day_unless_forced(runtime):
    instance, _, read, _ = runtime
    instance.init_plugin({"retention": True})
    read.return_value = None
    auto = RuleRefreshRequest(site_id="1", automatic=True)
    assert not instance.refresh_rules(None, auto).saved
    assert read.call_count == 1
    # 同日自动刷新（含顶栏手动全量刷新）不再重复抓取规则。
    assert not instance.refresh_rules(None, auto).saved
    assert read.call_count == 1
    assert not instance.refresh_rules(None, RuleRefreshRequest(site_id="1")).saved
    assert read.call_count == 2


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


def test_level_alias_order_resolves_threshold_and_conflict():
    official = Official(
        exempt_min_level="Veteran User",
        exempt_levels=["Veteran User", "上校"],
        conflict=True,
        conflict_fields=["exempt_min_level"],
    )
    cache = RuleCache(rules=official, verified=TODAY)
    order = [
        ["User", "列兵"],
        ["中校", "Insane User"],
        ["上校", "Veteran User"],
        ["少将", "Extreme User"],
    ]
    status = assess(
        station("上校"),
        TODAY,
        Preferences(),
        profile(5),
        cache,
        level_order=order,
    )
    assert status.state == "exempt" and "冲突" not in status.policy_note
    lower = assess(
        station("中校"),
        TODAY,
        Preferences(),
        profile(5),
        cache,
        level_order=order,
    )
    assert lower.state == "ok"


def test_standard_nexusphp_order_fallback_without_level_list():
    cache = RuleCache(rules=Official(exempt_min_level="Veteran User"), verified=TODAY)
    high = assess(station("Ultimate User"), TODAY, Preferences(), profile(5), cache)
    low = assess(station("Elite User"), TODAY, Preferences(), profile(5), cache)
    assert high.state == "exempt" and low.state == "ok"


def test_rule_change_flag_clears_after_next_matching_check():
    cache = RuleCache()
    first = Official(normal_days=60)
    cache.update(first, TODAY)
    assert not cache.changed
    second = Official(normal_days=30)
    cache.update(second, TODAY + timedelta(days=1))
    assert cache.changed
    cache.update(second, TODAY + timedelta(days=2))
    assert not cache.changed
