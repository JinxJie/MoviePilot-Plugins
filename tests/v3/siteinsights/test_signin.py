from threading import Event as ThreadEvent
from threading import Thread
from time import sleep
from unittest.mock import Mock

import app.plugins.siteinsights as plugin_module
from app.plugins.siteinsights import SiteInsights
from app.plugins.siteinsights import statistics as stats
from app.plugins.siteinsights.signin import runner
from app.plugins.siteinsights.signin.result import SiteResult


def test_signin_handlers_load_and_match():
    handlers = runner._handlers()
    assert len(handlers) == 25
    for url in (
        "https://www.open.cd/",
        "https://sunnypt.top/",
        "https://www.colapt.com/",
        "https://kp.m-team.cc/",
        "https://u2.dmhy.org/",
        "https://www.pttime.org/",
        "https://dstudio.me/",
    ):
        assert runner._build_handler(url) is not None, url


def test_signin_runner_dedup_retry_and_history(monkeypatch):
    instance = SiteInsights()
    instance.init_plugin(
        {
            "signin_enabled": True,
            "signin_sites": ["1", "2"],
            "signin_notify": False,
        }
    )
    infos = [
        {"id": "1", "name": "站A", "url": "https://a.invalid/", "builtin": True},
        {"id": "2", "name": "站B", "url": "https://b.invalid/", "builtin": True},
    ]
    monkeypatch.setattr(runner, "site_infos", lambda _: infos)
    calls = []

    def fake_signin(site):
        calls.append(site["id"])
        if site["id"] == "1":
            return SiteResult(site["name"], "签到成功", True, True)
        return SiteResult(site["name"], "登录或访问失败", False, False)

    monkeypatch.setattr(runner, "signin_site", fake_signin)
    monkeypatch.setattr(runner, "login_site", fake_signin)
    runner.execute(instance, "signin", None, False, instance._generation)
    assert calls == ["1", "2"]
    state = instance.signin_status(None)
    assert not state.running and state.done == 2 and state.failed == 1
    today = runner.plugin_now().date().isoformat()
    history = instance.get_data(key=f"签到-{today}")
    assert history["do"] == ["1", "2"]
    assert history["retry"] == ["2"]
    assert history["results"]["1"]["success"] is True
    assert history["results"]["2"]["logged_in"] is False

    calls.clear()
    runner.execute(instance, "signin", None, False, instance._generation)
    assert calls == ["2"]

    view = instance.signin_history(None)
    assert view.summary["success"] == 1
    assert view.summary["failed"] == 1
    site_a = next(item for item in view.sites if item.site_id == "1")
    assert site_a.signin and site_a.signin[0].status == "签到成功"

    calls.clear()
    runner.execute(instance, "signin", None, True, instance._generation)
    assert calls == ["1", "2"]


def test_generic_signin_uses_browser_headers_and_fallback_ua(monkeypatch):
    from types import SimpleNamespace

    calls: list[dict] = []

    class Response:
        status_code = 403
        text = "Forbidden"

    class Client:
        def __init__(self, **kwargs):
            calls.append(kwargs)

        def get_res(self, url, **kwargs):
            return Response()

    monkeypatch.setattr(runner, "RequestUtils", Client)
    monkeypatch.setattr(
        runner,
        "settings",
        SimpleNamespace(
            PROXY=None, PROXY_SERVER=None, USER_AGENT="", SITE_USER_AGENT=""
        ),
    )
    site = runner._secure_site_info(
        {"name": "站A", "url": "https://a.invalid/", "cookie": "sid=1", "ua": ""}
    )
    result = runner._signin_base(site)
    assert result.message == "签到失败，状态码：403！"
    headers = calls[0]["headers"]
    assert headers["Referer"] == "https://a.invalid/"
    assert "text/html" in headers["Accept"]
    assert headers["User-Agent"].startswith("Mozilla/5.0")
    assert "Content-Type" not in headers
    assert calls[0]["cookies"] == "sid=1"

    runner._login_base(site)
    assert calls[1]["headers"]["Referer"] == "https://a.invalid/"


