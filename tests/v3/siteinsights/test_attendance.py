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
        ('<a href="attendance.php">[签到得憨豆]</a>', True),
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
        assert status.signed_today is False
        assert set(status.model_dump()) == {"site_id", "today", "signed_today"}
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
