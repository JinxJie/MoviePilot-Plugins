from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from app.plugins import siteinsights as plugin
from app.plugins.siteinsights import attendance as checks
from app.plugins.siteinsights import statistics as stats

LOGIN = '<a href="logout.php">退出</a>'


@pytest.mark.parametrize(
    ("marker", "expected"),
    [
        ('<a href="attendance.php"><b>签 到</b></a>', False),
        ("<span>今日已签到</span>", True),
        ('<a href="attendance.php">已簽到</a>', True),
        ("<span>今天已經簽到</span>", True),
        ('<a href="attendance.php">今日已签到，签到已得 20 魔力值</a>', True),
        ("<span>签到已得 20 魔力值</span>", True),
        ("<div>今日已签到</div>", True),
        ('<span style="display: none">已签到</span>', None),
        ('<input type="button" value="打卡">', False),
        ("<button>今日未签到</button>", False),
        ('<a href="attendance.php">签到记录</a>', None),
        ('<a href="bakatest.php">每日签到</a>', None),
        ('<a href="attendance.php">[签到得憨豆]</a>', None),
        ('<a href="attendance.php" class="faqlink">[签到得魔力]</a>', None),
        (
            (
                '<span id="attendance-wrap"><a href="#" '
                'data-url="attendance-ajax.php" class="faqlink">签到得猫粮</a></span>'
            ),
            None,
        ),
        (
            (
                '<a href="attendance.php">[签到已得240, 补签卡: 9]</a>'
                '<a class="nav" href="/attendance.php">签到</a>'
            ),
            True,
        ),
        (
            (
                '<table><tr><td><a href="use.php">使用</a>: 1,331,742.0&nbsp;(签到已得100) '
                '<a href="invite.php">邀请</a></td></tr></table>'
            ),
            True,
        ),
        ('<input type="password"><b>已签到</b>', None),
        ("<span hidden>已签到</span><button>签到</button>", False),
        ("<span>已签到</span><button>签到</button>", None),
        ("<script>已签到</script>", None),
        ("", None),
    ],
)
def test_explicit_homepage_state(marker, expected):
    assert checks.parse_homepage(LOGIN + marker) is expected
    assert checks.parse_homepage(marker) is None


def test_read_only_cache_and_scope(monkeypatch):
    instance = plugin.SiteInsights()
    instance.init_plugin({"excluded": ["2"]})
    site = SimpleNamespace(
        is_active=True,
        domain="one.invalid",
        url="https://one.invalid/attendance.php?do=1",
        cookie="test=one",
        ua="test",
        proxy=False,
    )
    oper = Mock()
    oper.get.return_value = site
    monkeypatch.setattr(plugin, "SiteOper", lambda: oper)
    http = Mock()
    monkeypatch.setattr(checks, "RequestUtils", http)
    get = http.return_value.get_res
    get.return_value.status_code = 200
    http.get_decoded_html_content.return_value = LOGIN + "<button>签到</button>"
    assert instance.attendance(None, 2).signed_today is None
    oper.get.assert_not_called()
    for _ in range(2):
        status = instance.attendance(None, 1)
        assert status.signed_today is False and status.state == "unsigned"
        assert set(status.model_dump()) == {
            "site_id",
            "today",
            "signed_today",
            "state",
            "message",
        }
    get.assert_called_once_with(url="https://one.invalid/", allow_redirects=False)
    http.get_decoded_html_content.return_value = LOGIN + "<span>今日已签到</span>"
    assert instance.attendance(None, 1, refresh=True).signed_today is True
    site.cookie = "test=two"
    get.return_value.status_code = 302
    assert instance.attendance(None, 1).signed_today is None
    get.side_effect = TimeoutError()
    assert instance.attendance(None, 1, refresh=True).signed_today is None
    assert get.call_count == 4
    site.is_active = False
    assert instance.attendance(None, 1, refresh=True).signed_today is None
    site.is_active = True
    site.cookie = ""
    assert instance.attendance(None, 1, refresh=True).signed_today is None
    assert get.call_count == 4


def test_explicit_snapshot_beats_history(monkeypatch):
    instance = plugin.SiteInsights()
    instance.init_plugin({})
    snapshot = stats.Snapshot(
        today="2026-12-14",
        sites=[
            stats.Site(id="1", name="A", signed_today=False),
            stats.Site(id="2", name="B", signed_today=True),
        ],
    )
    monkeypatch.setattr(plugin, "collect", lambda *_: snapshot)
    monkeypatch.setattr(
        instance,
        "get_data",
        Mock(
            return_value={
                "results": {
                    "1": {"success": True},
                    "2": {"success": False, "message": "未签到"},
                }
            }
        ),
    )
    assert [s.signed_today for s in instance.snapshot(None).sites] == [False, True]


class FakeAttendanceHTTP:
    def __init__(self, responses):
        self.responses = list(responses)
        self.calls = []

    def __call__(self, **kwargs):
        return self

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def close(self):
        pass

    def get_res(self, url, allow_redirects=True):
        self.calls.append((url, allow_redirects))
        return self.responses.pop(0) if self.responses else None

    @staticmethod
    def get_decoded_html_content(response):
        return response.text


class FakeAttendanceResponse:
    def __init__(self, status=200, text="", headers=None):
        self.status_code = status
        self.text = text
        self.headers = headers or {}


