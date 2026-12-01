"""Offline Baozi plugin regressions. No network access or paid requests."""
import importlib.util
import logging
import sys
import types
from pathlib import Path
from unittest.mock import patch


def _stub(name):
    module = types.ModuleType(name)
    sys.modules[name] = module
    return module


for name in ("app", "app.plugins", "app.sdk", "app.sdk.config", "app.sdk.logging",
             "app.schemas", "app.schemas.types", "apscheduler", "apscheduler.triggers",
             "apscheduler.triggers.cron"):
    _stub(name)


class Base:
    def __init__(self):
        self.data = {}
        self.messages = []

    def get_data(self, key):
        return self.data.get(key)

    def save_data(self, key, value):
        self.data[key] = value

    def update_config(self, config):
        self.config = config

    def post_message(self, **kwargs):
        self.messages.append(kwargs)


sys.modules["app.plugins"]._PluginBase = Base
sys.modules["app.sdk.config"].settings = types.SimpleNamespace(PROXY={"https": "http://proxy.invalid"})
sys.modules["app.sdk.logging"].logger = logging.getLogger("baozi-test")
sys.modules["app.schemas.types"].NotificationType = types.SimpleNamespace(Plugin="plugin")
sys.modules["apscheduler.triggers.cron"].CronTrigger = types.SimpleNamespace(from_crontab=lambda value: value)
source = Path(__file__).resolve().parents[3] / "plugins.v3/baozilottery/__init__.py"
spec = importlib.util.spec_from_file_location("baozilottery", source)
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)

PAGE = '<div class="lucky-hero__balance"><strong>2,200</strong></div><div class="draw-tip">每次抽奖需要魔力：100</div>'


class Response:
    def __init__(self, text="", payload=None, status=200):
        self.text = text
        self.payload = payload
        self.status_code = status

    def json(self):
        if isinstance(self.payload, Exception):
            raise self.payload
        return self.payload


class Session:
    def __init__(self, responses):
        self.responses = list(responses)
        self.posts = []
        self.gets = 0

    def get(self, url, **kwargs):
        self.gets += 1
        return Response(text=PAGE)

    def post(self, url, **kwargs):
        self.posts.append((url, kwargs))
        return self.responses.pop(0)

    def close(self):
        pass


def plugin(responses, **config):
    obj = module.BaoziLottery()
    obj.init_plugin({"cookie": "test=value", "notify": True, **config})
    session = Session(responses)
    obj._session = lambda: session
    return obj, session


def test_mail_cleanup_exact_subject_and_verification():
    def page(ids):
        return '<form action="moveordel"><table>' + ''.join(
            f'<tr><td><input name="messages[]" value="{mid}" type="checkbox"></td>'
            f'<td><a href="messages.php?action=viewmessage&id={mid}">{subject}</a></td></tr>'
            for mid, subject in ids) + '</table></form>'

    inbox = page([('17', '幸运大转盘 中奖通知'), ('18', '幸运大转盘 系统通知'),
                  ('19', '其他邮件'), ('20', '幸运大转盘 中奖通知（测试）')])
    assert module.lottery_mail_ids(inbox) == ['17']
    assert module.lottery_mail_ids('<tr><input name="messages[]" value="17">'
                                   '<a href="viewmessage">幸运大转盘 中奖通知</a></tr>') == ['17']
    assert module.lottery_mail_ids('<tr><input name="messages[]" value="17">'
                                   '<input name="messages[]" value="18">'
                                   '<a href="viewmessage">幸运大转盘 中奖通知</a></tr>') == []
    assert module.lottery_mail_ids('<tr><input name="messages[]" value="17">'
                                   '<a href="viewmessage">幸运大转盘 中奖通知</a>'
                                   '<a href="viewmessage">其它</a></tr>') == []

    class MailSession:
        def __init__(self, pages, status=200):
            self.pages = iter(pages)
            self.posts = []
            self.status = status

        def get(self, url, **kwargs):
            return Response(text=next(self.pages))

        def post(self, url, **kwargs):
            self.posts.append((url, kwargs))
            return Response(status=self.status)

    obj, _ = plugin([])
    session = MailSession([inbox, page([('18', '幸运大转盘 系统通知')]),
                           page([('18', '幸运大转盘 系统通知')])])
    assert obj._clean_messages(session) == 1
    assert session.posts[0][1]['data'] == {'action': 'moveordel', 'messages[]': ['17'], 'delete': '删除'}
    assert len(session.posts) == 1
    empty = MailSession([page([('17', '幸运大转盘 中奖通知')]), page([]), page([])])
    assert obj._clean_messages(empty) == 1
    assert len(empty.posts) == 1
    for pages, status in [([inbox, inbox], 200), ([inbox], 500),
                          (['<html>login</html>'], 200)]:
        attempt = MailSession(pages, status)
        try:
            obj._clean_messages(attempt)
        except RuntimeError:
            pass
        else:
            assert False, 'mail cleanup must fail closed'
        assert len(attempt.posts) == (0 if status == 200 and pages[0] != inbox else 1)