def test_signin_both_mode_counts_unique_sites(monkeypatch):
    instance = SiteInsights()
    instance.init_plugin(
        {
            "signin_enabled": True,
            "signin_sites": ["1", "2"],
            "signin_login_sites": ["1", "2"],
            "signin_notify": False,
        }
    )
    infos = [
        {"id": "1", "name": "站A", "url": "https://a.invalid/", "builtin": True},
        {"id": "2", "name": "站B", "url": "https://b.invalid/", "builtin": True},
    ]
    monkeypatch.setattr(runner, "site_infos", lambda _: infos)
    signin_calls: list[str] = []
    login_calls: list[str] = []

    def fake_signin(site):
        signin_calls.append(site["id"])
        if site["id"] == "1":
            return SiteResult(site["name"], "签到成功", True, True)
        return SiteResult(site["name"], "签到失败", False, False)

    def fake_login(site):
        login_calls.append(site["id"])
        if site["id"] == "1":
            return SiteResult(site["name"], "登录成功", True, True)
        return SiteResult(site["name"], "登录失败", False, False)

    monkeypatch.setattr(runner, "signin_site", fake_signin)
    monkeypatch.setattr(runner, "login_site", fake_login)
    runner.execute(instance, "both", None, True, instance._generation)
    assert sorted(signin_calls) == ["1", "2"]
    assert sorted(login_calls) == ["1", "2"]
    state = instance.signin_status(None)
    assert state.total == 2 and state.done == 2 and state.failed == 1
    assert state.message == "任务完成：2 站，失败 1 站"


def test_signin_services_cover_cron_interval_and_random(monkeypatch):
    instance = SiteInsights()
    instance.init_plugin({"signin_enabled": True, "signin_cron": "0 9 * * *"})
    services = instance.get_service()
    assert any(item["id"] == "SiteInsights.signin" for item in services)
    instance.init_plugin({"signin_enabled": True, "signin_cron": "2.3/9-23"})
    service = next(
        item for item in instance.get_service() if item["id"] == "SiteInsights.signin"
    )
    assert service["trigger"] == "interval" and service["kwargs"]["hours"] == 2.3
    monkeypatch.setattr(
        runner,
        "random_schedule",
        lambda _: [runner.plugin_now().replace(hour=9, minute=0, second=0)],
    )
    instance.init_plugin({"signin_enabled": True, "signin_cron": ""})
    services = instance.get_service()
    assert any(item["id"].startswith("SiteInsights.signin.") for item in services)
    instance.init_plugin({"signin_enabled": False})
    assert instance.get_service() == []


def test_signin_notification_is_concise(monkeypatch):
    instance = SiteInsights()
    instance.init_plugin(
        {
            "signin_enabled": True,
            "signin_sites": ["1", "2"],
            "signin_notify": True,
        }
    )
    infos = [
        {"id": "1", "name": "成功站", "url": "https://a.invalid/", "builtin": True},
        {"id": "2", "name": "失败站", "url": "https://b.invalid/", "builtin": True},
    ]
    monkeypatch.setattr(runner, "site_infos", lambda _: infos)

    def fake_signin(site):
        if site["id"] == "1":
            return SiteResult(site["name"], "签到成功，获得 10 魔力", True, True)
        return SiteResult(site["name"], "签到失败，状态码：522！", False, False)

    monkeypatch.setattr(runner, "signin_site", fake_signin)
    send = Mock()
    monkeypatch.setattr(instance, "post_message", send)
    runner.execute(instance, "signin", None, True, instance._generation)
    assert send.call_count == 1
    kwargs = send.call_args.kwargs
    assert kwargs["title"] == "✅ 站点数仓·自动签到"
    text = kwargs["text"]
    lines = text.splitlines()
    assert lines[0] == "签到 成功1 失败1"
    assert "仅登录0 待重试1" in lines
    assert "失败：失败站" in lines
    assert "成功站" not in text
    assert all(len(line) <= 14 for line in lines)
    assert len(lines) <= 4


