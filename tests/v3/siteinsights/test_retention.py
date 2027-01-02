from concurrent.futures import ThreadPoolExecutor
from datetime import date, timedelta
from threading import Event, Thread
from time import monotonic, sleep
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from app.plugins import siteinsights as plugin
from app.plugins.siteinsights.clock import plugin_now
from app.plugins.siteinsights.official import Official
from app.plugins.siteinsights.retention import (
    RefreshRequest,
    Rule,
    evaluate,
    fingerprint,
    references,
    suggestion,
)
from app.plugins.siteinsights.retention_profile import ProfileResult
from app.plugins.siteinsights.statistics import Preferences, Site, Snapshot
from pydantic import ValidationError

TODAY = date(2026, 12, 14)
OFFICIAL = Official(normal_days=60, exempt_min_level="Nexus Master")


def fixed_now():
    return plugin_now().replace(
        year=2026, month=12, day=14, hour=9, minute=0, second=0, microsecond=0
    )


def test_references_are_suggestions_only():
    assert len(references()) == 57
    assert suggestion("WWW.HDSKY.ME").levels == ["Ultimate User", "Nexus Master"]
    assert suggestion("unknown.hdsky.me") is None
    for item in references().values():
        assert item.definition.endswith(".ts") and all(item.levels)
    assert (
        evaluate(None, TODAY, 20, "account", "Nexus Master", {}).state == "unconfigured"
    )
    for settings in (
        {"retention_notify_days": 0},
        {"retention_notify_days": 3651},
        {"refresh_interval_minutes": 0},
        {"refresh_interval_minutes": 1441},
        {"retention_time": "24:00"},
        {"retention_rules": {"1": {"enabled": "maybe"}}},
    ):
        with pytest.raises(ValidationError):
            Preferences(**settings)
    # 旧配置里的 days/periods 字段在迁移时被忽略，不再影响保号周期。
    legacy = Preferences(retention_rules={"1": {"days": 30, "periods": {"VIP": 9}}})
    assert not hasattr(legacy.retention_rules["1"], "days")
    assert Preferences().retention_notify_days == 20
    assert Preferences().refresh_interval_minutes == 60


@pytest.mark.parametrize(
    ("days_ago", "state", "label"),
    [
        (0, "ok", "未保号 · 距上次动向已过 0 天"),
        (19, "ok", "未保号 · 距上次动向已过 19 天"),
        (20, "overdue", "未保号 · 距上次动向已过 20 天"),
        (45, "overdue", "未保号 · 距上次动向已过 45 天"),
    ],
)
def test_dates_use_profile_activity_only(days_ago, state, label):
    last = (TODAY - timedelta(days=days_ago)).isoformat()
    status = evaluate(
        Rule(), TODAY, 20, "a", "User", {"profile": last, "manual": "2026-12-15"}
    )
    assert status.state == state and status.label == label
    assert status.elapsed == days_ago and status.threshold == 20
    assert status.last == last and status.source == "站点个人中心"


def test_exact_level_and_missing_profile():
    rule = Rule(exempt=["Nexus Master"])

    def check(level):
        return evaluate(rule, TODAY, 20, "a", level, {"profile": "2026-11-01"})

    assert check("  NEXUS  master ").state == "exempt"
    assert check("  NEXUS  master ").label == "已保号"
    assert check("Master").state == "overdue"
    assert check("Master").elapsed == 43
    assert check("Master").last == "2026-11-01"
    pending = evaluate(rule, TODAY, 20, "a", "", {"profile": "2026-11-01"})
    assert pending.state == "overdue" and pending.elapsed == 43
    no_profile = evaluate(rule, TODAY, 20, "a", "User", {"manual": "2026-12-15"})
    assert no_profile.state == "pending" and no_profile.elapsed is None
    future = evaluate(rule, TODAY, 20, "a", "User", {"profile": "2026-12-15"})
    assert future.state == "pending" and future.elapsed is None
    assert evaluate(rule, TODAY, 20, "", "Nexus Master", {}).state == "pending"
    assert evaluate(Rule(enabled=False), TODAY, 20, "a", "User", {}).state == "disabled"


