"""Offline Baozi plugin regressions. No network access or paid requests."""
import importlib.util
import json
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
        value = self.data.get(key)
        return json.loads(value) if isinstance(value, str) else value

    def save_data(self, key, value):
        if key in self.data and value is None:
            return  # MoviePilot's update drops None-valued fields.
        self.data[key] = json.dumps(value) if isinstance(value, (list, dict, tuple)) else value

    def del_data(self, key):
        self.data.pop(key, None)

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
    obj._stop_requested.wait = lambda seconds: False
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


def test_site_prize_rules_report_hits_not_inventory():
    prizes = [("邀请", 2), ("临时邀请", 3), ("VIP 7天", 2),
              ("勋章", 2), ("改名卡", 3), ("彩虹 ID 7天", 2),
              ("谢谢参与", 1)]
    totals = module.prize_stats(prizes)
    assert totals["中奖次数"] == 14 and totals["谢谢参与"] == 1
    assert totals["邀请中奖次数"] == 2 and totals["临时邀请中奖次数"] == 3
    assert totals["VIP中奖次数"] == 2 and totals["勋章中奖次数"] == 2
    assert totals["改名卡中奖次数"] == 3
    assert totals["彩虹ID中奖次数"] == 2 and totals["彩虹ID天数"] == 14
    assert "邀请" not in totals and "VIP天数" not in totals and "改名卡" not in totals


def test_conversion_requires_explicit_magic_in_response():
    prizes, magic = module.parse_prizes("5次 邀请<br>2次 VIP 7天<br>"
                                        "2次 勋章<br>1次 改名卡", bulk=True)
    assert magic == 0
    assert module.prize_stats(prizes)["邀请中奖次数"] == 5
    prizes, magic = module.parse_prizes("5次 邀请折换魔力 10,000<br>"
                                        "2次 VIP 折换魔力 2000<br>"
                                        "2次 勋章折换魔力 500<br>"
                                        "1次 改名卡", bulk=True)
    assert magic == 55000
    stats = module.prize_stats(prizes)
    assert stats["邀请中奖次数"] == 5 and stats["VIP中奖次数"] == 2
    assert stats["勋章中奖次数"] == 2 and stats["改名卡中奖次数"] == 1


def test_adaptive_duration_and_send_time_fallback():
    class Clock:
        now = 0.0
        sent = []
        waits = []

        def monotonic(self):
            return self.now

        def wait(self, seconds):
            self.waits.append(seconds)
            self.now += seconds
            return False

    clock = Clock()
    responses = [Response(payload={"ret": 0, "data": {"prize_text": "魔力 5", "duration": 3976}}),
                 Response(payload={"ret": 0, "data": {"prize_text": "魔力 5", "duration": 7666}}),
                 Response(payload={"ret": 0, "data": {"prize_text": "魔力 5", "duration": -1}}),
                 Response(payload={"ret": 0, "data": {"prize_text": "谢谢参与"}})]
    obj, session = plugin(responses, count=4, mode="single", interval=8)
    original_post = session.post

    def post(url, **kwargs):
        clock.sent.append(clock.now)
        clock.now += 0.3  # HTTP/JSON processing time is part of the cooldown.
        return original_post(url, **kwargs)

    session.post = post
    with patch.object(module.time, "monotonic", clock.monotonic), \
         patch.object(obj._stop_requested, "wait", clock.wait):
        result = obj._run()
    assert result["success"] and result["count"] == 4
    assert len(session.posts) == 4
    assert abs(clock.sent[1] - clock.sent[0] - 3.976) < 0.001
    assert abs(clock.sent[2] - clock.sent[1] - 7.666) < 0.001
    assert abs(clock.sent[3] - clock.sent[2] - 8) < 0.001
    assert abs(clock.waits[0] - 8) < 0.001
    assert abs(clock.waits[1] - 3.676) < 0.001
    assert module.draw_duration_ms("300000") == 300000
    for invalid in (None, False, 0, -1, 300001, "nan", "inf", "invalid", {}):
        assert module.draw_duration_ms(invalid) is None


def test_stop_during_initial_fallback_prevents_paid_request():
    obj, session = plugin([Response(payload={"ret": 0, "data": {"prize_text": "魔力 5"}})])
    def stop_on_wait(seconds):
        assert seconds == 8
        obj._stop_requested.set()
        return True
    with patch.object(obj._stop_requested, "wait", stop_on_wait):
        result = obj._run()
    assert not result["success"] and not session.posts
    assert obj.get_data("pending") is None


