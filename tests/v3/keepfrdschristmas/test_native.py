"""KEEPFRDS 圣诞礼盒插件的离线回归测试。"""
from datetime import datetime
from types import SimpleNamespace

import pytest

import app.plugins.keepfrdschristmas as plugin_module
from app.plugins.keepfrdschristmas import KeepfrdsChristmas


class FakeCookies:
    def __init__(self, values=None):
        self.values = values or {}

    def get_dict(self):
        return dict(self.values)


class Response:
    def __init__(self, status_code=200, text="", headers=None, cookies=None):
        self.status_code = status_code
        self.text = text
        self.headers = headers or {}
        self.cookies = FakeCookies(cookies)
        self.closed = False

    def close(self):
        self.closed = True


def calendar_html(
    day=5,
    *,
    year=2026,
    month=12,
    form_day=None,
    today_form=True,
    opened=False,
    details=False,
):
    timestamp = int(datetime(year, month, day, tzinfo=plugin_module.SITE_TIMEZONE).timestamp())
    door_text = "已打开" if opened else "打开礼盒"
    html = f'<main id="christmas" data-now="{timestamp}">'
    if today_form:
        html += (
            '<form class="christmas-door-today">'
            f'<input name="day" value="{form_day if form_day is not None else day}">'
            f"<span>{door_text}</span>"
            "</form>"
        )
    html += "</main>"
    if details:
        html += (
            f'<dialog id="christmas-note" data-day="{day}">'
            '<p class="christmas-reward">已领取 +1,234 魔力</p>'
            '<p class="christmas-prompt">灯火可亲 &amp; 岁月安然</p>'
            "</dialog>"
        )
    return html


@pytest.fixture()
def notices():
    return []


@pytest.fixture()
def plugin(notices):
    instance = KeepfrdsChristmas()
    instance.del_data("last_result")
    instance.post_message = lambda **kwargs: notices.append(kwargs)
    instance.init_plugin({"enabled": True, "run_time": "00:05"})
    return instance


def test_defaults_and_beijing_schedule():
    instance = KeepfrdsChristmas()
    instance.init_plugin({})
    assert instance.get_state() is False
    assert instance.get_service() == []
    assert instance._normalize_run_time("07:05") == "07:05"
    assert instance._normalize_run_time("invalid") == "00:05"

    instance.init_plugin({"enabled": True, "run_time": "08:30"})
    service = instance.get_service()[0]
    fields = {field.name: str(field) for field in service["trigger"].fields}
    assert str(service["trigger"].timezone) == "Asia/Shanghai"
    assert fields["minute"] == "30"
    assert fields["hour"] == "8"
    assert fields["day"] == "*"
    assert fields["month"] == "*"
    assert fields["year"] == "*"
    assert service["func"] == instance._run_daily
    assert service["kwargs"] == {"coalesce": True, "max_instances": 1, "misfire_grace_time": 3600}
    assert instance.get_command() == []
    assert instance.get_api() == []


def test_calendar_parser_and_beijing_site_date():
    parsed = KeepfrdsChristmas._parse_calendar(calendar_html(details=True))
    assert parsed["calendar_found"] is True
    assert parsed["today_day"] == 5
    assert parsed["reward"] == 1234
    assert parsed["reward_confirmed"] is True
    assert parsed["prompt"] == "灯火可亲 & 岁月安然"
    assert KeepfrdsChristmas._page_date(parsed).isoformat() == "2026-12-05"
    assert KeepfrdsChristmas._gift_details(parsed, 5) == {
        "reward": 1234,
        "prompt": "灯火可亲 & 岁月安然",
    }
    assert KeepfrdsChristmas._gift_details(parsed, 6) is None
    assert KeepfrdsChristmas._page_date({"server_timestamp": "invalid"}) is None


def test_request_contract_disables_redirects_and_closes_client(monkeypatch):
    response = Response()
    constructed = {}
    requested = {}
    clients = []

    class FakeClient:
        def __init__(self, **kwargs):
            constructed.update(kwargs)
            self.closed = False
            clients.append(self)

        def get_res(self, url, **kwargs):
            requested.update({"url": url, **kwargs})
            return response

        def close(self):
            self.closed = True

    client = FakeClient
    monkeypatch.setattr(plugin_module, "RequestUtils", lambda **kwargs: client(**kwargs))
    assert KeepfrdsChristmas._request("sid=placeholder", params={"day": 5}) is response
    assert constructed["cookies"] == "sid=placeholder"
    assert constructed["timeout"] == 15
    assert constructed["verify"] is True
    assert requested["url"] == plugin_module.CALENDAR_URL
    assert requested["params"] == {"day": 5}
    assert requested["allow_redirects"] is False
    assert requested["raise_exception"] is True
    assert clients[0].closed is True


