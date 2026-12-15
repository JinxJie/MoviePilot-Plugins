from datetime import date, timedelta
from types import SimpleNamespace
from typing import ClassVar
from unittest.mock import Mock

import pytest
from app.plugins import siteinsights as plugin
from app.plugins.siteinsights import retention_profile as profile
from app.plugins.siteinsights.retention import (
    Confirmation,
    ProfileRefreshRequest,
    Rule,
    evaluate,
)
from app.plugins.siteinsights.statistics import Site, Snapshot

TODAY = date(2026, 12, 14)
DAYS = [7, 3, 1]


def page(body: str, who: str = "alice", uid: str = "42") -> str:
    return (
        "<html><body>"
        f'<nav><a href="logout.php">退出</a><a href="userdetails.php?id={uid}">{who}</a></nav>'
        f"<h1>{who}</h1><table><tr><td>Username</td><td>{who}</td></tr>"
        f"<tr><td>User ID</td><td>{uid}</td></tr>{body}</table></body></html>"
    )


@pytest.mark.parametrize(
    ("body", "expected"),
    [
        (
            '<tr><td class="rowhead">最近登录</td><td class="rowfollow">2026-12-13 21:00:00</td></tr>',
            date(2026, 12, 13),
        ),
        ("<tr><th>上次登录：</th><td>2026/12/11 08:15</td></tr>", date(2026, 12, 11)),
        (
            "<tr><th>Last Login</th><td>Dec 12, 2026 10:00 AM</td></tr>",
            date(2026, 12, 12),
        ),
        (
            "<tr><th>Last Login Time</th><td>05 December 2026</td></tr>",
            date(2026, 12, 5),
        ),
        ("<tr><th>最近登入</th><td>2026年12月10日 09:30</td></tr>", date(2026, 12, 10)),
        (
            '<tr><th>上次登錄時間</th><td><time datetime="2026-12-09T20:30:00+08:00">3 days ago</time></td></tr>',
            date(2026, 12, 9),
        ),
        ("<li>Last Login: <span>2026-12-08 08:00</span></li>", date(2026, 12, 8)),
        ("<dl><dt>最近登录</dt><dd>2026.12.07 12:05</dd></dl>", date(2026, 12, 7)),
        (
            "<div><span>Last Login</span><span>2026-12-06</span></div>",
            date(2026, 12, 6),
        ),
        ("<div><p>最近登录 <b>2026-12-04 11:22</b></p></div>", date(2026, 12, 4)),
        (
            "<div>Last Login: <time datetime='2026-12-03T08:00:00Z'>Yesterday</time></div>",
            date(2026, 12, 3),
        ),
        ("<div>Last Login: Today 08:00</div>", TODAY),
        ("<div>最近登录：今天 08:00</div>", TODAY),
        ("<div>Last Login: Yesterday 21:00</div>", TODAY - timedelta(days=1)),
    ],
)
def test_explicit_login_date_formats(body, expected):
    assert profile.parse_last_login(page(body), TODAY, "42", "alice") == expected


@pytest.mark.parametrize(
    "body",
    [
        "<tr><th>Last Login</th><td>Never</td></tr><tr><th>Last Activity</th><td>2026-12-13</td></tr>",
        "<tr><th>Last Login IP</th><td>2026-12-13</td></tr>",
        "<tr><th>最近访问记录</th><td>共 26 条记录</td></tr>",
        "<tr><th>最近登录</th><td>2 hours ago</td></tr>",
        "<tr><th>最近登录</th><td>2027-01-10</td></tr>",
        '<tr style="display:none"><th>最近登录</th><td>2026-12-13</td></tr>',
        "<script>document.write('最近登录 2026-12-13')</script>",
        "",
    ],
)
def test_ambiguous_missing_hidden_and_future_dates_are_ignored(body):
    assert profile.parse_last_login(page(body), TODAY, "42", "alice") is None


