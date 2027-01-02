from datetime import UTC, date, datetime, timedelta
from types import SimpleNamespace
from unittest.mock import Mock

from app.plugins import siteinsights as plugin
from app.plugins.siteinsights import SiteInsights, report
from app.plugins.siteinsights import statistics as stats
from fastapi import FastAPI
from fastapi.testclient import TestClient

NOW = datetime(2026, 12, 14, 13, tzinfo=UTC).replace(tzinfo=None)


def row(day, **kwargs):
    fields = {
        "id": day,
        "updated_day": f"2026-12-{day:02}",
        "updated_time": "12:00:00",
        "userid": "1",
        "username": "Alice",
        "user_level": "VIP",
        "join_at": "2020-07-02",
        "upload": day * 100,
        "download": day * 10,
        "ratio": 10,
        "seeding": 15,
        "seeding_size": 400,
        "leeching": 2,
        "bonus": 100,
        "message_unread": 1,
        "seeding_info": [[1, 300], [2, 100]],
        "err_msg": None,
    }
    return SimpleNamespace(**{**fields, **kwargs})


def project(rows, days=7, **config):
    return stats.project(
        stats.Site(id="1", name="A"), rows, stats.Preferences(**config), NOW, days
    )


def test_lookback_rollback_and_baseline():
    site = project(
        [
            row(14, upload=40, seeding=2, bonus=25),
            row(11),
            row(13),
            row(12, err_msg="private"),
        ]
    )
    first, gap, latest = site.history
    assert first.up is None and first.issue == "首次记录"
    assert gap.up == 200 and gap.down == 20 and gap.issue == "跨日缺失"
    assert latest.up == 0 and latest.down == 10 and latest.issue == "累计流量回退"
    assert latest.seed_delta == -13 and latest.bonus_delta == -75
    assert "private" not in site.model_dump_json() and site.alerts


def test_baseline_zero_skips_only_that_direction():
    site = project(
        [
            row(12, upload=1000, download=0),
            row(13, upload=1300, download=50),
            row(14, upload=1500, download=90),
        ]
    )
    assert [p.up for p in site.history] == [None, 300, 200]
    assert [p.down for p in site.history] == [None, None, 40]


def test_baseline_lookback_window():
    site = project([row(7), row(14)], days=7)
    assert site.history[-1].issue == "跨日缺失"
    assert site.history[-1].up == 700 and site.history[-1].down == 70
    site = project([row(5), row(14)], days=14)
    assert site.history[-1].issue == "跨日缺失"
    assert site.history[-1].up is None and site.history[-1].down is None


def test_pb_rounding_marks_approximate_increment():
    step = stats.PB_STEP
    base = 1200 * step
    site = project(
        [
            row(13, upload=base, download=base),
            row(14, upload=base + step, download=base),
        ]
    )
    latest = site.history[-1]
    assert latest.up == base + step - base and latest.up_approx is True
    assert latest.down == 0 and latest.down_approx is True
    normal = project([row(13), row(14)]).history[-1]
    assert normal.up_approx is False and normal.down_approx is False


def test_account_boundary_same_day_and_window():
    site = project(
        [
            row(11),
            row(12, userid="2"),
            row(13),
            row(14, upload=1880, updated_time="12:10:00"),
            row(14),
        ],
        days=7,
    )
    assert [p.up for p in site.history] == [None, 580]
    assert project([row(13), row(14)], days=1).history[0].up == 100
    assert project([row(14, upload=None)]).history[0].upload is None
    assert project([row(13), row(14, upload=1300)]).history[-1].up == 0


def test_missing_and_alerts():
    assert project([]).history == []
    site = project(
        [row(10), row(11, upload=1000, ratio=0.7)],
        idle_days=1,
        warn_unread=True,
        ratios={"1": 0.9},
    )
    assert len(site.alerts) == 4
    assert len(site.alert_kinds) == len(site.alerts)
    assert "unread" in site.alert_kinds and "ratio" in site.alert_kinds
    default_alerts = ["ratio", "idle", "seed_drop", "stale", "collect"]
    assert (
        project(
            [row(10, ratio=0)],
            stale_hours=0,
            min_ratio=0,
            alert_items=default_alerts,
        ).alerts
        == []
    )
    assert project([row(14)], hide_username=True).username == ""
    assert project([row(14, err_msg="sensitive")]).history == []


def test_retention_level_requires_fresh_successful_snapshot():
    fresh = project([row(14)], retention=True, privacy=True)
    assert not fresh.level and fresh._retention_level == "VIP"
    for rows in ([row(12)], [row(13), row(14, err_msg="failed")]):
        site = project(rows, retention=True)
        assert site.level == "VIP" and not site._retention_level


def test_buckets():
    items = [[i, 100] for i in (0, 1, 2, 3, 4, 10, 11, 50, 51)]
    assert [
        b.count for b in stats.scarcity(items + [[None, 42], [], [1, -1], [1.5, 10]])
    ] == [1, 1, 2, 2, 2, 1]