def test_diagnostic_logs_redact_untrusted_response():
    import io
    stream = io.StringIO()
    handler = logging.StreamHandler(stream)
    handler.setFormatter(logging.Formatter("%(message)s"))
    log = sys.modules["app.sdk.logging"].logger
    log.addHandler(handler)
    log.setLevel(logging.INFO)
    try:
        obj, session = plugin([Response(payload={"ret": 1, "msg": "魔力不足 secret=value"})])
        result = obj._run()
        assert not result["success"] and len(session.posts) == 1
        assert "secret=value" not in stream.getvalue() + str(obj.messages)
        assert "明确拒绝" in stream.getvalue() and "待核对=False" in stream.getvalue()
        stream.seek(0)
        stream.truncate(0)
        obj, session = plugin([Response(payload=ValueError("secret=value"))])
        result = obj._run()
        assert not result["success"] and obj.get_data("pending")
        assert "secret=value" not in stream.getvalue() + str(obj.messages)
        assert "解析失败" in stream.getvalue() and "待核对=True" in stream.getvalue()
        stream.seek(0)
        stream.truncate(0)
        obj, session = plugin([Response(payload={"ret": 0, "data": {"prize_text": "魔力 5"}}),
                               Response(payload={"ret": 0, "data": {"prize_text": "谢谢参与"}})],
                              count=2, mode="single", interval=3)
        with patch.object(obj._stop_requested, "wait", return_value=False):
            assert obj._run()["success"]
        text = stream.getvalue()
        assert "间隔=首次" in text and "兜底间隔=3" in text and "配置兜底" in text
        assert "本笔奖品=魔力 5×1" in text and "确认次数=2" in text
        assert "test=value" not in text
    finally:
        log.removeHandler(handler)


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
    assert obj.get_data("history")[0]["prizes"] == [["魔力 5", 10]]
    assert "魔力 5 ×10" in obj.messages[-1]["text"]
    assert obj.get_page()


def test_unknown_result_archived_once_then_next_run_is_new_draw():
    obj, session = plugin([Response(payload=TimeoutError()),
                           Response(payload={"ret": 0, "data": {"prize_text": "谢谢参与"}})],
                          count=1, mode="single")
    assert not obj._run()["success"]
    marker = obj.get_data("pending")
    assert marker and len(session.posts) == 1
    again = module.BaoziLottery()
    again.data = obj.data
    again.init_plugin({"cookie": "test=value", "count": 1, "mode": "single"})
    again._session = lambda: session
    result = again._run()
    assert result["success"] and result["count"] == 1
    assert len(session.posts) == 2 and again.get_data("pending") is None
    assert again.get_data("unknown_history") == [marker]
    assert len(again.get_data("history")) == 1
    assert again.get_data("history")[0]["time"] != marker["time"] or len(session.posts) == 2


def test_pending_clear_failure_stops_after_confirmed_request():
    obj, session = plugin([Response(payload={"ret": 0, "data": {"prize_text": "谢谢参与"}})],
                          count=2, mode="single")
    obj.del_data = lambda key: None
    result = obj._run()
    assert not result["success"] and result["count"] == 0
    assert len(session.posts) == 1 and obj.get_data("pending")
    assert len(obj.get_data("history")) == 1


def test_archive_failure_does_not_issue_paid_request():
    obj, session = plugin([])
    marker = {"time": "2026-12-01T11:02:30", "count": 1, "cost": 100, "balance": 2200}
    obj.save_data("pending", marker)
    original = obj.save_data
    def fail_archive(key, value):
        if key == "unknown_history":
            return
        original(key, value)
    obj.save_data = fail_archive
    result = obj._run()
    assert not result["success"] and obj.get_data("pending") == marker
    assert not session.posts


def test_magic_display_never_uses_scientific_notation():
    obj, _ = plugin([])
    obj._read_page = lambda _: (100, 1493810.0)
    page = obj.get_page()
    assert "1,493,810" in str(page)
    assert "e+" not in str(page)
    assert module.format_magic(1493810.25) == "1,493,810.25"