@pytest.mark.parametrize(
    ("body", "expected", "at"),
    [
        (
            '<tr><td class="rowhead">最近动向</td><td class="rowfollow">2026-12-15 13:39:24 (< 1分前)</td></tr>',
            date(2026, 12, 15),
            "2026-12-15 13:39:24",
        ),
        (
            '<tr><td class="rowhead">最近動向</td><td class="rowfollow">2026-12-15 12:01:38</td></tr>',
            date(2026, 12, 15),
            "2026-12-15 12:01:38",
        ),
        (
            '<div class="meta"><span><i class="far fa-clock" aria-hidden="true"></i>最近动向：2026-12-15 13:40:20 (<span title="2026-12-15 13:40:20">&lt; 1分前</span>)</span></div>',
            date(2026, 12, 15),
            "2026-12-15 13:40:20",
        ),
        (
            '<div><span class="font-bold">最近动向：</span><span>2026-12-15 13:38:16 (2分钟前)</span></div>',
            date(2026, 12, 15),
            "2026-12-15 13:38:16",
        ),
        (
            "<li>Last Activity: 2026-12-13 08:00</li>",
            date(2026, 12, 13),
            "2026-12-13 08:00:00",
        ),
    ],
)
def test_recent_activity_field_is_used_when_login_field_absent(
    monkeypatch, body, expected, at
):
    result = read_pages(monkeypatch, page(body))
    assert result.day == expected and result.at == at
    assert result.message == profile.MESSAGE_OK


def test_recent_activity_does_not_override_explicit_login_field():
    html = page(
        "<tr><th>Last Login</th><td>Never</td></tr>"
        "<tr><th>最近动向</th><td>2026-12-15 13:39:24</td></tr>"
    )
    assert profile.parse_last_login(html, TODAY, "42", "alice") is None


def test_identity_accepts_profile_links_and_title_username():
    linked = (
        '<a href="logout.php">退出</a><div class="bar">'
        '<a href="userdetails.php?id=42">alice</a></div>'
        "<div>最近动向：2026-12-13 09:30:00</div>"
    )
    assert profile.parse_last_login(linked, TODAY, "42", "alice") == date(2026, 12, 13)
    titled = (
        "<title>站点 :: 用户详情 - alice - Powered by NexusPHP</title>"
        '<a href="logout.php">退出</a><p>最近动向：2026-12-13 09:30:00</p>'
    )
    assert profile.parse_last_login(titled, TODAY, "", "alice") == date(2026, 12, 13)
    assert profile.parse_last_login(titled, TODAY, "", "bob") is None


def test_account_must_be_verified_and_logout_required():
    html = page("<tr><td>最近登录</td><td>2026-12-13</td></tr>")
    assert profile.parse_last_login(html, TODAY, "42", "alice") == date(2026, 12, 13)
    assert profile.parse_last_login(html, TODAY, "42", "bob") is None
    assert profile.parse_last_login(html, TODAY, "99", "alice") is None
    assert profile.parse_last_login(html, TODAY, "42", "bob") is None
    no_name = '<a href="logout.php">退出</a><table><tr><th>最近登录</th><td>2026-12-13</td></tr></table>'
    assert profile.parse_last_login(no_name, TODAY, "42", "") is None
    assert profile.parse_last_login(no_name, TODAY, "", "alice") is None
    login_page = (
        '<form action="login.php"><input name="username"><input type="password"></form>'
        "<tr><th>最近登录</th><td>2026-12-13</td></tr>"
    )
    assert profile.parse_last_login(login_page, TODAY, "42", "alice") is None
    wrong_name = page(
        "<tr><td>最近登录</td><td>2026-12-13</td></tr>", who="mallory", uid="99"
    )
    assert profile.parse_last_login(wrong_name, TODAY, "42", "alice") is None


def test_generic_heading_and_gazelle_layout():
    html = (
        '<a href="logout.php">Logout</a><div class="user-info">'
        "<h2>alice (Power User)</h2><table><tr><td>Last Login</td><td>2026-12-13 07:15</td></tr></table></div>"
    )
    assert profile.parse_last_login(html, TODAY, "", "alice") == date(2026, 12, 13)