def test_level_presets_cover_sites():
    from app.plugins.siteinsights.levels import match_current, preset_levels

    cases = [
        ("sunnypt.top", "Insane User", 4),
        ("piggo.me", "猪仔", 0),
        ("pt.keepfrds.com", "Power User", 1),
        ("www.open.cd", "贵人-正六品(Elite User)", 2),
        ("pttime.org", "Power User", 2),
        ("monikadesign.uk", "User", 0),
        ("zeus.hamsters.space", "化蛹(Elite User)", 2),
        ("hudbt.hust.edu.cn", "破茧(Crazy User)", 3),
    ]
    for domain, current, expected in cases:
        levels = preset_levels(domain)
        assert levels, domain
        assert match_current(levels, current) == expected, domain


def test_level_rule_links_follow_site_navigation():
    from app.plugins.siteinsights import official
    from lxml import etree

    root = etree.HTML(
        """<html><body>
        <a href="/custom/user-level">用户等级</a>
        <a href="/adredir.php?id=6&url=%2Fforums.php%3Faction%3Dviewtopic%26forumid%3D3%26topicid%3D23">规则&amp;教程</a>
        <a href="/pages/7">用户等级 User Groups</a>
        <a href="/login.php">登录</a>
        </body></html>"""
    )
    links = official._links(root, "https://example.test/", "https://example.test/")
    urls = set(links)
    assert "https://example.test/custom/user-level" in urls
    assert any("topicid=23" in url for url in urls)
    assert "https://example.test/pages/7" in urls
    assert "https://example.test/login.php" not in urls


def test_cached_icon_falls_back_to_site_favicon(monkeypatch):
    from io import BytesIO

    from PIL import Image

    image = Image.effect_noise((32, 32), 80).convert("RGB")
    buffer = BytesIO()
    image.save(buffer, format="PNG")
    png = buffer.getvalue()

    class Response:
        def __init__(self, content):
            self.status_code = 200
            self.content = content

    calls = []

    class FakeHTTP:
        def __init__(self, **kwargs):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def close(self):
            pass

        def get_res(self, url, allow_redirects=True):
            calls.append(url)
            return Response(png if "fallback.invalid" in url else b"not-image")

    monkeypatch.setattr(stats, "RequestUtils", FakeHTTP)
    oper = Mock()
    oper.get_icon_by_domain.return_value = None
    oper.get_by_domain.return_value = SimpleNamespace(
        url="https://fallback.invalid/", cookie="c=1", ua="ua", proxy=False
    )
    icon = stats.cached_icon(oper, "fallback.invalid")
    assert icon.startswith("data:image/webp;base64,")
    assert calls == ["https://fallback.invalid/favicon.ico"]
    assert stats.cached_icon(oper, "fallback.invalid") == icon
    assert calls == ["https://fallback.invalid/favicon.ico"]

    oper.get_icon_by_domain.return_value = SimpleNamespace(base64="")
    oper.get_by_domain.return_value = SimpleNamespace(
        url="https://broken.invalid/", cookie="c=1", ua="ua", proxy=False
    )
    assert stats.cached_icon(oper, "broken.invalid") == ""
    assert calls[-1] == "https://broken.invalid/favicon.ico"
    assert stats.cached_icon(oper, "broken.invalid") == ""
    assert len(calls) == 2


def test_cached_icon_compacts_large_icons(monkeypatch):
    import base64
    from io import BytesIO

    from PIL import Image

    image = Image.effect_noise((64, 64), 80).convert("RGB")
    buffer = BytesIO()
    image.save(buffer, format="PNG")
    raw = base64.b64encode(buffer.getvalue()).decode("ascii")
    oper = Mock()
    oper.get_icon_by_domain.return_value = SimpleNamespace(base64=raw)
    icon = stats.cached_icon(oper, "large.invalid")
    assert icon.startswith("data:image/webp;base64,")
    assert len(icon) < len(raw)
    assert stats.cached_icon(oper, "large.invalid") == icon
    oper.get_icon_by_domain.return_value = SimpleNamespace(base64="YWJj")
    assert stats.cached_icon(oper, "small.invalid") == "data:image/png;base64,YWJj"


