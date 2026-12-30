from typing import ClassVar

import app.plugins.siteinsights.signin.sites.dstudio as dstudio_module
from app.plugins.siteinsights.signin import runner
from app.plugins.siteinsights.signin.sites.dstudio import DepthStudio

ATTENDANCE_SUCCESS = """
<html><body>
<a href="logout.php">退出</a>
<h1>签到成功</h1>
<p>这是您的第 92 次签到，已连续签到 63 天，本次签到获得 <b>300</b> 个魔力值。</p>
</body></html>
"""

ATTENDANCE_PENDING = """
<html><body>
<a href="logout.php">退出</a>
<p>您今天尚未签到</p>
<button>立即签到</button>
</body></html>
"""

LOGIN_PAGE = """
<html><body>
<form action="login.php" method="post">
<input type="text" name="username">
<input type="password" name="password">
</form>
</body></html>
"""

CHALLENGE_PAGE = """
<html><head><title>Just a moment...</title></head>
<body><div id="cf-chl-widget"></div></body></html>
"""


def wheel_page(phase: str, *, ticket: str = "tok-123", prize: str = "30 魔力") -> str:
    if phase == "ready":
        return f"""
<html><body>
<a href="logout.php">退出</a>
<section class="mw" data-phase="ready">
<form class="mw-ticket" action="magic-wheel.php" method="post">
<input type="hidden" name="ticket" value="{ticket}">
<input type="radio" name="panel" value="odds" checked>
<input type="radio" name="panel" value="history">
<button class="mw-start" type="submit"><span>立即抽奖</span></button>
</form>
</section>
</body></html>
"""
    if phase == "won":
        return f"""
<html><body>
<a href="logout.php">退出</a>
<section class="mw" data-phase="won">
<div class="mw-win"><strong>抽中 <span>{prize}</span></strong></div>
<div class="mw-records"><ol><li><time>2026-12-30 00:33</time><b>{prize}</b></li></ol></div>
</section>
</body></html>
"""
    return """
<html><body>
<a href="logout.php">退出</a>
<section class="mw" data-phase="locked">
<p>签到后才能抽奖</p>
</section>
</body></html>
"""


class Response:
    def __init__(self, status=200, text="", payload=None):
        self.status_code = status
        self.text = text
        self._payload = payload

    def json(self):
        if self._payload is None:
            raise ValueError("no json")
        return self._payload


class FakeClient:
    routes: ClassVar[dict] = {}
    gets: ClassVar[list] = []
    posts: ClassVar[list] = []
    clients: ClassVar[list] = []

    def __init__(self, **kwargs):
        self.kwargs = kwargs
        FakeClient.clients.append(self)

    @classmethod
    def queue(cls, path: str, *responses: Response) -> None:
        cls.routes.setdefault(path, []).extend(responses)

    @classmethod
    def next(cls, path: str) -> Response:
        queue = cls.routes.get(path) or []
        if len(queue) > 1:
            return queue.pop(0)
        if queue:
            return queue[0]
        return Response(404, "not found")

    def get_res(self, url, **kwargs):
        FakeClient.gets.append(url)
        return FakeClient.next(url)

    def post_res(self, url, data=None, allow_redirects=True, **kwargs):
        FakeClient.posts.append((url, dict(data or {}), {"allow_redirects": allow_redirects, **kwargs}))
        return FakeClient.next("POST " + url)


def site_info():
    return {
        "name": "Depth Studio",
        "url": "https://dstudio.me/",
        "cookie": "c_secure_uid=abc; c_secure_pass=def",
        "ua": "TestUA",
        "proxy": False,
        "timeout": 10,
    }


def install(monkeypatch, *responses: tuple):
    FakeClient.routes = {}
    FakeClient.gets = []
    FakeClient.posts = []
    FakeClient.clients = []
    monkeypatch.setattr(dstudio_module, "RequestUtils", FakeClient)
    for path, *items in responses:
        FakeClient.queue(path, *items)
    return FakeClient


