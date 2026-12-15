from concurrent.futures import ThreadPoolExecutor
from datetime import date, timedelta
from threading import Event
from unittest.mock import Mock

import pytest
from app.db.oper.site import SiteOper
from app.plugins import siteinsights as plugin
from app.plugins.siteinsights.retention import (
    Confirmation,
    Rule,
    evaluate,
    references,
    suggestion,
)
from app.plugins.siteinsights.statistics import Preferences, Site, Snapshot
from pydantic import ValidationError

TODAY = date(2026, 12, 14)
DAYS = [7, 3, 1]


def test_host_persisted_confirmation_is_private_and_instance_scoped():
    oper = SiteOper()
    domain = "retention-fixture.invalid"
    ok, message = oper.add(
        name="保号测试", domain=domain, url=f"https://{domain}", is_active=True
    )
    assert ok, message
    oper.update_userdata(
        domain,
        "保号测试",
        {"userid": "456", "username": "fixture-account", "user_level": "Power User"},
    )
    site_id = str(oper.get_by_domain(domain).id)
    instance = plugin.SiteInsights()
    cfg = {
        "privacy": True,
        "retention": True,
        "retention_rules": {site_id: {"days": 30}},
    }
    instance.init_plugin(cfg)

    def current(obj):
        return next(site for site in obj.snapshot(None).sites if site.id == site_id)

    first = current(instance)
    assert not first.level and not first.username and not first.url
    assert "fixture-account" not in first.model_dump_json()
    body = Confirmation(
        site_id=site_id,
        day=date.fromisoformat(instance.snapshot(None).today),
        revision=first.retention.revision,
    )
    try:
        assert instance.confirm_login(None, body).saved
        instance.init_plugin(cfg)
        assert current(instance).retention.remaining == 30
        clone = type("SiteInsightsFixtureClone", (plugin.SiteInsights,), {})()
        clone.init_plugin(cfg)
        assert current(clone).retention.state == "pending"
    finally:
        instance.del_data(key="retention-dates")


def test_references_are_suggestions_only():
    assert len(references()) == 57
    assert suggestion("WWW.HDSKY.ME").levels == ["Ultimate User", "Nexus Master"]
    assert suggestion("unknown.hdsky.me") is None
    for item in references().values():
        assert item.definition.endswith(".ts") and all(item.levels)
    assert (
        evaluate(None, TODAY, DAYS, "account", "Nexus Master", {}).state
        == "unconfigured"
    )
    for settings in (
        {"retention_days": []},
        {"retention_time": "24:00"},
        {"retention_rules": {"1": {"days": 0}}},
    ):
        with pytest.raises(ValidationError):
            Preferences(**settings)


@pytest.mark.parametrize(
    ("left", "state", "stage"),
    [
        (8, "ok", ""),
        (7, "soon", "7"),
        (4, "soon", "7"),
        (3, "soon", "3"),
        (1, "soon", "1"),
        (0, "today", "today"),
        (-1, "overdue", "overdue"),
    ],
)
def test_dates(left, state, stage):
    last = (TODAY - timedelta(days=30 - left)).isoformat()
    status = evaluate(Rule(days=30), TODAY, DAYS, "a", "User", {"manual": last})
    assert status.state == state and status.stage(DAYS) == stage
    assert (
        status.remaining == left
        and status.due == (TODAY + timedelta(days=left)).isoformat()
    )


def test_exact_level_and_fallback():
    rule = Rule(days=60, exempt=["Nexus Master"], periods={"Power User": 30})

    def check(level):
        return evaluate(rule, TODAY, DAYS, "a", level, {"manual": "2026-12-15"})

    assert check("  NEXUS  master ").state == "exempt"
    assert check("Master").days == 60
    assert check("Power User").days == 30
    assert check("").days == 30 and check("").state == "pending"
    assert check("User").last == ""
    assert evaluate(rule, TODAY, DAYS, "", "Nexus Master", {}).state == "pending"