def test_response_cookie_rotation_preserves_other_cookie():
    response = Response(cookies={"sid": "rotated"})
    cookie = KeepfrdsChristmas._merge_response_cookies("sid=old; token=keep", response)
    parsed = plugin_module.SimpleCookie()
    parsed.load(cookie)
    assert {name: morsel.value for name, morsel in parsed.items()} == {
        "sid": "rotated",
        "token": "keep",
    }


def test_success_persists_pending_before_claim_and_notifies(plugin, notices, monkeypatch):
    site_lookups = []

    class FakeSiteOper:
        def get_by_domain(self, domain):
            site_lookups.append(domain)
            return SimpleNamespace(cookie="sid=placeholder")

    monkeypatch.setattr(plugin_module, "SiteOper", FakeSiteOper)
    responses = [Response(text=calendar_html()), Response(text=calendar_html(details=True))]
    calls = []

    def request(cookie, params=None):
        calls.append((cookie, params, plugin.get_data("last_result")))
        return responses.pop(0)

    monkeypatch.setattr(plugin, "_request", request)
    assert plugin._run_daily() is True
    assert site_lookups == ["pt.keepfrds.com"]
    assert [(params) for _, params, _ in calls] == [None, {"day": 5}]
    assert calls[1][2] == {"date": "2026-12-05", "day": 5, "state": "pending"}
    assert plugin.get_data("last_result") == {
        "date": "2026-12-05",
        "day": 5,
        "state": "claimed",
        "reward": 1234,
        "prompt": "灯火可亲 & 岁月安然",
    }
    assert notices[-1]["title"] == "KEEPFRDS 圣诞礼盒：12 月 5 日已领取"
    assert "+1,234 魔力" in notices[-1]["text"]
    assert "灯火可亲 & 岁月安然" in notices[-1]["text"]


@pytest.mark.parametrize("year, month", [(2025, 12), (2026, 6), (2027, 12)])
def test_site_calendar_controls_activity_date(plugin, monkeypatch, year, month):
    monkeypatch.setattr(
        plugin_module,
        "SiteOper",
        lambda: SimpleNamespace(get_by_domain=lambda domain: SimpleNamespace(cookie="sid=placeholder")),
    )
    responses = [
        Response(text=calendar_html(year=year, month=month)),
        Response(text=calendar_html(year=year, month=month, details=True)),
    ]
    calls = []

    def request(cookie, params=None):
        calls.append(params)
        return responses.pop(0)

    monkeypatch.setattr(plugin, "_request", request)
    assert plugin._run_daily() is True
    assert calls == [None, {"day": 5}]
    assert plugin.get_data("last_result")["date"] == f"{year}-{month:02d}-05"
    assert plugin.get_data("last_result")["state"] == "claimed"


@pytest.mark.parametrize(
    "html",
    [calendar_html(today_form=False), calendar_html(form_day=6)],
    ids=["no-today-gift", "site-day-mismatch"],
)
def test_site_calendar_must_show_matching_today_gift(plugin, monkeypatch, html):
    monkeypatch.setattr(
        plugin_module,
        "SiteOper",
        lambda: SimpleNamespace(get_by_domain=lambda domain: SimpleNamespace(cookie="sid=placeholder")),
    )
    calls = []
    monkeypatch.setattr(
        plugin,
        "_request",
        lambda cookie, params=None: calls.append(params) or Response(text=html),
    )

    assert plugin._run_daily() is False
    assert calls == [None]
    assert plugin.get_data("last_result")["state"] == "error"


def test_already_opened_never_submits_claim(plugin, monkeypatch):
    responses = [Response(text=calendar_html(opened=True, details=True))]
    calls = []
    monkeypatch.setattr(
        plugin_module,
        "SiteOper",
        lambda: SimpleNamespace(get_by_domain=lambda domain: SimpleNamespace(cookie="sid=placeholder")),
    )

    def request(cookie, params=None):
        calls.append(params)
        return responses.pop(0)

    monkeypatch.setattr(plugin, "_request", request)
    assert plugin._run_daily() is True
    assert calls == [None]
    assert plugin.get_data("last_result")["state"] == "already_opened"


def test_homepage_renders_24_day_calendar_with_only_recorded_status(plugin):
    plugin.save_data(
        "last_result",
        {
            "date": "2026-12-02",
            "day": 2,
            "state": "claimed",
            "reward": 9188,
        },
    )

    page = plugin.get_page()[0]
    row = next(
        item for item in page["content"]
        if item.get("component") == "VCardText" and item.get("content")
    )["content"][0]
    cells = row["content"]
    assert len(cells) == 24
    assert all(cell["props"]["cols"] == 4 for cell in cells)
    assert all(cell["props"]["sm"] == 3 for cell in cells)
    assert all(cell["props"]["md"] == 2 for cell in cells)

    second_cell = cells[1]["content"][0]
    second_text = second_cell["content"][0]["content"]
    assert second_text[0]["text"] == "02"
    assert second_text[1]["text"] == "🎁 已打开"
    assert second_text[2]["text"] == "+9,188 魔力"
    first_cell = cells[0]["content"][0]
    assert len(first_cell["content"][0]["content"]) == 1