def test_dstudio_handler_matches_domain_only():
    assert runner._build_handler("https://dstudio.me/") is DepthStudio
    assert runner._build_handler("https://www.dstudio.me/") is DepthStudio
    assert runner._build_handler("https://notdstudio.me/") is not DepthStudio
    assert runner._build_handler("https://dstudio.me.evil.example/") is not DepthStudio


def test_dstudio_signin_draws_wheel_with_ticket_and_checked_panel(monkeypatch):
    client = install(
        monkeypatch,
        ("https://dstudio.me/attendance.php", Response(200, ATTENDANCE_SUCCESS)),
        ("https://dstudio.me/magic-wheel.php", Response(200, wheel_page("ready"))),
        (
            "POST https://dstudio.me/magic-wheel.php",
            Response(
                200,
                payload={
                    "slot": 5,
                    "label": "30 魔力",
                    "balance": "35,940.0",
                    "cards": 0,
                    "time": "2026-12-30 09:00",
                },
            ),
        ),
    )
    ok, message = DepthStudio().signin(site_info())
    assert ok is True
    assert message == "签到成功；魔力转盘抽中 30 魔力"
    assert client.gets == [
        "https://dstudio.me/attendance.php",
        "https://dstudio.me/magic-wheel.php",
    ]
    assert len(client.posts) == 1
    url, fields, kwargs = client.posts[0]
    assert url == "https://dstudio.me/magic-wheel.php"
    assert fields == {"ticket": "tok-123", "panel": "odds"}
    headers = client.clients[-1].kwargs["headers"]
    assert headers["Accept"] == "application/json"
    assert headers["Origin"] == "https://dstudio.me"
    assert headers["Referer"] == "https://dstudio.me/magic-wheel.php"
    assert headers["Content-Type"].startswith("application/x-www-form-urlencoded")
    assert kwargs["allow_redirects"] is False


def test_dstudio_signin_won_wheel_is_not_posted_again(monkeypatch):
    client = install(
        monkeypatch,
        ("https://dstudio.me/attendance.php", Response(200, ATTENDANCE_SUCCESS)),
        ("https://dstudio.me/magic-wheel.php", Response(200, wheel_page("won"))),
    )
    ok, message = DepthStudio().signin(site_info())
    assert ok is True
    assert message == "签到成功；魔力转盘今日已抽（30 魔力）"
    assert client.posts == []


def test_dstudio_signin_expired_ticket_rechecks_and_confirms_won(monkeypatch):
    client = install(
        monkeypatch,
        ("https://dstudio.me/attendance.php", Response(200, ATTENDANCE_SUCCESS)),
        (
            "https://dstudio.me/magic-wheel.php",
            Response(200, wheel_page("ready", ticket="old")),
            Response(200, wheel_page("won")),
        ),
        (
            "POST https://dstudio.me/magic-wheel.php",
            Response(403, payload={"error": "抽奖券已过期，请刷新页面。"}),
        ),
    )
    ok, message = DepthStudio().signin(site_info())
    assert ok is True
    assert message == "签到成功；魔力转盘今日已抽（30 魔力）"
    assert len(client.posts) == 1
    assert client.posts[0][1] == {"ticket": "old", "panel": "odds"}


def test_dstudio_signin_expired_ticket_retries_once_with_fresh_ticket(monkeypatch):
    client = install(
        monkeypatch,
        ("https://dstudio.me/attendance.php", Response(200, ATTENDANCE_SUCCESS)),
        (
            "https://dstudio.me/magic-wheel.php",
            Response(200, wheel_page("ready", ticket="old")),
            Response(200, wheel_page("ready", ticket="fresh")),
        ),
        (
            "POST https://dstudio.me/magic-wheel.php",
            Response(403, payload={"error": "抽奖券已过期，请刷新页面。"}),
            Response(200, payload={"slot": 1, "label": "10 魔力"}),
        ),
    )
    ok, message = DepthStudio().signin(site_info())
    assert ok is True
    assert message == "签到成功；魔力转盘抽中 10 魔力"
    assert [fields["ticket"] for _, fields, _ in client.posts] == ["old", "fresh"]