def test_collect_uses_stored_icons_and_prefetches_missing_in_background(monkeypatch):
    from threading import Event
    from time import monotonic, sleep

    with stats._icon_fetch_lock:
        stats._icon_fallback.clear()
        stats._icon_failed.clear()
        stats._icon_queue.clear()
        stats._icon_pending.clear()
    started, release = Event(), Event()
    fetched = []

    def fake_favicon(oper, domain, use_system_proxy=False):
        fetched.append(domain)
        started.set()
        assert release.wait(3)
        return "data:image/png;base64,YWJj"

    monkeypatch.setattr(stats, "_fallback_favicon", fake_favicon)
    oper = Mock()
    oper.list_active.return_value = [
        SimpleNamespace(id=1, domain="one.invalid", name="一站"),
        SimpleNamespace(id=2, domain="two.invalid", name="二站"),
    ]
    oper.get_userdata_by_domain.return_value = [row(14)]
    oper.get_icon_by_domain.side_effect = lambda domain: (
        SimpleNamespace(base64="YWJj") if domain == "one.invalid" else None
    )
    monkeypatch.setattr(stats, "SiteOper", lambda: oper)
    try:
        # 缺失站标不会在 collect 中同步访问站点，只登记后台补取。
        result = stats.collect(stats.Preferences())
        assert result.sites[0].icon.startswith("data:image/")
        assert result.sites[1].icon == ""
        assert started.wait(2)
        assert fetched == ["two.invalid"]
        # 同一站标仍在排队时不重复投递。
        assert stats.stored_icon(oper, "two.invalid") == ""
    finally:
        release.set()
        deadline = monotonic() + 2
        while monotonic() < deadline and stats._icon_workers:
            sleep(0.01)
    assert fetched == ["two.invalid"]
    with stats._icon_fetch_lock:
        stats._icon_fallback.clear()
        stats._icon_failed.clear()
        stats._icon_queue.clear()
        stats._icon_pending.clear()


def test_stored_icon_reuses_remembered_fallback(monkeypatch):
    from time import monotonic

    with stats._icon_fetch_lock:
        stats._icon_fallback.clear()
        stats._icon_failed.clear()
        stats._icon_fallback["remembered.invalid"] = (
            "data:image/png;base64,YWJj",
            monotonic(),
        )
    queued = []
    monkeypatch.setattr(
        stats, "_queue_icon_fetch", lambda domain, proxy: queued.append(domain)
    )
    oper = Mock()
    oper.get_icon_by_domain.return_value = None
    try:
        assert (
            stats.stored_icon(oper, "remembered.invalid")
            == "data:image/png;base64,YWJj"
        )
        assert queued == []
        assert stats.stored_icon(oper, "missing.invalid") == ""
        assert queued == ["missing.invalid"]
    finally:
        with stats._icon_fetch_lock:
            stats._icon_fallback.clear()


def test_collect_paginates_history_window_and_skips_old_rows(monkeypatch):
    rows = [row(day) for day in range(14, 4, -1)]

    class AsyncOper:
        def __init__(self):
            self.calls = []

        def list_active(self):
            return [SimpleNamespace(id=1, domain="one.invalid", name="一站")]

        def get_icon_by_domain(self, domain):
            return SimpleNamespace(base64="YWJj")

        async def async_get_userdata_by_domain(
            self, domain, workdate=None, *, page=None, count=None
        ):
            self.calls.append((domain, page, count))
            start = (page - 1) * count
            return rows[start : start + count]

    oper = AsyncOper()
    monkeypatch.setattr(stats, "SiteOper", lambda: oper)
    monkeypatch.setattr(stats, "USERDATA_PAGE_SIZE", 2)
    result = stats.collect(stats.Preferences(privacy=True, idle_days=0), 1, NOW)
    assert oper.calls == [("one.invalid", 1, 2), ("one.invalid", 2, 2)]
    assert [point.day for point in result.sites[0].history] == ["2026-12-14"]


def test_userdata_rows_keeps_latest_success_baseline_when_window_failed(monkeypatch):
    rows = [
        row(14, err_msg="failed"),
        row(13, err_msg="failed"),
        row(12, userid="9"),
        row(11, userid="9"),
        row(10, userid="9"),
    ]

    class AsyncOper:
        def __init__(self):
            self.calls = []

        async def async_get_userdata_by_domain(
            self, domain, workdate=None, *, page=None, count=None
        ):
            self.calls.append(page)
            start = (page - 1) * count
            return rows[start : start + count]

    oper = AsyncOper()
    monkeypatch.setattr(stats, "USERDATA_PAGE_SIZE", 2)
    selected = stats.userdata_rows(
        oper, "one.invalid", stats.Preferences(idle_days=0), NOW, 1
    )
    assert oper.calls == [1, 2]
    assert [item.updated_day for item in selected] == [
        "2026-12-14",
        "2026-12-13",
        "2026-12-12",
        "2026-12-11",
    ]
    full = stats.project(
        stats.Site(id="1", name="A"), rows, stats.Preferences(idle_days=0), NOW, 1
    )
    paged = stats.project(
        stats.Site(id="1", name="A"),
        selected,
        stats.Preferences(idle_days=0),
        NOW,
        1,
    )
    assert paged.alerts == full.alerts
    assert paged.updated == full.updated == "2026-12-12 12:00:00"
    assert [p.day for p in paged.history] == [p.day for p in full.history]