@pytest.fixture
def harness(monkeypatch):
    cfg = {
        "retention": True,
        "retention_notify": True,
        "retention_rules": {"1": {}, "2": {}},
    }
    instance = plugin.SiteInsights()
    instance.init_plugin(cfg)
    monkeypatch.setattr(instance, "chain", None)
    storage = {}
    fixed = fixed_now()
    monkeypatch.setattr(plugin, "plugin_now", lambda: fixed)
    monkeypatch.setattr(
        instance, "get_data", lambda key, plugin_id=None: storage.get(key)
    )
    monkeypatch.setattr(
        instance, "save_data", lambda key, value: storage.__setitem__(key, value)
    )
    monkeypatch.setattr(instance, "post_message", Mock())
    sites = [
        Site(id=i, name="站点 " + i, reachable=True, checked_at="2026-12-14 10:00:00")
        for i in ("1", "2")
    ]
    for site in sites:
        site._account = "private" + site.id
        site._userid = "u" + site.id
        site._policy_key = fingerprint(site.id, f"site{site.id}.invalid")
    data = Snapshot(today=TODAY.isoformat(), sites=sites)
    hosts = {
        i: SimpleNamespace(
            id=int(i),
            is_active=True,
            domain=f"site{i}.invalid",
            name=f"站点 {i}",
            url=f"https://site{i}.invalid/",
            cookie="",
        )
        for i in ("1", "2")
    }
    monkeypatch.setattr(
        plugin,
        "SiteOper",
        lambda: SimpleNamespace(
            get=lambda sid: hosts.get(str(sid)),
            list_active=lambda: list(hosts.values()),
        ),
    )
    monkeypatch.setattr(plugin, "read_official", Mock(return_value=OFFICIAL))
    monkeypatch.setattr(plugin, "collect", lambda *_: data)
    monkeypatch.setattr(
        plugin,
        "collect_site",
        lambda cfg, sid, *a, **k: next(
            (s for s in data.sites if s.id == str(sid)), None
        ),
    )
    monkeypatch.setattr(
        instance, "_read_site_profile", Mock(return_value=ProfileResult())
    )
    monkeypatch.setattr(instance, "_refresh_host_userdata", Mock(return_value=True))
    return instance, data, storage, cfg


def trigger(instance):
    job = next(
        item
        for item in instance.get_service()
        if item["id"] == "SiteInsights.retention"
    )
    job["func"](**job["func_kwargs"])


def test_reminders_only_for_overdue_with_threshold_and_dedup(harness):
    instance, data, storage, cfg = harness
    trigger(instance)
    instance.post_message.assert_not_called()
    storage["retention-dates"] = {
        "private1": {"profile": "2026-11-17"},
        "private2": {"profile": "2026-12-10"},
    }
    trigger(instance)
    assert instance.post_message.call_count == 1
    message = instance.post_message.call_args.kwargs
    assert message["title"] == "🛡️ 站点数仓·保号提醒"
    assert "站点 1" in message["text"] and "未保号" in message["text"]
    assert "已过27天" in message["text"]
    assert "站点 2" not in message["text"]
    trigger(instance)
    assert instance.post_message.call_count == 1
    instance.init_plugin({**cfg, "retention_notify_days": 25})
    trigger(instance)
    assert instance.post_message.call_count == 2
    data.sites[0]._retention_level = "Nexus Master"
    storage["retention-dates"]["private1"] = {"profile": "2026-10-01"}
    trigger(instance)
    assert instance.post_message.call_count == 2
    data.sites[0]._retention_level = ""
    instance.init_plugin({**cfg, "retention_notify_days": 30})
    storage["retention-dates"]["private1"] = {"profile": "2026-11-01"}
    trigger(instance)
    assert instance.post_message.call_count == 3
    assert "已过43天" in instance.post_message.call_args.kwargs["text"]
    trigger(instance)
    assert instance.post_message.call_count == 3