def test_empty_retry_keyword_only_retries_failed_sites(monkeypatch):
    instance = SiteInsights()
    instance.init_plugin(
        {
            "signin_enabled": True,
            "signin_sites": ["1", "2", "3"],
            "signin_retry_keyword": "",
            "signin_notify": False,
        }
    )
    infos = [
        {
            "id": sid,
            "name": f"站{sid}",
            "url": f"https://{sid}.invalid/",
            "builtin": True,
        }
        for sid in ("1", "2", "3")
    ]
    monkeypatch.setattr(runner, "site_infos", lambda _: infos)

    def fake_signin(site):
        if site["id"] == "1":
            return SiteResult(site["name"], "签到成功", True, True)
        if site["id"] == "2":
            return SiteResult(site["name"], "登录成功，签到未确认", False, True)
        return SiteResult(site["name"], "登录或访问失败", False, False)

    monkeypatch.setattr(runner, "signin_site", fake_signin)
    runner.execute(instance, "signin", None, True, instance._generation)
    today = runner.plugin_now().date().isoformat()
    history = instance.get_data(key=f"签到-{today}")
    assert history["retry"] == ["3"]
    calls = []
    monkeypatch.setattr(
        runner,
        "signin_site",
        lambda site: (
            calls.append(site["id"]) or SiteResult(site["name"], "失败", False)
        ),
    )
    runner.execute(instance, "signin", None, False, instance._generation)
    assert calls == ["3"]


def test_login_only_notification_does_not_claim_all_complete(monkeypatch):
    instance = SiteInsights()
    instance.init_plugin(
        {
            "signin_enabled": True,
            "signin_sites": ["1"],
            "signin_notify": True,
        }
    )
    infos = [
        {"id": "1", "name": "仅登录站", "url": "https://a.invalid/", "builtin": True},
    ]
    monkeypatch.setattr(runner, "site_infos", lambda _: infos)
    monkeypatch.setattr(
        runner,
        "signin_site",
        lambda site: SiteResult(site["name"], "登录成功，签到未确认", False, True),
    )
    send = Mock()
    monkeypatch.setattr(instance, "post_message", send)
    runner.execute(instance, "signin", None, True, instance._generation)
    text = send.call_args.kwargs["text"]
    assert "全部完成" not in text
    assert "签到未确认1站，本轮结束" in text
    assert all(len(line) <= 14 for line in text.splitlines())


def test_signin_notification_limits_failures_and_line_length(monkeypatch):
    instance = SiteInsights()
    instance.init_plugin(
        {
            "signin_enabled": True,
            "signin_sites": ["all"],
            "signin_notify": True,
        }
    )
    infos = [
        {
            "id": str(i),
            "name": f"失败站点{i}",
            "url": f"https://{i}.invalid/",
            "builtin": True,
        }
        for i in range(1, 11)
    ]
    monkeypatch.setattr(runner, "site_infos", lambda _: infos)
    monkeypatch.setattr(
        runner,
        "signin_site",
        lambda site: SiteResult(site["name"], "签到失败", False, False),
    )
    send = Mock()
    monkeypatch.setattr(instance, "post_message", send)
    runner.execute(instance, "signin", None, True, instance._generation)
    text = send.call_args.kwargs["text"]
    lines = text.splitlines()
    assert all(len(line) <= 14 for line in lines)
    assert lines[0] == "签到 成功0 失败10"
    assert "另有2站失败" in lines
    assert len(lines) == 11