@pytest.mark.parametrize(
    "html",
    [
        (
            '<a href="logout.php">退出</a><div><span>用户名：</span><div>'
            '<a href="userdetails.php?id=42"><b>alice</b></a>'
            '<img title="四周年站庆勋章"></div></div>'
            "<div>最近动向：2026-12-13 09:30:00</div>"
        ),
        (
            '<a href="logout.php">退出</a><table><tr><td>用户名</td><td>'
            '<a href="userdetails.php?id=42"><b>alice</b></a>'
            '<b title="发布者：0级">勋章</b>[用户可用]</td></tr>'
            "<tr><td>最近动向</td><td>2026-12-13 09:30:00</td></tr></table>"
        ),
    ],
)
def test_username_ignores_medals_and_labeled_badges(html):
    assert profile.parse_last_login(html, TODAY, "42", "alice") == date(2026, 12, 13)


def test_users_path_english_weekday_and_pm_time(monkeypatch):
    html = (
        "<title>alice - 会员 - MonikaDesign</title>"
        '<a href="logout.php">退出</a><table>'
        "<tr><td>上次登录时间</td><td>Sun, Dec 13, 2026 5:43 PM (1秒前)</td></tr>"
        "</table>"
    )
    result = read_pages(monkeypatch, html)
    assert result.day == date(2026, 12, 13) and result.at == "2026-12-13 17:43:00"
    assert result.message == profile.MESSAGE_OK


def test_non_numeric_snapshot_id_is_not_compared_with_page_numeric_uid(monkeypatch):
    html = (
        "<title>alice - 会员 - MonikaDesign</title>"
        '<a href="logout.php">退出</a><table>'
        "<tr><td>用户 ID</td><td>5962</td></tr>"
        "<tr><td>上次登录时间</td><td>Sun, Dec 13, 2026 5:43 PM (1秒前)</td></tr>"
        "</table>"
    )
    monkeypatch.setattr(profile, "RequestUtils", FakeHTTP)
    FakeHTTP.calls = []
    FakeHTTP.responses = [FakeResponse(200, html)]
    result = profile.read_last_login(site(), "alice", "alice", TODAY)
    assert result.day == date(2026, 12, 13) and result.message == profile.MESSAGE_OK


def test_uuid_account_uses_uuid_profile_route(monkeypatch):
    uid = "0339491e-e3d1-4bbb-ab83-be74ea979ca0"
    html = (
        "<title>xloli :: 用户详情 - alice - Powered by NexusPHP</title>"
        '<a href="logout.php">退出</a><h1>alice</h1>'
        "<table><tr><th>用户名</th><td>alice</td></tr>"
        "<tr><th>最近动向</th><td>2026-12-13 17:43:37</td></tr></table>"
    )
    monkeypatch.setattr(profile, "RequestUtils", FakeHTTP)
    FakeHTTP.calls = []
    FakeHTTP.responses = [FakeResponse(200, html)]
    result = profile.read_last_login(site(), uid, "alice", TODAY)
    assert result.day == date(2026, 12, 13)
    assert FakeHTTP.calls == [
        (f"https://one.invalid/userdetails.php?uuid={uid}", False)
    ]


def site(cookie="test=cookie"):
    return SimpleNamespace(
        is_active=True,
        domain="one.invalid",
        url="https://one.invalid/",
        cookie=cookie,
        ua="test-agent",
        proxy=False,
    )


class FakeResponse:
    def __init__(self, status=200, text=""):
        self.status_code = status
        self.text = text


class FakeHTTP:
    responses: ClassVar[list[FakeResponse]] = []
    calls: ClassVar[list[tuple[str, bool]]] = []
    kwargs: ClassVar[dict] = {}

    def __init__(self, **kwargs):
        self.kwargs = kwargs
        FakeHTTP.kwargs = kwargs

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def close(self):
        pass

    def get_res(self, url, allow_redirects=True):
        FakeHTTP.calls.append((url, allow_redirects))
        return FakeHTTP.responses.pop(0) if FakeHTTP.responses else None

    @staticmethod
    def get_decoded_html_content(response):
        return response.text