def test_reminder_refreshes_before_sending(harness, monkeypatch):
    instance, _data, storage, cfg = harness
    storage["retention-dates"] = {"private1": {"profile": "2026-11-17"}}
    log = []

    def read_profile(site_id, userid, username, today):
        log.append((site_id, "profile"))
        return ProfileResult()

    def host_refresh(site_id, *_args):
        log.append((site_id, "host"))
        return True

    monkeypatch.setattr(instance, "_read_site_profile", read_profile)
    monkeypatch.setattr(instance, "_refresh_host_userdata", host_refresh)
    trigger(instance)
    assert instance.post_message.call_count == 1
    assert ("1", "profile") in log and ("1", "host") in log
    assert log.index(("1", "profile")) < log.index(("1", "host"))
    assert [kind for _, kind in log].count("host") == 2
    instance.init_plugin({**cfg, "retention_notify": False})
    log.clear()
    instance.post_message.reset_mock()
    trigger(instance)
    instance.post_message.assert_not_called()
    assert [kind for _, kind in log] == ["profile", "profile"]


def test_retention_notice_uses_confirmed_delivery_and_retries_after_failure(
    harness, monkeypatch
):
    instance, data, storage, _ = harness
    storage["retention-dates"] = {"private1": {"profile": "2026-11-17"}}
    for site in data.sites:
        site._userid = ""
    sent = []

    class Chain:
        def post_message_strict(self, message, *, event_key):
            sent.append((message.title, message.text, event_key))
            if len(sent) == 1:
                raise RuntimeError("channel down")

    monkeypatch.setattr(instance, "chain", Chain())
    with pytest.raises(RuntimeError, match="channel down"):
        instance._remind(instance._generation)
    assert "retention-notices" not in storage
    assert instance.post_message.call_count == 0
    instance._remind(instance._generation)
    assert len(sent) == 2
    assert sent[0][0] == sent[1][0] == "🛡️ 站点数仓·保号提醒"
    assert sent[0][2] == sent[1][2]
    assert "站点 1" in sent[1][1] and "已过27天" in sent[1][1]
    assert storage["retention-notices"]["private1"] == "2026-11-17:20"
    instance._remind(instance._generation)
    assert len(sent) == 2


def test_slow_notice_keeps_snapshot_available_and_merges_markers(harness):
    instance, data, storage, _ = harness
    storage["retention-dates"] = {"private1": {"profile": "2026-11-17"}}
    for site in data.sites:
        site._userid = ""
    started, finish = Event(), Event()

    def send(**_):
        started.set()
        assert finish.wait(5)

    instance.post_message.side_effect = send
    with ThreadPoolExecutor(max_workers=2) as pool:
        sending = pool.submit(instance._remind, instance._generation)
        try:
            assert started.wait(3)
            snapshot = pool.submit(instance.snapshot, None).result(timeout=2)
            assert snapshot.sites[0].retention.state == "overdue"
            pool.submit(instance._remind, instance._generation).result(timeout=2)
            assert instance.post_message.call_count == 1
            storage["retention-notices"] = {"other": "keep"}
        finally:
            finish.set()
        sending.result(timeout=2)
    assert storage["retention-notices"]["other"] == "keep"
    assert storage["retention-notices"]["private1"] == "2026-11-17:20"
    instance._remind(instance._generation)
    assert instance.post_message.call_count == 1


@pytest.mark.parametrize("action", ["reload", "stop", "error"])
def test_notice_stale_or_failed_dispatch_does_not_commit(harness, action):
    instance, data, storage, cfg = harness
    storage["retention-dates"] = {"private1": {"profile": "2026-11-17"}}
    for site in data.sites:
        site._userid = ""

    def send(**_):
        if action == "reload":
            instance.init_plugin(cfg)
        elif action == "stop":
            instance.stop_service()
        else:
            raise RuntimeError("dispatch failed")

    instance.post_message.side_effect = send
    if action == "error":
        with pytest.raises(RuntimeError, match="dispatch failed"):
            instance._remind(instance._generation)
    else:
        instance._remind(instance._generation)
    assert "retention-notices" not in storage
    instance.init_plugin(cfg)
    instance.post_message.side_effect = None
    instance._remind(instance._generation)
    assert instance.post_message.call_count == 2
    assert storage["retention-notices"]["private1"] == "2026-11-17:20"