def test_pttime_already_signed_and_zhuque_skill_success(monkeypatch):
    from app.plugins.siteinsights.signin.sites.pttime import PTTime
    from app.plugins.siteinsights.signin.sites.zhuque import ZhuQue

    monkeypatch.setattr(
        PTTime,
        "get_page_source",
        lambda self, **kwargs: "拒绝访问：已签到，无需再签",
    )
    ok, message = PTTime().signin(
        {"name": "PT时间", "cookie": "x", "url": "https://www.pttime.org/"}
    )
    assert ok and "已签到" in message

    class FakeResponse:
        status_code = 200
        text = '{"status":200,"data":{"bonus":5}}'

        @staticmethod
        def json():
            return {"status": 200, "data": {"bonus": 5}}

    calls = []

    class FakeRequestUtils:
        def __init__(self, **kwargs):
            pass

        def post_res(self, **kwargs):
            calls.append(kwargs)
            return FakeResponse()

    monkeypatch.setattr(
        "app.plugins.siteinsights.signin.sites.zhuque.RequestUtils",
        FakeRequestUtils,
    )
    monkeypatch.setattr(
        ZhuQue,
        "get_page_source",
        lambda self, **kwargs: (
            '<html><head><meta name="x-csrf-token" content="t"></head></html>'
        ),
    )
    ok, message = ZhuQue().signin(
        {"name": "朱雀", "cookie": "x", "url": "https://zhuque.in/", "ua": "ua"}
    )
    assert calls[0]["json"] == {"all": 1, "resetModal": True}
    assert ok and "签到成功" in message and "登录成功" not in message
    result = runner._site_result("朱雀", ok, message, "签到")
    assert result.success is True and result.logged_in is True


def test_zhuque_zero_bonus_reports_skill_cooldown(monkeypatch):
    from app.plugins.siteinsights.signin.sites.zhuque import ZhuQue

    class FakeResponse:
        status_code = 200
        text = '{"status":200,"data":{"code":"FIRE_GENSHIN_CHARACTER_MAGIC_SUCCESS","bonus":0}}'

        @staticmethod
        def json():
            return {
                "status": 200,
                "data": {"code": "FIRE_GENSHIN_CHARACTER_MAGIC_SUCCESS", "bonus": 0},
            }

    class FakeRequestUtils:
        def __init__(self, **kwargs):
            pass

        def post_res(self, **kwargs):
            return FakeResponse()

    monkeypatch.setattr(
        "app.plugins.siteinsights.signin.sites.zhuque.RequestUtils",
        FakeRequestUtils,
    )
    monkeypatch.setattr(
        ZhuQue,
        "get_page_source",
        lambda self, **kwargs: (
            '<html><head><meta name="x-csrf-token" content="t"></head></html>'
        ),
    )
    ok, message = ZhuQue().signin(
        {"name": "朱雀", "cookie": "x", "url": "https://zhuque.in/", "ua": "ua"}
    )
    assert ok is True
    assert message == "签到成功，技能冷却中，未获得魔力"
    assert "释放成功" not in message and "0魔力" not in message


def test_secure_url_upgrades_http_and_rejects_unsafe(monkeypatch):
    from app.plugins.siteinsights.signin.compat import secure_url

    assert (
        secure_url("http://example.com/attendance.php")
        == "https://example.com/attendance.php"
    )
    assert secure_url("example.com") == "https://example.com"
    assert secure_url("ftp://example.com") == ""
    assert secure_url("https://user:pw@example.com") == ""

    class Site:
        id = 99
        name = "HTTP站"
        domain = "http-site.invalid"
        url = "http://http-site.invalid/"
        cookie = "a=b"
        ua = ""
        apikey = ""
        token = ""
        proxy = False
        render = False
        timeout = 15

    monkeypatch.setattr(runner.SiteOper, "list_active", lambda self: [Site()])
    instance = SiteInsights()
    instance.init_plugin({})
    infos = runner.site_infos(instance)
    assert infos and infos[0]["url"] == "https://http-site.invalid/"