def test_page_and_prizes():
    assert module.parse_page(PAGE) == (100, 2200.0)
    assert module.parse_page("<html>login</html>") == (None, None)
    assert module.parse_prizes("10次 魔力 20", True) == ([("魔力 20", 10)], 200)
    assert module.parse_prizes("2次 谢谢参与<br>8次 魔力 5", True)[1] == 40
    try:
        module.parse_prizes("2次 谢谢参与", True)
    except ValueError:
        pass
    else:
        assert False, "incomplete bulk must stop"


def test_success_bulk_and_single():
    obj, session = plugin([Response(payload={"ret": 0, "data": {"prize_text": "10次 魔力 5"}}),
                           Response(payload={"ret": 0, "data": {"prize_text": "谢谢参与"}})], count=11)
    with patch.object(obj._stop_requested, "wait", return_value=False):
        result = obj._run()
    assert result["success"] and result["count"] == 11
    assert len(session.posts) == 2 and session.posts[0][1]["data"] == {"option": "0"}
    assert session.posts[1][1]["data"] == {}
    assert obj.get_data("pending") is None
    assert sum(r["cost"] for r in obj.get_data("history")) == 1100
    assert "魔力 5 ×10" in obj.messages[-1]["text"]
    assert obj.get_page()


def test_unknown_response_blocks_next_run():
    obj, session = plugin([Response(payload=TimeoutError())], count=3)
    assert not obj._run()["success"]
    assert obj.get_data("pending") and len(session.posts) == 1
    again = module.BaoziLottery()
    again.data = obj.data
    again.init_plugin({"cookie": "test=value", "count": 3})
    again._session = lambda: session
    assert not again._run()["success"] and len(session.posts) == 1


def test_known_refusal_and_balance_guard():
    obj, session = plugin([Response(payload={"ret": 1, "msg": "魔力不足"})])
    assert not obj._run()["success"] and obj.get_data("pending") is None
    assert len(session.posts) == 1
    obj2, session2 = plugin([], reserve=2150)
    assert not obj2._run()["success"] and not session2.posts


def test_bad_success_keeps_pending():
    obj, session = plugin([Response(payload={"ret": 0, "data": {"prize_text": ""}})])
    assert not obj._run()["success"] and obj.get_data("pending")
    assert len(session.posts) == 1


def test_continuous_reinvests_prize_and_stops_at_reserve():
    obj, session = plugin([Response(payload={"ret": 0, "data": {"prize_text": "魔力 100"}}),
                           Response(payload={"ret": 0, "data": {"prize_text": "谢谢参与"}})],
                          continuous=True, mode="single", reserve=2100, notify_interval=1)
    balances = iter([2200, 2200, 2200, 2100, 2100])
    obj._read_page = lambda _: (100, next(balances))
    with patch.object(obj._stop_requested, "wait", return_value=False):
        result = obj._run()
    assert result["count"] == 2 and len(session.posts) == 2
    assert "魔力不足" in result["message"]
    assert len([m for m in obj.messages if "运行状态" in m["title"]]) == 2
    assert "当前余额：2100" in obj.messages[-1]["text"]


def test_continuous_stop_and_unknown_result():
    obj, session = plugin([Response(payload=TimeoutError())], continuous=True, mode="single")
    assert not obj._run()["success"] and len(session.posts) == 1
    assert obj.get_data("pending") and obj._run()["count"] == 0
    assert len(session.posts) == 1
    other, stopped_session = plugin([], continuous=True)
    assert not other._stop_run()["success"]
    other._lock.acquire()
    assert other._stop_run()["success"]
    other._lock.release()
    assert "停止" in other._run()["message"] and not stopped_session.posts
    assert not other._stop_requested.is_set()
    other.init_plugin({"cookie": "test=value", "continuous": True, "stop_current": True})
    assert not other._stop_requested.is_set()