def test_snapshot_never_exposes_private_account(harness):
    instance, data, _, _ = harness
    assert "private1" not in data.model_dump_json()
    assert instance.snapshot(None).sites[0].retention.state == "pending"


def refresh_env(monkeypatch):
    instance = plugin.SiteInsights()
    instance.init_plugin({"enabled": True, "retention": True})
    storage = {}
    fixed = fixed_now()
    monkeypatch.setattr(plugin, "plugin_now", lambda: fixed)
    monkeypatch.setattr(
        instance, "get_data", lambda key, plugin_id=None: storage.get(key)
    )
    monkeypatch.setattr(
        instance, "save_data", lambda key, value: storage.__setitem__(key, value)
    )
    monkeypatch.setattr(instance, "post_message", Mock())
    hosts = [
        SimpleNamespace(
            id=i,
            is_active=True,
            domain=f"site{i}.invalid",
            name=f"站点 {i}",
            url=f"https://site{i}.invalid/",
            cookie="",
        )
        for i in (1, 2, 3)
    ]
    monkeypatch.setattr(
        plugin,
        "SiteOper",
        lambda: SimpleNamespace(
            get=lambda sid: next((h for h in hosts if h.id == sid), None),
            list_active=lambda: list(hosts),
        ),
    )
    sites = {}
    for i in (1, 2, 3):
        site = Site(
            id=str(i),
            name=f"站点 {i}",
            reachable=True,
            checked_at="2026-12-14 10:00:00",
        )
        site._account = f"acct{i}"
        site._userid = f"u{i}"
        site._username = f"user{i}"
        site._policy_key = fingerprint(str(i), f"site{i}.invalid")
        sites[str(i)] = site
    monkeypatch.setattr(
        plugin, "collect_site", lambda cfg, sid, *a, **k: sites.get(str(sid))
    )
    data = Snapshot(today=TODAY.isoformat(), sites=list(sites.values()))
    monkeypatch.setattr(plugin, "collect", lambda *_: data)
    monkeypatch.setattr(plugin, "read_official", Mock(return_value=OFFICIAL))
    log = []
    last = TODAY - timedelta(days=3)

    def read_profile(self, site_id, userid, username, today):
        log.append((site_id, "profile"))
        return ProfileResult(day=last, at=f"{last.isoformat()} 08:00:00")

    def host_refresh(site_id, *_args):
        log.append((site_id, "host"))
        return True

    monkeypatch.setattr(type(instance), "_read_site_profile", read_profile)
    monkeypatch.setattr(instance, "_refresh_host_userdata", host_refresh)
    instance._preloads = []
    monkeypatch.setattr(
        instance, "_preload_level", lambda sid: instance._preloads.append(str(sid))
    )
    return instance, storage, log


def wait_refresh(instance, timeout=5.0):
    deadline = monotonic() + timeout
    while monotonic() < deadline:
        status = instance.refresh_status(None)
        if not status.running:
            return status
        sleep(0.01)
    raise AssertionError("refresh timeout")


def test_refresh_all_sites_skips_profile_and_level(monkeypatch):
    instance, storage, log = refresh_env(monkeypatch)
    started = instance.refresh(None, RefreshRequest(force=True))
    assert started.started and started.running and started.total == 3
    assert started.site_id == ""
    status = wait_refresh(instance)
    assert not status.running and status.started
    assert status.done == 3 and status.failed == 0
    assert status.message == "刷新完成：3 站"
    assert status.started_at == status.finished_at
    for sid in ("1", "2", "3"):
        kinds = [kind for site_id, kind in log if site_id == sid]
        assert kinds == ["host"]
        profiles = storage.get("retention-dates", {})
        assert "profile" not in profiles.get(f"acct{sid}", {})
    assert instance._preloads == []
    assert instance.refresh_status(None) == status


