import json
from types import SimpleNamespace

from app.plugins.siteinsights import api_sites, proxy


def _site(url: str, apikey: str = "secret-key", cookie: str = "", proxy_flag=False):
    return SimpleNamespace(
        url=url,
        domain=url.split("/")[2],
        apikey=apikey,
        token="",
        cookie=cookie,
        ua="agent",
        proxy=proxy_flag,
    )


def _client(monkeypatch, responses):
    calls = []

    class Fake:
        def __init__(self, **kwargs):
            self.kwargs = kwargs

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def close(self):
            return None

        def get_res(self, url, **kwargs):
            calls.append(("GET", url, kwargs, self.kwargs))
            return responses(url)

        def post_res(self, url, **kwargs):
            calls.append(("POST", url, kwargs, self.kwargs))
            return responses(url)

    monkeypatch.setattr(api_sites, "RequestUtils", Fake)
    return calls


def test_colapt_api_user_and_missing_activity(monkeypatch):
    payload = {
        "billed_downloaded_bytes": "0",
        "billed_uploaded_bytes": "3370841481",
        "class_name": "迷你罐",
        "joined_at": "2026-11-28T07:27:31.573133Z",
        "leeching": 0,
        "points_balance": "20421.3516",
        "ratio": None,
        "seeding": 427,
        "seeding_bytes": "3596237353243",
        "unread_messages": 0,
        "user": {"id": 262778, "username": "jiediao"},
    }
    calls = _client(
        monkeypatch,
        lambda url: SimpleNamespace(status_code=200, text=json.dumps(payload)),
    )
    result = api_sites.read_api_user(_site("https://www.colapt.com/"))
    assert result is not None and result.ok
    assert result.level == "迷你罐" and result.userid == "262778"
    assert result.upload == 3370841481 and result.seeding == 427
    assert result.last_active == "" and result.signed_today is None
    assert result.api_only
    assert "未提供最近活跃时间" in result.profile_message
    method, url, kwargs, _ = calls[0]
    assert method == "GET" and url == "https://www.colapt.com/api/v1/me/stats"
    assert kwargs["headers"]["X-API-Key"] == "secret-key"


def test_piggo_api_reads_last_access(monkeypatch):
    payload = {
        "data": {
            "user": {
                "id": 24630,
                "username": "jiediao",
                "last_access": "2026-12-18 17:47:07 (1天20小时前)",
                "created_at": "2025-11-24 22:40:31",
                "class": {"name": "猪仔"},
                "email": "jiediao1995@gmail.com",
                "stats": {
                    "uploaded": 1231453023109,
                    "downloaded": 251427385508,
                    "uploads": 4,
                    "seedbonus_per_hour": 109.738,
                },
            }
        }
    }
    calls = _client(
        monkeypatch,
        lambda url: SimpleNamespace(status_code=200, text=json.dumps(payload)),
    )
    result = api_sites.read_api_user(_site("https://piggo.me/", apikey="pigkey"))
    assert result is not None and result.ok
    assert result.username == "jiediao" and result.level == "猪仔"
    assert result.join_at == "2025-11-24 22:40:31"
    assert result.last_active == "2026-12-18 17:47:07"
    assert result.email == "jiediao1995@gmail.com"
    assert result.releases == 4 and result.hourly_bonus == 109.738
    assert "最近活跃" in result.profile_message
    assert calls[0][0] == "POST"
    assert calls[0][1] == "https://api.piggo.me/v1/api/me"