def test_read_only_profile_requests_and_fallback(monkeypatch):
    FakeHTTP.responses = [
        FakeResponse(404),
        FakeResponse(200, page("<tr><td>最近登录</td><td>2026-12-13 21:00</td></tr>")),
    ]
    FakeHTTP.calls = []
    monkeypatch.setattr(profile, "RequestUtils", FakeHTTP)
    result = profile.read_last_login(site(), "42", "alice", TODAY)
    assert result.day == date(2026, 12, 13) and result.message == profile.MESSAGE_OK
    assert FakeHTTP.calls == [
        ("https://one.invalid/userdetails.php?id=42", False),
        ("https://one.invalid/user.php?id=42", False),
    ]
    assert FakeHTTP.kwargs["cookies"] == "test=cookie"
    assert FakeHTTP.kwargs["verify"] is True
    assert FakeHTTP.kwargs["timeout"] == 6
    assert FakeHTTP.kwargs["accept_type"] == "text/html"


def read_pages(monkeypatch, *pages):
    monkeypatch.setattr(profile, "RequestUtils", FakeHTTP)
    monkeypatch.setattr(
        FakeHTTP, "responses", [FakeResponse(200, html) for html in pages]
    )
    monkeypatch.setattr(FakeHTTP, "calls", [])
    return profile.read_last_login(site(), "42", "alice", TODAY)


@pytest.mark.parametrize(
    ("body", "expected"),
    [
        ("<tr><th>封存状态</th><td><b>已封存</b></td></tr>", True),
        ("<tr><td>账号封存：</td><td>未封存</td></tr>", False),
        ("<dl><dt>是否封存</dt><dd>否</dd></dl>", False),
        ("<div>帳號封存狀態：是</div>", True),
        ("<div><span>Parked</span><span>YES</span></div>", True),
        ("<li>Account parked: <strong>No</strong></li>", False),
        ("<p>Parking status: Not parked</p>", False),
        ("<p>Parked: true</p><p>封存状态：已封存</p>", True),
        ("<p>Parked: yes</p><p>是否封存：否</p>", None),
        ("<tr><th>Parked</th><td></td><td>Yes</td></tr>", None),
        ("<tr><th>账号状态</th><td>正常</td></tr>", None),
        ("<tr><th>UID</th><td>99</td></tr><p>Parked: yes</p>", None),
        ("<p>Username: bob</p><p>是否封存：是</p>", None),
        ("<p>已封存</p><p>Not parked</p>", None),
        ("<p>说明：账号封存：是</p><p>Parked: yes means inactive</p>", None),
        ('<a href="park.php"><span>Parked: yes</span></a>', None),
        ('<tr><th>封存状态</th><td><a href="park.php">封存</a></td></tr>', None),
        ("<p hidden>Parked: yes</p><script>是否封存：是</script>", None),
        ('<p title="Parked: yes">设置封存</p>', None),
        ("", None),
    ],
)
def test_parked_requires_explicit_profile_field(monkeypatch, body, expected):
    html = page(body + "<tr><th>Last Login</th><td>Today</td></tr>")
    result = read_pages(monkeypatch, html)
    assert result.parked is expected
    assert result.day == TODAY and result.message == profile.MESSAGE_OK
    assert FakeHTTP.calls == [("https://one.invalid/userdetails.php?id=42", False)]


@pytest.mark.parametrize(
    "html",
    [
        page("<p>Parked: Yes</p>", who="bob"),
        page("<p>Parked: Yes</p>", uid="99"),
        '<a href="logout.php">Logout</a><p>Parked: Yes</p>',
        '<form action="login.php"><input type="password"></form><h1>alice</h1><p>Parked: Yes</p>',
    ],
)
def test_unverified_parked_is_never_carried_to_next_page(monkeypatch, html):
    result = read_pages(monkeypatch, html, page("<p>Last Login: Today</p>"))
    assert result == profile.ProfileResult(
        TODAY, profile.MESSAGE_OK, None, TODAY.isoformat()
    )
    assert result.parked is None


def test_parked_without_date_and_conflicting_fallback(monkeypatch):
    first = page("<p>账号封存：未封存</p>")
    result = read_pages(monkeypatch, first)
    assert result.day is None and result.message == profile.MESSAGE_NO_DATE
    assert result.parked is False
    assert len(FakeHTTP.calls) == 3
    result = read_pages(monkeypatch, first, page("<p>Last Login: Today</p>"))
    assert result.day == TODAY and result.parked is False
    other = page("<p>Parked: Yes</p><p>Last Login: Today</p>")
    result = read_pages(monkeypatch, first, other)
    assert result.day == TODAY and result.parked is None
    assert len(FakeHTTP.calls) == 2