def test_privacy_masks_history_and_progress(monkeypatch):
    instance = SiteInsights()
    instance.init_plugin({"privacy": True})
    infos = [
        {"id": "1", "name": "真实站A", "url": "https://a.invalid/", "builtin": True},
        {"id": "2", "name": "真实站B", "url": "https://b.invalid/", "builtin": True},
    ]
    monkeypatch.setattr(runner, "site_infos", lambda _: infos)
    today = runner.plugin_now().date().isoformat()
    instance.save_data(
        key=f"签到-{today}",
        value={
            "do": ["1", "2"],
            "retry": [],
            "results": {
                "1": {
                    "site": "真实站A",
                    "message": "签到成功",
                    "success": True,
                    "logged_in": True,
                },
                "2": {
                    "site": "真实站B",
                    "message": "登录成功，签到未确认",
                    "success": False,
                    "logged_in": True,
                },
            },
        },
    )
    view = instance.signin_history(None)
    dumped = view.model_dump_json()
    assert "真实站A" not in dumped and "真实站B" not in dumped
    assert "站点 1" in dumped and "站点 2" in dumped


def test_cancelled_generation_does_not_save_or_notify(monkeypatch):
    instance = SiteInsights()
    instance.init_plugin({"signin_sites": ["1"], "signin_notify": True})
    infos = [{"id": "1", "name": "站A", "url": "https://a.invalid/", "builtin": True}]
    monkeypatch.setattr(runner, "site_infos", lambda _: infos)
    original = instance._generation

    def fake_signin(site):
        instance._generation = original + 1
        return SiteResult(site["name"], "签到成功", True, True)

    monkeypatch.setattr(runner, "signin_site", fake_signin)
    send = Mock()
    monkeypatch.setattr(instance, "post_message", send)
    save = Mock(wraps=instance.save_data)
    monkeypatch.setattr(instance, "save_data", save)
    runner.execute(instance, "signin", None, True, original)
    assert send.call_count == 0
    assert not any(
        str(call.kwargs.get("key", "")).startswith("签到-")
        for call in save.call_args_list
    )


def test_invalid_retry_keyword_is_rejected_and_runtime_tolerant(monkeypatch):
    from app.plugins.siteinsights.statistics import Preferences
    from pydantic import ValidationError

    try:
        Preferences(signin_retry_keyword="[")
    except ValidationError:
        pass
    else:
        raise AssertionError("invalid retry keyword should be rejected")

    instance = SiteInsights()
    instance.init_plugin({"signin_sites": ["1"], "signin_retry_keyword": "["})
    assert instance._cfg.signin_retry_keyword == ""
    infos = [{"id": "1", "name": "站A", "url": "https://a.invalid/", "builtin": True}]
    monkeypatch.setattr(runner, "site_infos", lambda _: infos)
    monkeypatch.setattr(
        runner,
        "signin_site",
        lambda site: SiteResult(site["name"], "签到成功", True, True),
    )
    runner.execute(instance, "signin", None, True, instance._generation)
    assert instance.signin_status(None).done == 1


def test_history_cleanup_and_random_23h(monkeypatch):

    instance = SiteInsights()
    instance.init_plugin({})
    instance.save_data(key="签到-2026-01-01", value={"do": []})
    instance.save_data(key="登录-2026-01-01", value={"do": []})
    runner.cleanup_history(instance, runner.plugin_now().date())
    assert instance.get_data(key="签到-2026-01-01") is None
    assert instance.get_data(key="登录-2026-01-01") is None

    now = runner.plugin_now().replace(hour=23, minute=30, second=0, microsecond=0)
    monkeypatch.setattr(runner, "plugin_now", lambda: now)
    instance.init_plugin({"signin_enabled": True})
    instance.del_data(key=runner.RANDOM_SCHEDULE_KEY)
    assert runner.random_schedule(instance) == []

    instance.init_plugin({"signin_enabled": True, "signin_cron": "0  9  *  *  *"})
    services = instance.get_service()
    assert any(item["id"] == "SiteInsights.signin" for item in services)
    assert SiteInsights._trigger("0  9  *  *  *") is not None


def test_snapshot_cache_serves_without_recollect(monkeypatch):
    instance = SiteInsights()
    instance.init_plugin({})
    calls = []
    snapshot = runner.plugin_now()

    def fake_collect(*args, **kwargs):
        calls.append(args)
        return stats.Snapshot(today=snapshot.date().isoformat(), sites=[])

    monkeypatch.setattr(plugin_module, "collect", fake_collect)
    instance._cache_snapshot(instance._cfg, "rev-1")
    assert calls
    calls.clear()
    result = instance.snapshot(None, days=7)
    assert result.revision == "rev-1"
    assert calls == []
    instance.snapshot(None, days=365)
    instance.snapshot(None, days=365)
    assert len(calls) == 1