@pytest.fixture
def harness(monkeypatch):
    cfg = {
        "retention": True,
        "retention_notify": True,
        "retention_rules": {"1": {"days": 30, "allow_signin": True}, "2": {"days": 30}},
    }
    instance = plugin.SiteInsights()
    instance.init_plugin(cfg)
    storage = {}

    def read(key, plugin_id=None):
        return storage.get(key)

    def write(key, value):
        storage[key] = value

    monkeypatch.setattr(instance, "get_data", read)
    monkeypatch.setattr(instance, "save_data", write)
    monkeypatch.setattr(instance, "post_message", Mock())
    sites = [
        Site(id=i, name="站点 " + i, reachable=True, checked_at="2026-12-14 10:00:00")
        for i in ("1", "2")
    ]
    for site in sites:
        site._account = "private" + site.id
        site._userid = "u" + site.id
    data = Snapshot(today=TODAY.isoformat(), sites=sites)
    monkeypatch.setattr(plugin, "collect", lambda *_: data)
    return instance, data, storage, cfg


def test_manual_and_switched_account(harness):
    instance, data, _, cfg = harness
    first = instance.snapshot(None).sites[0]
    assert first.retention.state == "pending"
    assert "private1" not in data.model_dump_json()
    request = Confirmation(site_id="1", day=TODAY, revision=first.retention.revision)
    assert not instance.confirm_login(
        None, request.model_copy(update={"day": TODAY + timedelta(days=1)})
    ).saved
    first._account = "other"
    assert not instance.confirm_login(None, request).saved
    first._account = "private1"
    assert instance.confirm_login(None, request).saved
    assert not instance.confirm_login(None, request).saved
    assert instance.snapshot(None).sites[0].retention.remaining == 30
    first._account = "other"
    assert instance.snapshot(None).sites[0].retention.last == ""
    instance.init_plugin({**cfg, "excluded": ["1"]})
    assert not instance.confirm_login(None, request).saved


def test_signin_never_counts_even_with_legacy_opt_in(harness):
    instance, data, storage, cfg = harness
    assert cfg["retention_rules"]["1"]["allow_signin"]
    assert "allow_signin" not in instance.preferences(None).model_dump_json()
    before = instance.snapshot(None).sites[0].retention
    record = {"message": "签到成功", "success": True, "userid": "u1"}
    storage["签到-" + data.today] = {"results": {"1": record}}
    first = instance.snapshot(None).sites[0]
    assert first.signed_today is True
    assert first.retention.state == "pending" and first.retention.last == ""
    assert first.retention.revision == before.revision
    assert "retention-dates" not in storage
    storage["retention-dates"] = {"private1": {"signin": data.today}}
    assert instance.snapshot(None).sites[0].retention == before
    request = Confirmation(
        site_id="1", day=TODAY - timedelta(days=27), revision=before.revision
    )
    assert instance.confirm_login(None, request).saved
    instance.init_plugin(cfg)
    status = instance.snapshot(None).sites[0].retention
    assert status.source == "手动确认" and status.remaining == 3
    (job,) = instance.get_service()
    job["func"](**job["func_kwargs"])
    assert "剩余 3 天" in instance.post_message.call_args.kwargs["text"]


def test_global_rules_and_community_precedence(harness):
    instance, data, storage, _ = harness
    storage["retention-dates"] = {"private1": {"manual": TODAY.isoformat()}}
    first = data.sites[0]
    first._retention_level = "Power User"
    first._community_levels = ["Power User"]

    def status(**changes):
        instance.init_plugin({"retention": True, **changes})
        return instance.snapshot(None).sites[0].retention

    assert status().remaining == 30
    assert status(retention_period=45).remaining == 45
    assert status(retention_community=True).state == "exempt"
    assert (
        status(
            retention_community=True, retention_rules={"1": {"no_community": True}}
        ).remaining
        == 30
    )
    override = {"1": {"exempt": ["VIP"], "days": 60, "periods": {"Power User": 90}}}
    assert status(retention_community=True, retention_rules=override).remaining == 90
    first._retention_level = "User"
    assert status(retention_rules=override).remaining == 60
    assert status(retention_rules={"1": {"enabled": False}}).state == "disabled"
    first._retention_level = ""
    assert status(retention_community=True).remaining == 30
    assert "Power User" not in data.model_dump_json()
    for n in (0, 3651):
        with pytest.raises(ValidationError):
            Preferences(retention_period=n)