def test_homepage_leaves_unrecorded_days_without_status(plugin):
    page = plugin.get_page()[0]
    row = next(
        item for item in page["content"]
        if item.get("component") == "VCardText" and item.get("content")
    )["content"][0]
    assert len(row["content"]) == 24
    assert all(
        len(cell["content"][0]["content"][0]["content"]) == 1
        for cell in row["content"]
    )


@pytest.mark.parametrize(
    ("state", "expected"),
    [("pending", "⏳ 待确认"), ("uncertain", "⚠️ 待核对"), ("error", "! 运行失败")],
)
def test_homepage_maps_non_success_states(plugin, state, expected):
    plugin.save_data("last_result", {"date": "2026-12-05", "day": 5, "state": state})
    page = plugin.get_page()[0]
    row = next(
        item for item in page["content"]
        if item.get("component") == "VCardText" and item.get("content")
    )["content"][0]
    cell_content = row["content"][4]["content"][0]["content"][0]["content"]
    assert cell_content[1]["text"] == expected


@pytest.mark.parametrize("state", ["pending", "claimed", "already_opened", "uncertain"])
def test_read_failure_preserves_same_day_protective_state(plugin, notices, state):
    previous = {"date": "2026-12-05", "day": 5, "state": state}
    plugin.save_data("last_result", previous)

    assert plugin._failure("读取日历失败", "2026-12-05", 5) is False
    assert plugin.get_data("last_result") == previous
    assert notices[-1]["title"] == "KEEPFRDS 圣诞礼盒运行失败"


def test_login_redirect_reports_error_without_claim(plugin, notices, monkeypatch):
    calls = []
    monkeypatch.setattr(
        plugin_module,
        "SiteOper",
        lambda: SimpleNamespace(get_by_domain=lambda domain: SimpleNamespace(cookie="sid=placeholder")),
    )
    response = Response(status_code=302, headers={"Location": "/login.php"})
    monkeypatch.setattr(plugin, "_request", lambda cookie, params=None: calls.append(params) or response)

    assert plugin._run_daily() is False
    assert calls == [None]
    assert response.closed is True
    assert plugin.get_data("last_result")["state"] == "error"
    assert "Cookie 已失效" in notices[-1]["text"]


def test_uncertain_claim_is_never_retried(plugin, monkeypatch):
    responses = [
        Response(text=calendar_html()),
        Response(text=calendar_html()),
        Response(text=calendar_html()),
    ]
    calls = []
    monkeypatch.setattr(
        plugin_module,
        "SiteOper",
        lambda: SimpleNamespace(get_by_domain=lambda domain: SimpleNamespace(cookie="sid=placeholder")),
    )

    def request(cookie, params=None):
        calls.append(params)
        response = responses.pop(0)
        if params is not None:
            response.text = "unconfirmed claim response"
        return response

    monkeypatch.setattr(plugin, "_request", request)
    assert plugin._run_daily() is False
    assert plugin.get_data("last_result")["state"] == "uncertain"
    assert plugin._run_daily() is False
    assert calls == [None, {"day": 5}, None]
    assert plugin.get_data("last_result")["state"] == "uncertain"


def test_calendar_read_failure_does_not_clear_uncertain_claim(plugin, monkeypatch):
    responses = [
        Response(text=calendar_html()),
        Response(text=calendar_html()),
        Response(status_code=503),
        Response(text=calendar_html()),
    ]
    calls = []
    monkeypatch.setattr(
        plugin_module,
        "SiteOper",
        lambda: SimpleNamespace(get_by_domain=lambda domain: SimpleNamespace(cookie="sid=placeholder")),
    )

    def request(cookie, params=None):
        calls.append(params)
        response = responses.pop(0)
        if params is not None:
            response.text = "unconfirmed claim response"
        return response

    monkeypatch.setattr(plugin, "_request", request)
    assert plugin._run_daily() is False
    assert plugin.get_data("last_result")["state"] == "uncertain"

    assert plugin._run_daily() is False
    assert plugin.get_data("last_result")["state"] == "uncertain"

    assert plugin._run_daily() is False
    assert calls == [None, {"day": 5}, None, None]
    assert plugin.get_data("last_result")["state"] == "uncertain"