def test_single_site_cache_update_skips_full_collect(monkeypatch):
    instance = SiteInsights()
    instance.init_plugin({})
    now = runner.plugin_now()
    data = stats.Snapshot(today=now.date().isoformat(), sites=[])
    monkeypatch.setattr(plugin_module, "collect", lambda *a, **k: data)
    instance._cache_snapshot(instance._cfg, "r1")
    monkeypatch.setattr(
        plugin_module,
        "collect_site",
        lambda *_a, **_k: stats.Site(id="1", name="一站", history=[]),
    )
    calls = []
    monkeypatch.setattr(
        plugin_module, "collect", lambda *a, **k: calls.append("collect") or data
    )
    instance._update_cached_site(instance._cfg, "1", "r2")
    assert calls == []
    assert instance._snapshot_cache["revision"] == "r2"


def test_single_site_cache_update_preserves_enrichment(monkeypatch):
    instance = SiteInsights()
    instance.init_plugin({})
    now = runner.plugin_now()
    site = stats.Site(id="1", name="一站", history=[], signed_today=True)
    site.retention = (
        stats.Status.model_validate(
            {"state": "ok", "last": "2026-12-01", "threshold": 30}
        )
        if hasattr(stats, "Status")
        else None
    )
    data = stats.Snapshot(today=now.date().isoformat(), sites=[site])
    monkeypatch.setattr(plugin_module, "collect", lambda *a, **k: data)
    instance._cache_snapshot(instance._cfg, "r1")
    fresh = stats.Site(
        id="1",
        name="一站",
        history=[stats.Point(day="2026-12-18")],
    )
    fresh.updated = "2026-12-18 10:00:00"
    monkeypatch.setattr(plugin_module, "collect_site", lambda *_a, **_k: fresh)
    instance._update_cached_site(instance._cfg, "1", "r2")
    cached_site = instance._snapshot_cache["snapshot"].sites[0]
    assert cached_site.signed_today is True
    assert cached_site.updated == "2026-12-18 10:00:00"


def test_snapshot_cache_miss_persists_long_period(monkeypatch):
    instance = SiteInsights()
    instance.init_plugin({})
    calls = []
    today = runner.plugin_now().date().isoformat()

    def fake_collect(_cfg, days, *args, **kwargs):
        calls.append(days)
        return stats.Snapshot(today=today, sites=[])

    monkeypatch.setattr(plugin_module, "collect", fake_collect)
    first = instance.snapshot(None, days=365)
    second = instance.snapshot(None, days=365)
    assert calls == [365]
    assert first.today == second.today == today
    assert instance._snapshot_cache["snapshot"] is None
    assert 365 in instance._snapshot_cache["extra"]
    instance.init_plugin({})
    instance.snapshot(None, days=365)
    assert calls == [365, 365]


def test_snapshot_miss_does_not_persist_after_reload(monkeypatch):
    instance = SiteInsights()
    instance.init_plugin({})
    calls = []
    today = runner.plugin_now().date().isoformat()

    def fake_collect(_cfg, days, *args, **kwargs):
        calls.append(days)
        if len(calls) == 1:
            instance.init_plugin({})
        return stats.Snapshot(today=today, sites=[])

    monkeypatch.setattr(plugin_module, "collect", fake_collect)
    instance.snapshot(None, days=365)
    assert instance._snapshot_cache is None
    instance.snapshot(None, days=365)
    assert calls == [365, 365]