def test_userdata_rows_falls_back_for_old_host_without_pagination():
    rows = [row(14), row(13)]

    class SyncOper:
        def __init__(self):
            self.calls = []

        def get_userdata_by_domain(self, domain):
            self.calls.append(domain)
            return rows

    sync_oper = SyncOper()
    assert (
        stats.userdata_rows(sync_oper, "old.invalid", stats.Preferences(), NOW, 7)
        == rows
    )
    assert sync_oper.calls == ["old.invalid"]

    class LegacyAsyncOper:
        def __init__(self):
            self.calls = []

        def get_userdata_by_domain(self, domain):
            self.calls.append(("sync", domain))
            return rows

        async def async_get_userdata_by_domain(self, domain, workdate=None):
            return rows

    legacy = LegacyAsyncOper()
    assert (
        stats.userdata_rows(legacy, "legacy.invalid", stats.Preferences(), NOW, 7)
        == rows
    )
    assert legacy.calls == [("sync", "legacy.invalid")]


def test_userdata_window_uses_sync_in_worker_thread_without_event_loop():
    rows = [row(14), row(13)]

    class WorkerOper:
        def __init__(self):
            self.calls = []

        def get_userdata_by_domain(self, domain):
            self.calls.append(("sync", domain))
            return rows

        async def async_get_userdata_by_domain(
            self, domain, workdate=None, *, page=None, count=None
        ):
            self.calls.append(("async", page))
            return rows

    oper = WorkerOper()
    selected, truncated = stats.userdata_window(
        oper, "worker.invalid", stats.Preferences(idle_days=0), NOW, 7
    )
    assert selected == rows and truncated is False
    # 普通线程没有 AnyIO 事件循环时走同步查询，不逐站新建事件循环。
    assert oper.calls == [("sync", "worker.invalid")]


def test_history_pagination_cap_marks_truncated(monkeypatch):
    rows = [row(day, err_msg="failed") for day in range(14, 6, -1)]

    class AsyncOper:
        def __init__(self):
            self.calls = []

        def list_active(self):
            return [SimpleNamespace(id=1, domain="one.invalid", name="一站")]

        async def async_get_userdata_by_domain(
            self, domain, workdate=None, *, page=None, count=None
        ):
            self.calls.append(page)
            start = (page - 1) * count
            return rows[start : start + count]

    oper = AsyncOper()
    monkeypatch.setattr(stats, "SiteOper", lambda: oper)
    monkeypatch.setattr(stats, "USERDATA_PAGE_SIZE", 2)
    monkeypatch.setattr(stats, "USERDATA_MAX_PAGES", 2)
    result = stats.collect(stats.Preferences(privacy=True, idle_days=0), 1, NOW)
    assert oper.calls == [1, 2]
    assert stats.USERDATA_TRUNCATED_ALERT in result.sites[0].alerts
    selected, truncated = stats.userdata_window(
        oper, "one.invalid", stats.Preferences(idle_days=0), NOW, 1
    )
    assert truncated is True and len(selected) == 4
    assert oper.calls == [1, 2, 1, 2]


def test_private_collect_and_excluded(monkeypatch):
    oper = Mock()
    oper.list_active.return_value = [
        SimpleNamespace(id=i, domain=f"secret{i}", name="private") for i in (1, 2)
    ]
    oper.get_userdata_by_domain.return_value = [row(14)]
    oper.get_icon_by_domain.return_value = SimpleNamespace(base64="YWJj")
    monkeypatch.setattr(stats, "SiteOper", lambda: oper)
    result = stats.collect(stats.Preferences(privacy=True, excluded=["2"]))
    assert result.sites[0].name == "站点 1"
    assert all(
        key not in result.model_dump_json()
        for key in ["private", "Alice", "secret", "VIP", "2020-07-02"]
    )
    oper.get_userdata_by_domain.assert_called_once_with("secret1")
    oper.get_icon_by_domain.assert_not_called()
    assert stats.collect(stats.Preferences()).sites[0].icon.startswith("data:image/")
    oper.get_userdata_by_domain.side_effect = RuntimeError("private error")
    assert stats.collect(stats.Preferences()).sites[0].alerts == ["读取站点快照失败"]


def test_reports_only_include_selected_interval():
    data = stats.Snapshot(
        today="2026-12-14", sites=[project([row(12), row(13), row(14, upload=1800)])]
    )
    day = date(2026, 12, 13)
    result = report(data, day, day, 3)
    assert "100.0B" in result and "10.0B" in result and "500.0B" not in result
    assert "—" in report(data, day - timedelta(days=1), day - timedelta(days=1), 3)


def test_lifecycle_and_notifications(monkeypatch):
    instance = SiteInsights()
    instance.init_plugin({})
    assert not instance.get_state() and not instance.get_service()
    cfg = {
        "enabled": True,
        "daily": True,
        "weekly": True,
        "monthly": True,
        "warn": True,
    }
    instance.init_plugin(cfg)
    task = next(
        job for job in instance.get_service() if job["id"] == "SiteInsights.digest"
    )
    instance.init_plugin(cfg)
    send = Mock()
    monkeypatch.setattr(instance, "post_message", send)
    monkeypatch.setattr(
        plugin,
        "collect",
        lambda *_: stats.Snapshot(today="2026-12-14", sites=[project([])]),
    )
    task["func"](**task["func_kwargs"])
    send.assert_not_called()
    current = next(
        job for job in instance.get_service() if job["id"] == "SiteInsights.digest"
    )
    current["func"](**current["func_kwargs"])
    assert send.call_count >= 2
    send.reset_mock()
    instance.stop_service()
    instance.stop_service()
    current["func"](**current["func_kwargs"])
    send.assert_not_called()
    assert not instance.get_service()
    meta = instance.get_dashboard_meta()
    assert meta == [{"key": "large", "name": "站点数仓"}]
    cols, attrs, elements = instance.get_dashboard("large")
    assert cols == {"cols": 12, "md": 12, "sm": 12}
    assert attrs["title"] == "站点数仓"
    assert isinstance(elements, list) and elements[0]["component"] == "VAlert"
    assert instance.get_sidebar_nav()[0]["permission"] == "manage"


