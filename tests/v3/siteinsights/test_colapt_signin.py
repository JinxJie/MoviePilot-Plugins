from typing import ClassVar

import app.plugins.siteinsights.signin.sites.colapt as colapt_module
from app.plugins.siteinsights.signin import runner
from app.plugins.siteinsights.signin.sites.colapt import ColaPT


class Response:
    def __init__(self, status, payload=None):
        self.status_code = status
        self._payload = payload or {}

    def json(self):
        return self._payload


class FakeClient:
    instances: ClassVar[list] = []

    def __init__(self, **kwargs):
        self.kwargs = kwargs
        self.gets = []
        self.posts = []
        self.state = {"logged_in": False, "checked_in": False}
        FakeClient.instances.append(self)

    def get_res(self, url, allow_redirects=True):
        self.gets.append(url)
        if url.endswith("/api/v1/me/cola"):
            return Response(
                200,
                {
                    "today": {"logged_in": self.state["logged_in"]},
                    "week": {"checked_in": self.state["checked_in"]},
                },
            )
        if url.endswith("/api/v1/me"):
            return Response(
                200,
                {"id": 1, "status": "active", "session": {"csrf_token": "csrf-1"}},
            )
        return Response(404)

    def post_res(self, url, data=None, headers=None, allow_redirects=True):
        self.posts.append((url, data, headers))
        if url.endswith("/daily-login"):
            self.state["logged_in"] = True
            return Response(200, {"earned": 2, "balance": 10})
        if url.endswith("/checkin"):
            self.state["checked_in"] = True
            return Response(200, {"earned": 5, "balance": 15})
        return Response(404)


def site_info(cookie="reelcore_session=a; rc_did=b; reelcore_session_marker=c"):
    return {
        "name": "可乐PT",
        "url": "https://www.colapt.com/",
        "cookie": cookie,
        "ua": "TestUA",
        "proxy": False,
        "timeout": 10,
    }


def test_colapt_handler_matches_and_requires_all_cookies():
    assert runner._build_handler("https://www.colapt.com/") is ColaPT
    assert runner._build_handler("https://colapt.com/") is ColaPT
    assert runner._build_handler("https://notcolapt.com/") is not ColaPT
    ok, message = ColaPT().signin(site_info("reelcore_session_marker=c"))
    assert ok is False
    assert "reelcore_session" in message and "rc_did" in message


def test_colapt_signin_daily_login_and_weekly_checkin(monkeypatch):
    FakeClient.instances.clear()
    monkeypatch.setattr(colapt_module, "RequestUtils", FakeClient)
    ok, message = ColaPT().signin(site_info())
    assert ok is True and "今日登录与本周签到均已完成" in message
    client = FakeClient.instances[-1]
    assert client.kwargs["cookies"].startswith("reelcore_session=a")
    assert client.kwargs["headers"]["Origin"] == "https://www.colapt.com"
    assert client.kwargs["headers"]["Referer"] == "https://www.colapt.com/home"
    assert [url.rsplit("/api/", 1)[-1] for url in client.gets] == [
        "v1/me/cola",
        "v1/me",
        "v1/me",
        "v1/me/cola",
    ]
    assert [url.rsplit("/api/", 1)[-1] for url, _, _ in client.posts] == [
        "v1/me/cola/daily-login",
        "v1/me/cola/checkin",
    ]
    assert all(headers["X-CSRF-Token"] == "csrf-1" for _, _, headers in client.posts)


def test_colapt_signin_skips_completed_actions(monkeypatch):
    FakeClient.instances.clear()
    monkeypatch.setattr(colapt_module, "RequestUtils", FakeClient)

    class DoneClient(FakeClient):
        def __init__(self, **kwargs):
            super().__init__(**kwargs)
            self.state = {"logged_in": True, "checked_in": True}

    monkeypatch.setattr(colapt_module, "RequestUtils", DoneClient)
    ok, message = ColaPT().signin(site_info())
    assert ok is True and "均已完成" in message
    client = FakeClient.instances[-1]
    assert client.posts == []
    assert len(client.gets) == 1


def test_colapt_signin_duplicate_checkin_is_success(monkeypatch):
    FakeClient.instances.clear()

    class DuplicateClient(FakeClient):
        def __init__(self, **kwargs):
            super().__init__(**kwargs)
            self.state = {"logged_in": True, "checked_in": False}

        def post_res(self, url, data=None, headers=None, allow_redirects=True):
            self.posts.append((url, data, headers))
            return Response(409, {"message": "weekly_checkin_done"})

    monkeypatch.setattr(colapt_module, "RequestUtils", DuplicateClient)
    ok, message = ColaPT().signin(site_info())
    assert ok is True and "本周签到" in message


def test_colapt_signin_reports_expired_cookie(monkeypatch):
    class ExpiredClient(FakeClient):
        def get_res(self, url, allow_redirects=True):
            return Response(401)

    monkeypatch.setattr(colapt_module, "RequestUtils", ExpiredClient)
    ok, message = ColaPT().signin(site_info())
    assert ok is False and "Cookie 已失效" in message


def test_colapt_signin_refreshes_csrf_after_daily_login(monkeypatch):
    class RotatingClient(FakeClient):
        def __init__(self, **kwargs):
            super().__init__(**kwargs)
            self.csrf = "csrf-1"

        def get_res(self, url, allow_redirects=True):
            self.gets.append(url)
            if url.endswith("/api/v1/me/cola"):
                return Response(
                    200,
                    {
                        "today": {"logged_in": self.state["logged_in"]},
                        "week": {"checked_in": self.state["checked_in"]},
                    },
                )
            if url.endswith("/api/v1/me"):
                return Response(
                    200,
                    {"id": 1, "status": "active", "session": {"csrf_token": self.csrf}},
                )
            return Response(404)

        def post_res(self, url, data=None, headers=None, allow_redirects=True):
            self.posts.append((url, data, headers))
            if headers.get("X-CSRF-Token") != self.csrf:
                return Response(403, {"message": "csrf expired"})
            if url.endswith("/daily-login"):
                self.state["logged_in"] = True
                self.csrf = "csrf-2"
                return Response(200, {"earned": 2})
            if url.endswith("/checkin"):
                self.state["checked_in"] = True
                return Response(200, {"earned": 5})
            return Response(404)

    FakeClient.instances.clear()
    monkeypatch.setattr(colapt_module, "RequestUtils", RotatingClient)
    ok, message = ColaPT().signin(site_info())
    assert ok is True and "均已完成" in message
    client = FakeClient.instances[-1]
    assert client.posts[-1][2]["X-CSRF-Token"] == "csrf-2"