def test_profile_failures_report_safe_messages(monkeypatch):
    assert (
        profile.read_last_login(site(""), "42", "alice", TODAY).message
        == profile.MESSAGE_NO_COOKIE
    )
    http_site = site()
    http_site.url = "http://one.invalid/"
    assert (
        profile.read_last_login(http_site, "42", "alice", TODAY).message
        == profile.MESSAGE_NOT_SECURE
    )
    no_account = profile.read_last_login(site(), "", "", TODAY)
    assert no_account.message == profile.MESSAGE_NO_ACCOUNT

    FakeHTTP.calls = []
    FakeHTTP.responses = []
    monkeypatch.setattr(profile, "RequestUtils", FakeHTTP)
    assert (
        profile.read_last_login(site(), "42", "", TODAY).message
        == profile.MESSAGE_UNAVAILABLE
    )

    login = '<form action="login.php"><input type="password"></form>'
    FakeHTTP.responses = [FakeResponse(200, login), FakeResponse(200, login)]
    assert (
        profile.read_last_login(site(), "42", "", TODAY).message
        == profile.MESSAGE_LOGGED_OUT
    )

    redirect = FakeResponse(302)
    redirect.headers = {"Location": "login.php?returnto=userdetails.php"}
    FakeHTTP.responses = [redirect, redirect, redirect]
    assert (
        profile.read_last_login(site(), "42", "alice", TODAY).message
        == profile.MESSAGE_LOGGED_OUT
    )

    FakeHTTP.responses = [
        FakeResponse(
            200,
            page("<tr><td>最近登录</td><td>2026-12-13</td></tr>", who="bob", uid="99"),
        ),
        FakeResponse(
            200,
            page("<tr><td>最近登录</td><td>2026-12-13</td></tr>", who="bob", uid="99"),
        ),
    ]
    assert (
        profile.read_last_login(site(), "42", "alice", TODAY).message
        == profile.MESSAGE_MISMATCH
    )

    FakeHTTP.responses = [
        FakeResponse(200, page("<tr><td>最近登录</td><td>Never</td></tr>"))
    ] * 2
    assert (
        profile.read_last_login(site(), "42", "alice", TODAY).message
        == profile.MESSAGE_NO_DATE
    )

    class Failing(FakeHTTP):
        def get_res(self, url, allow_redirects=True):
            raise TimeoutError()

    monkeypatch.setattr(profile, "RequestUtils", Failing)
    assert (
        profile.read_last_login(site(), "42", "alice", TODAY).message
        == profile.MESSAGE_UNAVAILABLE
    )


def harness(monkeypatch):
    cfg = {
        "retention": True,
        "retention_notify": True,
        "retention_rules": {"1": {"days": 30}},
    }
    instance = plugin.SiteInsights()
    instance.init_plugin(cfg)
    storage = {}
    monkeypatch.setattr(
        instance, "get_data", lambda key, plugin_id=None: storage.get(key)
    )
    monkeypatch.setattr(
        instance, "save_data", lambda key, value: storage.__setitem__(key, value)
    )
    monkeypatch.setattr(instance, "post_message", Mock())
    site_snapshot = Site(
        id="1", name="站点 1", reachable=True, checked_at="2026-12-14 10:00:00"
    )
    site_snapshot._account = "private1"
    site_snapshot._userid = "42"
    site_snapshot._username = "alice"
    data = Snapshot(today=TODAY.isoformat(), sites=[site_snapshot])
    monkeypatch.setattr(plugin, "collect", lambda *_: data)
    return instance, data, storage, cfg