def test_homepage_follows_same_host_redirect_and_retries_network_failure(monkeypatch):
    http = FakeAttendanceHTTP(
        [
            None,
            FakeAttendanceResponse(302, headers={"Location": "/index.php"}),
            FakeAttendanceResponse(200, LOGIN + "<span>签到已得 20 魔力值</span>"),
        ]
    )
    monkeypatch.setattr(checks, "RequestUtils", http)
    site = SimpleNamespace(cookie="c=1", ua="ua", proxy=False)
    assert checks.read_homepage(site, "https://one.invalid/", "2026-12-15") is True
    assert http.calls == [
        ("https://one.invalid/", False),
        ("https://one.invalid/", False),
        ("https://one.invalid/index.php", False),
    ]

    cross = FakeAttendanceHTTP(
        [FakeAttendanceResponse(302, headers={"Location": "https://other.invalid/"})]
    )
    monkeypatch.setattr(checks, "RequestUtils", cross)
    assert checks.read_homepage(site, "https://one.invalid/", "2026-12-15") is None
    assert cross.calls == [("https://one.invalid/", False)]


def test_plain_attendance_link_is_not_followed_to_avoid_signing(monkeypatch):
    http = FakeAttendanceHTTP(
        [
            FakeAttendanceResponse(
                200,
                LOGIN + '<a href="attendance.php">[今日签到，得到魔力加成]</a>',
            )
        ]
    )
    monkeypatch.setattr(checks, "RequestUtils", http)
    site = SimpleNamespace(cookie="c=1", ua="ua", proxy=False)
    assert checks.read_homepage(site, "https://one.invalid/", "2026-12-15") is None
    assert http.calls == [("https://one.invalid/", False)]


@pytest.mark.parametrize(
    ("home", "page", "url", "expected"),
    [
        (
            '<a href="attendance.php?type=list">签到详情</a>',
            (
                "<p>签到日：20261215</p><p>时间：2026-12-15 09:30:04</p>"
                "<p>只能补签7天内的未签到。</p>"
            ),
            "https://one.invalid/attendance.php?type=list",
            True,
        ),
        (
            '<a href="attendance.php?type=list">签到详情</a>',
            "<p>签到日：20261214</p>",
            "https://one.invalid/attendance.php?type=list",
            False,
        ),
        (
            '<a href="bakatest.php">每日签到</a>',
            "<p>今天已经签过到了(已连续47天签到)</p>",
            "https://one.invalid/bakatest.php",
            True,
        ),
    ],
)
def test_secondary_attendance_page_resolves_homepage_ambiguity(
    monkeypatch, home, page, url, expected
):
    http = FakeAttendanceHTTP(
        [
            FakeAttendanceResponse(200, LOGIN + home),
            FakeAttendanceResponse(200, LOGIN + page),
        ]
    )
    monkeypatch.setattr(checks, "RequestUtils", http)
    site = SimpleNamespace(cookie="c=1", ua="ua", proxy=False)
    assert checks.read_homepage(site, "https://one.invalid/", "2026-12-15") is expected
    assert http.calls[1] == (url, False)


def test_http_site_attendance_upgrades_to_https(monkeypatch):
    instance = plugin.SiteInsights()
    instance.init_plugin({})
    site = SimpleNamespace(
        is_active=True,
        domain="one.invalid",
        url="http://one.invalid/",
        cookie="test=one",
        ua="test",
        proxy=False,
    )
    oper = Mock()
    oper.get.return_value = site
    monkeypatch.setattr(plugin, "SiteOper", lambda: oper)
    http = Mock()
    monkeypatch.setattr(checks, "RequestUtils", http)
    get = http.return_value.get_res
    get.return_value.status_code = 200
    http.get_decoded_html_content.return_value = LOGIN + "<span>今日已签到</span>"
    assert instance.attendance(None, 1).signed_today is True
    get.assert_called_once_with(url="https://one.invalid/", allow_redirects=False)


def test_signed_result_reused_across_refresh(monkeypatch):
    instance = plugin.SiteInsights()
    instance.init_plugin({})
    site = SimpleNamespace(
        is_active=True,
        domain="one.invalid",
        url="https://one.invalid/",
        cookie="test=one",
        ua="test",
        proxy=False,
    )
    oper = Mock()
    oper.get.return_value = site
    monkeypatch.setattr(plugin, "SiteOper", lambda: oper)
    http = Mock()
    monkeypatch.setattr(checks, "RequestUtils", http)
    http.return_value.get_res.return_value.status_code = 200
    http.get_decoded_html_content.return_value = LOGIN + "<span>今日已签到</span>"
    assert instance.attendance(None, 1).signed_today is True
    assert http.return_value.get_res.call_count == 1
    assert instance.attendance(None, 1, refresh=True).signed_today is True
    assert http.return_value.get_res.call_count == 1


def test_historical_signin_reward_on_attendance_page_is_not_today():
    page = LOGIN + (
        "<p>前30天签到记录</p>"
        "<span>连续天数：29</span><span>签到日：20261218</span>"
        "<span>签到已得 20 魔力值</span>"
    )
    assert (
        checks.parse_attendance_page(
            page, "2026-12-19", "https://one.invalid/attendance.php?type=list"
        )
        is False
    )
    assert (
        checks.parse_attendance_page(
            page.replace("20261218", "20261219"),
            "2026-12-19",
            "https://one.invalid/attendance.php?type=list",
        )
        is True
    )
    assert (
        checks.parse_attendance_page(
            LOGIN + "<p>今日未签到</p><p>签到日：20261218</p>",
            "2026-12-19",
            "https://one.invalid/attendance.php",
        )
        is False
    )


def test_hidden_signed_text_on_secondary_page_is_ignored():
    html = LOGIN + '<span style="display: none">今日已签到</span><button>签到</button>'
    assert (
        checks.parse_attendance_page(
            html, "2026-12-17", "https://one.invalid/attendance.php"
        )
        is False
    )