def test_single_site_refresh_reads_profile_before_host(monkeypatch):
    instance, storage, log = refresh_env(monkeypatch)
    started = instance.refresh(None, RefreshRequest(site_id="1", force=True))
    assert started.started and started.total == 1
    wait_refresh(instance)
    assert [kind for site_id, kind in log if site_id == "1"] == ["profile", "host"]
    assert storage["retention-dates"]["acct1"]["profile"] == last_day()


def last_day():
    return (TODAY - timedelta(days=3)).isoformat()


def test_refresh_auto_throttle_and_force(monkeypatch):
    instance, _, log = refresh_env(monkeypatch)
    first = instance.start_refresh(RefreshRequest(force=False))
    assert first.started and first.running
    wait_refresh(instance)
    second = instance.start_refresh(RefreshRequest(force=False))
    assert not second.started and not second.running
    assert second.message == "数据刚刚已刷新。"
    assert [kind for _, kind in log].count("host") == 3
    third = instance.start_refresh(RefreshRequest(force=True))
    assert third.started and third.running and third.total == 3
    wait_refresh(instance)
    assert [kind for _, kind in log].count("host") == 6
    fourth = instance.start_refresh(RefreshRequest(force=False))
    assert not fourth.started and fourth.message == "数据刚刚已刷新。"


def test_full_refresh_does_not_read_profile(monkeypatch):
    instance, _, log = refresh_env(monkeypatch)
    assert instance.start_refresh(RefreshRequest(force=True)).started
    wait_refresh(instance)
    assert [kind for _, kind in log].count("profile") == 0
    assert instance.start_refresh(RefreshRequest(force=True)).started
    wait_refresh(instance)
    assert [kind for _, kind in log].count("profile") == 0
    assert [kind for _, kind in log].count("host") == 6


def test_refresh_publishes_snapshot_before_finishing(monkeypatch):
    instance, _, _ = refresh_env(monkeypatch)
    started, release = Event(), Event()
    calls = []

    def slow_collect(_cfg, days, *_args, **_kwargs):
        calls.append(days)
        started.set()
        assert release.wait(5)
        return Snapshot(
            today=TODAY.isoformat(),
            sites=[Site(id="1", name="新快照", history=[])],
        )

    monkeypatch.setattr(plugin, "collect", slow_collect)
    instance.start_refresh(RefreshRequest(force=True))
    assert started.wait(3)
    # 快照构建期间仍报告进行中，且前端请求会等待刷新构建而不是自行 collect。
    status = instance.refresh_status(None)
    assert status.running and status.current == "正在生成快照"
    assert instance._snapshot_cache is None
    results = []
    reader = Thread(target=lambda: results.append(instance.snapshot(None, days=7)))
    reader.start()
    try:
        sleep(0.05)
        assert calls == [7]
        assert results == []
    finally:
        release.set()
        reader.join(3)
    status = wait_refresh(instance)
    assert not status.running and status.revision
    assert calls == [7]
    assert len(results) == 1
    assert results[0].sites[0].name == "新快照"
    assert results[0].revision == status.revision


def test_failed_refresh_build_still_releases_snapshot_request(monkeypatch):
    instance, _, _ = refresh_env(monkeypatch)
    calls = []

    def broken_collect(*_args, **_kwargs):
        calls.append("broken")
        raise RuntimeError("collect failed")

    monkeypatch.setattr(plugin, "collect", broken_collect)
    instance.start_refresh(RefreshRequest(force=True))
    status = wait_refresh(instance)
    assert not status.running and status.revision == ""

    def ok_collect(_cfg, days, *_args, **_kwargs):
        calls.append(days)
        return Snapshot(today=TODAY.isoformat(), sites=[])

    monkeypatch.setattr(plugin, "collect", ok_collect)
    result = instance.snapshot(None, days=7)
    assert result.today == TODAY.isoformat()
    assert calls == ["broken", 7]