def test_period_preferences_support_today_and_migrate_legacy_quarter():
    assert stats.Preferences(days=1).days == 1
    assert stats.Preferences(days=365).days == 365
    assert stats.Preferences(days=90).days == 30
    assert stats.Preferences(days="90").days == 30


def test_api_models_and_admin(monkeypatch):
    inst = SiteInsights()
    inst.init_plugin({"days": 30})
    app = FastAPI()
    for route in inst.get_api():
        assert route["auth"] == "bear"
        app.add_api_route(
            route["path"],
            route["endpoint"],
            methods=route["methods"],
            response_model=route["response_model"],
        )
    assert set(app.openapi()["paths"]) == {
        "/snapshot",
        "/profile",
        "/level",
        "/preferences",
        "/directory",
        "/attendance",
        "/check-cron",
        "/limit-rules",
        "/monitor",
        "/monitor/refresh",
        "/refresh",
        "/refresh-login",
        "/refresh-rules",
        "/limit-rules/refresh",
        "/signin/status",
        "/signin/history",
        "/signin/run",
    }
    client = TestClient(app)
    from app.api.dependencies.auth import get_current_active_user

    user = SimpleNamespace(is_superuser=False)
    app.dependency_overrides[get_current_active_user] = lambda: user
    for path in (
        "/snapshot",
        "/profile",
        "/level?site_id=1",
        "/preferences",
        "/directory",
        "/attendance?site_id=1",
        "/check-cron?cron=invalid",
        "/monitor",
        "/refresh",
    ):
        assert client.get(path).status_code == 403
    for path, body in (
        ("/refresh", {"site_id": "1"}),
        ("/refresh-login", {"site_id": "1"}),
        ("/refresh-rules", {"site_id": "1"}),
        ("/limit-rules/refresh", {"site_id": "1"}),
        ("/monitor/refresh", {}),
    ):
        assert client.post(path, json=body).status_code == 403
    user.is_superuser = True
    monkeypatch.setattr(
        plugin, "collect", lambda *_: stats.Snapshot(today="2026-12-14", sites=[])
    )
    assert client.get(
        "/check-cron", params={"cron": "*/15 8-20 * * mon-fri"}
    ).json() == {"valid": True}
    assert client.get("/check-cron", params={"cron": "0 25 * * *"}).json() == {
        "valid": False
    }
    assert client.get("/snapshot?days=0").status_code == 422
    assert client.get("/snapshot?days=7").json()["sites"] == []
    assert client.get("/preferences").json()["days"] == 30
    user.name = "admin"
    user.settings = {"nickname": "Alex"}
    user.avatar = "data:image/ico;base64,YWJj"
    user.email = "alex@example.org"
    snapshot = client.get("/snapshot").json()
    assert snapshot["profile"] == {
        "name": "Alex",
        "avatar": user.avatar,
        "email": "alex@example.org",
    }
    assert snapshot["owner"] == snapshot["profile"]
    inst.init_plugin({"hide_username": True})
    hidden = client.get("/snapshot").json()
    assert hidden["profile"] is None
    # 「隐藏用户名」只影响站点账号与页面称呼，「PT 档案」仍展示账号资料。
    assert hidden["owner"] == {
        "name": "Alex",
        "avatar": user.avatar,
        "email": "alex@example.org",
    }
    inst.init_plugin({"privacy": True})
    private = client.get("/snapshot").json()
    assert private["profile"] is None
    assert private["owner"] is None
    user.avatar = "https://example.org/external"
    user.settings = None
    assert stats.viewer(user, stats.Preferences()) == stats.Profile(
        name="admin", avatar="", email="alex@example.org"
    )
    user.email = "not-an-email"
    assert stats.viewer(user, stats.Preferences()).email == ""


def test_homepage_and_privacy(monkeypatch):
    assert (
        stats.homepage("https://demo.invalid:8443/path?q=hidden#detail")
        == "https://demo.invalid:8443/"
    )
    assert stats.homepage("http://[::1]:8080/") == "http://[::1]:8080/"
    for bad in (
        None,
        "javascript:alert(1)",
        "https://user:pass@example.org/",
        "https://a:bad",
        "//example.org",
    ):
        assert stats.homepage(bad) == ""
    oper = Mock()
    oper.list_active.return_value = [
        SimpleNamespace(
            id=1, name="Test", domain="a.invalid", url="https://a.invalid/?private=1"
        )
    ]
    regular = next(stats.entries(oper, stats.Preferences()))[0]
    private = next(stats.entries(oper, stats.Preferences(privacy=True)))[0]
    assert regular.url == "https://a.invalid/"
    assert private.url == "" and "a.invalid" not in private.model_dump_json()