def test_dstudio_signin_wheel_error_keeps_signin_success(monkeypatch):
    install(
        monkeypatch,
        ("https://dstudio.me/attendance.php", Response(200, ATTENDANCE_SUCCESS)),
        ("https://dstudio.me/magic-wheel.php", Response(200, wheel_page("ready"))),
        (
            "POST https://dstudio.me/magic-wheel.php",
            Response(500, payload={"error": "系统繁忙"}),
        ),
    )
    ok, message = DepthStudio().signin(site_info())
    assert ok is True
    assert message == "签到成功；魔力转盘失败：系统繁忙"


def test_dstudio_signin_wheel_exception_keeps_signin_success(monkeypatch):
    class BrokenPostClient(FakeClient):
        def post_res(self, url, data=None, allow_redirects=True, **kwargs):
            raise RuntimeError("connection reset")

    FakeClient.routes = {}
    FakeClient.gets = []
    FakeClient.posts = []
    FakeClient.clients = []
    monkeypatch.setattr(dstudio_module, "RequestUtils", BrokenPostClient)
    FakeClient.queue("https://dstudio.me/attendance.php", Response(200, ATTENDANCE_SUCCESS))
    FakeClient.queue("https://dstudio.me/magic-wheel.php", Response(200, wheel_page("ready")))
    ok, message = DepthStudio().signin(site_info())
    assert ok is True
    assert message.startswith("签到成功；魔力转盘失败：")
    assert "connection reset" in message


def test_dstudio_signin_login_expired_skips_wheel(monkeypatch):
    client = install(
        monkeypatch,
        ("https://dstudio.me/attendance.php", Response(200, LOGIN_PAGE)),
    )
    ok, message = DepthStudio().signin(site_info())
    assert ok is False
    assert message == "签到失败，Cookie已失效"
    assert client.gets == ["https://dstudio.me/attendance.php"]
    assert client.posts == []


def test_dstudio_signin_unconfirmed_skips_wheel(monkeypatch):
    client = install(
        monkeypatch,
        ("https://dstudio.me/attendance.php", Response(200, ATTENDANCE_PENDING)),
    )
    ok, message = DepthStudio().signin(site_info())
    assert ok is False
    assert message == "签到失败，未确认签到结果"
    assert len(client.gets) == 1
    assert client.posts == []


def test_dstudio_signin_cloudflare_challenge(monkeypatch):
    install(
        monkeypatch,
        ("https://dstudio.me/attendance.php", Response(200, CHALLENGE_PAGE)),
    )
    ok, message = DepthStudio().signin(site_info())
    assert ok is False
    assert "Cloudflare" in message


def test_dstudio_signin_wheel_locked_phase(monkeypatch):
    client = install(
        monkeypatch,
        ("https://dstudio.me/attendance.php", Response(200, ATTENDANCE_SUCCESS)),
        ("https://dstudio.me/magic-wheel.php", Response(200, wheel_page("locked"))),
    )
    ok, message = DepthStudio().signin(site_info())
    assert ok is True
    assert message == "签到成功；魔力转盘未解锁（需先签到）"
    assert client.posts == []


def test_dstudio_signin_wheel_login_expired(monkeypatch):
    install(
        monkeypatch,
        ("https://dstudio.me/attendance.php", Response(200, ATTENDANCE_SUCCESS)),
        ("https://dstudio.me/magic-wheel.php", Response(200, LOGIN_PAGE)),
    )
    ok, message = DepthStudio().signin(site_info())
    assert ok is True
    assert message == "签到成功；魔力转盘失败：Cookie已失效"