def test_full_refresh_prefetches_active_sites_once(monkeypatch):
    instance, _, _ = refresh_env(monkeypatch)
    calls = []
    hosts = [
        SimpleNamespace(
            id=i,
            is_active=True,
            domain=f"site{i}.invalid",
            name=f"站点 {i}",
            url=f"https://site{i}.invalid/",
            cookie="",
        )
        for i in (1, 2, 3)
    ]
    monkeypatch.setattr(
        plugin,
        "SiteOper",
        lambda: SimpleNamespace(
            get=lambda sid: next((h for h in hosts if h.id == sid), None),
            list_active=lambda: calls.append(1) or list(hosts),
        ),
    )
    assert instance.start_refresh(RefreshRequest(force=True)).started
    wait_refresh(instance)
    # 活动站点在刷新开始时预取一次，工作线程不再逐站重复查询。
    assert calls == [1]


def test_refresh_status_reports_current_site(monkeypatch):
    instance, _, _ = refresh_env(monkeypatch)
    started, finish = Event(), Event()

    def host_refresh(site_id, *_args):
        started.set()
        assert finish.wait(5)
        return True

    monkeypatch.setattr(instance, "_refresh_host_userdata", host_refresh)
    instance.start_refresh(RefreshRequest(site_id="2", force=True))
    assert started.wait(3)
    assert instance.refresh_status(None).current == "站点 2"
    finish.set()
    status = wait_refresh(instance)
    assert status.current == ""


def test_refresh_auto_throttle_uses_configured_interval(monkeypatch):
    instance, _, _ = refresh_env(monkeypatch)
    clock = [fixed_now()]
    monkeypatch.setattr(plugin, "plugin_now", lambda: clock[0])
    instance.init_plugin(
        {"enabled": True, "retention": True, "refresh_interval_minutes": 10}
    )
    first = instance.start_refresh(RefreshRequest(force=False))
    assert first.started
    wait_refresh(instance)
    clock[0] = clock[0] + timedelta(minutes=5)
    second = instance.start_refresh(RefreshRequest(force=False))
    assert not second.started and second.message == "数据刚刚已刷新。"
    clock[0] = clock[0] + timedelta(minutes=5, seconds=1)
    third = instance.start_refresh(RefreshRequest(force=False))
    assert third.started and third.running
    wait_refresh(instance)


def test_refresh_single_site(monkeypatch):
    instance, storage, log = refresh_env(monkeypatch)
    started = instance.start_refresh(RefreshRequest(site_id="2", force=True))
    assert started.total == 1 and started.site_id == "2"
    status = wait_refresh(instance)
    assert status.done == 1 and status.failed == 0
    assert [site_id for site_id, _ in log] == ["2", "2"]
    assert set(storage["retention-dates"]) == {"acct2"}


def test_refresh_reentry_and_generation_change(monkeypatch):
    instance, _, _ = refresh_env(monkeypatch)
    started, finish = Event(), Event()

    def host_refresh(site_id, *_args):
        started.set()
        assert finish.wait(5)
        return True

    monkeypatch.setattr(instance, "_refresh_host_userdata", host_refresh)
    first = instance.start_refresh(RefreshRequest(site_id="1", force=True))
    assert first.running
    assert started.wait(3)
    second = instance.start_refresh(RefreshRequest(site_id="2", force=True))
    assert second.running and second.site_id == "1" and second.total == 1
    instance.init_plugin({"enabled": True, "retention": True})
    finish.set()
    deadline = monotonic() + 3
    while monotonic() < deadline and instance.refresh_status(None).started:
        sleep(0.01)
    status = instance.refresh_status(None)
    assert not status.running and not status.started and status.total == 0