def test_profile_preferred_over_manual_and_refresh_persists(monkeypatch):
    instance, _, storage, _ = harness(monkeypatch)
    host_site = SimpleNamespace(is_active=True, domain="one.invalid")
    oper = SimpleNamespace(get=lambda site_id: host_site)
    monkeypatch.setattr(plugin, "SiteOper", lambda: oper)
    read = Mock(
        return_value=profile.ProfileResult(
            day=date(2026, 12, 10), message=profile.MESSAGE_OK
        )
    )
    monkeypatch.setattr(plugin, "read_last_login", read)
    storage["retention-dates"] = {"private1": {"manual": "2026-12-01"}}

    before = instance.snapshot(None).sites[0].retention
    assert before.source == "手动确认" and before.remaining == 17
    response = instance.refresh_login(None, ProfileRefreshRequest(site_id="1"))
    assert response.saved and response.last_login == "2026-12-10"
    assert response.message == profile.MESSAGE_OK
    read.assert_called_once_with(host_site, "42", "alice", TODAY)
    assert storage["retention-dates"]["private1"]["profile"] == "2026-12-10"
    assert storage["retention-dates"]["private1"]["manual"] == "2026-12-01"
    assert "signin" not in storage["retention-dates"]["private1"]

    after = instance.snapshot(None).sites[0].retention
    assert (
        after.source == "站点个人中心"
        and after.due == "2027-01-09"
        and after.remaining == 26
    )
    # 手动补录作为兜底，可覆盖个人中心记录，下次读取会再次以个人中心为准。
    manual = instance.confirm_login(
        None, Confirmation(site_id="1", day=date(2026, 12, 12), revision=after.revision)
    )
    assert manual.saved
    assert "profile" not in storage["retention-dates"]["private1"]
    assert instance.snapshot(None).sites[0].retention.source == "手动确认"


def test_refresh_login_rejects_account_change_and_keeps_old_dates(monkeypatch):
    instance, data, storage, _ = harness(monkeypatch)
    host_site = SimpleNamespace(is_active=True, domain="one.invalid")
    monkeypatch.setattr(
        plugin, "SiteOper", lambda: SimpleNamespace(get=lambda _: host_site)
    )
    monkeypatch.setattr(
        plugin,
        "read_last_login",
        lambda *_: profile.ProfileResult(
            day=date(2026, 12, 10), message=profile.MESSAGE_OK
        ),
    )
    changed = Snapshot(today=TODAY.isoformat(), sites=[Site(id="1", name="站点 1")])
    changed.sites[0]._account = "other"
    changed.sites[0]._userid = "42"
    calls = iter([data, changed])
    monkeypatch.setattr(plugin, "collect", lambda *_: next(calls))
    response = instance.refresh_login(None, ProfileRefreshRequest(site_id="1"))
    assert not response.saved and "账号" in response.message
    assert "retention-dates" not in storage


def test_profile_endpoint_reads_caches_and_refreshes(monkeypatch):
    instance, data, storage, _ = harness(monkeypatch)
    host_site = SimpleNamespace(is_active=True, domain="one.invalid")
    monkeypatch.setattr(
        plugin, "SiteOper", lambda: SimpleNamespace(get=lambda _: host_site)
    )
    monkeypatch.setattr(
        plugin,
        "collect_site",
        lambda cfg, sid, *a, **k: data.sites[0] if sid == 1 else None,
    )
    read = Mock(
        return_value=profile.ProfileResult(
            day=TODAY,
            message=profile.MESSAGE_OK,
            parked=False,
            at=f"{TODAY.isoformat()} 09:30:00",
        )
    )
    monkeypatch.setattr(plugin, "read_last_login", read)
    first = instance.profile(None, 1)
    assert first.ok and first.updated
    assert first.last_login == TODAY.isoformat()
    assert first.last_at == f"{TODAY.isoformat()} 09:30:00"
    assert first.parked is False
    assert storage["retention-dates"]["private1"]["profile_at"] == first.last_at
    cached = instance.profile(None, 1)
    assert not cached.updated and cached.last_at == first.last_at
    assert read.call_count == 1
    refreshed = instance.profile(None, 1, refresh=True)
    assert refreshed.updated and read.call_count == 2
    assert instance.profile(None, 2).ok is False