def test_snapshot_extra_only_supported_periods_and_bounded(monkeypatch):
    instance = SiteInsights()
    instance.init_plugin({})
    calls = []
    today = runner.plugin_now().date().isoformat()

    def fake_collect(_cfg, days, *args, **kwargs):
        calls.append(days)
        return stats.Snapshot(today=today, sites=[])

    monkeypatch.setattr(plugin_module, "collect", fake_collect)
    for _ in range(2):
        instance.snapshot(None, days=100)
    assert calls.count(100) == 2
    assert instance._snapshot_cache is None
    for period in (7, 30, 365):
        instance.snapshot(None, days=period)
    assert calls.count(7) == 1 and calls.count(30) == 1 and calls.count(365) == 1
    extra = instance._snapshot_cache["extra"]
    assert list(extra) == [7, 30, 365]
    instance.snapshot(None, days=7)
    assert list(extra) == [30, 365, 7]
    monkeypatch.setattr(plugin_module, "SNAPSHOT_EXTRA_LIMIT", 2)
    instance.init_plugin({})
    calls.clear()
    for period in (7, 30, 365):
        instance.snapshot(None, days=period)
    assert list(instance._snapshot_cache["extra"]) == [30, 365]


def test_snapshot_concurrent_miss_collects_once(monkeypatch):
    instance = SiteInsights()
    instance.init_plugin({})
    today = runner.plugin_now().date().isoformat()
    calls = []
    started = ThreadEvent()
    release = ThreadEvent()

    def fake_collect(_cfg, days, *args, **kwargs):
        calls.append(days)
        started.set()
        release.wait(2)
        return stats.Snapshot(today=today, sites=[])

    monkeypatch.setattr(plugin_module, "collect", fake_collect)
    results = []

    def run():
        results.append(instance.snapshot(None, days=365))

    first = Thread(target=run)
    first.start()
    assert started.wait(2)
    second = Thread(target=run)
    second.start()
    sleep(0.05)
    release.set()
    first.join(2)
    second.join(2)
    assert len(results) == 2
    assert calls == [365]
    assert all(item.today == today for item in results)


def test_snapshot_waiters_keep_waiting_past_timeout(monkeypatch):
    instance = SiteInsights()
    instance.init_plugin({})
    today = runner.plugin_now().date().isoformat()
    monkeypatch.setattr(plugin_module, "SNAPSHOT_WAIT_SECONDS", 0.01)
    calls = []
    started = ThreadEvent()
    release = ThreadEvent()

    def fake_collect(_cfg, days, *_args, **_kwargs):
        calls.append(days)
        started.set()
        release.wait(3)
        return stats.Snapshot(today=today, sites=[])

    monkeypatch.setattr(plugin_module, "collect", fake_collect)
    results = []
    leader = Thread(target=lambda: results.append(instance.snapshot(None, days=365)))
    leader.start()
    assert started.wait(2)
    waiters = [
        Thread(target=lambda: results.append(instance.snapshot(None, days=365)))
        for _ in range(3)
    ]
    for waiter in waiters:
        waiter.start()
    try:
        sleep(0.08)
        assert calls == [365]
    finally:
        release.set()
    leader.join(2)
    for waiter in waiters:
        waiter.join(2)
    assert len(results) == 4
    assert calls == [365]


def test_long_period_collect_not_written_back_after_single_site_refresh(monkeypatch):
    instance = SiteInsights()
    instance.init_plugin({})
    today = runner.plugin_now().date().isoformat()
    base = stats.Snapshot(
        today=today,
        sites=[stats.Site(id="1", name="old", history=[stats.Point(day=today, up=1)])],
    )
    monkeypatch.setattr(plugin_module, "collect", lambda *_args, **_kwargs: base)
    instance._cache_snapshot(instance._cfg, "r1")

    started = ThreadEvent()
    release = ThreadEvent()
    calls = []

    def slow_collect(_cfg, days, *_args, **_kwargs):
        calls.append(days)
        started.set()
        release.wait(2)
        return stats.Snapshot(
            today=today,
            sites=[stats.Site(id="1", name="stale", history=[])],
        )

    monkeypatch.setattr(plugin_module, "collect", slow_collect)
    results = []
    leader = Thread(target=lambda: results.append(instance.snapshot(None, days=365)))
    leader.start()
    assert started.wait(2)

    fresh = stats.Site(id="1", name="fresh", history=[stats.Point(day=today, up=2)])
    monkeypatch.setattr(plugin_module, "collect_site", lambda *_args, **_kwargs: fresh)
    instance._update_cached_site(instance._cfg, "1", "r2")
    assert instance._snapshot_cache["revision"] == "r2"
    assert instance._snapshot_cache["extra"] == {}
    release.set()
    leader.join(2)

    assert len(results) == 1 and results[0].sites[0].name == "stale"
    assert instance._snapshot_cache["extra"] == {}

    def later_collect(_cfg, days, *_args, **_kwargs):
        calls.append(days)
        return stats.Snapshot(
            today=today,
            sites=[stats.Site(id="1", name="fresh2", history=[])],
        )

    monkeypatch.setattr(plugin_module, "collect", later_collect)
    after = instance.snapshot(None, days=365)
    assert after.sites[0].name == "fresh2"
    assert calls == [365, 365]