def test_signin_result_uses_today_and_site_id(monkeypatch):
    instance = SiteInsights()
    instance.init_plugin({})
    today = "2026-12-14"

    def snapshot(*_):
        return stats.Snapshot(
            today=today, sites=[stats.Site(id=str(i), name="same") for i in range(6)]
        )

    monkeypatch.setattr(plugin, "collect", snapshot)
    read = Mock(
        return_value={
            "results": {
                "0": {"success": True, "message": "今日已签到"},
                "1": {"success": False, "logged_in": True, "message": "今日未签到"},
                "2": {"success": False, "logged_in": True},
                "3": {"success": True, "message": "登录成功"},
                "4": {"success": "false"},
                "5": {"success": False, "logged_in": False, "message": "登录失败"},
            }
        }
    )
    monkeypatch.setattr(instance, "get_data", read)
    result = instance.snapshot(None)
    assert (
        (),
        {"key": f"签到-{today}", "plugin_id": "AutoSignIn"},
    ) in [tuple(call) for call in read.call_args_list]
    assert [s.signed_today for s in result.sites] == [
        True,
        False,
        None,
        None,
        None,
        None,
    ]
    for unavailable in [None, {"results": []}, {"do": [0, 1]}]:
        read.return_value = unavailable
        instance._snapshot_cache = None
        assert all(s.signed_today is None for s in instance.snapshot(None).sites)
    read.side_effect = RuntimeError("read failed")
    instance._snapshot_cache = None
    assert all(s.signed_today is None for s in instance.snapshot(None).sites)


def test_access_snapshot_uses_host_statistics(monkeypatch):
    oper = Mock()
    oper.list_active.return_value = [
        SimpleNamespace(id=i, domain=f"private{i}", name="Secret") for i in range(4)
    ]
    oper.get_userdata_by_domain.return_value = []

    async def records():
        return [
            SimpleNamespace(domain=f"private{i}", lst_state=state, lst_mod_date=stamp)
            for i, (state, stamp) in enumerate(
                [
                    (0, "2026-12-14 13:45:00"),
                    (1, "2026-12-13 10:00:00"),
                    (0, "invalid"),
                    (2, "2026-12-14 10:00:00"),
                ]
            )
        ]

    oper.async_list_statistics = records
    monkeypatch.setattr(stats, "SiteOper", lambda: oper)
    instance = SiteInsights()
    instance.init_plugin({"privacy": True})
    app = FastAPI()
    app.add_api_route("/snapshot", instance.snapshot, response_model=stats.Snapshot)
    app.dependency_overrides[plugin.get_current_active_superuser] = lambda: (
        SimpleNamespace(name="me")
    )
    client = TestClient(app)
    response = client.get("/snapshot")
    assert "private" not in response.text and "Secret" not in response.text
    sites = response.json()["sites"]
    assert [site["reachable"] for site in sites] == [True, False, None, None]
    expected = datetime.fromisoformat("2026-12-14 13:45:00").astimezone(
        stats.plugin_now().tzinfo
    )
    assert sites[0]["checked_at"] == expected.strftime("%Y-%m-%d %H:%M:%S")
    assert sites[2]["checked_at"] == ""
    del oper.async_list_statistics
    instance._snapshot_cache = None
    assert client.get("/snapshot").json()["sites"][0]["reachable"] is None


def test_recent_failure_keeps_last_success_outside_window():
    site = project(
        [row(10, user_level="VIP"), row(14, err_msg="采集失败")],
        days=1,
        idle_days=1,
    )
    assert site.level == "VIP"
    assert site.updated.startswith("2026-12-10")
    assert len(site.history) == 1 and site.history[0].day == "2026-12-10"
    assert "最近采集失败" in site.alerts
    assert "暂无有效快照" not in site.alerts


def test_recent_invalid_timestamp_success_still_falls_back():
    site = project(
        [
            row(10, user_level="VIP"),
            row(14, updated_time="99:99:99"),
        ],
        days=1,
        idle_days=1,
    )
    assert site.level == "VIP"
    assert site.updated.startswith("2026-12-10")
    assert len(site.history) == 1 and site.history[0].day == "2026-12-10"
    assert "暂无有效快照" not in site.alerts


def test_recent_future_timestamp_does_not_block_fallback():
    site = project(
        [
            row(10, user_level="VIP"),
            row(14, updated_day="2026-12-20"),
        ],
        days=1,
        idle_days=1,
    )
    assert site.level == "VIP"
    assert site.updated.startswith("2026-12-10")
    assert "暂无有效快照" not in site.alerts