def test_hdarea_and_mteam_api_fields(monkeypatch):
    hdarea = {
        "success": True,
        "data": {
            "id": 133886,
            "username": "jiediao",
            "class_name": "Elite User",
            "added": "2025-06-19 10:33:39",
            "last_access": "2026-12-16 22:21:06",
            "uploaded": 2285934803313,
            "downloaded": 677024459339,
            "share_ratio": 3.376,
            "seedbonus": 5699734,
            "seeding_count": 675,
            "seeding_size": 9256942219748,
            "unread_messages_count": 0,
            "signed_in_today": True,
            "email": "jiediao1995@gmail.com",
            "uploaded_torrents_count": 6,
            "hourly_bonus": 88.5,
        },
    }
    _client(
        monkeypatch,
        lambda url: SimpleNamespace(status_code=200, text=json.dumps(hdarea)),
    )
    result = api_sites.read_api_user(_site("https://hdarea.club/"))
    assert result is not None and result.ok
    assert result.level == "Elite User"
    assert result.last_active == "2026-12-16 22:21:06"
    assert result.signed_today is True
    assert result.email == "jiediao1995@gmail.com"
    assert result.releases == 6 and result.hourly_bonus == 88.5
    assert "已签到" in result.sign_message

    mteam = {
        "code": "0",
        "data": {
            "id": "356468",
            "username": "jiediao",
            "role": "8",
            "createdDate": "2025-04-28 14:31:48",
            "memberCount": {
                "uploaded": "61426107268391",
                "downloaded": "2698538638922",
                "shareRate": "22.763",
                "bonus": "3891567.6",
            },
            "memberStatus": {
                "lastLogin": "2026-12-12 12:30:43",
                "lastBrowse": "2026-12-12 12:34:31",
            },
            "email": "jiediao1995@gmail.com",
        },
    }
    mteam_bonus = {
        "code": "0",
        "data": {"formulaParams": {"finalBs": "115.409"}},
    }
    mteam_peer = {
        "code": "0",
        "data": {"uploadCount": "35", "seederCount": "1505"},
    }

    def mteam_response(url):
        payload = mteam
        if url.endswith("/api/tracker/mybonus"):
            payload = mteam_bonus
        elif url.endswith("/api/tracker/myPeerStatistics"):
            payload = mteam_peer
        return SimpleNamespace(status_code=200, text=json.dumps(payload))

    calls = _client(monkeypatch, mteam_response)
    result = api_sites.read_api_user(_site("https://kp.m-team.cc/"))
    assert result is not None and result.ok
    assert result.level == "Ultimate User"
    assert result.last_active == "2026-12-12 12:34:31"
    assert result.signed_today is None
    assert result.email == "jiediao1995@gmail.com"
    assert result.hourly_bonus == 115.409 and result.releases == 35
    urls = [call[1] for call in calls]
    assert "https://api.m-team.cc/api/tracker/mybonus" in urls
    assert "https://api.m-team.cc/api/tracker/myPeerStatistics" in urls


def test_api_error_is_sanitized(monkeypatch):
    body = {
        "error": {
            "code": "api_key_scope_denied",
            "message": "This API key isn't authorized: secret-key",
        }
    }
    _client(
        monkeypatch,
        lambda url: SimpleNamespace(status_code=403, text=json.dumps(body)),
    )
    result = api_sites.read_api_user(_site("https://www.colapt.com/"))
    assert result is not None and not result.ok
    assert "secret-key" not in result.error
    assert "无权限" in result.error or "authorized" in result.error


def test_proxy_for_switch_and_site_proxy(monkeypatch):
    monkeypatch.setattr(
        proxy, "settings", SimpleNamespace(PROXY="http://proxy.invalid:8080")
    )
    site = _site("https://www.colapt.com/")
    assert proxy.proxy_for(site, False) is None
    assert proxy.proxy_for(site, True) == "http://proxy.invalid:8080"
    site.proxy = True
    assert proxy.proxy_for(site, False) == "http://proxy.invalid:8080"


def test_attendance_uses_api_key_signed_and_colapt_activity(monkeypatch):
    from app.plugins.siteinsights import attendance

    checks = attendance.AttendanceChecks()
    monkeypatch.setattr(
        attendance,
        "read_api_user",
        lambda site, use: api_sites.ApiUser(
            source="HDArea API",
            signed_today=True,
            sign_message="站点 API 显示今日已签到",
        ),
    )
    hdarea = attendance.Attendance(site_id="1", today="2026-12-16")
    checks.check(_site("https://hdarea.club/"), hdarea, False)
    assert hdarea.signed_today is True and hdarea.state == "signed"

    monkeypatch.setattr(
        attendance,
        "read_api_user",
        lambda site, use: api_sites.ApiUser(
            source="ColaPT API", last_active="2026-12-16 08:00:00"
        ),
    )
    cola = _site("https://www.colapt.com/")
    today_result = attendance.Attendance(site_id="2", today="2026-12-16")
    checks.check(cola, today_result, False)
    assert today_result.signed_today is True and "自动签到" in today_result.message

    monkeypatch.setattr(
        attendance,
        "read_api_user",
        lambda site, use: api_sites.ApiUser(
            source="ColaPT API", last_active="2026-12-15 08:00:00"
        ),
    )
    old_result = attendance.Attendance(site_id="3", today="2026-12-16")
    checks.check(cola, old_result, False)
    assert old_result.signed_today is False and old_result.state == "unsigned"

    monkeypatch.setattr(
        attendance,
        "read_api_user",
        lambda site, use: api_sites.ApiUser(
            source="ColaPT API",
            sign_message="可乐PT 开放接口未提供最近活跃时间，无法判断自动签到状态",
        ),
    )
    unknown = attendance.Attendance(site_id="4", today="2026-12-16")
    checks.check(cola, unknown, False)
    assert unknown.signed_today is None and unknown.state == "unsupported"
    assert "最近活跃" in unknown.message