def test_refresh_host_userdata_calls_running_modules(monkeypatch):
    instance = plugin.SiteInsights()
    instance.init_plugin({})
    host = SimpleNamespace(id=1, is_active=True, domain="one.invalid", name="一站")
    oper = Mock()
    oper.get.return_value = host
    oper.update_userdata.return_value = (True, "ok")
    monkeypatch.setattr(plugin, "SiteOper", lambda: oper)
    indexer = {"id": "one", "domain": "one.invalid"}
    helper = Mock()
    helper.get_indexer.return_value = indexer
    monkeypatch.setattr(plugin, "SitesHelper", lambda: helper)
    userdata = SimpleNamespace(
        userid="42", model_dump=lambda: {"userid": "42", "username": "alice"}
    )
    module = Mock()
    module.refresh_userdata.return_value = userdata
    manager = Mock()
    manager.get_running_modules.return_value = iter([module])
    monkeypatch.setattr(plugin, "ModuleManager", lambda: manager)
    events = Mock()
    monkeypatch.setattr(plugin, "eventmanager", events)
    assert instance._refresh_host_userdata("1") is True
    helper.get_indexer.assert_called_once_with("one.invalid")
    module.refresh_userdata.assert_called_once_with(site=indexer)
    oper.update_userdata.assert_called_once_with(
        "one.invalid", "一站", {"userid": "42", "username": "alice"}
    )
    events.send_event.assert_called_once_with(
        plugin.EventType.SiteRefreshed, {"site_id": 1}
    )


def test_refresh_host_userdata_failure_paths(monkeypatch):
    instance = plugin.SiteInsights()
    instance.init_plugin({})
    host = SimpleNamespace(id=1, is_active=True, domain="one.invalid", name="一站")
    oper = Mock()
    oper.get.return_value = host
    oper.update_userdata.return_value = (True, "ok")
    monkeypatch.setattr(plugin, "SiteOper", lambda: oper)
    helper = Mock()
    helper.get_indexer.return_value = None
    monkeypatch.setattr(plugin, "SitesHelper", lambda: helper)
    manager = Mock()
    manager.get_running_modules.return_value = []
    monkeypatch.setattr(plugin, "ModuleManager", lambda: manager)
    events = Mock()
    monkeypatch.setattr(plugin, "eventmanager", events)
    assert instance._refresh_host_userdata("1") is False
    helper.get_indexer.return_value = {"id": "one"}
    module = Mock()
    module.refresh_userdata.return_value = SimpleNamespace(userid="")
    manager.get_running_modules.return_value = [module]
    assert instance._refresh_host_userdata("1") is False
    module.refresh_userdata.return_value = SimpleNamespace(
        userid="42", model_dump=lambda: {"userid": "42"}
    )
    oper.update_userdata.return_value = (False, "failed")
    assert instance._refresh_host_userdata("1") is False
    oper.update_userdata.assert_called_once()
    events.send_event.assert_not_called()


def wait_host_inflight(instance, site_id, timeout=2.0):
    deadline = monotonic() + timeout
    while monotonic() < deadline:
        if site_id not in instance._host_inflight:
            return
        sleep(0.01)
    raise AssertionError("host refresh inflight cleanup timeout")


def test_host_refresh_timeout_cancels_and_dedupes_inflight(monkeypatch):
    instance = plugin.SiteInsights()
    instance.init_plugin({})
    monkeypatch.setattr(plugin, "HOST_REFRESH_TIMEOUT", 0.05)
    started, release = Event(), Event()
    calls = []

    def slow(site_id, cancelled=None):
        calls.append((site_id, cancelled))
        started.set()
        release.wait(2)
        return not (cancelled is not None and cancelled.is_set())

    monkeypatch.setattr(instance, "_refresh_host_userdata", slow)
    try:
        assert instance._host_refresh_bounded("1") is False
        assert started.wait(2)
        assert len(calls) == 1 and calls[0][1] is not None
        assert calls[0][1].is_set()
        # 上一调用仍阻塞时再次刷新同一站点，不再创建新线程。
        assert instance._host_refresh_bounded("1") is False
        assert len(calls) == 1
        assert instance._host_refresh_bounded("2") is False
        deadline = monotonic() + 2
        while len(calls) < 2 and monotonic() < deadline:
            sleep(0.01)
        assert len(calls) == 2
    finally:
        release.set()
        wait_host_inflight(instance, "1")
        wait_host_inflight(instance, "2")