def test_fallback_skips_invalid_older_timestamp():
    site = project(
        [
            row(10, user_level="VIP"),
            row(12, updated_time="not-a-time"),
            row(14, err_msg="采集失败"),
        ],
        days=1,
        idle_days=1,
    )
    assert site.level == "VIP"
    assert site.updated.startswith("2026-12-10")
    assert "最近采集失败" in site.alerts
    assert "暂无有效快照" not in site.alerts


def test_profile_stats_cache_and_identities(monkeypatch):
    instance = SiteInsights()
    instance.init_plugin({"enabled": True})
    storage: dict = {}
    monkeypatch.setattr(
        instance, "get_data", lambda key, plugin_id=None: storage.get(key)
    )
    monkeypatch.setattr(
        instance, "save_data", lambda key, value: storage.__setitem__(key, value)
    )
    calls: list = []
    monkeypatch.setattr(
        plugin,
        "read_profile_stats",
        lambda host, **kwargs: (
            calls.append(kwargs)
            or {
                "releases": 9,
                "email": "jiediao1995@gmail.com",
                "bonus_per_hour": 147.17,
                "message": "ok",
            }
        ),
    )
    host = SimpleNamespace(id=1, domain="a.invalid", cookie="c=1", is_active=True)
    now = plugin.plugin_now()
    instance._load_profile_stats(
        "1", host, stats.Preferences(), now, userid="1", username="jiediao"
    )
    assert calls and storage["profile-stats"]["1"]["releases"] == 9
    assert storage["profile-stats"]["1"]["ok"] is True
    # 24 小时内重复刷新复用缓存，不重复请求个人中心。
    instance._load_profile_stats(
        "1", host, stats.Preferences(), now, userid="1", username="jiediao"
    )
    assert len(calls) == 1
    # 缺少 Cookie 与隐私模式都不请求。
    instance._load_profile_stats(
        "2",
        SimpleNamespace(id=2, domain="b.invalid", cookie="", is_active=True),
        stats.Preferences(),
        now,
    )
    instance._load_profile_stats(
        "1", host, stats.Preferences(privacy=True), now, force=True
    )
    assert len(calls) == 1

    def site(site_id, username):
        item = stats.Site(id=site_id, name=f"站点{site_id}", username="")
        item._username = username
        return item

    storage["profile-stats"]["3"] = {
        "saved_at": now.isoformat(timespec="seconds"),
        "ok": True,
        "releases": None,
        "email": "jiediao1995@gmail.com",
        "bonus_per_hour": None,
    }
    storage["profile-stats"]["2"] = {
        "saved_at": now.isoformat(timespec="seconds"),
        "ok": True,
        "releases": None,
        "email": "244017248@qq.com",
        "bonus_per_hour": 20.0,
    }
    data = stats.Snapshot(
        today="2026-12-31",
        sites=[
            site("1", "jiediao"),
            site("2", "diaojie"),
            site("3", "jiediao"),
            site("4", "2.156 TB"),
        ],
    )
    instance._apply_profile_stats(data, stats.Preferences())
    first, second, third = data.sites[:3]
    assert first.releases == 9 and first.hourly_bonus == 147.17
    assert first.email == "jiediao1995@gmail.com"
    assert second.releases is None and second.hourly_bonus == 20.0
    assert third.email == "jiediao1995@gmail.com"
    # 流量数值误填的用户名（如 "2.156 TB"）不计入身份汇总。
    assert data.identities.usernames == [
        stats.Identity(value="jiediao", count=2),
        stats.Identity(value="diaojie", count=1),
    ]
    assert data.identities.emails == [
        stats.Identity(value="jiediao1995@gmail.com", count=2),
        stats.Identity(value="244017248@qq.com", count=1),
    ]

    private = stats.Snapshot(today="2026-12-31", sites=[stats.Site(id="1", name="A")])
    instance._apply_profile_stats(private, stats.Preferences(privacy=True))
    assert private.sites[0].email == "" and private.sites[0].releases is None
    assert private.identities.usernames == [] and private.identities.emails == []