def test_snapshot_does_not_cache_old_config_after_reload(monkeypatch):
    instance = SiteInsights()
    instance.init_plugin({"privacy": False})
    today = runner.plugin_now().date().isoformat()
    started = ThreadEvent()
    release = ThreadEvent()
    seen = []

    def fake_collect(cfg, days, *_args, **_kwargs):
        seen.append(cfg.privacy)
        if cfg.privacy:
            return stats.Snapshot(
                today=today,
                sites=[stats.Site(id="1", name="站点 1", history=[])],
            )
        started.set()
        release.wait(2)
        return stats.Snapshot(
            today=today,
            sites=[stats.Site(id="1", name="Secret", history=[])],
        )

    monkeypatch.setattr(plugin_module, "collect", fake_collect)
    old_results = []
    old_request = Thread(
        target=lambda: old_results.append(instance.snapshot(None, days=365))
    )
    old_request.start()
    assert started.wait(2)
    instance.init_plugin({"privacy": True})
    masked = instance.snapshot(None, days=365)
    assert masked.sites[0].name == "站点 1"
    release.set()
    old_request.join(2)
    assert old_results[0].sites[0].name == "Secret"
    again = instance.snapshot(None, days=365)
    assert again.sites[0].name == "站点 1"
    assert seen.count(False) == 1 and seen.count(True) == 1


def test_signin_notification_items_filter_lines(monkeypatch):
    instance = SiteInsights()
    instance.init_plugin({"signin_notify": True, "signin_notify_items": ["failures"]})
    send = Mock()
    monkeypatch.setattr(instance, "post_message", send)
    summaries = [
        {
            "mode": "签到",
            "success": 1,
            "failed": 1,
            "login_only": 0,
            "retry": 1,
            "issues": [("失败站", "签到失败")],
        }
    ]
    runner._notify(instance, "signin", summaries)
    assert send.call_count == 1
    assert send.call_args.kwargs["text"].splitlines() == ["失败：失败站"]

    # 仅选失败明细时，无失败不发送通知
    send.reset_mock()
    ok_summary = {
        "mode": "签到",
        "success": 2,
        "failed": 0,
        "login_only": 0,
        "retry": 0,
        "issues": [],
    }
    runner._notify(instance, "signin", [ok_summary])
    assert send.call_count == 0

    instance.init_plugin(
        {"signin_notify": True, "signin_notify_items": ["summary", "done"]}
    )
    runner._notify(instance, "signin", [ok_summary])
    assert send.call_args.kwargs["text"].splitlines() == [
        "签到 成功2 失败0",
        "全部完成",
    ]

    instance.init_plugin(
        {"signin_notify": True, "signin_notify_items": ["unconfirmed"]}
    )
    send.reset_mock()
    unconfirmed = {
        "mode": "签到",
        "success": 0,
        "failed": 0,
        "login_only": 1,
        "retry": 0,
        "issues": [],
    }
    runner._notify(instance, "signin", [unconfirmed])
    assert send.call_args.kwargs["text"] == "签到未确认1站，本轮结束"