def test_host_refresh_caps_inflight_threads(monkeypatch):
    instance = plugin.SiteInsights()
    instance.init_plugin({})
    monkeypatch.setattr(plugin, "HOST_REFRESH_TIMEOUT", 0.05)
    monkeypatch.setattr(plugin, "HOST_REFRESH_MAX_INFLIGHT", 1)
    started, release = Event(), Event()
    calls = []

    def slow(site_id, cancelled=None):
        calls.append(site_id)
        started.set()
        release.wait(2)
        return False

    monkeypatch.setattr(instance, "_refresh_host_userdata", slow)
    try:
        assert instance._host_refresh_bounded("1") is False
        assert started.wait(2)
        # 达到在途上限后其他站点快速失败，不继续创建阻塞线程。
        assert instance._host_refresh_bounded("2") is False
        assert calls == ["1"]
    finally:
        release.set()
        wait_host_inflight(instance, "1")


@pytest.mark.parametrize("action", ["stop", "reload"])
def test_host_refresh_cancel_on_stop_or_reload(monkeypatch, action):
    instance = plugin.SiteInsights()
    instance.init_plugin({})
    monkeypatch.setattr(plugin, "HOST_REFRESH_TIMEOUT", 1.0)
    started = Event()
    cancelled = []

    def slow(site_id, cancel=None):
        cancelled.append(cancel)
        started.set()
        assert cancel is not None and cancel.wait(2)
        return False

    monkeypatch.setattr(instance, "_refresh_host_userdata", slow)
    result = {}
    worker = Thread(
        target=lambda: result.setdefault("ok", instance._host_refresh_bounded("1")),
        daemon=True,
    )
    worker.start()
    try:
        assert started.wait(2)
        if action == "stop":
            instance.stop_service()
        else:
            instance.init_plugin({})
        assert cancelled[0].is_set()
        worker.join(2)
        assert not worker.is_alive()
        assert result["ok"] is False
        wait_host_inflight(instance, "1")
    finally:
        if cancelled:
            cancelled[0].set()
        worker.join(2)


def test_retention_notice_items_filter_zero_and_overdue(monkeypatch):
    from app.plugins.siteinsights.retention import Status

    cfg = {
        "retention": True,
        "retention_notify": True,
        "retention_notify_items": ["overdue"],
    }
    instance = plugin.SiteInsights()
    instance.init_plugin(cfg)
    monkeypatch.setattr(instance, "_apply_retention", lambda data, cfg: None)
    zero_site = Site(id="1", name="零站")
    zero_site._account = "zero"
    zero_site.retention = Status(
        state="ok", label="", zero_warning="新户流量 0", zero_due="2026-12-20"
    )
    overdue_site = Site(id="2", name="老站")
    overdue_site._account = "old"
    overdue_site.retention = Status(
        state="overdue", label="未保号", elapsed=30, threshold=20, last="2026-11-01"
    )
    data = Snapshot(today="2026-12-14", sites=[zero_site, overdue_site])
    storage = {}
    monkeypatch.setattr(
        instance, "get_data", lambda key, plugin_id=None: storage.get(key)
    )
    monkeypatch.setattr(
        instance, "save_data", lambda key, value: storage.__setitem__(key, value)
    )
    delivered = []
    monkeypatch.setattr(
        instance,
        "_deliver_notice",
        lambda title, text, event_key, notice_type="": delivered.append(text),
    )
    instance._send_notices(data, instance._cfg, instance._generation)
    assert len(delivered) == 1
    assert "老站" in delivered[0] and "零站" not in delivered[0]

    # 仅保留新户零流量提醒
    instance.init_plugin({**cfg, "retention_notify_items": ["zero"]})
    storage.clear()
    delivered.clear()
    instance._send_notices(data, instance._cfg, instance._generation)
    assert len(delivered) == 1
    assert "零站" in delivered[0] and "老站" not in delivered[0]

    # 勾选项为空时跳过全部提醒
    instance.init_plugin({**cfg, "retention_notify_items": []})
    storage.clear()
    delivered.clear()
    instance._send_notices(data, instance._cfg, instance._generation)
    assert delivered == []