def test_refresh_login_normalizes_optional_host_site_and_fails_safe(monkeypatch):
    instance, _, storage, cfg = harness(monkeypatch)
    host_site = SimpleNamespace(is_active=True, domain="one.invalid")
    monkeypatch.setattr(
        plugin, "SiteOper", lambda: SimpleNamespace(get=lambda _: host_site)
    )
    monkeypatch.setattr(
        plugin,
        "read_last_login",
        lambda *_: profile.ProfileResult(message=profile.MESSAGE_NO_DATE),
    )
    response = instance.refresh_login(None, ProfileRefreshRequest(site_id="1"))
    assert not response.saved and response.message == profile.MESSAGE_NO_DATE
    assert "retention-dates" not in storage
    cfg["retention_rules"]["1"]["enabled"] = False
    instance.init_plugin(cfg)
    assert not instance.refresh_login(None, ProfileRefreshRequest(site_id="1")).saved
    instance.init_plugin({**cfg, "retention": False})
    assert not instance.refresh_login(None, ProfileRefreshRequest(site_id="1")).saved


def test_reminder_reads_profile_before_alert_and_skips_same_day(monkeypatch):
    instance, data, storage, _ = harness(monkeypatch)
    reads = []

    def read_profile(self, site_id, userid, username, today):
        assert today == TODAY
        reads.append(site_id)
        return profile.ProfileResult(day=date(2026, 11, 17), message=profile.MESSAGE_OK)

    monkeypatch.setattr(type(instance), "_read_site_profile", read_profile)
    (job,) = instance.get_service()
    assert job["id"] == "SiteInsights.retention"
    job["func"](**job["func_kwargs"])
    assert reads == ["1"]
    assert storage["retention-dates"]["private1"]["profile"] == "2026-11-17"
    assert "剩余 3 天" in instance.post_message.call_args.kwargs["text"]
    storage["retention-dates"]["private1"]["profile_checked_at"] = (
        data.today + "T09:00:00+00:00"
    )
    job["func"](**job["func_kwargs"])
    assert reads == ["1"]
    assert instance.post_message.call_count == 1


def test_background_prewarms_profile_cache_without_notifications(monkeypatch):
    instance, _, storage, cfg = harness(monkeypatch)
    instance.init_plugin({**cfg, "retention_notify": False})
    reads = []

    def read_profile(self, site_id, userid, username, today):
        assert today == TODAY
        reads.append(site_id)
        return profile.ProfileResult(day=date(2026, 11, 17), message=profile.MESSAGE_OK)

    monkeypatch.setattr(type(instance), "_read_site_profile", read_profile)
    (job,) = instance.get_service()
    job["func"](**job["func_kwargs"])
    assert reads == ["1"]
    assert storage["retention-dates"]["private1"]["profile"] == "2026-11-17"
    instance.post_message.assert_not_called()
    job["func"](**job["func_kwargs"])
    assert reads == ["1"]


def test_evaluate_profile_precedence_and_future_fallback():
    rule = Rule(days=30)
    record = {"profile": "2026-12-12", "manual": "2026-12-01"}
    status = evaluate(rule, TODAY, DAYS, "a", "User", record)
    assert status.source == "站点个人中心" and status.remaining == 28
    assert status.last == "2026-12-12"
    fallback = evaluate(
        rule,
        TODAY,
        DAYS,
        "a",
        "User",
        {"profile": "2027-01-01", "manual": "2026-12-01"},
    )
    assert fallback.source == "手动确认" and fallback.remaining == 17
    ignored = evaluate(
        rule,
        TODAY,
        DAYS,
        "a",
        "User",
        {"profile": "2026-12-12", "signin": "2026-12-14"},
    )
    assert ignored.source == "站点个人中心" and ignored.last == "2026-12-12"


def test_http_site_upgrades_to_https_for_read_only_profile(monkeypatch):
    FakeHTTP.calls = []
    FakeHTTP.responses = [
        FakeResponse(200, page("<tr><td>最近登录</td><td>2026-12-13 21:00</td></tr>"))
    ]
    monkeypatch.setattr(profile, "RequestUtils", FakeHTTP)
    http_site = site()
    http_site.url = "http://one.invalid/"
    result = profile.read_last_login(http_site, "42", "alice", TODAY)
    assert result.day == date(2026, 12, 13) and result.message == profile.MESSAGE_OK
    assert FakeHTTP.calls == [("https://one.invalid/userdetails.php?id=42", False)]