def test_optional_signin_failure_preserves_manual_confirmation(harness, monkeypatch):
    instance, _, storage, _ = harness

    def read(key, plugin_id=None):
        if plugin_id == "AutoSignIn":
            raise RuntimeError("unavailable")
        return storage.get(key)

    monkeypatch.setattr(instance, "get_data", read)
    status = instance.snapshot(None).sites[0].retention
    assert status.state == "pending"
    body = Confirmation(site_id="1", day=TODAY, revision=status.revision)
    assert instance.confirm_login(None, body).saved
    assert instance.snapshot(None).sites[0].retention.source == "手动确认"


def test_downgrade_and_changed_period_invalidate_confirmation(harness):
    instance, data, _, cfg = harness
    cfg["retention_rules"]["1"].update(exempt=["VIP"], periods={"Power User": 60})
    instance.init_plugin(cfg)
    first = data.sites[0]
    first._retention_level = "VIP"
    assert instance.snapshot(None).sites[0].retention.state == "exempt"
    first._retention_level = "Power User"
    status = instance.snapshot(None).sites[0].retention
    assert status.state == "pending" and status.days == 60
    request = Confirmation(site_id="1", day=TODAY, revision=status.revision)
    first._retention_level = "User"
    assert not instance.confirm_login(None, request).saved
    assert instance.snapshot(None).sites[0].retention.days == 30


def test_reminders_are_independent_and_persistent(harness):
    instance, data, storage, cfg = harness
    (job,) = instance.get_service()
    assert job["id"] == "SiteInsights.retention"

    def trigger():
        job["func"](**job["func_kwargs"])

    trigger()
    assert instance.post_message.call_count == 1
    assert instance.post_message.call_args.kwargs["title"] == "🛡️ 保号提醒 12-14"
    text = instance.post_message.call_args.kwargs["text"]
    assert text.count("待确认") == 2 and "❓ 站点 1 待确认" in text
    assert "请确认最近登录日期" in text
    trigger()
    instance.init_plugin(cfg)
    trigger()
    (job,) = instance.get_service()
    trigger()
    assert instance.post_message.call_count == 1
    storage["retention-dates"] = {"private1": {"manual": "2026-11-17"}}
    trigger()
    assert instance.post_message.call_count == 2
    assert "剩余 3 天" in instance.post_message.call_args.kwargs["text"]
    data.today = "2026-12-15"
    trigger()
    assert instance.post_message.call_count == 2
    data.today = "2026-12-16"
    trigger()
    assert instance.post_message.call_count == 3
    instance.stop_service()
    data.today = "2026-12-17"
    trigger()
    assert not instance.get_service() and instance.post_message.call_count == 3


def test_slow_notice_keeps_snapshot_available_and_merges_markers(harness):
    instance, data, storage, _ = harness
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
            assert snapshot.sites[0].retention.state == "pending"
            pool.submit(instance._remind, instance._generation).result(timeout=2)
            assert instance.post_message.call_count == 1
            storage["retention-notices"] = {"other": "keep"}
        finally:
            finish.set()
        sending.result(timeout=2)
    assert storage["retention-notices"]["other"] == "keep"
    assert "private1" in storage["retention-notices"]
    instance._remind(instance._generation)
    assert instance.post_message.call_count == 1


@pytest.mark.parametrize("action", ["reload", "stop", "error"])
def test_notice_stale_or_failed_dispatch_does_not_commit(harness, action):
    instance, data, storage, cfg = harness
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
    assert "private1" in storage["retention-notices"]