def test_profile_stats_merges_api_and_tnode(monkeypatch):
    from app.plugins.siteinsights.api_sites import ApiUser

    instance = SiteInsights()
    instance.init_plugin({"enabled": True})
    storage: dict = {}
    monkeypatch.setattr(
        instance, "get_data", lambda key, plugin_id=None: storage.get(key)
    )
    monkeypatch.setattr(
        instance, "save_data", lambda key, value: storage.__setitem__(key, value)
    )
    now = plugin.plugin_now()
    page_calls: list = []
    monkeypatch.setattr(
        plugin,
        "read_profile_stats",
        lambda *a, **k: (
            page_calls.append("page")
            or {
                "releases": None,
                "email": "",
                "bonus_per_hour": None,
                "message": "",
            }
        ),
    )
    monkeypatch.setattr(
        plugin,
        "read_api_user",
        lambda host, proxy=False: ApiUser(
            source="API",
            username="jiediao",
            email="jiediao1995@gmail.com",
            releases=35,
            hourly_bonus=115.409,
        ),
    )
    # 仅 API Key 的站点不发网页请求，直接使用开放接口字段。
    host = SimpleNamespace(
        id=9,
        domain="m-team.cc",
        cookie="",
        apikey="key",
        ua="",
        url="https://kp.m-team.cc/",
    )
    instance._load_profile_stats("9", host, stats.Preferences(), now)
    assert page_calls == []
    saved = storage["profile-stats"]["9"]
    assert saved["version"] == plugin.PROFILE_STATS_VERSION
    assert saved["email"] == "jiediao1995@gmail.com"
    assert saved["releases"] == 35 and saved["bonus_per_hour"] == 115.409
    assert saved["username"] == "jiediao"

    # TNode 站点通过开放接口补邮箱与用户名。
    monkeypatch.setattr(plugin, "read_api_user", lambda host, proxy=False: None)
    monkeypatch.setattr(plugin.tnode, "is_tnode", lambda host: True)
    monkeypatch.setattr(
        plugin.tnode,
        "read_user",
        lambda host, proxy=False: ApiUser(
            source="TNode API", username="jiediao", email="zhuque@example.org"
        ),
    )
    tnode_host = SimpleNamespace(
        id=35,
        domain="zhuque.in",
        cookie="c=1",
        apikey="",
        ua="",
        url="https://zhuque.in/",
    )
    instance._load_profile_stats("35", tnode_host, stats.Preferences(), now)
    tnode_saved = storage["profile-stats"]["35"]
    assert tnode_saved["email"] == "zhuque@example.org"
    assert tnode_saved["username"] == "jiediao"
    assert page_calls == ["page"]


def test_profile_stats_low_privacy_uid_and_link(monkeypatch):
    instance = SiteInsights()
    instance.init_plugin({"enabled": True})
    storage: dict = {}
    monkeypatch.setattr(
        instance, "get_data", lambda key, plugin_id=None: storage.get(key)
    )
    monkeypatch.setattr(
        instance, "save_data", lambda key, value: storage.__setitem__(key, value)
    )
    now = plugin.plugin_now()
    monkeypatch.setattr(
        plugin,
        "read_profile_stats",
        lambda *a, **k: {
            "releases": None,
            "email": "",
            "bonus_per_hour": None,
            "uid": "5962",
            "engine": "unit3d",
            "message": "",
        },
    )
    host = SimpleNamespace(
        id=43,
        domain="monikadesign.uk",
        cookie="c=1",
        apikey="",
        ua="",
        url="https://monikadesign.uk/",
    )
    instance._load_profile_stats(
        "43", host, stats.Preferences(), now, username="jiediao"
    )
    saved = storage["profile-stats"]["43"]
    assert saved["uid"] == "5962"
    assert saved["low_privacy"] == "https://monikadesign.uk/users/jiediao"

    site = stats.Site(id="43", name="莫妮卡", url="https://monikadesign.uk/")
    data = stats.Snapshot(today="2026-12-31", sites=[site])
    instance._apply_profile_stats(data, stats.Preferences())
    assert site.uid == "5962"
    assert site.low_privacy == "https://monikadesign.uk/users/jiediao"

    # 无解析缓存时用宿主 userid 兜底 NexusPHP 低隐私链接
    fallback = stats.Site(id="10", name="观众", url="https://audiences.me/")
    fallback._userid = "29756"
    data2 = stats.Snapshot(today="2026-12-31", sites=[fallback])
    instance._apply_profile_stats(data2, stats.Preferences())
    assert fallback.uid == "29756"
    assert fallback.low_privacy == "https://audiences.me/userdetails.php?id=29756"

    private = stats.Snapshot(
        today="2026-12-31",
        sites=[stats.Site(id="43", name="X", url="https://x.invalid/")],
    )
    instance._apply_profile_stats(private, stats.Preferences(privacy=True))
    assert private.sites[0].uid == "" and private.sites[0].low_privacy == ""

    cfg = stats.Preferences(
        low_privacy_sites=[
            {
                "id": "10",
                "name": "观众",
                "uid": "29756",
                "link": "https://audiences.me/userdetails.php?id=29756",
            },
            {
                "id": "10",
                "name": "观众",
                "uid": "29756",
                "link": "https://audiences.me/userdetails.php?id=29756",
            },
            {"id": "2", "name": "无链接", "uid": "1", "link": "javascript:alert(1)"},
            {
                "id": "3",
                "name": "家园",
                "uid": "132629",
                "link": "https://hdhome.org/userdetails.php?id=132629",
            },
            {
                "id": "4",
                "name": "朱雀",
                "uid": "2046",
                "link": "https://zhuque.in/user/info/2046",
            },
            {
                "id": "5",
                "name": "莫妮卡",
                "uid": "5962",
                "link": "https://monikadesign.uk/users/jiediao",
            },
        ]
    )
    assert [item.id for item in cfg.low_privacy_sites] == ["10", "3", "4"]