def test_bulk_progress_grand_prize_and_template():
    obj, session = plugin([Response(payload={"ret": 0, "data": {"prize_text": "1次 VIP 7天<br>9次 魔力 5"}})],
                          continuous=True, grand_stop=True, notify_interval=7,
                          big_prize_keywords="VIP")
    result = obj._run()
    assert result["count"] == 10 and len(session.posts) == 1
    assert "大奖" in result["message"]
    titles = [m["title"] for m in obj.messages]
    assert any("运行状态" in t for t in titles)
    assert any("命中大奖" in t for t in titles)
    assert "本轮盈亏" in obj.messages[-1]["text"]
    assert "当前余额：2200" in obj.messages[-1]["text"]


def test_lifecycle_and_proxy():
    obj, session = plugin([])
    form, defaults = obj.get_form()
    assert form and defaults["enabled"] is False and defaults["onlyonce"] is False
    assert defaults["big_prize_keywords"] == obj._big_prize_keywords == "1000000,勋章"
    obj.init_plugin({"big_prize_keywords": "自定义奖品"})
    assert obj._big_prize_keywords == "自定义奖品"
    assert obj.get_api()[0]["methods"] == ["POST"]
    assert obj.get_api()[0]["auth"] == "bear"
    assert obj.get_command() == [] and obj.get_service() == []
    assert obj._proxy_value() == "http://proxy.invalid"
    obj.init_plugin({"cookie": "test=value", "enabled": True})
    assert obj.get_state() and obj.get_service()
    obj.stop_service()


def test_cookie_source_and_grouped_form():
    obj, _ = plugin([])
    form, defaults = obj.get_form()
    sections = form[0]["content"]
    assert [item["content"][0]["content"][1]["text"] for item in sections] == [
        "基础设置", "站点设置", "抽奖参数", "站内信", "说明"]
    site_fields = sections[1]["content"][2]["content"][0]["content"]
    assert site_fields[0]["content"][0]["props"]["model"] == "cookie_source"
    assert defaults["cookie_source"] == "manual"
    assert defaults["big_prize_keywords"] == "1000000,勋章"
    assert defaults["clean_mail"] is False
    assert obj._clean_mail is False
    obj.init_plugin({"cookie": "test=value", "clean_mail": True, "stop_current": True})
    assert obj._clean_mail and obj.config["clean_mail"] is True
    for section in sections:
        for row in section["content"][2]["content"]:
            assert sum(col["props"]["md"] for col in row["content"]) <= 12
            assert all(col["props"]["cols"] == 12 for col in row["content"])
    prize_fields = [col["content"][0] for row in sections[2]["content"][2]["content"]
                    for col in row["content"]]
    keyword_field = next(item for item in prize_fields if item["props"].get("model") == "big_prize_keywords")
    assert keyword_field["props"]["placeholder"] == "1000000,勋章"
    assert keyword_field["props"]["persistent-hint"] is True
    assert obj._resolve_cookie() == "test=value"

    class SiteOper:
        def get_by_domain(self, domain):
            assert domain == "t-baozi.cc"
            return types.SimpleNamespace(cookie="site=redacted")

    site_module = types.ModuleType("app.db.site_oper")
    site_module.SiteOper = SiteOper
    with patch.dict(sys.modules, {"app.db": types.ModuleType("app.db"),
                                  "app.db.site_oper": site_module}):
        obj.init_plugin({"enabled": True, "cookie_source": "site"})
        assert obj.get_service() and obj._resolve_cookie() == "site=redacted"
        class FakeCurl:
            @staticmethod
            def Session(**kwargs):
                return types.SimpleNamespace(headers={}, proxies={})
        with patch.object(module, "curl_requests", FakeCurl):
            assert module.BaoziLottery._session(obj).headers["Cookie"] == "site=redacted"
        obj.init_plugin({"cookie_source": "site", "stop_current": True})
        assert obj.config["cookie_source"] == "site" and obj.config["cookie"] == ""
    obj.init_plugin({"enabled": True, "cookie_source": "site"})
    assert obj.get_service()
    try:
        obj._resolve_cookie()
    except RuntimeError as exc:
        assert "站点管理" in str(exc)
    else:
        assert False, "missing site module must not fall back to manual cookie"