def test_known_refusal_and_balance_guard():
    obj, session = plugin([Response(payload={"ret": 1, "msg": "魔力不足"})])
    assert not obj._run()["success"] and obj.get_data("pending") is None
    assert len(session.posts) == 1
    obj2, session2 = plugin([], reserve=2150)
    assert not obj2._run()["success"] and not session2.posts


def test_duplicate_rejection_retries_three_times_then_succeeds():
    refusal = Response(payload={"ret": 1, "msg": "操作重复，请稍后"})
    success = Response(payload={"ret": 0, "data": {"prize_text": "谢谢参与"}})
    obj, session = plugin([refusal, refusal, refusal, success], count=1, mode="single")
    waits = []
    obj._stop_requested.wait = lambda seconds: waits.append(seconds) or False
    result = obj._run()
    assert result["success"] and result["count"] == 1
    assert len(session.posts) == 4 and waits == [obj._interval, 10, 20, 40]
    assert obj.get_data("pending") is None and len(obj.get_data("history")) == 1


def test_duplicate_retry_resets_next_draw_queue_clock():
    refusal = Response(payload={"ret": 1, "msg": "重复"})
    success = Response(payload={"ret": 0, "data": {"prize_text": "谢谢参与"}})
    obj, session = plugin([refusal, success, success], count=2, mode="single")
    clock = [0.0]
    waits = []
    original_post = session.post
    def post(*args, **kwargs):
        response = original_post(*args, **kwargs)
        clock[0] += 1
        return response
    def wait(seconds):
        waits.append(seconds)
        clock[0] += seconds
        return False
    session.post = post
    obj._stop_requested.wait = wait
    with patch.object(module.time, "monotonic", side_effect=lambda: clock[0]):
        result = obj._run()
    assert result["success"] and result["count"] == 2
    assert len(session.posts) == 3 and waits == [obj._interval, 10, obj._interval - 1]


def test_duplicate_rejection_exhaustion_stops_without_consumption():
    refusal = Response(payload={"ret": 1, "msg": "重复"})
    obj, session = plugin([refusal] * 4, count=1, mode="single")
    waits = []
    obj._stop_requested.wait = lambda seconds: waits.append(seconds) or False
    result = obj._run()
    assert not result["success"] and result["count"] == 0
    assert "重试" in result["message"] and len(session.posts) == 4
    assert waits == [obj._interval, 10, 20, 40]
    assert obj.get_data("pending") is None and not obj.get_data("history")


def test_duplicate_rejection_changed_balance_never_retries():
    obj, session = plugin([Response(payload={"ret": 1, "msg": "重复"})], count=1, mode="single")
    balances = iter([2200, 2200, 2100, 2100])
    obj._read_page = lambda _: (100, next(balances))
    result = obj._run()
    assert not result["success"] and len(session.posts) == 1
    assert obj.get_data("pending") and "待核对" in result["message"]


def test_duplicate_rejection_stop_during_wait_does_not_retry():
    obj, session = plugin([Response(payload={"ret": 1, "msg": "重复"})], count=1, mode="single")
    waits = []
    def wait(seconds):
        waits.append(seconds)
        if len(waits) == 2:
            obj._stop_requested.set()
        return False
    obj._stop_requested.wait = wait
    result = obj._run()
    assert not result["success"] and len(session.posts) == 1
    assert obj.get_data("pending") is None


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
    assert "当前余额：2,100" in obj.messages[-1]["text"]


def test_continuous_stop_and_unknown_result():
    obj, session = plugin([Response(payload=TimeoutError()),
                           Response(payload=TimeoutError())], continuous=True, mode="single")
    assert not obj._run()["success"] and len(session.posts) == 1
    first = obj.get_data("pending")
    assert first and obj._run()["count"] == 0
    assert len(session.posts) == 2
    assert obj.get_data("unknown_history") == [first]
    assert obj.get_data("pending")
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
    assert "当前余额：2,200" in obj.messages[-1]["text"]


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
        "基础设置", "站点设置", "抽奖参数", "说明"]
    site_fields = sections[1]["content"][2]["content"][0]["content"]
    assert site_fields[0]["content"][0]["props"]["model"] == "cookie_source"
    models = [col["content"][0]["props"]["model"] for section in sections[:3]
              for row in section["content"][2]["content"] for col in row["content"]]
    assert len(models) == len(set(models)) == len(defaults)
    assert set(models) == set(defaults)
    assert models.index("clean_mail") > models.index("grand_stop")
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