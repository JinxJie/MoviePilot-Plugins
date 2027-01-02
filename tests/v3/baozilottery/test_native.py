"""Offline Baozi plugin regressions. No network access or paid requests."""

import importlib.util
import json
import logging
import sys
import threading
import types
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest.mock import MagicMock, patch
from urllib.parse import parse_qs, urlsplit

import pytest


def _stub(name):
    module = types.ModuleType(name)
    sys.modules[name] = module
    return module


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
        self.data[key] = (
            json.dumps(value) if isinstance(value, (list, dict, tuple)) else value
        )

    def del_data(self, key):
        self.data.pop(key, None)

    def update_config(self, config):
        self.config = config

    def post_message(self, **kwargs):
        self.messages.append(kwargs)


with patch.dict(sys.modules):
    for name in (
        "app",
        "app.sdk.plugin",
        "app.sdk",
        "app.sdk.config",
        "app.sdk.logging",
        "app.schemas",
        "app.schemas.types",
        "apscheduler",
        "apscheduler.triggers",
        "apscheduler.triggers.cron",
    ):
        _stub(name)
    sys.modules["app.sdk.plugin"]._PluginBase = Base
    sys.modules["app.sdk.config"].settings = types.SimpleNamespace(
        PROXY={"https": "http://proxy.invalid"}
    )
    sys.modules["app.sdk.logging"].logger = logging.getLogger("baozi-test")
    sys.modules["app.schemas.types"].MessageType = types.SimpleNamespace(
        Plugin="plugin"
    )
    sys.modules["apscheduler.triggers.cron"].CronTrigger = types.SimpleNamespace(
        from_crontab=lambda value: value
    )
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


def _pause_task_at(obj, session, stage):
    entered, release = threading.Event(), threading.Event()

    def pause(value=None):
        entered.set()
        if not release.wait(5):
            raise RuntimeError("test task was not released")
        return value

    if stage == "submit":
        original = session.post

        def post(*args, **kwargs):
            pause()
            return original(*args, **kwargs)

        session.post = post
    elif stage == "ledger":
        original = obj._paid_with_refusal_retry

        def paid(*args, **kwargs):
            return pause(original(*args, **kwargs))

        obj._paid_with_refusal_retry = paid
    elif stage == "mail":
        obj._clean_messages = lambda _: pause(0)
    else:
        assert stage == "close"
        session.close = pause
    return entered, release


@pytest.mark.parametrize("stage", ["ledger", "mail", "close"])
@pytest.mark.parametrize("next_unknown", [True, False])
def test_stop_service_drains_old_task_before_shared_storage_is_reused(
    stage, next_unknown
):
    success = Response(payload={"ret": 0, "data": {"prize_text": "谢谢参与"}})
    old, session = plugin(
        [success], count=1, mode="single", clean_mail=stage == "mail", notify=False
    )
    entered, release = _pause_task_at(old, session, stage)
    waiting = threading.Event()
    original_wait = old._run_finished.wait

    def wait(timeout):
        waiting.set()
        return original_wait(timeout)

    old._run_finished.wait = wait
    with ThreadPoolExecutor(max_workers=2) as pool:
        running = pool.submit(old._run)
        stopping = None
        try:
            assert entered.wait(5)
            stopping = pool.submit(old.stop_service)
            assert waiting.wait(5)
            assert not stopping.done() and old._lock.locked()
            assert not old._run()["success"]
            assert len(session.posts) == 1
        finally:
            release.set()
        assert stopping is not None and stopping.result(timeout=5) is True
        assert running.result(timeout=5)["count"] == 1
    assert old._run_finished.is_set() and not old._lock.locked()
    limit = module.BaoziLottery.UNKNOWN_RESULT_MAX_STREAK
    responses = (
        [Response(payload=ValueError("unknown response"))] * limit
        if next_unknown
        else [success]
    )
    new, new_session = plugin(responses, count=1, mode="single", notify=False)
    new.data = old.data
    result = new._run()
    history = new.get_data("history")
    assert [item["sequence"] for item in history] == ([1] if next_unknown else [1, 2])
    assert new.get_data("statistics")["total"]["count"] == (1 if next_unknown else 2)
    assert len(new_session.posts) == (limit if next_unknown else 1)
    assert result["success"] is not next_unknown
    # 未知结果已归档，不再保留待核对标记
    assert new.get_data("pending") is None
    assert old.stop_service() is True
    assert new.get_data("pending") is None


@pytest.mark.parametrize("stage", ["submit", "ledger", "mail", "close"])
def test_stop_service_timeout_is_explicit_and_retryable(stage):
    success = Response(payload={"ret": 0, "data": {"prize_text": "谢谢参与"}})
    obj, session = plugin(
        [success], count=1, mode="single", clean_mail=stage == "mail", notify=False
    )
    entered, release = _pause_task_at(obj, session, stage)
    obj.STOP_TIMEOUT = 0.02
    with ThreadPoolExecutor(max_workers=1) as pool:
        running = pool.submit(obj._run)
        try:
            assert entered.wait(5)
            assert obj.stop_service() is False
            assert obj._lock.locked() and not obj._run_finished.is_set()
            if stage != "submit":
                assert not obj._run()["success"]
            assert obj._service_stopping
        finally:
            release.set()
        assert running.result(timeout=5)["count"] == 1
    assert obj.stop_service() is True
    assert obj._run()["message"] == "插件服务正在停止"
    assert len(session.posts) == 1


def test_stop_service_inside_task_reports_not_drained_without_waiting_for_itself():
    obj, session = plugin([], notify=False)
    stops = []

    def wait(_seconds):
        stops.append(obj.stop_service())
        return True

    obj._stop_requested.wait = wait
    assert obj._run()["count"] == 0
    assert stops == [False] and not session.posts
    assert obj._run_finished.is_set() and obj.stop_service() is True
    assert not obj._run()["success"]


@pytest.mark.parametrize("source", ["pending", "legacy_archive", "guard_only"])
def test_unknown_result_guard_survives_runs_and_confirmation_without_blocking_mail_cleanup(
    source,
):
    success = Response(payload={"ret": 0, "data": {"prize_text": "谢谢参与"}})
    config = {"cookie": "test=value", "count": 1, "mode": "single", "clean_mail": True}
    obj, session = plugin(
        [Response(payload={"ret": 1, "msg": "魔力不足"}), success, success], **config
    )
    marker = {"time": "2026-12-03T10:00:00", "count": 1, "cost": 100, "balance": 2200}
    if source == "pending":
        obj.save_data("pending", marker)
    elif source == "legacy_archive":
        obj.save_data("unknown_history", [marker])
    else:
        obj.save_data("unknown_mail_guard", True)
    obj._clean_messages = MagicMock(return_value=0)
    assert obj._run()["count"] == 0
    obj._clean_messages.assert_called_once_with(session)
    assert obj.get_data("pending") is None and not obj._unknown_mail_guard()
    text = obj.messages[-1]["text"]
    assert "历史未知结果待核对" in text
    assert "清信：已清理 0 封" in text
    assert all(module._notice_len(line) <= 14 for line in text.splitlines())
    if source != "guard_only":
        history = obj.get_data("unknown_history")
        assert history and all(
            item.get("handled") is True and item.get("handled_at") for item in history
        )
    again, _ = plugin([], **config)
    again.data = obj.data
    again._session = lambda: session
    again._clean_messages = MagicMock(return_value=0)
    assert again._run()["success"]
    again._clean_messages.assert_called_once_with(session)
    assert "历史未知结果待核对" not in again.messages[-1]["text"]
    assert "存在尚未核对的历史未知抽奖" not in str(again.get_page())
    archive = again.get_data("unknown_history")
    statistics = again.get_data("statistics")
    again.init_plugin({**config, "confirm_unknown": True})
    assert again.config["confirm_unknown"] is False
    assert not again._unknown_mail_guard()
    assert again.get_data("unknown_history") == archive
    assert again.get_data("statistics") == statistics
    assert again._run()["success"]
    assert again._clean_messages.call_count == 2
    assert len(session.posts) == 3


def test_unknown_guard_is_saved_before_archiving_and_survives_history_truncation():
    obj, session = plugin(
        [Response(payload={"ret": 1, "msg": "魔力不足"})], clean_mail=True, notify=False
    )
    archive = [{"time": str(index), "count": 1, "cost": 100} for index in range(200)]
    marker = {"time": "new", "count": 1, "cost": 100}
    obj.save_data("unknown_history", archive)
    obj.save_data("pending", marker)
    obj._clean_messages = MagicMock(return_value=0)
    assert not obj._run()["success"]
    assert len(obj.get_data("unknown_history")) == 200
    assert obj.get_data("unknown_history") == [*archive[1:], marker]
    assert obj.get_data("unknown_mail_guard") is True
    obj.save_data("unknown_history", [])
    assert obj._unknown_mail_guard()
    obj._clean_messages.assert_called_once_with(session)
    assert len(session.posts) == 1


@pytest.mark.parametrize("failure_key", ["unknown_mail_guard", "unknown_history"])
def test_unknown_archive_write_failure_keeps_pending_and_still_cleans_mail(failure_key):
    obj, session = plugin([], clean_mail=True)
    marker = {"time": "unknown", "count": 1, "cost": 100}
    obj.save_data("pending", marker)
    original = obj.save_data

    def save(key, value):
        if key != failure_key:
            original(key, value)

    obj.save_data = save
    obj._clean_messages = MagicMock(return_value=0)
    assert not obj._run()["success"]
    assert obj.get_data("pending") == marker
    assert not session.posts
    obj._clean_messages.assert_called_once_with(session)


def test_confirmation_during_active_task_cannot_clear_its_unknown_request(caplog):
    config = {"cookie": "test=value", "count": 1, "mode": "single", "clean_mail": True}
    obj, session = plugin([Response(payload=ValueError("unknown response"))], **config)
    original = session.post

    def post(*args, **kwargs):
        obj.init_plugin({**config, "confirm_unknown": True})
        return original(*args, **kwargs)

    session.post = post
    obj._clean_messages = MagicMock(return_value=0)
    assert not obj._run()["success"]
    # 未知结果归档后继续，本轮不会再留下 pending；运行中确认依然被拒绝。
    assert obj.get_data("pending") is None and obj.config["confirm_unknown"] is False
    assert "确认未执行" in caplog.text
    # 配置变更会停止本轮收尾的辅助联网，不清信。
    obj._clean_messages.assert_not_called()
    obj.init_plugin({**config, "confirm_unknown": True})
    assert obj.get_data("pending") is None
    assert len(obj.get_data("unknown_history")) == 1
    assert obj.get_data("unknown_mail_guard") is False
    assert len(session.posts) == 1


def test_confirmed_old_unknown_does_not_cover_later_unknown_requests():
    config = {"cookie": "test=value", "count": 1, "mode": "single", "clean_mail": True}
    obj, _session = plugin(
        [
            Response(payload=ValueError("unknown response")),
            Response(payload={"ret": 1, "msg": "魔力不足"}),
        ],
        **config,
    )
    obj.save_data("unknown_history", [{"time": "older"}])
    obj.init_plugin({**config, "confirm_unknown": True})
    obj._clean_messages = MagicMock(return_value=0)
    assert not obj._unknown_mail_guard()
    result = obj._run()
    assert not result["success"] or result["count"] == 0
    # 新的未知请求同样归档，不会留在 pending，也不会被旧确认覆盖掉。
    assert obj.get_data("pending") is None
    assert len(obj.get_data("unknown_history")) >= 1
    assert obj._clean_messages.call_count >= 1


def test_failed_confirmation_write_keeps_unknown_mail_guard():
    obj, _ = plugin([])
    obj.save_data("pending", {"time": "unknown", "count": 1, "cost": 100})
    original = obj.save_data

    def save(key, value):
        if key != "unknown_mail_guard" or value is not False:
            original(key, value)

    obj.save_data = save
    with pytest.raises(RuntimeError, match="保存失败"):
        obj.init_plugin({"cookie": "test=value", "confirm_unknown": True})
    assert obj.config["confirm_unknown"] is False
    assert obj._unknown_mail_guard() and obj.get_data("unknown_history")


@pytest.mark.parametrize(
    "header,expected",
    [
        ("120", 120),
        ("2", 10),
        ("00000000000120", 120),
        ("invalid", 10),
        ("Thu, 03 Dec 2026 08:02:00 GMT", 120),
        ("Thu, 03 Dec 2026 07:59:00 GMT", 10),
    ],
)
@pytest.mark.parametrize("status", [200, 400, 429])
def test_paid_refusal_respects_retry_after_seconds_and_http_date(
    header, expected, status
):
    refusal = Response(status=status, payload={"ret": 1, "msg": "操作频繁"})
    refusal.headers = {"Retry-After": header}
    success = Response(payload={"ret": 0, "data": {"prize_text": "谢谢参与"}})
    obj, session = plugin([refusal, success], count=1, mode="single")
    waits = []
    obj._stop_requested.wait = lambda seconds: waits.append(seconds) or False
    now = module.datetime(2026, 12, 3, 8, tzinfo=module.UTC)
    with patch.object(module, "datetime", wraps=module.datetime) as clock:
        clock.now.return_value = now
        result = obj._run()
    assert result["success"] and result["count"] == 1 and len(session.posts) == 2
    assert waits == [obj._interval, expected]
    assert obj.get_data("pending") is None
    assert obj.get_data("statistics")["total"]["cost"] == 100


@pytest.mark.parametrize(
    "interval,expected", [(8, [120, 120, 120]), (150, [120, 120, 120])]
)
def test_paid_retry_updates_server_wait_for_each_refusal(interval, expected):
    responses = []
    for header in ("120", "2", "60"):
        response = Response(status=429, payload={"ret": 1, "msg": "操作频繁"})
        response.headers = {"Retry-After": header}
        responses.append(response)
    responses.append(Response(payload={"ret": 0, "data": {"prize_text": "谢谢参与"}}))
    obj, session = plugin(responses, interval=interval)
    waits = []
    obj._stop_requested.wait = lambda seconds: waits.append(seconds) or False
    assert obj._run()["success"]
    assert waits == [interval, *expected] and len(session.posts) == 4


@pytest.mark.parametrize("header", ["301", "9" * 1000, "Thu, 03 Dec 2026 08:06:00 GMT"])
def test_paid_excessive_retry_after_is_capped_and_round_continues(header):
    """超长 Retry-After 只封顶等待，不结束本轮；补试成功照常计入。"""
    refusal = Response(status=429, payload={"ret": 1, "msg": "操作频繁"})
    refusal.headers = {"Retry-After": header}
    obj, session = plugin(
        [refusal, Response(payload={"ret": 0, "data": {"prize_text": "谢谢参与"}})]
    )
    waits = []
    obj._stop_requested.wait = lambda seconds: waits.append(seconds) or False
    now = module.datetime(2026, 12, 3, 8, tzinfo=module.UTC)
    with patch.object(module, "datetime", wraps=module.datetime) as clock:
        clock.now.return_value = now
        result = obj._run()
    assert result["success"] and result["count"] == 1
    assert all(seconds <= obj.REFUSAL_MAX_DELAY for seconds in waits)
    assert len(session.posts) == 2 and obj.get_data("pending") is None


@pytest.mark.parametrize("action", ["stop", "reload", "stop_service"])
def test_stop_or_reload_interrupts_retry_after_wait_without_resubmission(action):
    refusal = Response(status=429, payload={"ret": 1, "msg": "操作频繁"})
    refusal.headers = {"Retry-After": "120"}
    obj, session = plugin([refusal])

    def wait(seconds):
        if seconds == 120:
            if action == "stop":
                obj._stop_run()
            elif action == "reload":
                obj.init_plugin({"cookie": "test=value"})
            else:
                assert obj.stop_service() is False
        return obj._stop_requested.is_set()

    obj._stop_requested.wait = wait
    result = obj._run()
    assert not result["success"] and result["count"] == 0
    assert len(session.posts) == 1 and obj.get_data("pending") is None


@pytest.mark.parametrize("header", ["120", "999999"])
def test_retry_after_never_makes_unknown_paid_response_retryable(header):
    response = Response(status=429, payload=ValueError("unknown response"))
    response.headers = {"Retry-After": header}
    limit = module.BaoziLottery.UNKNOWN_RESULT_MAX_STREAK
    obj, session = plugin([response] * limit)
    assert not obj._run()["success"]
    # Retry-After 不会让未知响应变得可安全重试，但也不会单笔停机。
    assert len(session.posts) == limit
    assert obj.get_data("pending") is None
    assert len(obj.get_data("unknown_history")) == limit


@pytest.mark.parametrize("notify", [True, False])
def test_scheduled_grand_prize_stop_is_success_but_partial_failure_is_not(notify):
    from app.scheduler.execution import SchedulerExecutionOwner

    prize = Response(payload={"ret": 0, "data": {"prize_text": "限量纪念勋章"}})
    obj, session = plugin([prize], count=2, grand_stop=True, notify=notify)
    result = obj._run_scheduled()
    assert result == (True, "命中大奖，已按设置停止")
    assert SchedulerExecutionOwner._get_result_error(result) is None
    assert len(session.posts) == 1 and obj.get_data("statistics")["total"]["count"] == 1
    obj, session = plugin(
        [
            prize,
            Response(payload=ValueError("unknown response")),
            Response(payload={"ret": 0, "data": {"prize_text": "谢谢参与"}}),
        ],
        count=2,
        grand_stop=False,
        notify=notify,
    )
    result = obj._run_scheduled()
    # 未知结果归档后继续，本轮照常完成并报告成功。
    assert result[0] is True
    assert SchedulerExecutionOwner._get_result_error(result) is None
    assert len(session.posts) == 3
    assert obj.get_data("statistics")["total"]["count"] == 2
    assert obj.get_data("pending") is None
    assert obj.get_data("unknown_history")


def test_import_restores_host_modules():
    from app.sdk.logging import logger as host_logger

    assert hasattr(sys.modules["app"], "__path__")
    assert host_logger is not module.logger
    assert module._PluginBase is Base


@pytest.mark.parametrize("stage", ["pending", "retry_read"])
@pytest.mark.parametrize("action", ["stop", "reload", "stop_service"])
def test_stop_or_reload_at_submission_boundary_prevents_paid_request(stage, action):
    refusal = Response(payload={"ret": 1, "msg": "重复"})
    success = Response(payload={"ret": 0, "data": {"prize_text": "谢谢参与"}})
    obj, session = plugin(
        [refusal, success] if stage == "retry_read" else [success],
        count=1,
        mode="single",
    )
    controls = []

    def control():
        if action == "stop":
            controls.append(obj._stop_run())
        elif action == "reload":
            obj.init_plugin(
                {"cookie": "test=value", "reserve": 2200, "count": 1, "mode": "single"}
            )
            controls.append(obj._reserve)
        else:
            obj.stop_service()
            controls.append(True)

    original_write = obj._write
    reads = 0

    def write(key, value):
        original_write(key, value)
        if stage == "pending" and key == "pending" and value is not None:
            control()

    def read_page(_):
        nonlocal reads
        reads += 1
        if stage == "retry_read" and reads == 4:
            control()
        return 100, 2200.0

    obj._write = write
    obj._read_page = read_page
    result = obj._run()
    assert controls and not result["success"] and result["count"] == 0
    assert len(session.posts) == (1 if stage == "retry_read" else 0)
    assert obj.get_data("pending") is None and not obj.get_data("history")


@pytest.mark.parametrize("action", ["stop", "reload", "stop_service"])
def test_control_waits_for_inflight_paid_submission(action):
    success = Response(payload={"ret": 0, "data": {"prize_text": "谢谢参与"}})
    obj, session = plugin([success])
    entered = threading.Event()
    release = threading.Event()
    requested = threading.Event()
    finished = threading.Event()
    original_post = session.post
    generation = obj._run_generation

    def post(*args, **kwargs):
        entered.set()
        if not release.wait(5):
            raise RuntimeError("test submission was not released")
        return original_post(*args, **kwargs)

    def control():
        requested.set()
        try:
            if action == "stop":
                obj._stop_run()
            elif action == "reload":
                obj.init_plugin({"cookie": "test=value", "reserve": 2200})
            else:
                obj.stop_service()
        finally:
            finished.set()

    session.post = post
    obj._lock.acquire()
    with ThreadPoolExecutor(max_workers=2) as pool:
        submitter = pool.submit(
            obj._paid_with_refusal_retry, session, False, 100, 2200.0, 0, generation
        )
        controller = None
        try:
            assert entered.wait(5)
            controller = pool.submit(control)
            assert requested.wait(5)
            assert not finished.wait(0.05)
        finally:
            release.set()
            try:
                submitter.result(timeout=5)
                if controller is not None:
                    controller.result(timeout=5)
            finally:
                obj._lock.release()
    assert len(session.posts) == 1
    assert finished.is_set() and obj._stop_requested.is_set()
    result, _ = obj._paid_with_refusal_retry(session, False, 100, 2200.0, 0, generation)
    assert result[0] is None and len(session.posts) == 1


def test_scheduled_result_matches_host_contract_and_keeps_api_dictionary():
    from app.scheduler.execution import SchedulerExecutionOwner

    obj, session = plugin(
        [Response(payload={"ret": 1, "msg": "魔力不足"})], enabled=True
    )
    service = obj.get_service()[0]
    result = service["func"]()
    assert result == (False, "魔力不足")
    assert SchedulerExecutionOwner._get_result_error(result) == "魔力不足"
    assert len(session.posts) == 1
    success = Response(payload={"ret": 0, "data": {"prize_text": "谢谢参与"}})
    obj, _ = plugin([success], enabled=True)
    result = obj.get_service()[0]["func"]()
    assert result == (True, "已完成")
    assert SchedulerExecutionOwner._get_result_error(result) is None
    obj, _ = plugin([success])
    assert obj.get_api()[0]["endpoint"]() == {
        "success": True,
        "message": "已完成",
        "count": 1,
    }


def test_history_save_failure_keeps_confirmed_cost_and_prizes():
    obj, session = plugin(
        [Response(payload={"ret": 0, "data": {"prize_text": "魔力 5"}})],
        count=2,
        mode="single",
        clean_mail=True,
    )
    original_write = obj._write

    def fail_history(key, value):
        if key == "history":
            raise RuntimeError("storage unavailable")
        original_write(key, value)

    obj._write = fail_history
    with patch.object(obj, "_clean_messages") as clean:
        result = obj._run()
    assert not result["success"] and result["count"] == 1
    assert "站点已确认" in result["message"] and "保存失败" in result["message"]
    assert len(session.posts) == 1 and obj.get_data("pending")
    assert not obj.get_data("history")
    clean.assert_called_once_with(session)
    assert "消耗：100 魔力" in obj.messages[-1]["text"]
    assert "盈亏：-95 魔力" in obj.messages[-1]["text"]
    assert "魔力 5 ×1" in obj.messages[-1]["text"]


@pytest.mark.parametrize(
    "system, custom, expected",
    [
        (False, "", {}),
        (
            False,
            "http://custom.invalid",
            {"http": "http://custom.invalid", "https": "http://custom.invalid"},
        ),
        (True, "", {"http": "http://proxy.invalid", "https": "http://proxy.invalid"}),
    ],
)
def test_session_disables_environment_proxy_and_preserves_selected_proxy(
    system, custom, expected
):
    calls = []

    class FakeCurl:
        @staticmethod
        def Session(**kwargs):
            calls.append(kwargs)
            return types.SimpleNamespace(headers={}, proxies={})

    obj = module.BaoziLottery()
    obj.init_plugin(
        {"cookie": "test=value", "use_system_proxy": system, "proxy": custom}
    )
    with patch.object(module, "curl_requests", FakeCurl):
        session = obj._session()
    assert calls == [{"impersonate": "chrome110", "trust_env": False}]
    assert session.proxies == expected


def _native_mail_page(rows, links=""):
    return (
        links + '<form method="post" action="messages.php">'
        '<input type="hidden" name="action" value="moveordel">'
        '<input type="hidden" name="box" value="1"><table>'
        + "".join(
            f'<tr><td><input name="messages[]" value="{mid}" type="checkbox"></td>'
            f'<td><a href="messages.php?action=viewmessage&id={mid}">{subject}</a></td></tr>'
            for mid, subject in rows
        )
        + '</table><button name="delete" value="删除">删除</button></form>'
    )


def test_mail_cleanup_exact_subject_and_verification():
    page = _native_mail_page

    inbox = page(
        [
            ("17", "幸运大转盘 中奖通知"),
            ("18", "幸运大转盘 系统通知"),
            ("19", "其他邮件"),
            ("20", "幸运大转盘 中奖通知（测试）"),
        ]
    )
    assert module.lottery_mail_ids(inbox) == ["17"]
    assert module.lottery_mail_ids(
        '<tr><input name="messages[]" value="17">'
        '<a href="viewmessage">幸运大转盘 中奖通知</a></tr>'
    ) == ["17"]
    assert (
        module.lottery_mail_ids(
            '<tr><input name="messages[]" value="17">'
            '<input name="messages[]" value="18">'
            '<a href="viewmessage">幸运大转盘 中奖通知</a></tr>'
        )
        == []
    )
    assert (
        module.lottery_mail_ids(
            '<tr><input name="messages[]" value="17">'
            '<a href="viewmessage">幸运大转盘 中奖通知</a>'
            '<a href="viewmessage">其它</a></tr>'
        )
        == []
    )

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
    session = MailSession(
        [
            inbox,
            page([("18", "幸运大转盘 系统通知")]),
            page([("18", "幸运大转盘 系统通知")]),
        ]
    )
    assert obj._clean_messages(session) == 1
    assert parse_qs(session.posts[0][1]["data"]) == {
        "action": ["moveordel"],
        "messages[]": ["17"],
        "delete": ["删除"],
        "box": ["1"],
    }
    assert len(session.posts) == 1
    empty = MailSession([page([("17", "幸运大转盘 中奖通知")]), page([]), page([])])
    assert obj._clean_messages(empty) == 1
    assert len(empty.posts) == 1
    for pages, status in [([inbox, inbox], 500), (["<html>login</html>"], 200)]:
        attempt = MailSession(pages, status)
        try:
            obj._clean_messages(attempt)
        except RuntimeError:
            pass
        else:
            assert False, "mail cleanup must fail closed"
        assert len(attempt.posts) == (0 if status == 200 and pages[0] != inbox else 1)


@pytest.mark.parametrize("ids", [["17"], ["17", "21"]])
def test_mail_cleanup_encodes_ids_as_repeated_form_fields(ids):
    from curl_cffi import CurlOpt
    from curl_cffi.requests.utils import set_curl_options

    inbox = _native_mail_page([(mid, module.MAIL_SUBJECT) for mid in ids])
    empty = _native_mail_page([])
    obj, _ = plugin([])
    session = types.SimpleNamespace(post=MagicMock(return_value=Response(status=302)))
    url = obj.BASE + "/messages.php?action=viewmailbox&box=1&page=0"
    with patch.object(
        obj, "_mail_page", side_effect=[(url, inbox), (url, empty), (url, empty)]
    ):
        assert obj._clean_messages(session) == len(ids)

    session.post.assert_called_once()
    args, kwargs = session.post.call_args
    assert args == (obj.BASE + "/messages.php",)
    assert kwargs["allow_redirects"] is False
    assert kwargs["headers"]["Referer"] == url
    curl = MagicMock()
    set_curl_options(
        curl,
        "POST",
        args[0],
        data=kwargs["data"],
        params_list=[None, None],
        headers_list=[None, None],
        cookies_list=[None, None],
        proxies_list=[None, None],
        verify_list=[True, None],
    )
    bodies = [
        args[1]
        for args, _ in curl.setopt.call_args_list
        if args[0] == CurlOpt.POSTFIELDS
    ]
    assert len(bodies) == 1
    assert parse_qs(bodies[0].decode()) == {
        "action": ["moveordel"],
        "messages[]": ids,
        "delete": ["删除"],
        "box": ["1"],
    }


@pytest.mark.parametrize("container", ["div", "li", "tr"])
def test_mail_ids_match_checkbox_and_message_link_without_table_rows(container):
    html = "".join(
        f'<{container}><input value="{mid}" name="messages[]" type="checkbox">'
        f'<a href="messages.php?action=viewmessage&amp;id={mid}"><span>{subject}</span></a></{container}>'
        for mid, subject in [
            ("17", module.MAIL_SUBJECT),
            ("18", "其他邮件"),
            ("19", module.MAIL_SUBJECT + "（测试）"),
        ]
    )
    assert module.lottery_mail_ids(html) == ["17"]
    assert (
        module.lottery_mail_ids(
            f'<{container}><input name="messages[]" value="17">'
            f'<a href="messages.php?action=viewmessage&amp;id=18">幸运大转盘 中奖通知</a></{container}>'
        )
        == []
    )


def _mailbox_session(rows, page_size=2):
    class MailSession:
        def __init__(self):
            self.rows = list(rows)
            self.gets = []
            self.posts = []

        def get(self, url, **kwargs):
            query = parse_qs(urlsplit(url).query)
            assert query["action"] == ["viewmailbox"] and query["box"] == ["1"]
            page = int(query["page"][0])
            self.gets.append(page)
            links = "".join(
                f'<a href="messages.php?action=viewmailbox&amp;box=1&amp;page={number}">{number + 1}</a>'
                for number in range((len(self.rows) + page_size - 1) // page_size)
            )
            return Response(
                text=_native_mail_page(
                    self.rows[page * page_size : (page + 1) * page_size], links
                )
            )

        def post(self, url, **kwargs):
            assert url.endswith("/messages.php") and kwargs["allow_redirects"] is False
            data = parse_qs(kwargs["data"])
            ids = data["messages[]"]
            assert data["action"] == ["moveordel"] and data["delete"] == ["删除"]
            assert data["box"] == ["1"]
            assert ids and all(
                subject == module.MAIL_SUBJECT
                for mid, subject in self.rows
                if mid in ids
            )
            self.posts.append(ids)
            self.rows = [(mid, subject) for mid, subject in self.rows if mid not in ids]
            return Response(status=302)

    return MailSession()


def _mail_form_page(
    rows, token="token-1", *, name="messages[]", action="messages.php", native=True
):
    controls = "".join(
        f'<div><input type="checkbox" name="{name}" value="{mid}">'
        f'<a href="messages.php?action=viewmessage&amp;id={mid}">{subject}</a></div>'
        for mid, subject in rows
    )
    operation = "moveordel" if native else "manage"
    return (
        f'<form method="post" action="{action}">'
        f'<input type="hidden" name="action" value="{operation}">'
        f'<input type="hidden" name="csrf" value="{token}">'
        '<input type="hidden" name="scope[]" value="one">'
        '<input type="hidden" name="scope[]" value="two">'
        '<input type="hidden" name="box" value="1">'
        f'{controls}<button name="operate" value="remove"><span>删除</span></button></form>'
    )


def _scripted_mail_session(pages, replies):
    return types.SimpleNamespace(
        get=MagicMock(side_effect=[Response(text=html) for html in pages]),
        post=MagicMock(side_effect=replies),
    )


def test_mail_form_fallback_only_submits_remaining_ids_and_refreshes_hidden_fields(
    caplog,
):
    obj, _ = plugin([])
    rows = [
        ("17", module.MAIL_SUBJECT),
        ("18", module.MAIL_SUBJECT),
        ("19", "其他邮件"),
    ]
    inbox = _mail_form_page(rows)
    partial = _mail_form_page(rows[1:], token="token-2")
    after = _mail_form_page(rows[2:], token="token-3")
    session = _scripted_mail_session(
        [inbox, partial, after, after], [Response(), Response(status=302)]
    )
    with caplog.at_level(logging.INFO):
        assert obj._clean_messages(session) == 2
    assert session.post.call_count == 2
    native, fallback = session.post.call_args_list
    assert parse_qs(native.kwargs["data"])["messages[]"] == ["17", "18"]
    assert parse_qs(fallback.kwargs["data"]) == {
        "action": ["moveordel"],
        "csrf": ["token-2"],
        "scope[]": ["one", "two"],
        "box": ["1"],
        "messages[]": ["18"],
        "operate": ["remove"],
    }
    assert "按真实表单重试" in caplog.text
    assert all(
        call.kwargs["allow_redirects"] is False for call in session.post.call_args_list
    )


def test_mail_first_submission_preserves_real_form_hidden_fields():
    obj, _ = plugin([])
    inbox = _mail_form_page([("17", module.MAIL_SUBJECT)])
    after = _mail_form_page([])
    session = _scripted_mail_session([inbox, after, after], [Response(status=302)])
    assert obj._clean_messages(session) == 1
    session.post.assert_called_once()
    assert parse_qs(session.post.call_args.kwargs["data"]) == {
        "action": ["moveordel"],
        "csrf": ["token-1"],
        "scope[]": ["one", "two"],
        "box": ["1"],
        "messages[]": ["17"],
        "operate": ["remove"],
    }


@pytest.mark.parametrize("name", ["messages[]", "msg[]", "message_ids[]"])
def test_form_layout_fallback_uses_real_message_field_without_native_submission(name):
    obj, _ = plugin([])
    inbox = _mail_form_page(
        [("17", module.MAIL_SUBJECT), ("18", "其他邮件")], name=name, native=False
    )
    after = _mail_form_page([("18", "其他邮件")], name=name, native=False)
    session = _scripted_mail_session([inbox, after, after], [Response(status=303)])
    assert obj._clean_messages(session) == 1
    session.post.assert_called_once()
    data = parse_qs(session.post.call_args.kwargs["data"])
    assert data[name] == ["17"] and data["operate"] == ["remove"]
    assert "delete" not in data


@pytest.mark.parametrize(
    "outcome", [TimeoutError("response lost"), Response(status=500)]
)
@pytest.mark.parametrize("removed", [True, False])
def test_unknown_mail_submission_verifies_but_never_retries_remaining_ids(
    outcome, removed
):
    obj, _ = plugin([])
    inbox = _mail_form_page([("17", module.MAIL_SUBJECT)])
    after = _mail_form_page([]) if removed else inbox
    session = _scripted_mail_session([inbox, after, after], [outcome])
    if removed:
        assert obj._clean_messages(session) == 1
    else:
        with pytest.raises(RuntimeError, match="结果未知"):
            obj._clean_messages(session)
    session.post.assert_called_once()


@pytest.mark.parametrize("outcome", [Response(status=403), Response(status=429)])
def test_mail_auth_or_rate_rejection_never_runs_fallback(outcome):
    obj, _ = plugin([])
    session = _scripted_mail_session(
        [_mail_form_page([("17", module.MAIL_SUBJECT)])], [outcome]
    )
    with pytest.raises(RuntimeError, match="拒绝"):
        obj._clean_messages(session)
    session.post.assert_called_once()
    session.get.assert_called_once()


@pytest.mark.parametrize(
    "after",
    [
        "<html>login</html>",
        "<html>temporary error</html>",
        "<html><!--moveordel--></html>",
        '<form action="moveordel"></form>',
    ],
)
def test_mail_unrecognized_verification_page_is_not_success_or_fallback(after):
    obj, _ = plugin([])
    session = _scripted_mail_session(
        [_mail_form_page([("17", module.MAIL_SUBJECT)]), after], [Response()]
    )
    with pytest.raises(RuntimeError, match="结果未知"):
        obj._clean_messages(session)
    session.post.assert_called_once()


def test_mail_subject_change_is_not_mistaken_for_deleted_message():
    obj, _ = plugin([])
    session = _scripted_mail_session(
        [
            _mail_form_page([("17", module.MAIL_SUBJECT)]),
            _mail_form_page([("17", "其他邮件")]),
        ],
        [Response()],
    )
    with pytest.raises(RuntimeError, match="无法唯一"):
        obj._clean_messages(session)
    session.post.assert_called_once()


@pytest.mark.parametrize(
    "change", ["foreign", "sent", "duplicate", "get", "disabled", "override"]
)
def test_unsafe_or_ambiguous_mail_form_is_never_submitted(change):
    obj, _ = plugin([])
    inbox = _mail_form_page([("17", module.MAIL_SUBJECT)])
    if change == "foreign":
        inbox = inbox.replace(
            'action="messages.php"', 'action="https://other.invalid/messages.php"'
        )
    elif change == "sent":
        inbox = inbox.replace('name="box" value="1"', 'name="box" value="2"')
    elif change == "duplicate":
        inbox += inbox
    elif change == "get":
        inbox = inbox.replace('method="post"', 'method="get"')
    elif change == "disabled":
        inbox = inbox.replace("<button name=", "<button disabled name=")
    else:
        inbox = inbox.replace("<button name=", '<button formaction="other.php" name=')
    session = _scripted_mail_session([inbox, inbox], [Response()])
    with pytest.raises(RuntimeError, match="无法唯一"):
        obj._clean_messages(session)
    session.post.assert_not_called()


def test_form_fallback_reduces_batch_only_after_verified_no_change():
    obj, _ = plugin([])
    rows = [(str(mid), module.MAIL_SUBJECT) for mid in range(1, 7)] + [
        ("7", "其他邮件")
    ]
    posts = []
    reads = []

    def get(url, **kwargs):
        reads.append(url)
        return Response(text=_mail_form_page(rows, token=f"token-{len(reads)}"))

    def post(url, **kwargs):
        data = parse_qs(kwargs["data"])
        ids = data["messages[]"]
        posts.append(data)
        if data.get("operate") == ["remove"]:
            assert data["csrf"] == [f"token-{len(reads)}"]
            if len(ids) <= 5:
                rows[:] = [(mid, subject) for mid, subject in rows if mid not in ids]
        return Response()

    session = types.SimpleNamespace(get=get, post=post)
    assert obj._clean_messages(session) == 6
    assert rows == [("7", "其他邮件")]
    assert [len(data["messages[]"]) for data in posts] == [6, 6, 6, 5, 1]


def test_mail_cleanup_scans_all_pages_and_rechecks_shifted_rows():
    other = [(str(mid), "其他邮件") for mid in range(1, 6)]
    wins = [(str(mid), module.MAIL_SUBJECT) for mid in range(6, 15)]
    rows = other[:3] + wins[:3] + other[3:] + wins[3:]
    obj, _ = plugin([])
    session = _mailbox_session(rows)
    assert obj._clean_messages(session) == len(wins)
    assert session.rows == other
    assert {mid for batch in session.posts for mid in batch} == {mid for mid, _ in wins}
    assert len(session.gets) < 100


def test_mail_cleanup_does_not_stop_after_twenty_batches():
    rows = [(str(mid), module.MAIL_SUBJECT) for mid in range(1, 24)]
    obj, _ = plugin([])
    session = _mailbox_session(rows, page_size=1)
    assert obj._clean_messages(session) == len(rows)
    assert not session.rows and len(session.posts) == len(rows)


def test_mail_cleanup_does_not_follow_sent_box_or_foreign_page_links():
    obj, _ = plugin([])
    html = (
        _native_mail_page([])
        + '<a href="messages.php?action=viewmailbox&amp;box=1&amp;page=0">当前页</a>'
        '<a href="messages.php?action=viewmailbox&amp;box=2&amp;page=1">发件箱</a>'
        '<a href="other.php?action=viewmailbox&amp;box=1&amp;page=2">其他页面</a>'
        '<a href="https://other.invalid/messages.php?action=viewmailbox&amp;box=1&amp;page=3">其他站点</a>'
        '<a href="messages.php?action=viewmailbox&amp;box=1&amp;page=-1">无效页码</a>'
    )
    session = types.SimpleNamespace(
        get=MagicMock(return_value=Response(text=html)), post=MagicMock()
    )
    assert obj._clean_messages(session) == 0
    session.get.assert_called_once()
    session.post.assert_not_called()


def test_mail_cleanup_never_resubmits_a_deleted_id_that_reappears_on_another_page():
    obj, _ = plugin([])
    inbox = _native_mail_page([("17", module.MAIL_SUBJECT)])
    empty = (
        _native_mail_page([])
        + '<a href="messages.php?action=viewmailbox&amp;box=1&amp;page=1">下一页</a>'
    )
    session = types.SimpleNamespace(
        get=MagicMock(
            side_effect=[Response(text=page) for page in [inbox, empty, inbox]]
        ),
        post=MagicMock(return_value=Response(status=302)),
    )
    with pytest.raises(RuntimeError, match="再次出现"):
        obj._clean_messages(session)
    session.post.assert_called_once()
    # 删除核验页复用后少一次首页 GET：启动、核验、第 1 页共 3 次。
    assert session.get.call_count == 3


@pytest.mark.parametrize("clean_mail", [True, False])
@pytest.mark.parametrize(
    "ending",
    ["complete", "stop", "reload", "stop_service", "prize", "refusal", "unknown"],
)
def test_run_cleans_confirmed_mail_after_stopping(ending, clean_mail):
    success = Response(payload={"ret": 0, "data": {"prize_text": "魔力 5"}})
    responses = [success]
    if ending == "refusal":
        responses.append(Response(payload={"ret": 1, "msg": "魔力不足"}))
    elif ending == "unknown":
        responses.extend(
            [Response(payload=ValueError("unknown result"))]
            * module.BaoziLottery.UNKNOWN_RESULT_MAX_STREAK
        )
    config = {
        "cookie": "test=value",
        "count": 1 if ending == "complete" else 2,
        "mode": "single",
        "clean_mail": clean_mail,
        "grand_stop": ending == "prize",
        "big_prize_keywords": "魔力",
    }
    obj, session = plugin(responses, **config)
    original_get, original_post = session.get, session.post
    inbox = _native_mail_page([("17", module.MAIL_SUBJECT), ("18", "其他邮件")])
    after = _native_mail_page([("18", "其他邮件")])
    pages = iter([inbox, after, after])
    mail_posts, mail_gets = [], []

    def get(url, **kwargs):
        if "/messages.php" in url:
            mail_gets.append(url)
            assert not any(
                message["title"].endswith("本轮结束") for message in obj.messages
            )
            return Response(text=next(pages))
        return original_get(url, **kwargs)

    def post(url, **kwargs):
        if url.endswith("/messages.php"):
            assert obj._lock.locked()
            assert obj.get_data("pending") is None
            assert obj.get_data("history")[0]["count"] == 1
            mail_posts.append((url, kwargs))
            return Response(status=302)
        return original_post(url, **kwargs)

    def wait(seconds):
        if session.posts:
            if ending == "stop":
                assert obj._stop_run()["success"]
            elif ending == "reload":
                obj.init_plugin({**config, "stop_current": True})
            elif ending == "stop_service":
                obj.stop_service()
        return obj._stop_requested.is_set()

    session.get, session.post = get, post
    obj._stop_requested.wait = wait
    result = obj._run()
    assert result["count"] == 1
    assert result["success"] is (ending in ("complete", "prize"))
    expected_posts = 1
    if ending == "refusal":
        expected_posts = 2
    elif ending == "unknown":
        expected_posts = 1 + module.BaoziLottery.UNKNOWN_RESULT_MAX_STREAK
    assert len(session.posts) == expected_posts
    should_clean = clean_mail and ending != "stop_service"
    assert len(mail_posts) == int(should_clean)
    assert bool(mail_gets) is should_clean
    if ending == "stop_service":
        # 服务停止/重载只保证写账收敛，跳过清信与结算通知。
        assert not any(
            message["title"].endswith("本轮结束") for message in obj.messages
        )
        assert "服务停止" in result["message"]
        assert not obj._lock.locked() and obj._run_finished.is_set()
        return
    if should_clean:
        settlement = next(
            message["text"]
            for message in obj.messages
            if message["title"].endswith("本轮结束")
        )
        assert "完成：1 次" in settlement and "消耗：100 魔力" in settlement
        assert "盈亏：-95 魔力" in settlement and "魔力 5 ×1" in settlement
        assert f"⏹️ {module._notice_reason(result['message'])}" in settlement
        assert "回收：未启用" in settlement
        assert "清信：已清理 1 封" in settlement
        assert parse_qs(mail_posts[0][1]["data"]) == {
            "action": ["moveordel"],
            "messages[]": ["17"],
            "delete": ["删除"],
            "box": ["1"],
        }
    else:
        settlement = next(
            message["text"]
            for message in obj.messages
            if message["title"].endswith("本轮结束")
        )
        expected_mail = "未启用"
        assert f"清信：{expected_mail}" in settlement
    assert obj.get_data("pending") is None
    assert obj.messages[-1]["title"].endswith("本轮结束")
    assert not obj._lock.locked() and not obj._stop_requested.is_set()


@pytest.mark.parametrize("control", ["stop", "form", "stop_service"])
def test_stop_before_first_draw_still_cleans_old_wins_and_sends_settlement(control):
    config = {"cookie": "test=value", "count": 2, "mode": "single", "clean_mail": True}
    obj, session = plugin([], **config)
    clean = MagicMock(return_value=3)
    waits = []

    def wait(seconds):
        waits.append(seconds)
        if control == "stop":
            assert obj._stop_run()["success"]
        elif control == "form":
            obj.init_plugin({**config, "stop_current": True})
        else:
            obj.stop_service()
        return True

    obj._stop_requested.wait = wait
    with patch.object(obj, "_clean_messages", clean):
        result = obj._run()
    assert waits and result["count"] == 0 and not session.posts
    assert "停止" in result["message"] and obj.get_data("pending") is None
    if control == "stop_service":
        # 服务停止优先收敛：不启动清信，也不发送结算通知。
        clean.assert_not_called()
        assert not [
            message
            for message in obj.messages
            if message["title"].endswith("本轮结束")
        ]
        assert not obj._lock.locked() and not obj._stop_requested.is_set()
        return
    clean.assert_called_once_with(session)
    settlements = [
        message for message in obj.messages if message["title"].endswith("本轮结束")
    ]
    assert len(settlements) == 1
    assert (
        "完成：0 次" in settlements[0]["text"]
        and "消耗：0 魔力" in settlements[0]["text"]
    )
    assert "回收：未启用" in settlements[0]["text"]
    assert "清信：已清理 3 封" in settlements[0]["text"]
    assert not obj._lock.locked() and not obj._stop_requested.is_set()


@pytest.mark.parametrize("notify", [True, False])
@pytest.mark.parametrize("clean_mail", [True, False])
def test_stop_config_reload_keeps_current_round_notification_and_cleanup_options(
    notify, clean_mail
):
    config = {
        "cookie": "test=value",
        "count": 2,
        "mode": "single",
        "clean_mail": clean_mail,
        "notify": notify,
    }
    obj, session = plugin(
        [Response(payload={"ret": 0, "data": {"prize_text": "魔力 5"}})], **config
    )

    def wait(seconds):
        if session.posts:
            obj.init_plugin(
                {
                    **config,
                    "stop_current": True,
                    "clean_mail": not clean_mail,
                    "notify": not notify,
                }
            )
        return obj._stop_requested.is_set()

    obj._stop_requested.wait = wait
    with patch.object(obj, "_clean_messages", return_value=2) as clean:
        result = obj._run()
    assert result["count"] == 1 and len(session.posts) == 1
    assert clean.call_count == int(clean_mail)
    assert len(obj.messages) == int(notify)
    if notify:
        assert obj.messages[0]["title"].endswith("本轮结束")
        assert "消耗：100 魔力" in obj.messages[0]["text"]
        expected_mail = "已清理 2 封" if clean_mail else "未启用"
        assert f"清信：{expected_mail}" in obj.messages[0]["text"]
    assert obj._clean_mail is not clean_mail and obj._notify is not notify


@pytest.mark.parametrize("notify", [True, False])
def test_cleanup_failure_keeps_settlement_and_releases_run_lock(notify, caplog):
    obj, session = plugin(
        [Response(payload={"ret": 0, "data": {"prize_text": "魔力 5"}})],
        clean_mail=True,
        notify=notify,
    )
    with patch.object(
        obj, "_clean_messages", side_effect=RuntimeError("delete unconfirmed")
    ) as clean:
        result = obj._run()
    assert result == {"success": True, "message": "已完成", "count": 1}
    clean.assert_called_once_with(session)
    assert "清理未完成" in caplog.text
    assert len(obj.messages) == (1 if notify else 0)
    if notify:
        assert obj.messages[0]["title"].endswith("本轮结束")
        assert "消耗：100 魔力" in obj.messages[0]["text"]
        assert (
            "清信：异常"
            in obj.messages[0]["text"]
        )
    assert not obj._lock.locked() and not obj._stop_requested.is_set()


def test_dependency_manifest_declares_curl_cffi():
    import tomllib

    manifest = Path(module.__file__).with_name("pyproject.toml")
    project = tomllib.loads(manifest.read_text(encoding="utf-8"))["project"]
    assert project["name"] == "moviepilot-plugin-baozilottery"
    assert project["requires-python"] == ">=3.14"
    assert "curl_cffi>=0.7.0" in project["dependencies"]


def test_plugin_name_and_default_switches():
    obj = module.BaoziLottery()
    assert obj.plugin_name == "包子幸运大转盘·焕新版"
    assert obj._use_system_proxy is False and obj._auto_reclaim is False
    obj.init_plugin({"cookie": "test=value"})
    assert obj._use_system_proxy is False and obj._auto_reclaim is False
    form, defaults = obj.get_form()
    assert defaults["use_system_proxy"] is False and defaults["auto_reclaim"] is False
    assert form and obj._proxy_value() == ""


@pytest.mark.parametrize("system", [True, False])
@pytest.mark.parametrize("reclaim", [True, False])
def test_explicit_proxy_and_reclaim_settings_survive_reload(system, reclaim):
    obj = module.BaoziLottery()
    obj.init_plugin(
        {
            "cookie": "test=value",
            "use_system_proxy": system,
            "auto_reclaim": reclaim,
            "stop_current": True,
        }
    )
    restored = module.BaoziLottery()
    restored.init_plugin(obj.config)
    assert restored._use_system_proxy is system
    assert restored._auto_reclaim is reclaim
    assert restored._proxy_value() == ("http://proxy.invalid" if system else "")


@pytest.mark.parametrize(
    "name,days",
    [
        ("彩虹 ID 7天", 7),
        ("彩虹ID 3日", 3),
        ("彩虹ID&nbsp;7&nbsp;天", 7),
        ("彩虹ID&#32;7&#22825;", 7),
        ("彩虹ID <b>3</b> 天", 3),
        ("彩虹 ID 48 小时", 2),
        ("彩虹ID 48小時", 2),
        ("彩虹ID 1.5days", 1.5),
        ("彩虹ID 2W", 14),
        ("彩虹ID 1周", 7),
        ("彩虹ID 1天12小时", 1.5),
        ("彩虹ID", None),
        ("彩虹ID 0天", None),
        ("彩虹ID -7天", None),
    ],
)
def test_rainbow_duration_formats_preserve_hit_counts(name, days):
    stats = module.prize_stats([(name, 2)])
    assert stats["彩虹ID中奖次数"] == 2
    assert stats["彩虹ID天数"] == (days * 2 if days is not None else 0)
    assert stats["彩虹ID未识别时长次数"] == (2 if days is None else 0)


def test_prize_response_decodes_html_entities_without_losing_duration():
    prizes, magic = module.parse_prizes("彩虹ID&nbsp;<b>7</b>&nbsp;天")
    assert prizes == [("彩虹ID\u00a07\u00a0天", 1)] and magic == 0
    assert module.prize_stats(prizes)["彩虹ID天数"] == 7


@pytest.mark.parametrize(
    "prizes,value,note",
    [
        ({"彩虹ID&nbsp;48&nbsp;小时": 2}, "4 天", "2 次中奖"),
        ({"彩虹ID": 3}, "天数未知", "3 次天数未知"),
        ({"彩虹ID 2日": 2, "彩虹ID": 3}, "4 天", "3 次天数未知"),
    ],
)
def test_rainbow_overview_recalculates_saved_totals_without_rewriting_history(
    prizes, value, note
):
    obj, _ = plugin([], cookie="")
    obj.save_data(
        "statistics", {"total": {"prizes": prizes}, "days": {}, "last_sequence": 500}
    )
    before = dict(obj.data)
    overview = _page_section(obj.get_page(), "🏆 奖品总览")
    card = next(
        node
        for node in _invite_nodes(overview)
        if node.get("component") == "VCardText"
        and any(child.get("text") == "彩虹 ID" for child in node.get("content", []))
    )
    assert card["content"][1]["text"] == value
    assert note in str(card) and obj.data == before


@pytest.mark.parametrize("status", [408, 429, 500, 502, 503, 504])
def test_balance_read_recovers_from_transient_http_without_paid_requests(status):
    obj, _ = plugin([])
    session = MagicMock()
    session.get.side_effect = [Response(status=status), Response(text=PAGE)]
    obj._stop_requested.wait = MagicMock(return_value=False)
    assert obj._read_page(session) == (100, 2200)
    assert session.get.call_count == 2
    session.post.assert_not_called()
    obj._stop_requested.wait.assert_called_once_with(30 if status == 429 else 2)


@pytest.mark.parametrize("error", ["Timeout", "ConnectionError", "SSLError"])
def test_balance_read_recovers_from_curl_errors_and_redacts_details(error, caplog):
    obj, _ = plugin([])
    session = MagicMock()
    session.get.side_effect = [
        getattr(module.curl_requests.exceptions, error)("secret=never-log"),
        Response(text=PAGE),
    ]
    assert obj._read_page(session) == (100, 2200)
    assert session.get.call_count == 2 and "secret=never-log" not in caplog.text
    session.post.assert_not_called()


@pytest.mark.parametrize(
    "status,header,expected",
    [(429, "45", 45), (429, "2", 30), (503, "60", 60), (503, "invalid", 2)],
)
def test_balance_read_observes_retry_after_seconds(status, header, expected):
    obj, _ = plugin([])
    response = Response(status=status)
    response.headers = {"Retry-After": header}
    session = MagicMock()
    session.get.side_effect = [response, Response(text=PAGE)]
    obj._stop_requested.wait = MagicMock(return_value=False)
    assert obj._read_page(session) == (100, 2200)
    obj._stop_requested.wait.assert_called_once_with(expected)
    session.post.assert_not_called()


@pytest.mark.parametrize("header", ["301", "999999999999999999999999"])
def test_balance_read_does_not_retry_earlier_than_excessive_server_cooldown(header):
    obj, _ = plugin([])
    response = Response(status=429)
    response.headers = {"Retry-After": header}
    session = MagicMock()
    session.get.return_value = response
    with pytest.raises(RuntimeError, match="300 秒"):
        obj._read_page(session)
    session.get.assert_called_once()
    session.post.assert_not_called()


@pytest.mark.parametrize(
    "failure", [TimeoutError("secret=never-log"), Response(status=429)]
)
def test_balance_read_retries_are_bounded(failure, caplog):
    obj, _ = plugin([])
    session = MagicMock()
    session.get.side_effect = [failure] * 5
    waits = []
    obj._stop_requested.wait = lambda seconds: waits.append(seconds) or False
    with pytest.raises(RuntimeError, match="连续5次失败"):
        obj._read_page(session)
    assert session.get.call_count == 5
    assert waits == ([30] * 4 if isinstance(failure, Response) else [2, 5, 10, 20])
    assert "secret=never-log" not in caplog.text
    session.post.assert_not_called()


@pytest.mark.parametrize("action", ["stop", "reload"])
def test_balance_read_retry_respects_stop_and_reload(action):
    obj, _ = plugin([])
    session = MagicMock()
    session.get.return_value = Response(status=429)

    def wait(_seconds):
        if action == "stop":
            obj._stop_requested.set()
        else:
            obj.init_plugin({"cookie": "test=value"})
        return False

    obj._stop_requested.wait = wait
    with pytest.raises(RuntimeError, match="取消余额读取重试"):
        obj._read_page(session)
    session.get.assert_called_once()
    session.post.assert_not_called()


@pytest.mark.parametrize(
    "response",
    [Response(status=401), Response(status=403), Response(text="<html>login</html>")],
)
def test_balance_read_does_not_retry_login_or_unparseable_pages(response):
    obj, _ = plugin([])
    session = MagicMock()
    session.get.return_value = response
    with pytest.raises(RuntimeError):
        obj._read_page(session)
    session.get.assert_called_once()
    session.post.assert_not_called()


@pytest.mark.parametrize("failure", [TimeoutError("offline"), Response(status=429)])
def test_run_continues_after_transient_balance_failure_between_confirmed_draws(failure):
    success = Response(payload={"ret": 0, "data": {"prize_text": "谢谢参与"}})
    obj, session = plugin([success, success], count=2, mode="single")
    session.get = MagicMock(
        side_effect=[
            Response(text=PAGE),
            Response(text=PAGE),
            failure,
            Response(text=PAGE),
            Response(text=PAGE),
        ]
    )
    result = obj._run()
    assert result["success"] and result["count"] == 2 and len(session.posts) == 2
    assert session.get.call_count == 5 and obj.get_data("pending") is None
    assert obj.get_data("statistics")["total"]["count"] == 2


@pytest.mark.parametrize(
    "message", ["操作频繁", "太快", "冷却中", "请稍后", "操作重复，请稍后"]
)
@pytest.mark.parametrize("status", [200, 400, 429])
def test_explicit_transient_refusal_retries_only_after_unchanged_balance(
    message, status
):
    refusal = Response(status=status, payload={"ret": 1, "msg": message})
    success = Response(payload={"ret": 0, "data": {"prize_text": "谢谢参与"}})
    obj, session = plugin([refusal, refusal, refusal, success], count=1, mode="single")
    waits = []
    obj._stop_requested.wait = lambda seconds: waits.append(seconds) or False
    result = obj._run()
    assert result["success"] and result["count"] == 1 and len(session.posts) == 4
    assert waits == [obj._interval, 10, 20, 40]
    assert obj.get_data("pending") is None and len(obj.get_data("history")) == 1
    assert obj.get_data("statistics")["total"]["cost"] == 100


@pytest.mark.parametrize(
    "balances",
    [
        [2200, 2200, 2200, 2300, 2300],  # 余额增加：与本笔无关，继续
        [2200, 2200, 2200, 2150, 2150],  # 减少但不足一次消耗：继续
    ],
)
def test_transient_refusal_balance_change_does_not_stop_round(balances):
    """余额变化不中断本轮：继续补试，成功照常计入。"""
    obj, session = plugin(
        [
            Response(payload={"ret": 1, "msg": "太快"}),
            Response(payload={"ret": 0, "data": {"prize_text": "谢谢参与"}}),
        ]
    )
    obj._read_page = MagicMock(side_effect=[(100, value) for value in balances])
    result = obj._run()
    assert result["success"] and result["count"] == 1 and len(session.posts) == 2
    assert obj.get_data("pending") is None


def test_refusal_that_actually_charged_stops_before_duplicate_submission():
    """拒绝后余额恰好少了一次消耗：说明已扣费，必须停手不重复提交。"""
    obj, session = plugin([Response(payload={"ret": 1, "msg": "太快"})])
    obj._read_page = MagicMock(side_effect=[(100, 2200), (100, 2200), (100, 2100)])
    result = obj._run()
    assert not result["success"] and len(session.posts) == 1
    assert "扣除了本次消耗" in result["message"] and obj.get_data("pending") is None


def test_transient_refusal_exhaustion_cools_down_and_continues_round():
    """补试耗尽只冷却，不结束本轮；冷却后再抽成功即完成目标。"""
    refusal = Response(payload={"ret": 1, "msg": "频繁"})
    success = Response(payload={"ret": 0, "data": {"prize_text": "谢谢参与"}})
    obj = module.BaoziLottery()
    attempts = obj.REFUSAL_MAX_ATTEMPTS + 1
    obj, _session = plugin([refusal] * attempts + [success], count=1, mode="single")
    waits = []
    obj._stop_requested.wait = lambda seconds: waits.append(seconds) or False
    result = obj._run()
    assert result["success"] and result["count"] == 1
    assert obj.THROTTLE_COOLDOWN in waits
    assert obj.get_data("pending") is None and len(obj.get_data("history")) == 1


@pytest.mark.parametrize(
    "payload",
    [ValueError("invalid JSON"), {}, {"ret": 0}, {"ret": 1, "msg": "unknown"}],
)
def test_http_rate_limit_without_explicit_safe_refusal_never_retries_paid_request(
    payload,
):
    limit = module.BaoziLottery.UNKNOWN_RESULT_MAX_STREAK
    obj, session = plugin([Response(status=429, payload=payload)] * limit)
    result = obj._run()
    assert not result["success"] and result["count"] == 0
    # 结果未知不再单笔停机：连续达到上限才暂停，且不保留待核对标记。
    assert len(session.posts) == limit
    assert obj.get_data("pending") is None
    assert len(obj.get_data("unknown_history")) == limit


def test_unknown_result_continues_and_resyncs_from_next_balance():
    """未知结果不停机：归档后继续，下一笔余额变化自然重新统计。"""
    obj, session = plugin(
        [
            Response(payload=TimeoutError()),
            Response(payload={"ret": 0, "data": {"prize_text": "谢谢参与"}}),
        ],
        count=2,
        mode="single",
    )
    balances = [(100, 2200.0), (100, 2200.0), (100, 2000.0)]
    obj._read_page = MagicMock(side_effect=balances)
    result = obj._run()
    # 未知那笔不计入，第二笔确认后继续，直到达到目标次数
    assert len(session.posts) >= 2
    assert obj.get_data("pending") is None
    assert obj.get_data("unknown_history")
    assert obj.get_data("statistics")["total"]["cost"] == result["count"] * 100


def test_manual_stop_has_priority_over_unknown_result_continue():
    """手动停止优先级最高：未知结果后的排队等待中收到停止立即退出。"""
    obj, session = plugin(
        [Response(payload=TimeoutError())],
        count=5,
        mode="single",
    )
    stops = []
    waits = MagicMock()

    def wait(seconds):
        stops.append(seconds)
        # 第一次是开抽前的首次排队，放行；之后是未知结果后的排队，此时发出停止。
        if len(stops) > 1:
            obj._stop_requested.set()
            return True
        return False

    waits.side_effect = wait
    obj._stop_requested.wait = waits
    result = obj._run()
    assert not result["success"]
    assert "停止" in result["message"]
    assert len(session.posts) == 1
    assert obj.get_data("pending") is None
    assert not obj._lock.locked()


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
    prizes = [
        ("邀请", 2),
        ("临时邀请", 3),
        ("VIP 7天", 2),
        ("勋章", 2),
        ("改名卡", 3),
        ("彩虹 ID 7天", 2),
        ("谢谢参与", 1),
    ]
    totals = module.prize_stats(prizes)
    assert totals["中奖次数"] == 14 and totals["谢谢参与"] == 1
    assert totals["邀请中奖次数"] == 2 and totals["临时邀请中奖次数"] == 3
    assert totals["VIP中奖次数"] == 2 and totals["勋章中奖次数"] == 2
    assert totals["改名卡中奖次数"] == 3
    assert totals["彩虹ID中奖次数"] == 2 and totals["彩虹ID天数"] == 14
    assert "邀请" not in totals and "VIP天数" not in totals and "改名卡" not in totals


def test_conversion_requires_explicit_magic_in_response():
    prizes, magic = module.parse_prizes(
        "5次 邀请<br>2次 VIP 7天<br>2次 勋章<br>1次 改名卡", bulk=True
    )
    assert magic == 0
    assert module.prize_stats(prizes)["邀请中奖次数"] == 5
    prizes, magic = module.parse_prizes(
        "5次 邀请折换魔力 10,000<br>"
        "2次 VIP 折换魔力 2000<br>"
        "2次 勋章折换魔力 500<br>"
        "1次 改名卡",
        bulk=True,
    )
    assert magic == 55000
    stats = module.prize_stats(prizes)
    assert stats["邀请中奖次数"] == 5 and stats["VIP中奖次数"] == 2
    assert stats["勋章中奖次数"] == 2 and stats["改名卡中奖次数"] == 1


def test_duration_only_extends_configured_minimum_send_interval():
    class Clock:
        def __init__(self):
            self.now = 0.0
            self.sent = []
            self.waits = []

        def monotonic(self):
            return self.now

        def wait(self, seconds):
            self.waits.append(seconds)
            self.now += seconds
            return False

    clock = Clock()
    responses = [
        Response(
            payload={"ret": 0, "data": {"prize_text": "魔力 5", "duration": 3976}}
        ),
        Response(
            payload={"ret": 0, "data": {"prize_text": "魔力 5", "duration": 12000}}
        ),
        Response(payload={"ret": 0, "data": {"prize_text": "魔力 5", "duration": -1}}),
        Response(payload={"ret": 0, "data": {"prize_text": "谢谢参与"}}),
    ]
    obj, session = plugin(responses, count=4, mode="single", interval=8)
    original_post = session.post

    def post(url, **kwargs):
        clock.sent.append(clock.now)
        clock.now += 0.3  # HTTP/JSON processing time is part of the cooldown.
        return original_post(url, **kwargs)

    session.post = post
    with (
        patch.object(module.time, "monotonic", clock.monotonic),
        patch.object(obj._stop_requested, "wait", clock.wait),
    ):
        result = obj._run()
    assert result["success"] and result["count"] == 4
    assert len(session.posts) == 4
    assert abs(clock.sent[1] - clock.sent[0] - 8) < 0.001
    assert abs(clock.sent[2] - clock.sent[1] - 12) < 0.001
    assert abs(clock.sent[3] - clock.sent[2] - 8) < 0.001
    assert abs(clock.waits[0] - 8) < 0.001
    assert abs(clock.waits[1] - 7.7) < 0.001
    assert module.draw_duration_ms("300000") == 300000
    for invalid in (None, False, 0, -1, 300001, "nan", "inf", "invalid", {}):
        assert module.draw_duration_ms(invalid) is None


def test_stop_during_initial_fallback_prevents_paid_request():
    obj, session = plugin(
        [Response(payload={"ret": 0, "data": {"prize_text": "魔力 5"}})]
    )

    def stop_on_wait(seconds):
        assert seconds == 8
        obj._stop_requested.set()
        return True

    with patch.object(obj._stop_requested, "wait", stop_on_wait):
        result = obj._run()
    assert not result["success"] and not session.posts
    assert obj.get_data("pending") is None


@pytest.mark.parametrize("stage", ["post", "payload", "notification", "close"])
def test_exception_logs_keep_redacted_metadata_without_original_traceback(
    stage, caplog
):
    secret = "Cookie: session=never-log-this"
    response = Response(
        payload=ValueError(secret)
        if stage == "payload"
        else {"ret": 0, "data": {"prize_text": "谢谢参与"}}
    )
    obj, session = plugin([response], count=1, mode="single")
    if stage == "post":
        session.post = MagicMock(side_effect=TimeoutError(secret))
    elif stage == "notification":
        obj.post_message = MagicMock(side_effect=RuntimeError(secret))
    elif stage == "close":
        session.close = MagicMock(side_effect=OSError(secret))
    result = obj._run()
    # 付费结果未知时本轮继续，不会再留下待核对标记；脱敏要求保持不变。
    assert result["success"] is (stage not in ("post", "payload"))
    assert obj.get_data("pending") is None
    limit = module.BaoziLottery.UNKNOWN_RESULT_MAX_STREAK
    if stage == "post":
        assert session.post.call_count == limit
    elif stage == "payload":
        assert len(session.posts) == limit
    else:
        assert len(session.posts) == 1
    records = [record for record in caplog.records if record.exc_info]
    assert records
    for record in records:
        error_type, error, traceback = record.exc_info
        assert error_type is RuntimeError
        assert isinstance(error, RuntimeError) and traceback is None
        assert secret not in str(error)
    assert secret not in caplog.text + str(obj.messages) + str(result)


def test_diagnostic_logs_redact_untrusted_response():
    import io

    stream = io.StringIO()
    handler = logging.StreamHandler(stream)
    handler.setFormatter(logging.Formatter("%(message)s"))
    log = module.logger
    log.addHandler(handler)
    log.setLevel(logging.INFO)
    try:
        obj, session = plugin(
            [Response(payload={"ret": 1, "msg": "魔力不足 secret=value"})]
        )
        result = obj._run()
        assert not result["success"] and len(session.posts) == 1
        assert "secret=value" not in stream.getvalue() + str(obj.messages)
        assert "明确拒绝" in stream.getvalue() and "待核对=False" in stream.getvalue()
        stream.seek(0)
        stream.truncate(0)
        limit = module.BaoziLottery.UNKNOWN_RESULT_MAX_STREAK
        obj, session = plugin([Response(payload=ValueError("secret=value"))] * limit)
        result = obj._run()
        assert not result["success"] and obj.get_data("pending") is None
        assert "secret=value" not in stream.getvalue() + str(obj.messages)
        assert "解析失败" in stream.getvalue() and "待核对=False" in stream.getvalue()
        stream.seek(0)
        stream.truncate(0)
        obj, session = plugin(
            [
                Response(payload={"ret": 0, "data": {"prize_text": "魔力 5"}}),
                Response(payload={"ret": 0, "data": {"prize_text": "谢谢参与"}}),
            ],
            count=2,
            mode="single",
            interval=3,
        )
        with patch.object(obj._stop_requested, "wait", return_value=False):
            assert obj._run()["success"]
        text = stream.getvalue()
        assert "间隔=首次" in text and "兜底间隔=3" in text and "配置兜底" in text
        assert "本笔奖品=魔力 5×1" in text and "确认次数=2" in text
        assert "test=value" not in text
    finally:
        log.removeHandler(handler)


def test_success_bulk_and_single():
    obj, session = plugin(
        [
            Response(payload={"ret": 0, "data": {"prize_text": "10次 魔力 5"}}),
            Response(payload={"ret": 0, "data": {"prize_text": "谢谢参与"}}),
        ],
        count=11,
    )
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


def test_unknown_result_is_archived_and_same_round_continues():
    """一笔结果未知后本轮继续，未知记录入档、不补记奖品、不留待核对。"""
    obj, session = plugin(
        [
            Response(payload=TimeoutError()),
            Response(payload={"ret": 0, "data": {"prize_text": "谢谢参与"}}),
        ],
        count=1,
        mode="single",
    )
    result = obj._run()
    assert result["success"] and result["count"] == 1
    assert len(session.posts) == 2
    assert obj.get_data("pending") is None
    unknown = obj.get_data("unknown_history")
    assert unknown and len(unknown) == 1
    assert obj.get_data("statistics")["total"]["count"] == 1
    assert len(obj.get_data("history")) == 1


def test_pending_clear_failure_stops_after_confirmed_request():
    obj, session = plugin(
        [Response(payload={"ret": 0, "data": {"prize_text": "谢谢参与"}})],
        count=2,
        mode="single",
    )
    obj.del_data = lambda key: None
    result = obj._run()
    assert not result["success"] and result["count"] == 1
    assert "站点已确认" in result["message"] and "保存失败" in result["message"]
    assert len(session.posts) == 1 and obj.get_data("pending")
    assert len(obj.get_data("history")) == 1
    assert "完成：1 次" in obj.messages[-1]["text"]
    assert "消耗：100 魔力" in obj.messages[-1]["text"]
    assert "谢谢参与 ×1" in obj.messages[-1]["text"]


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
    assert len(session.posts) == 3 and waits == [obj._interval, 10, 10 - 1]


def test_duplicate_rejection_exhaustion_cools_down_and_keeps_round():
    """重复拒绝补试耗尽：冷却后继续本轮，不结束、不产生待核对。"""
    refusal = Response(payload={"ret": 1, "msg": "重复"})
    success = Response(payload={"ret": 0, "data": {"prize_text": "谢谢参与"}})
    probe = module.BaoziLottery()
    attempts = probe.REFUSAL_MAX_ATTEMPTS + 1
    obj, _session = plugin([refusal] * attempts + [success], count=1, mode="single")
    waits = []
    obj._stop_requested.wait = lambda seconds: waits.append(seconds) or False
    result = obj._run()
    assert result["success"] and result["count"] == 1
    assert probe.THROTTLE_COOLDOWN in waits
    assert obj.get_data("pending") is None and len(obj.get_data("history")) == 1


def test_duplicate_rejection_changed_balance_never_retries():
    obj, session = plugin(
        [Response(payload={"ret": 1, "msg": "重复"})], count=1, mode="single"
    )
    balances = iter([2200, 2200, 2100, 2100])
    obj._read_page = lambda _: (100, next(balances))
    result = obj._run()
    assert not result["success"] and len(session.posts) == 1
    assert obj.get_data("pending") is None and "未重复提交" in result["message"]
    assert "待核对" not in result["message"]


def test_duplicate_rejection_stop_during_wait_does_not_retry():
    obj, session = plugin(
        [Response(payload={"ret": 1, "msg": "重复"})], count=1, mode="single"
    )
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


def test_bad_success_is_archived_and_round_continues():
    """奖品格式异常属于结果未知：归档该笔后继续，不再卡住等待人工核对。"""
    obj, session = plugin(
        [
            Response(payload={"ret": 0, "data": {"prize_text": ""}}),
            Response(payload={"ret": 0, "data": {"prize_text": "谢谢参与"}}),
        ],
        count=1,
        mode="single",
    )
    result = obj._run()
    assert result["success"] and result["count"] == 1
    assert len(session.posts) == 2
    assert obj.get_data("pending") is None
    assert obj.get_data("unknown_history")


@pytest.mark.parametrize("first_prize", ["魔力 200000", "谢谢参与"])
def test_maximum_recalculates_target_from_latest_balance(first_prize, caplog):
    obj, session = plugin(
        [
            Response(payload={"ret": 0, "data": {"prize_text": first_prize}}),
            Response(payload={"ret": 0, "data": {"prize_text": "谢谢参与"}}),
            Response(payload={"ret": 0, "data": {"prize_text": "谢谢参与"}}),
        ],
        maximum=True,
        mode="single",
        reserve=1000000,
    )
    balances = iter([1100000, 1100000, 1200000, 1100000, 1000000, 1000000])
    obj._read_page = lambda _: (100000, next(balances))
    with caplog.at_level(logging.INFO, logger=module.logger.name):
        result = obj._run()
    assert result["count"] == 3 and len(session.posts) == 3
    assert "魔力不足" in result["message"] and obj.get_data("pending") is None
    assert len(obj.get_data("history")) == 3
    requests = [
        record.getMessage()
        for record in caplog.records
        if "包子抽奖请求：" in record.getMessage()
    ]
    assert len(requests) == 3
    assert (
        "进度=0/1" in requests[0]
        and "进度=1/3" in requests[1]
        and "进度=2/3" in requests[2]
    )
    assert "1,000,000 魔力" in obj.messages[-1]["text"]


@pytest.mark.parametrize("mode", ["auto", "bulk"])
def test_maximum_switches_to_bulk_after_balance_increases(mode):
    obj, session = plugin(
        [
            Response(payload={"ret": 0, "data": {"prize_text": "魔力 1000"}}),
            Response(payload={"ret": 0, "data": {"prize_text": "10次 谢谢参与"}}),
        ],
        maximum=True,
        mode=mode,
        reserve=1000000,
    )
    balances = iter([1000100, 1000100, 1001000, 1000000, 1000000])
    obj._read_page = lambda _: (100, next(balances))
    result = obj._run()
    assert result["count"] == 11 and "魔力不足" in result["message"]
    assert [url.rsplit("/", 1)[-1] for url, _ in session.posts] == [
        "lucky-draw",
        "lucky-draw-bulk",
    ]
    assert [row["count"] for row in obj.get_data("history")] == [1, 10]
    assert obj.get_data("pending") is None


@pytest.mark.parametrize("mode", ["single", "auto", "bulk"])
def test_maximum_shrinks_estimate_when_balance_decreases(mode, caplog):
    success = Response(payload={"ret": 0, "data": {"prize_text": "谢谢参与"}})
    obj, session = plugin([success] * 3, maximum=True, mode=mode, reserve=1000000)
    balances = iter([1001200, 1000300, 1000200, 1000100, 1000000, 1000000])
    obj._read_page = lambda _: (100, next(balances))
    with caplog.at_level(logging.INFO, logger=module.logger.name):
        result = obj._run()
    assert result["count"] == 3 and len(session.posts) == 3
    assert "魔力不足" in result["message"] and obj.get_data("pending") is None
    assert all(url.endswith("/lucky-draw") for url, _ in session.posts)
    assert "进度=0/3" in caplog.text and "进度=2/3" in caplog.text


@pytest.mark.parametrize("balance", [999999, 1000000, 1000099])
def test_maximum_below_single_draw_budget_does_not_submit(balance):
    obj, session = plugin([], maximum=True, reserve=1000000)
    obj._read_page = lambda _: (100, balance)
    result = obj._run()
    assert not result["success"] and result["count"] == 0
    assert "魔力不足" in result["message"] and not session.posts
    assert obj.get_data("pending") is None


def test_maximum_keeps_round_safety_cap_when_balance_is_replenished():
    success = Response(payload={"ret": 0, "data": {"prize_text": "10次 魔力 100"}})
    obj, session = plugin([success] * 500, maximum=True, reserve=1000000)
    obj._read_page = lambda _: (100, 1001000)
    result = obj._run()
    assert result["count"] == 5000 and len(session.posts) == 500
    assert result["message"] == "达到本轮安全上限 5000 次"
    assert all(url.endswith("/lucky-draw-bulk") for url, _ in session.posts)
    assert obj.get_data("pending") is None


def test_maximum_manual_stop_after_initial_estimate():
    success = Response(payload={"ret": 0, "data": {"prize_text": "魔力 100"}})
    obj, session = plugin([success], maximum=True, mode="single", reserve=2100)
    waits = []

    def wait(seconds):
        waits.append(seconds)
        if len(waits) == 2:
            obj._stop_requested.set()
        return False

    obj._stop_requested.wait = wait
    result = obj._run()
    assert result["count"] == 1 and len(session.posts) == 1
    assert result["message"] == "用户手动停止抽奖"
    assert obj.get_data("pending") is None


def test_maximum_unknown_result_stops_after_reinvesting():
    limit = module.BaoziLottery.UNKNOWN_RESULT_MAX_STREAK
    obj, session = plugin(
        [
            Response(payload={"ret": 0, "data": {"prize_text": "魔力 100"}}),
            *[Response(payload=TimeoutError())] * limit,
        ],
        maximum=True,
        mode="single",
        reserve=2100,
    )
    result = obj._run()
    assert not result["success"] and result["count"] == 1
    assert "结果未知" in result["message"]
    assert len(session.posts) == 1 + limit
    assert obj.get_data("pending") is None and len(obj.get_data("history")) == 1


def test_fixed_count_does_not_reinvest_prize():
    obj, session = plugin(
        [
            Response(payload={"ret": 0, "data": {"prize_text": "魔力 100000"}}),
        ],
        count=1,
        mode="single",
        reserve=2100,
    )
    result = obj._run()
    assert result == {"success": True, "message": "已完成", "count": 1}
    assert len(session.posts) == 1 and obj.get_data("pending") is None


def test_continuous_exceeds_old_cap_and_stops_at_reserve():
    draws = 5001
    reserve = 1000000
    starting_balance = reserve + draws * 100
    success = Response(payload={"ret": 0, "data": {"prize_text": "谢谢参与"}})
    obj, session = plugin(
        [success] * draws, continuous=True, mode="single", reserve=reserve
    )
    balances = iter(
        [starting_balance, *(starting_balance - n * 100 for n in range(draws)), reserve]
    )
    obj._read_page = lambda _: (100, next(balances))
    waits = []
    obj._stop_requested.wait = lambda seconds: waits.append(seconds) or False

    result = obj._run()

    assert result["count"] == draws and len(session.posts) == draws
    assert "魔力不足" in result["message"]
    assert all(url.endswith("/lucky-draw") for url, _ in session.posts)
    assert len(waits) > draws
    assert obj.get_data("pending") is None


def test_continuous_bulk_falls_back_to_single_before_reserve():
    success = Response(payload={"ret": 0, "data": {"prize_text": "谢谢参与"}})
    obj, session = plugin(
        [success, success], continuous=True, mode="bulk", reserve=1000
    )
    balances = iter([1200, 1200, 1100, 1000, 1000])
    obj._read_page = lambda _: (100, next(balances))

    result = obj._run()

    assert result["count"] == 2 and "魔力不足" in result["message"]
    assert all(url.endswith("/lucky-draw") for url, _ in session.posts)
    assert obj.get_data("pending") is None


def test_continuous_reinvests_prize_and_stops_at_reserve():
    obj, session = plugin(
        [
            Response(payload={"ret": 0, "data": {"prize_text": "魔力 100"}}),
            Response(payload={"ret": 0, "data": {"prize_text": "谢谢参与"}}),
        ],
        continuous=True,
        mode="single",
        reserve=2100,
        notify_interval=1,
    )
    balances = iter([2200, 2200, 2200, 2200, 2100, 2100, 2100])
    obj._read_page = lambda _: (100, next(balances))
    with patch.object(obj._stop_requested, "wait", return_value=False):
        result = obj._run()
    assert result["count"] == 2 and len(session.posts) == 2
    assert "魔力不足" in result["message"]
    assert len([m for m in obj.messages if "运行播报" in m["title"]]) == 2
    assert "余额：2,100" in obj.messages[-1]["text"]


def test_continuous_stop_and_unknown_result():
    """连续未知达到上限才暂停本轮，未知记录全部保留且无待核对残留。"""
    limit = module.BaoziLottery.UNKNOWN_RESULT_MAX_STREAK
    obj, session = plugin(
        [Response(payload=TimeoutError())] * limit,
        continuous=True,
        mode="single",
    )
    result = obj._run()
    assert not result["success"] and len(session.posts) == limit
    assert obj.get_data("pending") is None
    assert len(obj.get_data("unknown_history")) == limit
    other, stopped_session = plugin([], continuous=True)
    assert not other._stop_run()["success"]
    other._lock.acquire()
    assert other._stop_run()["success"]
    other._lock.release()
    assert "停止" in other._run()["message"] and not stopped_session.posts
    assert not other._stop_requested.is_set()
    other.init_plugin(
        {"cookie": "test=value", "continuous": True, "stop_current": True}
    )
    assert not other._stop_requested.is_set()


@pytest.mark.parametrize("balance, displayed", [(0, "0"), (1234567.25, "1,234,567.25")])
def test_bulk_progress_grand_prize_and_template(balance, displayed):
    obj, session = plugin(
        [
            Response(
                payload={"ret": 0, "data": {"prize_text": "1次 VIP 7天<br>9次 魔力 5"}}
            )
        ],
        continuous=True,
        grand_stop=True,
        notify_interval=7,
        big_prize_keywords="VIP",
    )
    with patch.object(
        obj,
        "_read_page",
        side_effect=[(100, 2200), (100, 2200), (100, balance), (100, balance)],
    ) as read_page:
        result = obj._run()
    assert result["count"] == 10 and len(session.posts) == 1
    assert "大奖" in result["message"]
    assert read_page.call_count == 4
    progress, jackpot, settlement = obj.messages
    assert "运行播报" in progress["title"] and "已抽：10 次" in progress["text"]
    assert "战利品" in progress["text"]
    assert jackpot["title"] == "🎉 欧气爆棚·命中大奖！"
    balance_line = "💰 余额：0 魔力" if balance == 0 else "💰1234567.25魔力"
    assert jackpot["text"].splitlines()[1:5] == [
        "🏆 VIP 7天×1",
        "🎲 已抽：10 次",
        balance_line,
        "",
    ]
    assert "🛑 已按设置停止" in jackpot["text"]
    assert result["message"] == "命中大奖，已按设置停止"
    assert "⏹️ 大奖后停止" in settlement["text"]
    assert "止损" not in jackpot["text"] + settlement["text"]
    assert "盈亏" in settlement["text"]
    for message in obj.messages:
        assert message["text"].startswith("🕒 ")
        assert all(module._notice_len(line) <= 14 for line in message["text"].splitlines())
        assert "2,200" not in message["text"]
    if balance == 0:
        assert all("0 魔力" in message["text"] for message in obj.messages)
    assert obj.get_data("pending") is None


@pytest.mark.parametrize(
    "mode,draws,prizes",
    [
        ("single", 4, ["魔力 5", "谢谢参与", "魔力 5", "魔力 10"]),
        ("bulk", 20, ["10次 魔力 5", "5次 魔力 5<br>5次 魔力 10"]),
    ],
)
def test_progress_notifications_keep_cumulative_prizes_and_reset_for_next_run(
    mode, draws, prizes
):
    responses = [
        Response(payload={"ret": 0, "data": {"prize_text": text}}) for text in prizes
    ]
    obj, session = plugin(responses, count=draws, mode=mode, notify_interval=draws // 2)
    assert obj._run()["success"]
    progress = [
        message["text"] for message in obj.messages if "运行播报" in message["title"]
    ]
    assert len(progress) == 2
    assert all("战利品" in text and "本区间奖品" not in text for text in progress)
    assert (
        f"已抽：{draws // 2} 次" in progress[0] and f"已抽：{draws} 次" in progress[1]
    )
    assert f"魔力 5 ×{1 if mode == 'single' else 10}" in progress[0]
    assert f"魔力 5 ×{2 if mode == 'single' else 15}" in progress[1]
    assert f"魔力 10 ×{1 if mode == 'single' else 5}" in progress[1]
    next_prize = "10次 魔力 20" if mode == "bulk" else "魔力 20"
    session.responses = [
        Response(payload={"ret": 0, "data": {"prize_text": next_prize}})
    ] * len(prizes)
    obj.messages.clear()
    assert obj._run()["success"]
    progress = [
        message["text"] for message in obj.messages if "运行播报" in message["title"]
    ]
    assert len(progress) == 2
    assert all("魔力 5" not in text and "魔力 10" not in text for text in progress)
    assert f"魔力 20 ×{draws}" in progress[-1]


def test_progress_notification_reads_post_draw_balance_without_grand_prize():
    obj, session = plugin(
        [Response(payload={"ret": 0, "data": {"prize_text": "谢谢参与"}})],
        count=1,
        mode="single",
        notify_interval=1,
    )
    with patch.object(
        obj,
        "_read_page",
        side_effect=[(100, 2200), (100, 2200), (100, 2100), (100, 2100)],
    ) as read_page:
        result = obj._run()
    assert result["success"] and result["count"] == 1 and len(session.posts) == 1
    assert read_page.call_count == 4
    progress, settlement = obj.messages
    assert "运行播报" in progress["title"] and "本轮结束" in settlement["title"]
    assert "余额：2,100 魔力" in progress["text"]
    assert "谢谢参与 ×1" in progress["text"]
    assert all(module._notice_len(line) <= 14 for line in progress["text"].splitlines())


@pytest.mark.parametrize("grand_stop", [True, False])
@pytest.mark.parametrize("mode, draws, prize_text, displayed_prizes", [
    ("single", 1, "VIP 7天", "VIP 7天 ×1"),
    ("bulk", 10, "2次 VIP 7天<br>1次 魔力 1000000<br>7次 谢谢参与", "VIP 7天 ×2、魔力 1000000 ×1"),
])
def test_grand_prize_notification_without_progress_uses_live_balance(grand_stop, mode, draws, prize_text, displayed_prizes):
    obj, session = plugin([Response(payload={"ret": 0, "data": {"prize_text": prize_text}}),
                           Response(payload={"ret": 0, "data": {"prize_text":
                                    "10次 谢谢参与" if mode == "bulk" else "谢谢参与"}})],
                          count=draws * 2, mode=mode, notify_interval=0, grand_stop=grand_stop,
                          big_prize_keywords=" , VIP, 7天 , 1000000, ")
    balances = [2200, 2200, 2100, 2100] if grand_stop else [2200, 2200, 2100, 2100, 2000]
    with patch.object(obj, "_read_page", side_effect=[(100, value) for value in balances]) as read_page:
        result = obj._run()
    assert result["count"] == draws * (1 if grand_stop else 2)
    assert result["success"] is True
    assert len(session.posts) == (1 if grand_stop else 2)
    assert read_page.call_count == len(balances)
    jackpot, settlement = obj.messages
    assert "命中大奖" in jackpot["title"] and "本轮结束" in settlement["title"]
    preview = [jackpot["title"], *jackpot["text"].splitlines()]
    assert preview[1].startswith("🕒 ")
    prize_line = "🏆 VIP 7天×1" if mode == "single" else "🏆 VIP 7天等2项"
    assert preview[2:5] == [
        prize_line,
        f"🎲 已抽：{draws} 次",
        "💰 余额：2,100 魔力",
    ]
    assert preview[5] == ""
    assert all(module._notice_len(line) <= 14 for line in preview)
    if mode == "bulk":
        assert "🎁 完整奖品" in jackpot["text"]
        assert "VIP 7天" in jackpot["text"] and "魔力 1000000" in jackpot["text"]
    if grand_stop:
        assert "🛑 已按设置停止" in jackpot["text"]
    else:
        assert "🎲 继续抽奖" in jackpot["text"]
        assert "已按设置停止" not in jackpot["text"]
    assert obj.get_data("pending") is None


@pytest.mark.parametrize("grand_stop", [True, False])
def test_disabled_notifications_do_not_read_extra_balance_or_change_grand_stop(
    grand_stop,
):
    obj, session = plugin(
        [
            Response(payload={"ret": 0, "data": {"prize_text": "VIP 7天"}}),
            Response(payload={"ret": 0, "data": {"prize_text": "谢谢参与"}}),
        ],
        count=2,
        mode="single",
        notify=False,
        notify_interval=1,
        grand_stop=grand_stop,
        big_prize_keywords="VIP",
    )
    with patch.object(obj, "_read_page", return_value=(100, 2200)) as read_page:
        result = obj._run()
    assert result["count"] == (1 if grand_stop else 2)
    assert result["success"] is True
    assert len(session.posts) == result["count"]
    assert read_page.call_count == result["count"] + 2
    assert not obj.messages


def test_no_progress_or_grand_prize_skips_notification_balance_read():
    obj, session = plugin(
        [Response(payload={"ret": 0, "data": {"prize_text": "谢谢参与"}})],
        count=1,
        mode="single",
        notify_interval=7,
    )
    with patch.object(obj, "_read_page", return_value=(100, 2200)) as read_page:
        result = obj._run()
    assert result["success"] and len(session.posts) == 1
    assert read_page.call_count == 3
    assert len(obj.messages) == 1 and "本轮结束" in obj.messages[0]["title"]


@pytest.mark.parametrize("grand_stop", [True, False])
def test_notification_balance_failure_preserves_messages_and_draw_result(
    grand_stop, caplog
):
    obj, session = plugin(
        [
            Response(payload={"ret": 0, "data": {"prize_text": "VIP 7天"}}),
            Response(payload={"ret": 0, "data": {"prize_text": "谢谢参与"}}),
        ],
        count=2,
        mode="single",
        notify_interval=1,
        grand_stop=grand_stop,
        big_prize_keywords="VIP",
    )
    reads = [(100, 2200), (100, 2200), RuntimeError("offline balance read")]
    reads += [(100, 2100)] if grand_stop else [(100, 2100), (100, 2000), (100, 2000)]
    with patch.object(obj, "_read_page", side_effect=reads) as read_page:
        result = obj._run()
    assert result["count"] == (1 if grand_stop else 2)
    assert result["success"] is True
    assert len(session.posts) == result["count"]
    assert read_page.call_count == len(reads)
    progress, jackpot = obj.messages[:2]
    assert "运行播报" in progress["title"] and "命中大奖" in jackpot["title"]
    for message in (progress, jackpot):
        assert "余额：获取失败" in message["text"]
        assert "2,200" not in message["text"]
        assert all(module._notice_len(line) <= 14 for line in message["text"].splitlines())
    assert "VIP 7天×1" in jackpot["text"]
    if not grand_stop:
        assert "余额：2,000 魔力" in obj.messages[2]["text"]
    assert "通知余额读取失败：RuntimeError" in caplog.text
    assert "获取失败" not in obj.messages[-1]["text"]
    assert obj.get_data("pending") is None
    assert sum(row["count"] for row in obj.get_data("history")) == result["count"]


def test_lifecycle_and_proxy():
    obj, _session = plugin([])
    form, defaults = obj.get_form()
    assert form and defaults["enabled"] is False and defaults["onlyonce"] is False
    assert defaults["big_prize_keywords"] == obj._big_prize_keywords == "1000000,勋章"
    obj.init_plugin({"big_prize_keywords": "自定义奖品"})
    assert obj._big_prize_keywords == "自定义奖品"
    assert obj.get_api()[0]["methods"] == ["POST"]
    assert obj.get_api()[0]["auth"] == "bear"
    assert obj.get_command() == [] and obj.get_service() == []
    assert obj._proxy_value() == ""
    obj.init_plugin({"cookie": "test=value", "enabled": True})
    assert obj.get_state() and obj.get_service()
    obj.stop_service()


def test_onlyonce_thread_preserves_plugin_logging_context():
    from contextvars import Context, ContextVar

    context = ContextVar("baozi-plugin-log-level", default="global")
    obj, _ = plugin([])
    observed = []
    finished = threading.Event()

    def run():
        observed.append(context.get())
        finished.set()

    # A fresh context simulates runtimes where raw threads do not inherit it.
    def launch(**kwargs):
        return threading.Thread(
            target=Context().run,
            args=(kwargs["target"], *kwargs.get("args", ())),
            daemon=True,
            name=kwargs["name"],
        )

    token = context.set("instance-debug")
    try:
        with (
            patch.object(obj, "_run", side_effect=run),
            patch.object(module, "threading", types.SimpleNamespace(Thread=launch)),
        ):
            obj.init_plugin(
                {"cookie": "test=value", "onlyonce": True, "auto_reclaim": True}
            )
            assert finished.wait(2), "one-off worker did not start"
    finally:
        context.reset(token)
    assert observed == ["instance-debug"]
    assert obj.config["auto_reclaim"] is True and obj.config["onlyonce"] is False


def test_cookie_source_and_grouped_form():
    obj, _ = plugin([])
    form, defaults = obj.get_form()
    sections = form[0]["content"]
    assert [item["content"][0]["content"][1]["text"] for item in sections] == [
        "基础设置",
        "站点设置",
        "抽奖参数",
        "说明",
    ]
    site_fields = sections[1]["content"][2]["content"][0]["content"]
    assert site_fields[0]["content"][0]["props"]["model"] == "cookie_source"
    models = [
        col["content"][0]["props"]["model"]
        for section in sections[:3]
        for row in section["content"][2]["content"]
        for col in row["content"]
    ]
    assert len(models) == len(set(models)) == len(defaults)
    assert set(models) == set(defaults)
    continuous_field = next(
        col["content"][0]
        for row in sections[2]["content"][2]["content"]
        for col in row["content"]
        if col["content"][0]["props"].get("model") == "continuous"
    )
    assert continuous_field["props"]["label"] == "⚠️ 梭哈"
    assert "无限次数" in continuous_field["props"]["hint"]
    assert "大量魔力" in continuous_field["props"]["hint"]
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
    prize_fields = [
        col["content"][0]
        for row in sections[2]["content"][2]["content"]
        for col in row["content"]
    ]
    keyword_field = next(
        item
        for item in prize_fields
        if item["props"].get("model") == "big_prize_keywords"
    )
    assert keyword_field["props"]["placeholder"] == "1000000,勋章"
    assert keyword_field["props"]["persistent-hint"] is True
    assert obj._resolve_cookie() == "test=value"

    class SiteOper:
        def get_by_domain(self, domain):
            assert domain == "t-baozi.cc"
            return types.SimpleNamespace(cookie="site=redacted")

    site_module = types.ModuleType("app.db.oper.site")
    site_module.SiteOper = SiteOper
    with patch.dict(
        sys.modules,
        {
            "app.db": types.ModuleType("app.db"),
            "app.db.oper": types.ModuleType("app.db.oper"),
            "app.db.oper.site": site_module,
        },
    ):
        obj.init_plugin({"enabled": True, "cookie_source": "site"})
        assert obj.get_service() and obj._resolve_cookie() == "site=redacted"

        class FakeCurl:
            @staticmethod
            def Session(**kwargs):
                return types.SimpleNamespace(headers={}, proxies={})

        with patch.object(module, "curl_requests", FakeCurl):
            assert (
                module.BaoziLottery._session(obj).headers["Cookie"] == "site=redacted"
            )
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


# Temporary-invite regressions use mocked sessions, including mutating POSTs.
EMPTY_INVITE_ROW = (
    '<tr class="mybonus-exchange-row"><td class="rowhead_center mybonus-exchange-row__number">'
    '<form id="bonus-exchange-15" action="?action=exchange" method="post">'
    '<input form="bonus-exchange-15" type="hidden" name="option" value="15"></form><b>16</b></td>'
    '<td class="rowfollow" align="left"><h1>回收1个邀请</h1>选择要回收的邀请类型。'
    "每次回收 1 个未使用的邀请，返还第 7 项兑换价格的 50%；临时邀请会回收最早到期的 1 个。"
    '<div class="mybonus-reclaim-options"><select form="bonus-exchange-15" '
    'id="reclaim-invite-type-15" disabled="disabled"><option>暂无可回收邀请</option></select></div></td>'
    '<td class="rowfollow mybonus-reclaim-reward" align="center">'
    '<strong>+25,000.0</strong><small>返还</small></td><td class="rowfollow" align="center">'
    '<input form="bonus-exchange-15" type="submit" name="submit" '
    'value="暂无可回收邀请" disabled="disabled"></td></tr>'
)


def _invite_response(
    count=2, *, text=None, status=200, path="/mybonus.php", location=""
):
    if text is None:
        text = (
            f'<form id="bonus-exchange-15" action="?action=exchange" method="post">'
            f'<input form="bonus-exchange-15" type="hidden" name="option" value="15"></form>'
            f'<select form="bonus-exchange-15" name="invite_type">'
            f'<option value="temporary">临时邀请（可用 {count} 个）</option></select>'
            f'<input form="bonus-exchange-15" type="submit" name="submit" value="回收">'
        )
    response = Response(text=text, status=status)
    response.url = module.BaoziLottery.BASE + path
    response.headers = {"Location": location} if location else {}
    return response


def _invite_plugin(**config):
    obj, _ = plugin([], **{"auto_reclaim": True, **config})
    session = MagicMock(spec=["get", "post", "close"])
    session.get.side_effect = AssertionError("unexpected mocked GET")
    session.post.side_effect = AssertionError("unexpected paid request")
    obj._session = MagicMock(return_value=session)
    obj._stop_requested.wait = MagicMock(return_value=False)
    return obj, session


def _invite_nodes(value):
    if isinstance(value, dict):
        yield value
        for child in value.values():
            yield from _invite_nodes(child)
    elif isinstance(value, (list, tuple)):
        for child in value:
            yield from _invite_nodes(child)


def _assert_info_kpis(page):
    info = _page_section(page, "🎰 我的抽奖信息")
    labels = [
        node["text"]
        for node in _invite_nodes(info)
        if node.get("component") == "span"
        and node.get("props", {}).get("class")
        == "text-caption text-medium-emphasis d-block mt-1"
    ]
    assert labels == ["当前魔力（实时）", "累计抽奖", "今日盈亏", "累计总盈亏"]
    columns = [
        node
        for node in _invite_nodes(info)
        if node.get("component") == "VCol"
        and node.get("props", {}).get("cols") == 6
        and node.get("props", {}).get("md") == 3
        and node.get("props", {}).get("lg") == 3
    ]
    assert len(columns) == 4
    assert "不含谢谢参与" not in [node.get("text") for node in _invite_nodes(info)]
    return info


def _invite_site(initial, changes, **config):
    obj, session = _invite_plugin(**config)
    current = [initial]
    changes = iter(changes)
    events = []

    def get(url, **kwargs):
        assert kwargs.get("timeout")
        assert kwargs["allow_redirects"] is False
        assert url == obj.BASE + "/mybonus.php"
        events.append(("inventory", current[0]))
        return _invite_response(current[0])

    def post(url, **kwargs):
        assert url == obj.BASE + "/mybonus.php?action=exchange"
        assert kwargs["allow_redirects"] is False and kwargs.get("timeout")
        assert kwargs["data"] == {
            "option": "15",
            "invite_type": "temporary",
            "submit": "回收",
        }
        events.append(("reclaim", current[0], module.time.monotonic()))
        change = next(changes)
        if isinstance(change, Exception):
            raise change
        if isinstance(change, Response):
            return change
        current[0] = change
        return _invite_response(text="", path="/mybonus.php?action=exchange")

    session.get.side_effect = get
    session.post.side_effect = post
    return obj, session, events


@pytest.mark.parametrize(
    "html, expected",
    [
        (EMPTY_INVITE_ROW, 0),
        (EMPTY_INVITE_ROW + "<span>临时邀请：0 个</span>", 0),
        ("<span>临时邀请：0 个</span>", 0),
        ("<span>临时邀请：2 个</span>", 2),
        ("<span>拥有2个临时邀请</span>", 2),
        ("<span>临时邀请：1,234 个</span>", 1234),
        (
            (
                '<tr><td>已有邀请数：2</td><td><a href="mybonus.php?do=reclaim_invite&amp;type=temporary">'
                "回收1个邀请</a></td><td>价格：8000 魔力</td></tr>"
            ),
            2,
        ),
        (
            '<select name="invite_type"><option value="temporary">临时邀请（可用 1 个）</option></select>',
            1,
        ),
        (
            '<select name="invite_type"><option value="temporary">临时邀请（可用 1,234 个）</option></select>',
            1234,
        ),
        (
            (
                "<span>永久邀请：99 个</span><span>临时邀请：2 个</span>"
                '<a href="mybonus.php?do=reclaim_invite&amp;type=temporary">回收1个邀请</a>'
                "<span>价格：8000 魔力</span>"
            ),
            2,
        ),
        ("<span>临时邀请：2 个</span><span>拥有2个临时邀请</span>", 2),
    ],
)
def test_parse_invites_reads_only_explicit_temporary_inventory(html, expected):
    count = module.parse_invites(html)
    assert type(count) is int and count == expected and count >= 0


@pytest.mark.parametrize(
    "html",
    [
        "",
        "<html>login</html>",
        "<span>永久邀请：2 个</span>",
        (
            '<a href="mybonus.php?do=reclaim_invite&amp;type=temporary">回收1个邀请</a>'
            "<span>价格：8000 魔力</span>"
        ),
        (
            '<tr><td>已有邀请数：2</td><td><a href="mybonus.php?do=reclaim_invite&amp;type=permanent">'
            "回收1个邀请</a></td></tr>"
        ),
        "<span>临时邀请：-1 个</span>",
        "<span>临时邀请：2.5 个</span>",
        "<span>临时邀请：2 个</span><span>临时邀请：3 个</span>",
        (
            "<span>临时邀请：2 个</span><tr><td>已有邀请数：3</td>"
            '<td><a href="mybonus.php?do=reclaim_invite&amp;type=temporary">回收1个邀请</a></td></tr>'
        ),
        "<script>临时邀请：2 个</script><style>临时邀请：3 个</style>",
    ],
)
def test_parse_invites_rejects_unknown_negative_fractional_or_conflicting_counts(html):
    with pytest.raises(ValueError):
        module.parse_invites(html)


@pytest.mark.parametrize(
    "html",
    [
        EMPTY_INVITE_ROW.replace('disabled="disabled"', "", 1),
        EMPTY_INVITE_ROW.replace(
            'value="暂无可回收邀请" disabled="disabled"', 'value="暂无可回收邀请"'
        ),
        EMPTY_INVITE_ROW.replace(
            "<option>暂无可回收邀请</option>", "<option>暂不可用</option>"
        ),
        EMPTY_INVITE_ROW.replace('value="暂无可回收邀请"', 'value="回收"'),
        EMPTY_INVITE_ROW.replace("回收1个邀请", "兑换1个邀请"),
        EMPTY_INVITE_ROW.replace(
            'form="bonus-exchange-15" type="submit"', 'form="other" type="submit"'
        ),
        EMPTY_INVITE_ROW.replace(
            "<option>暂无可回收邀请</option>",
            '<option>暂无可回收邀请</option><option value="temporary">临时邀请</option>',
        ),
        EMPTY_INVITE_ROW.replace("</div></td>", "</div></td></tr><tr><td>"),
        EMPTY_INVITE_ROW + "<span>临时邀请：1 个</span>",
        "<span>暂无可回收邀请</span>",
    ],
)
def test_parse_invites_requires_matching_disabled_empty_inventory_controls(html):
    with pytest.raises(ValueError):
        module.parse_invites(html)


def test_parse_reclaim_form_preserves_hidden_fields_and_selects_only_temporary():
    html = (
        _invite_response(2)
        .text.replace(
            '<option value="temporary">',
            '<option value="permanent">永久邀请（可用 99 个）</option>'
            '<option value="temporary">',
        )
        .replace(
            "</form>",
            '<input form="bonus-exchange-15" type="hidden" name="csrf" value="test-token"></form>',
        )
    )
    html += (
        '<td class="mybonus-exchange-row__number"><b>16</b></td>'
        '<td class="mybonus-reclaim-reward"><strong>+25,000.0</strong><small>返还</small></td>'
    )
    assert module.parse_invites(html) == 2
    assert module.parse_invite_reclaim_form(html) == {
        "action": "?action=exchange",
        "method": "post",
        "data": {
            "option": "15",
            "csrf": "test-token",
            "invite_type": "temporary",
            "submit": "回收",
        },
    }


@pytest.mark.parametrize("form_id", ["", ' id="reclaim"'])
@pytest.mark.parametrize(
    "button",
    [
        '<input type="submit" name="submit" value="回收">',
        '<button name="submit" value="回收"><span>回收</span></button>',
    ],
)
def test_parse_reclaim_form_accepts_nested_controls_and_submit_buttons(form_id, button):
    html = (
        f'<form{form_id} action="?action=exchange" method="post">'
        '<input type="hidden" name="option" value="15">'
        '<input type="hidden" name="csrf" value="test-token">'
        '<select name="invite_type"><option value="permanent">永久邀请（可用 99 个）</option>'
        '<option value="temporary">临时邀请（可用 2 个）</option></select>'
        f"{button}</form>"
    )
    assert module.parse_invites(html) == 2
    assert module.parse_invite_reclaim_form(html) == {
        "action": "?action=exchange",
        "method": "post",
        "data": {
            "option": "15",
            "csrf": "test-token",
            "invite_type": "temporary",
            "submit": "回收",
        },
    }


@pytest.mark.parametrize(
    "change",
    [
        lambda html: html.replace(
            '<input type="submit"', '<input formaction="/other.php" type="submit"'
        ),
        lambda html: html.replace(
            '<input type="submit"', '<input formmethod="get" type="submit"'
        ),
        lambda html: html.replace(
            '<input type="submit"', '<input formenctype="text/plain" type="submit"'
        ),
        lambda html: html.replace("<select ", '<select form="unrelated" '),
        lambda html: html.replace("<select ", "<fieldset disabled><select ").replace(
            "</select>", "</select></fieldset>"
        ),
        lambda html: html.replace("<select ", "<template><select ").replace(
            "</select>", "</select></template>"
        ),
        lambda html: (
            html.replace("<form ", '<form id="duplicate" ')
            + '<form id="duplicate"></form>'
        ),
        lambda html: html.replace("</form>", "<form></form></form>"),
    ],
)
def test_nested_reclaim_form_rejects_overrides_disabled_or_ambiguous_controls(change):
    html = (
        '<form action="?action=exchange" method="post">'
        '<input type="hidden" name="option" value="15">'
        '<select name="invite_type"><option value="temporary">临时邀请（可用 1 个）</option></select>'
        '<input type="submit" name="submit" value="回收"></form>'
    )
    with pytest.raises(ValueError, match="回收表单"):
        module.parse_invite_reclaim_form(change(html))


@pytest.mark.parametrize("count", [1, 10])
def test_continuous_draw_checks_real_inventory_with_unrecognized_prize_label(
    count, caplog
):
    obj, session = _invite_plugin(
        continuous=True, mode="single" if count == 1 else "bulk", notify_interval=count
    )
    inventory = [0]
    events = []

    def get(url, **kwargs):
        assert url == obj.BASE + "/mybonus.php"
        events.append(("inventory", inventory[0]))
        html = (
            f'<form action="?action=exchange" method="post">'
            '<input type="hidden" name="option" value="15">'
            '<select name="invite_type">'
            f'<option value="temporary">临时邀请（可用 {inventory[0]} 个）</option></select>'
            '<input type="submit" name="submit" value="回收"></form>'
        )
        return _invite_response(text=html)

    def post(url, **kwargs):
        if url == obj.BASE + "/mybonus.php?action=exchange":
            assert kwargs["data"] == {
                "option": "15",
                "invite_type": "temporary",
                "submit": "回收",
            }
            assert kwargs["allow_redirects"] is False
            assert obj.get_data("pending") is None
            events.append(("reclaim", inventory[0]))
            inventory[0] -= 1
            return _invite_response(text="")
        path = "/plugin/lucky-draw" if count == 1 else "/plugin/lucky-draw-bulk"
        assert url == obj.BASE + path
        events.append(("draw", inventory[0]))
        inventory[0] += 1
        prize = "限时邀请 ×1" if count == 1 else "1次 限时邀请 ×1<br>9次 谢谢参与"
        return Response(payload={"ret": 0, "data": {"prize_text": prize}})

    obj._notify_result = MagicMock(
        side_effect=lambda title, lines, **kwargs: (
            obj._stop_requested.set() if "运行播报" in title else None
        )
    )
    session.get.side_effect = get
    session.post.side_effect = post
    with (
        caplog.at_level(logging.INFO, logger="baozi-test"),
        patch.object(obj, "_read_page", return_value=(100, 2200.0)),
    ):
        result = obj._run()
    assert result["count"] == count and "停止" in result["message"]
    assert events == [
        ("inventory", 0),
        ("draw", 0),
        ("inventory", 1),
        ("reclaim", 1),
        ("inventory", 0),
    ]
    assert inventory[0] == 0 and obj.get_data("pending") is None
    assert "邀请回收检查开始：触发=抽奖确认" in caplog.text
    assert (
        "当前临时邀请：1 个" in caplog.text and "已确认回收：本轮 1 个" in caplog.text
    )
    progress = next(
        call for call in obj._notify_result.call_args_list if "运行播报" in call.args[0]
    )
    assert any("已回收 1 个" in line for line in progress.args[1])


@pytest.mark.parametrize(
    "change",
    [
        lambda html: html.replace('value="temporary"', 'value="permanent"'),
        lambda html: html.replace('value="回收"', 'value="购买"'),
        lambda html: html.replace('method="post"', 'method="get"'),
        lambda html: html.replace(
            "</form>",
            '<input form="bonus-exchange-15" type="hidden" name="option" value="16"></form>',
        ),
        lambda html: html.replace(
            "</form>",
            '<input form="bonus-exchange-15" type="hidden" name="invite_type" value="permanent"></form>',
        ),
        lambda html: html.replace(
            "</form>",
            '</form><form id="bonus-exchange-15" action="?action=exchange" method="post"></form>',
        ),
        lambda html: html.replace("<select ", "<select disabled "),
        lambda html: html.replace("<option ", "<option disabled "),
        lambda html: html.replace('type="submit"', 'disabled type="submit"'),
        lambda html: html + html.replace("bonus-exchange-15", "another-reclaim"),
    ],
)
def test_parse_reclaim_form_rejects_unknown_disabled_or_ambiguous_forms(change):
    with pytest.raises(ValueError):
        module.parse_invite_reclaim_form(change(_invite_response(2).text))


@pytest.mark.parametrize(
    "action",
    ["https://other.invalid/mybonus.php?action=exchange", "/other.php?action=exchange"],
)
def test_reclaim_rejects_form_target_outside_bonus_page_without_post(action):
    obj, session = _invite_plugin()
    session.get.side_effect = [
        _invite_response(
            text=_invite_response(1).text.replace("?action=exchange", action)
        )
    ]
    with pytest.raises(RuntimeError, match="提交地址不安全"):
        obj._reclaim_invites(session, obj._run_generation)
    session.post.assert_not_called()
    session.get.assert_called_once()


@pytest.mark.parametrize("status", [200, 302, 303])
def test_run_confirms_last_reclaim_when_site_disables_empty_inventory_controls(status):
    obj, session = _invite_plugin(count=1, mode="single")
    session.get.side_effect = [
        _invite_response(1),
        _invite_response(text=EMPTY_INVITE_ROW),
        _invite_response(text=EMPTY_INVITE_ROW),
    ]
    session.post.side_effect = [
        _invite_response(text="", status=status, location="mybonus.php"),
        Response(payload={"ret": 0, "data": {"prize_text": "谢谢参与"}}),
    ]
    with patch.object(obj, "_read_page", return_value=(100, 2200.0)):
        result = obj._run()
    assert result["success"] and result["count"] == 1
    assert session.get.call_count == 3
    reclaim_posts = [
        call for call in session.post.call_args_list if "mybonus.php" in call.args[0]
    ]
    assert len(reclaim_posts) == 1
    assert reclaim_posts[0].kwargs["data"]["invite_type"] == "temporary"
    settlement = obj.messages[-1]["text"]
    assert "回收：已回收 1 个" in settlement
    assert "回收已暂停" not in settlement


def test_reclaim_disabled_empty_inventory_sends_no_mutating_request():
    obj, session = _invite_plugin()
    session.get.side_effect = [_invite_response(text=EMPTY_INVITE_ROW)]
    assert obj._reclaim_invites(session, obj._run_generation) == 0
    session.get.assert_called_once()
    session.post.assert_not_called()
    obj._stop_requested.wait.assert_not_called()


@pytest.mark.parametrize("status", [200, 302, 303])
def test_reclaim_refreshes_form_fields_after_each_verified_post(status):
    obj, session = _invite_plugin()

    def snapshot(count, option):
        html = _invite_response(count).text.replace(
            'name="option" value="15"', f'name="option" value="{option}"'
        )
        return _invite_response(
            text=html.replace(
                "</form>",
                f'<input form="bonus-exchange-15" type="hidden" name="csrf" value="token-{count}"></form>',
            )
        )

    session.get.side_effect = [snapshot(2, 15), snapshot(1, 16), snapshot(0, 17)]
    session.post.side_effect = [
        _invite_response(text="", status=status, location="mybonus.php")
    ] * 2
    assert obj._reclaim_invites(session, obj._run_generation) == 2
    assert [call.kwargs["data"] for call in session.post.call_args_list] == [
        {
            "option": "15",
            "csrf": "token-2",
            "invite_type": "temporary",
            "submit": "回收",
        },
        {
            "option": "16",
            "csrf": "token-1",
            "invite_type": "temporary",
            "submit": "回收",
        },
    ]
    assert session.get.call_count == 3
    assert all(
        call.kwargs["allow_redirects"] is False for call in session.post.call_args_list
    )


def test_auto_reclaim_defaults_off_and_has_one_saved_form_model():
    obj, _ = plugin([])
    assert obj._auto_reclaim is False
    form, defaults = obj.get_form()
    assert defaults["auto_reclaim"] is False
    assert (
        sum(
            node.get("props", {}).get("model") == "auto_reclaim"
            for node in _invite_nodes(form)
        )
        == 1
    )
    assert obj.get_state() is False and obj.get_service() == []


@pytest.mark.parametrize("enabled", [True, False])
def test_auto_reclaim_configuration_survives_save_and_reload(enabled):
    obj, _ = _invite_plugin()
    obj.init_plugin(
        {"cookie": "test=value", "auto_reclaim": enabled, "stop_current": True}
    )
    assert obj._auto_reclaim is enabled
    assert obj.config["auto_reclaim"] is enabled
    assert obj.config["stop_current"] is False
    restored = module.BaoziLottery()
    restored.init_plugin(dict(obj.config))
    assert restored._auto_reclaim is enabled
    assert restored._enabled is False


@pytest.mark.parametrize("draw_enabled", [True, False])
def test_auto_reclaim_does_not_register_independent_service(draw_enabled):
    obj, _ = _invite_plugin(enabled=draw_enabled, cron="15 10 * * *")
    services = {service["id"]: service for service in obj.get_service()}
    assert ("BaoziLottery" in services) is draw_enabled
    if draw_enabled:
        assert services["BaoziLottery"]["trigger"] == "15 10 * * *"
    assert "BaoziInviteReclaim" not in services
    assert obj.get_state() is draw_enabled
    assert obj._auto_reclaim is True


@pytest.mark.parametrize("bare_response", [True, False])
def test_read_invites_is_readonly_bounded_and_does_not_follow_redirects(bare_response):
    obj, session = _invite_plugin(auto_reclaim=False)
    session.get.side_effect = None
    session.get.return_value = (
        Response(text="<span>临时邀请：2 个</span>")
        if bare_response
        else _invite_response()
    )
    assert obj._read_invites(session) == 2
    session.get.assert_called_once()
    args, kwargs = session.get.call_args
    assert args == (obj.BASE + "/mybonus.php",)
    assert kwargs.get("timeout") and kwargs["allow_redirects"] is False
    session.post.assert_not_called()


@pytest.mark.parametrize(
    "response",
    [
        _invite_response(text="<html>login</html>"),
        _invite_response(text="<span>永久邀请：2 个</span>"),
        _invite_response(text="<span>临时邀请：2 个</span><span>临时邀请：3 个</span>"),
        _invite_response(status=500),
        _invite_response(status=302, location="login.php"),
        _invite_response(path="/login.php"),
        TimeoutError("offline timeout"),
    ],
)
def test_read_invites_wraps_parse_login_http_and_network_failures(response):
    obj, session = _invite_plugin()
    session.get.side_effect = [response]
    with pytest.raises(RuntimeError):
        obj._read_invites(session)
    session.get.assert_called_once()
    session.post.assert_not_called()


@pytest.mark.parametrize("auto_reclaim", [True, False])
def test_page_shows_only_four_kpis_without_reading_invites(auto_reclaim):
    obj, session = _invite_plugin(auto_reclaim=auto_reclaim)
    with (
        patch.object(obj, "_read_page", return_value=(100, 2200.0)),
        patch.object(obj, "_read_invites") as read_invites,
        patch.object(obj, "_reclaim_invites") as reclaim,
    ):
        page = obj.get_page()
    _assert_info_kpis(page)
    read_invites.assert_not_called()
    reclaim.assert_not_called()
    session.get.assert_not_called()
    session.post.assert_not_called()
    session.close.assert_called_once()


def test_page_balance_failure_preserves_history_without_reading_invites():
    obj, session = _invite_plugin(auto_reclaim=False)
    obj.save_data(
        "history",
        [
            {
                "time": "confirmed",
                "count": 1,
                "cost": 100,
                "magic": 0,
                "prizes": [["谢谢参与", 1]],
            }
        ],
    )
    before = dict(obj.data)
    with (
        patch.object(
            obj, "_read_page", side_effect=RuntimeError("balance unavailable")
        ),
        patch.object(obj, "_read_invites") as read_invites,
        patch.object(obj, "_reclaim_invites") as reclaim,
    ):
        page = obj.get_page()
    info = _assert_info_kpis(page)
    assert "获取失败" in str(info)
    assert obj.data == before
    read_invites.assert_not_called()
    reclaim.assert_not_called()
    session.get.assert_not_called()
    session.post.assert_not_called()
    session.close.assert_called_once()


def test_page_without_cookie_shows_only_four_kpis_and_skips_network():
    obj, session = _invite_plugin(auto_reclaim=False)
    obj.init_plugin({"auto_reclaim": False})
    obj._session.reset_mock()
    session.reset_mock()
    page = obj.get_page()
    _assert_info_kpis(page)
    obj._session.assert_not_called()
    session.get.assert_not_called()
    session.post.assert_not_called()
    session.close.assert_not_called()


def test_reclaim_zero_inventory_sends_no_mutating_request_or_wait():
    obj, session, events = _invite_site(0, [])
    result = obj._reclaim_invites(session, obj._run_generation)
    assert type(result) is int and result == 0
    assert events == [("inventory", 0)]
    obj._stop_requested.wait.assert_not_called()
    session.post.assert_not_called()


@pytest.mark.parametrize("interval, expected_wait", [(3, 10), (12, 12), (45, 45)])
def test_reclaim_reclaims_whenever_page_shows_inventory(interval, expected_wait):
    """页面上有临时邀请就继续回收，直到库存归零；不额外做提交后复核。"""
    obj, session, events = _invite_site(3, [2, 1, 0], interval=interval)
    waits = []
    obj._stop_requested.wait.side_effect = lambda seconds: (
        waits.append(seconds) or False
    )

    result = obj._reclaim_invites(session, obj._run_generation)

    assert result == 3
    assert [event[:2] for event in events] == [
        ("inventory", 3),
        ("reclaim", 3),
        ("inventory", 2),
        ("reclaim", 2),
        ("inventory", 1),
        ("reclaim", 1),
        ("inventory", 0),
    ]
    assert session.post.call_count == 3
    # 每次提交前只等一个间隔，间隔取最小 30 秒与配置值中的较大者。
    assert waits == [expected_wait, expected_wait, expected_wait]
    assert obj.get_data("history") is None and obj.get_data("pending") is None


@pytest.mark.parametrize("before, after", [(2, 2), (2, 3)])
def test_reclaim_pauses_after_repeated_no_effect_without_aborting_run(before, after):
    """提交返回正常但库存没降：只暂停本轮回收，不抛错、不中断抽奖。"""
    obj, session, _events = _invite_site(before, [after] * 3)
    limit = obj.RECLAIM_MAX_NO_EFFECT

    result = obj._reclaim_invites(session, obj._run_generation)

    assert result == 0
    assert session.post.call_count == limit
    assert session.get.call_count == limit + 1


@pytest.mark.parametrize(
    "before, changes, expected",
    [
        (3, [0], 1),
        (3, [1, 0], 2),
    ],
)
def test_reclaim_counts_only_own_posts_when_stock_drop_is_larger(
    before, changes, expected
):
    """一次提交只确认一个；额外下降可能来自用户回收或邀请到期，不归给插件。"""
    obj, session, events = _invite_site(before, changes)

    result = obj._reclaim_invites(session, obj._run_generation)

    assert result == expected
    assert [event[:2] for event in events][:3] == [
        ("inventory", before),
        ("reclaim", before),
        ("inventory", changes[0]),
    ]


@pytest.mark.parametrize(
    "failure", [TimeoutError("submit timeout"), _invite_response(status=500)]
)
def test_reclaim_submission_failure_pauses_without_raising(failure):
    """提交网络异常或非预期状态码只暂停本轮回收，已回收数量如实保留。"""
    obj, session, events = _invite_site(2, [failure])

    result = obj._reclaim_invites(session, obj._run_generation)

    assert result == 0
    assert [event[0] for event in events] == ["inventory", "reclaim"]
    session.post.assert_called_once()


@pytest.mark.parametrize(
    "failure",
    [
        _invite_response(status=302, location="login.php"),
        _invite_response(status=200, path="/login.php"),
    ],
)
def test_reclaim_login_loss_still_aborts_round(failure):
    """登录失效属于必须停手的信号，本轮回收明确中止。"""
    obj, session, events = _invite_site(2, [failure])

    with pytest.raises(RuntimeError, match="登录失效"):
        obj._reclaim_invites(session, obj._run_generation)

    assert [event[0] for event in events] == ["inventory", "reclaim"]
    session.post.assert_called_once()


def test_reclaim_inventory_read_failure_keeps_confirmed_count():
    """回收途中读不到库存：保留已确认数量并暂停，不重复提交。"""
    obj, session = _invite_plugin()
    session.get.side_effect = [_invite_response(2), TimeoutError("inventory timeout")]
    session.post.side_effect = None
    session.post.return_value = _invite_response(text="")

    result = obj._reclaim_invites(session, obj._run_generation)

    assert result == 0
    session.post.assert_called_once()
    assert session.get.call_count == 2


def test_reclaim_initial_inventory_unavailable_is_recoverable():
    """首次读取失败归类为可恢复，由上层冷却后重试。"""
    obj, session = _invite_plugin()
    session.get.side_effect = [_invite_response(text="unrecognized inventory")]
    session.post.side_effect = None

    with pytest.raises(module._InviteInventoryUnavailable):
        obj._reclaim_invites(session, obj._run_generation)

    session.post.assert_not_called()


def test_reclaim_stops_at_zero_without_extra_post():
    obj, session, events = _invite_site(1, [0])

    assert obj._reclaim_invites(session, obj._run_generation) == 1
    assert session.post.call_count == 1
    assert [event[:2] for event in events] == [
        ("inventory", 1),
        ("reclaim", 1),
        ("inventory", 0),
    ]


def test_reclaim_safety_cap_limits_posts_per_round():
    obj, session, events = _invite_site(4, [3, 2, 1, 0])
    assert obj.MAX_RECLAIM == 100
    obj.MAX_RECLAIM = 2

    result = obj._reclaim_invites(session, obj._run_generation)

    assert result == 2
    assert session.post.call_count == 2
    assert len([event for event in events if event[0] == "reclaim"]) == 2


def _invite_control(obj, action):
    if action == "stop":
        assert obj._stop_run()["success"]
    elif action == "reload":
        obj.init_plugin({"cookie": "test=value", "auto_reclaim": True})
    elif action == "generation":
        obj._run_generation += 1
    elif action == "disable":
        obj._auto_reclaim = False
    else:
        assert action == "stop_service"
        obj.stop_service()


@pytest.mark.parametrize(
    "action", ["stop", "reload", "generation", "disable", "stop_service"]
)
@pytest.mark.parametrize("boundary", ["before_read", "after_read", "wait"])
def test_reclaim_control_boundaries_prevent_next_mutating_post(action, boundary):
    obj, session, events = _invite_site(2, [1, 0])
    generation = obj._run_generation
    original_get = session.get.side_effect

    def get(url, **kwargs):
        response = original_get(url, **kwargs)
        if boundary == "after_read" and events == [("inventory", 2)]:
            _invite_control(obj, action)
        return response

    def wait(seconds):
        assert seconds >= 3
        _invite_control(obj, action)
        return obj._stop_requested.is_set()

    session.get.side_effect = get
    obj._stop_requested.wait.side_effect = wait
    obj._lock.acquire()
    try:
        if boundary == "before_read":
            _invite_control(obj, action)
        result = obj._reclaim_invites(session, generation)
    finally:
        obj._lock.release()
    # 新逻辑不再有提交后复核等待：wait 边界发生在第二次读取前，
    # 此时已完成 1 次提交但尚未确认生效，因此回收数为 0、提交数为 1。
    assert type(result) is int and result == 0
    expected_posts = int(boundary == "wait")
    assert len([event for event in events if event[0] == "reclaim"]) == expected_posts
    if boundary == "before_read":
        session.get.assert_not_called()
    assert session.post.call_count == expected_posts


@pytest.mark.parametrize("action", ["stop", "reload", "disable", "stop_service"])
def test_reclaim_submission_lock_serializes_inflight_post_with_control(action):
    obj, session, events = _invite_site(1, [0])
    generation = obj._run_generation
    entered, release, requested, finished = (threading.Event() for _ in range(4))
    original_post = session.post.side_effect

    def post(url, **kwargs):
        entered.set()
        if not release.wait(5):
            raise RuntimeError("test reclaim was not released")
        return original_post(url, **kwargs)

    def control():
        requested.set()
        try:
            if action == "disable":
                obj.init_plugin({"cookie": "test=value", "auto_reclaim": False})
            else:
                _invite_control(obj, action)
        finally:
            finished.set()

    session.post.side_effect = post
    obj._lock.acquire()
    with ThreadPoolExecutor(max_workers=2) as pool:
        submitter = pool.submit(obj._reclaim_invites, session, generation)
        controller = None
        try:
            assert entered.wait(5)
            controller = pool.submit(control)
            assert requested.wait(5)
            assert not finished.wait(0.05)
        finally:
            release.set()
            try:
                result = submitter.result(timeout=5)
                if controller is not None:
                    controller.result(timeout=5)
            finally:
                obj._lock.release()
    # 控制请求在提交锁外等待，提交完成后才生效；此时该笔尚未被页面确认，
    # 因此回收计数为 0 或 1 都合法，关键是只提交了一次且控制已收敛。
    assert type(result) is int and result in (0, 1) and finished.is_set()
    assert session.post.call_count == 1
    assert len([event for event in events if event[0] == "reclaim"]) == 1
    assert obj._reclaim_invites(session, generation) == 0
    assert len([event for event in events if event[0] == "reclaim"]) == 1


@pytest.mark.parametrize("stopped", [True, False])
def test_reclaim_scheduler_compatibility_entrypoint_never_creates_session(stopped):
    obj, session = _invite_plugin(auto_reclaim=stopped)
    if stopped:
        obj._stop_requested.set()
    result = obj._run_reclaim_scheduled()
    assert isinstance(result, tuple) and len(result) == 2
    assert result[0] is False and "已停用" in result[1]
    obj._session.assert_not_called()
    session.get.assert_not_called()
    session.post.assert_not_called()
    assert not obj._lock.locked()


def test_reclaim_scheduler_compatibility_entrypoint_stays_idle_without_draw():
    obj, session, _ = _invite_site(1, [0], enabled=False)
    result = obj._run_reclaim_scheduled()
    assert result == (False, "独立邀请回收任务已停用，仅在抽奖运行期间检查")
    obj._session.assert_not_called()
    session.get.assert_not_called()
    session.post.assert_not_called()
    assert not obj._lock.locked()


def test_running_draw_does_not_leave_a_reclaim_scheduler_behind():
    obj, _ = _invite_plugin(enabled=True)
    services = {service["id"]: service for service in obj.get_service()}
    assert list(services) == ["BaoziLottery"]
    assert obj._run_reclaim_scheduled() == (
        False,
        "独立邀请回收任务已停用，仅在抽奖运行期间检查",
    )


def test_disabled_auto_reclaim_does_not_run_during_confirmed_draw():
    obj, session = _invite_plugin(auto_reclaim=False)
    session.post.side_effect = [
        Response(payload={"ret": 0, "data": {"prize_text": "谢谢参与"}})
    ]
    with (
        patch.object(obj, "_read_page", return_value=(100, 2200.0)),
        patch.object(obj, "_reclaim_invites") as reclaim,
    ):
        result = obj._run()
    assert result["success"] and result["count"] == 1
    reclaim.assert_not_called()
    assert session.post.call_count == 1
    session.get.assert_not_called()


@pytest.mark.parametrize(
    "failure, expected",
    [
        ("timeout", 1),
        ("http", 1),
        ("read", 1),
    ],
)
def test_run_notification_preserves_partial_invite_reclaims(failure, expected):
    """回收中断时结算只累计页面已确认下降的数量，且不重发未知请求。"""
    obj, session = _invite_plugin(count=1, mode="single")
    snapshots = [_invite_response(2), _invite_response(1)]
    if failure == "read":
        snapshots.append(TimeoutError("inventory failed"))
    session.get.side_effect = snapshots
    if failure == "timeout":
        outcome = TimeoutError("response lost")
    elif failure == "http":
        outcome = _invite_response(status=500)
    else:
        outcome = _invite_response()
    session.post.side_effect = [
        _invite_response(),
        outcome,
        Response(payload={"ret": 0, "data": {"prize_text": "谢谢参与"}}),
    ]
    with patch.object(obj, "_read_page", return_value=(100, 2200.0)):
        result = obj._run()
    assert result["success"] and result["count"] == 1
    settlement = obj.messages[-1]["text"]
    # 新逻辑以页面库存下降作为唯一凭据：中断前已确认的下降必须如实保留，
    # 结算不得把它们算成 0，也不得把未确认的提交算成成功。
    assert f"回收{expected}个" in settlement
    assert "暂停" in settlement or "重试" in settlement
    assert "清信：未启用" in settlement
    assert obj.get_data("pending") is None
    assert not obj._lock.locked()


@pytest.mark.parametrize("available", [True, False])
def test_run_notification_reports_zero_invites_or_inventory_read_failure(available):
    """
    结算区分零库存与读取失败，失败检查不会被报成成功回收。
    """
    obj, session = _invite_plugin(count=1, mode="single")
    session.get.side_effect = (
        [_invite_response(0), _invite_response(0)]
        if available
        else [TimeoutError("offline")]
    )
    session.post.side_effect = [
        Response(payload={"ret": 0, "data": {"prize_text": "谢谢参与"}})
    ]
    with (
        patch.object(obj, "_read_page", return_value=(100, 2200.0)),
        patch.object(module.time, "monotonic", return_value=0),
    ):
        result = obj._run()
    assert result["success"]
    text = obj.messages[-1]["text"]
    if available:
        assert "已回收 0 个" in text and "重试" not in text
    else:
        assert "回收0个·重试" in text
    assert session.post.call_count == 1


@pytest.mark.parametrize("deleted", [0, 4])
def test_run_notification_includes_completed_mail_cleanup(deleted):
    """
    邮件清理后发送单条结算，成功数量包含零封结果。
    """
    obj, _ = plugin(
        [Response(payload={"ret": 0, "data": {"prize_text": "魔力 5"}})],
        clean_mail=True,
    )

    def cleanup(_):
        assert not obj.messages
        return deleted

    with patch.object(obj, "_clean_messages", side_effect=cleanup):
        result = obj._run()
    assert result["success"] and len(obj.messages) == 1
    assert f"清信：已清理 {deleted} 封" in obj.messages[0]["text"]


def test_run_rechecks_invites_after_every_confirmed_single_draw():
    obj, session = _invite_plugin(count=11, mode="single")
    session.post.side_effect = [
        Response(payload={"ret": 0, "data": {"prize_text": "谢谢参与"}})
    ] * 11
    checkpoints = []

    def reclaim(current_session, generation):
        assert current_session is session and generation == obj._run_generation
        checkpoints.append(sum(row["count"] for row in obj.get_data("history") or []))
        return 0

    with (
        patch.object(obj, "_read_page", return_value=(100, 2200.0)),
        patch.object(obj, "_reclaim_invites", side_effect=reclaim),
    ):
        result = obj._run()
    assert result == {"success": True, "message": "已完成", "count": 11}
    assert checkpoints == list(range(12))
    assert session.post.call_count == 11


def test_run_reclaims_temporary_invite_immediately_before_next_draw():
    obj, session = _invite_plugin(count=3, mode="single")
    session.post.side_effect = [
        Response(payload={"ret": 0, "data": {"prize_text": "谢谢参与"}}),
        Response(payload={"ret": 0, "data": {"prize_text": "临时邀请"}}),
        Response(payload={"ret": 0, "data": {"prize_text": "谢谢参与"}}),
    ]
    checkpoints = []

    def reclaim(current_session, generation):
        assert current_session is session and generation == obj._run_generation
        checkpoints.append(sum(row["count"] for row in obj.get_data("history") or []))
        return 0

    with (
        patch.object(obj, "_read_page", return_value=(100, 2200.0)),
        patch.object(obj, "_reclaim_invites", side_effect=reclaim),
    ):
        result = obj._run()
    assert result["success"] and result["count"] == 3
    assert checkpoints == [0, 1, 2, 3]
    assert session.post.call_count == 3


def test_run_rechecks_after_each_confirmed_bulk_ten_draw():
    obj, session = _invite_plugin(count=20, mode="bulk")
    session.post.side_effect = [
        Response(payload={"ret": 0, "data": {"prize_text": "10次 谢谢参与"}}),
        Response(payload={"ret": 0, "data": {"prize_text": "10次 谢谢参与"}}),
    ]
    checkpoints = []

    def reclaim(current_session, generation):
        assert current_session is session and generation == obj._run_generation
        checkpoints.append(sum(row["count"] for row in obj.get_data("history") or []))
        return 0

    with (
        patch.object(obj, "_read_page", return_value=(100, 2200.0)),
        patch.object(obj, "_reclaim_invites", side_effect=reclaim),
    ):
        result = obj._run()
    assert result["success"] and result["count"] == 20
    assert checkpoints == [0, 10, 20]
    assert session.post.call_count == 2


def test_run_reclaims_before_balance_and_after_each_confirmed_ledger():
    obj, session = _invite_plugin(count=2, mode="single")
    session.post.side_effect = [
        Response(payload={"ret": 0, "data": {"prize_text": "临时邀请"}})
    ] * 2
    events = []

    def balance(_):
        events.append("balance")
        return 100, 2200.0

    def reclaim(current_session, generation):
        assert current_session is session and generation == obj._run_generation
        assert obj._lock.locked() and obj.get_data("pending") is None
        confirmed = sum(row["count"] for row in obj.get_data("history") or [])
        assert session.post.call_count == confirmed
        events.append(("reclaim", confirmed))
        return int(confirmed > 0)

    with (
        patch.object(obj, "_read_page", side_effect=balance),
        patch.object(obj, "_reclaim_invites", side_effect=reclaim),
    ):
        result = obj._run()
    assert result["success"] and result["count"] == 2
    assert events[:2] == [("reclaim", 0), "balance"]
    assert [event for event in events if isinstance(event, tuple)] == [
        ("reclaim", 0),
        ("reclaim", 1),
        ("reclaim", 2),
    ]
    assert sum(row["cost"] for row in obj.get_data("history")) == 200
    assert obj.get_data("pending") is None
    assert session.post.call_count == 2
    assert "回收：已回收 2 个" in obj.messages[-1]["text"]


def test_run_reclaims_confirmed_invite_prize_before_grand_prize_stop():
    obj, session = _invite_plugin(
        count=2,
        mode="single",
        grand_stop=True,
        notify_interval=1,
        big_prize_keywords="临时邀请",
    )
    session.post.side_effect = [
        Response(payload={"ret": 0, "data": {"prize_text": "临时邀请"}})
    ]
    confirmed_at_reclaim = []

    def reclaim(current_session, generation):
        assert current_session is session and generation == obj._run_generation
        assert obj.get_data("pending") is None
        history = obj.get_data("history") or []
        confirmed_at_reclaim.append(sum(row["count"] for row in history))
        if history:
            assert history[0]["prizes"] == [["临时邀请", 1]]
            assert not any("命中大奖" in message["title"] for message in obj.messages)
        return int(bool(history))

    def balance(_):
        return 100, 27200.0 if confirmed_at_reclaim == [0, 1] else 2200.0

    with (
        patch.object(obj, "_read_page", side_effect=balance) as read_page,
        patch.object(obj, "_reclaim_invites", side_effect=reclaim),
    ):
        result = obj._run()
    assert result["count"] == 1 and "大奖" in result["message"]
    assert confirmed_at_reclaim == [0, 1]
    assert session.post.call_count == 1 and obj.get_data("pending") is None
    assert obj.get_data("history")[0]["cost"] == 100
    assert read_page.call_count == 4
    progress, jackpot, settlement = obj.messages
    assert "运行播报" in progress["title"] and "命中大奖" in jackpot["title"]
    assert "回收：已回收 1 个" in progress["text"]
    for message in (progress, jackpot, settlement):
        assert "27200 魔力" in message["text"]


@pytest.mark.parametrize("failure_phase", ["initial", "after_confirmed_draw"])
def test_run_reclaim_unconfirmed_result_disables_retry_for_round_and_preserves_draw_ledger(
    failure_phase,
):
    target_count = 2 if failure_phase == "initial" else 10
    obj, session = _invite_plugin(count=target_count, mode="single")
    session.post.side_effect = [
        Response(payload={"ret": 0, "data": {"prize_text": "魔力 5"}})
    ] * target_count
    calls = []

    def reclaim(current_session, generation):
        assert current_session is session and generation == obj._run_generation
        assert obj.get_data("pending") is None
        calls.append(sum(row["count"] for row in obj.get_data("history") or []))
        if failure_phase == "initial" or calls[-1] == 10:
            raise RuntimeError("offline reclaim failed")
        return 0

    with (
        patch.object(obj, "_read_page", return_value=(100, 2200.0)),
        patch.object(obj, "_reclaim_invites", side_effect=reclaim),
    ):
        result = obj._run()
    assert result["success"] and result["count"] == target_count
    assert calls == ([0] if failure_phase == "initial" else list(range(11)))
    assert session.post.call_count == target_count and obj.get_data("pending") is None
    history = obj.get_data("history")
    assert (
        len(history) == target_count
        and sum(row["cost"] for row in history) == target_count * 100
    )
    assert sum(row["magic"] for row in history) == target_count * 5
    assert (
        f"消耗：{module.format_magic(target_count * 100)} 魔力"
        in obj.messages[-1]["text"]
    )
    assert (
        f"盈亏：-{module.format_magic(target_count * 95)} 魔力"
        in obj.messages[-1]["text"]
    )
    assert "暂停·回收" in obj.messages[-1]["text"]


def test_reclaim_read_failure_after_submit_is_not_inventory_unavailable():
    """首次读取成功并提交后读取失败，属于结果未知，不应归类为可恢复的首次读取失败。"""
    obj, session = _invite_plugin()
    session.get.side_effect = [_invite_response(1), TimeoutError("offline")]
    session.post.side_effect = None
    session.post.return_value = _invite_response(text="")

    result = obj._reclaim_invites(session, obj._run_generation)

    assert result == 0
    session.post.assert_called_once()
    assert session.get.call_count == 2


def test_run_reclaims_four_invite_wins_after_initial_read_failure_immediately(caplog):
    obj, session, events = _invite_site(0, [3, 2, 1, 0], count=4, mode="single")
    clock = [0.0]
    inventory = [0]
    reads = []

    def get(url, **kwargs):
        assert url == obj.BASE + "/mybonus.php"
        assert kwargs["allow_redirects"] is False
        reads.append(clock[0])
        if len(reads) == 1:
            raise TimeoutError("initial read failed")
        return _invite_response(inventory[0])

    def post(url, **kwargs):
        assert obj._lock.locked()
        if url == obj.BASE + "/mybonus.php?action=exchange":
            assert kwargs["data"] == {
                "option": "15",
                "invite_type": "temporary",
                "submit": "回收",
            }
            assert kwargs["allow_redirects"] is False
            events.append(("reclaim", inventory[0], clock[0]))
            inventory[0] -= 1
            return _invite_response(text="")
        assert url == obj.BASE + "/plugin/lucky-draw"
        inventory[0] += 1
        clock[0] += 15
        return Response(payload={"ret": 0, "data": {"prize_text": "临时邀请"}})

    session.get.side_effect = get
    session.post.side_effect = post
    with (
        caplog.at_level(logging.INFO, logger="baozi-test"),
        patch.object(module.time, "monotonic", side_effect=lambda: clock[0]),
        patch.object(obj, "_read_page", return_value=(100, 2200.0)),
    ):
        result = obj._run()
    assert result["success"] and result["count"] == 4
    assert reads == [0, 15, 15, 30, 30, 45, 45, 60, 60]
    assert inventory[0] == 0 and len(events) == 4
    assert all(event[0] == "reclaim" for event in events)
    assert sum(row["count"] for row in obj.get_data("history")) == 4
    assert obj.get_data("pending") is None
    assert "60 秒后重新检查" in caplog.text
    assert "库存检查已恢复" in caplog.text
    assert "定时邀请检查跳过" not in caplog.text
    assert "本轮 1 个，当前剩余 0 个" in caplog.text
    assert "回收：已回收 4 个" in obj.messages[-1]["text"]


def test_run_repeated_read_failures_observe_cooldown_and_eventually_recover(caplog):
    obj, session = _invite_plugin(count=5, mode="single")
    clock = [0.0]
    reads = []

    def get(url, **kwargs):
        assert url == obj.BASE + "/mybonus.php"
        reads.append(clock[0])
        if len(reads) <= 2:
            raise TimeoutError("offline")
        return _invite_response(0)

    def post(*args, **kwargs):
        clock[0] += 30
        return Response(payload={"ret": 0, "data": {"prize_text": "谢谢参与"}})

    session.get.side_effect = get
    session.post.side_effect = post
    with (
        caplog.at_level(logging.INFO, logger="baozi-test"),
        patch.object(module.time, "monotonic", side_effect=lambda: clock[0]),
        patch.object(obj, "_read_page", return_value=(100, 2200.0)),
    ):
        result = obj._run()
    assert result["success"] and result["count"] == 5
    assert reads == [0, 60, 120, 150]
    assert caplog.text.count("60 秒后重新检查") == 2
    assert caplog.text.count("库存检查已恢复") == 1
    assert "无需回收" in caplog.text


@pytest.mark.parametrize(
    "action", ["stop", "reload", "generation", "disable", "stop_service"]
)
def test_read_failure_cooldown_respects_control_before_recovery(action):
    obj, session = _invite_plugin(count=2, mode="single")
    clock = [0.0]
    session.get.side_effect = TimeoutError("initial inventory failure")

    def post(*args, **kwargs):
        _invite_control(obj, action)
        clock[0] = 60
        return Response(payload={"ret": 0, "data": {"prize_text": "临时邀请"}})

    session.post.side_effect = post
    with (
        patch.object(module.time, "monotonic", side_effect=lambda: clock[0]),
        patch.object(obj, "_read_page", return_value=(100, 2200.0)),
    ):
        obj._run()
    session.get.assert_called_once()
    assert obj.get_data("pending") is None


def test_reclaim_configuration_and_scheduler_skips_are_logged_without_cookie(caplog):
    obj, _ = _invite_plugin()
    with caplog.at_level(logging.INFO, logger="baozi-test"):
        obj.init_plugin({"cookie": "secret=never-log-this", "auto_reclaim": False})
        assert not obj._run_reclaim_scheduled()[0]
        obj.init_plugin({"cookie": "secret=never-log-this", "auto_reclaim": True})
        obj._stop_requested.set()
        assert not obj._run_reclaim_scheduled()[0]
    assert "自动回收配置：关闭" in caplog.text
    assert "自动回收配置：开启" in caplog.text
    assert "定时邀请检查跳过" not in caplog.text
    assert "secret" not in caplog.text


@pytest.mark.parametrize("failure_key", ["history", "pending"])
def test_run_does_not_reclaim_after_uncommitted_draw_ledger(failure_key):
    obj, session = _invite_plugin(count=2, mode="single")
    session.post.side_effect = [
        Response(payload={"ret": 0, "data": {"prize_text": "临时邀请"}})
    ]
    original_write = obj._write

    def write(key, value):
        if key == failure_key and (key == "history" or value is None):
            raise RuntimeError("offline storage failure")
        original_write(key, value)

    obj._write = write
    with (
        patch.object(obj, "_read_page", return_value=(100, 2200.0)),
        patch.object(obj, "_reclaim_invites", return_value=0) as reclaim,
    ):
        result = obj._run()
    assert not result["success"] and result["count"] == 1
    assert "保存失败" in result["message"] and obj.get_data("pending")
    reclaim.assert_called_once()
    assert session.post.call_count == 1


def _page_section(page, title):
    return next(
        node
        for node in _invite_nodes(page)
        if node.get("component") == "VCard"
        and any(
            child.get("component") == "VCardTitle" and child.get("text") == title
            for child in node.get("content", [])
        )
    )


def _page_table_rows(card):
    table = next(
        node for node in _invite_nodes(card) if node.get("component") == "VTable"
    )
    return [
        [cell.get("text") for cell in row["content"]]
        for row in table["content"][1]["content"]
    ]


def test_page_empty_state_is_serializable_and_makes_no_site_request():
    obj, session = _invite_plugin()
    obj.init_plugin({})
    before = dict(obj.data)
    page = obj.get_page()
    _assert_info_kpis(page)
    assert obj.data == before
    obj._session.assert_not_called()
    session.get.assert_not_called()
    session.post.assert_not_called()
    titles = [
        node["text"]
        for node in _invite_nodes(page)
        if node.get("component") == "VCardTitle"
    ]
    assert titles == [
        "🎰 我的抽奖信息",
        "🏆 奖品总览",
        "🎯 今日抽奖命中明细",
        "🎯 历史抽奖命中明细",
        "📋 运行记录（最近 20 条）",
    ]
    assert "今日及历史统计独立累计" in json.dumps(page, ensure_ascii=False)
    assert "已清理的旧记录无法恢复" in json.dumps(page, ensure_ascii=False)
    assert "状态：就绪" in str(page)
    assert not any(
        node.get("component") == "VApexChart" for node in _invite_nodes(page)
    )
    for title in ("🎯 今日抽奖命中明细", "🎯 历史抽奖命中明细"):
        card = _page_section(page, title)
        assert "暂无中奖记录" in str(card) and "盈亏率 +0.0%" in str(card)
        assert _page_table_rows(card) == [["暂无记录"]]
    assert _page_table_rows(_page_section(page, "📋 运行记录（最近 20 条）")) == [
        ["暂无记录"]
    ]


def test_page_separates_today_from_saved_history_and_excludes_unknown_results():
    obj, session = _invite_plugin()
    now = module.datetime(2026, 12, 1, 12, 0)
    obj.save_data(
        "history",
        [
            {
                "time": "2026-11-30T23:59:59",
                "count": 4,
                "cost": 400,
                "magic": 50,
                "prizes": [["魔力 50", 1], ["临时邀请", 1], ["谢谢参与", 2]],
            },
            {
                "time": "2026-12-01T00:00:00",
                "count": 4,
                "cost": 400,
                "magic": 300,
                "prizes": [["魔力 100", 3], ["谢谢参与", 1]],
            },
            {
                "time": "2026-12-01T11:00:00",
                "count": 2,
                "cost": 0,
                "magic": 0,
                "prizes": [["临时邀请", 1], ["限量纪念勋章", 1]],
            },
        ],
    )
    obj.save_data("pending", {"time": "2026-12-01T11:59:00", "count": 10, "cost": 100})
    obj.save_data(
        "unknown_history", [{"time": "2026-12-01T11:58:00", "count": 10, "cost": 100}]
    )
    before = dict(obj.data)
    with (
        patch.object(module, "datetime", wraps=module.datetime) as clock,
        patch.object(obj, "_read_page", return_value=(100, 1493810.25)),
        patch.object(obj, "_read_invites", return_value=7) as read_invites,
        patch.object(obj, "_reclaim_invites") as reclaim,
    ):
        clock.now.return_value = now
        page = obj.get_page()
    assert obj.data == before
    reclaim.assert_not_called()
    read_invites.assert_not_called()
    session.get.assert_not_called()
    session.post.assert_not_called()
    session.close.assert_called_once()
    assert page[0]["component"] == "VAlert" and "待核对请求" in page[0]["props"]["text"]
    assert "未知奖品不计入统计" in page[0]["props"]["text"]
    info = _page_section(page, "🎰 我的抽奖信息")
    _assert_info_kpis(page)
    assert "1,493,810.25" in str(info) and "状态：结果待核对" in str(info)
    assert "盈亏率 -25.0%" in str(info) and "-450" in str(info)
    for title, expected, pnl in [
        (
            "🎯 今日抽奖命中明细",
            {"魔力 100": 3, "临时邀请": 1, "限量纪念勋章": 1},
            "-100",
        ),
        (
            "🎯 历史抽奖命中明细",
            {"魔力 50": 1, "临时邀请": 2, "魔力 100": 3, "限量纪念勋章": 1},
            "-450",
        ),
    ]:
        card = _page_section(page, title)
        chart = next(
            node["props"]
            for node in _invite_nodes(card)
            if node.get("component") == "VApexChart"
        )
        assert dict(zip(chart["options"]["labels"], chart["series"])) == expected
        assert chart["options"]["chart"]["type"] == "donut"
        assert any(
            node.get("text") == pnl
            and "text-error" in node.get("props", {}).get("class", "")
            for node in _invite_nodes(card)
        )
        expected_wins = sum(expected.values())
        assert _page_table_rows(card) == [
            [name, str(count), f"{count / expected_wins * 100:.1f}%"]
            for name, count in expected.items()
        ]
    assert "60.0%" in str(_page_section(page, "🎯 今日抽奖命中明细"))
    assert "谢谢参与 3 次" in str(_page_section(page, "🎯 历史抽奖命中明细"))


def test_page_overview_keeps_baozi_prize_categories_and_units():
    obj, _ = plugin([], cookie="")
    obj.save_data(
        "history",
        [
            {
                "count": 12,
                "cost": 1200,
                "magic": 0,
                "prizes": [
                    ["临时邀请", 2],
                    ["永久邀请", 1],
                    ["彩虹ID 7天", 2],
                    ["VIP 30天", 1],
                    ["勋章", 1],
                    ["改名卡", 1],
                    ["补签卡", 1],
                    ["上传量 1.5 GB", 1],
                    ["上传量奖励", 1],
                    ["神秘奖品", 1],
                ],
            }
        ],
    )
    page = obj.get_page()
    overview = _page_section(page, "🏆 奖品总览")
    values = {}
    for node in _invite_nodes(overview):
        if node.get("component") != "VCardText":
            continue
        spans = [
            child["text"]
            for child in node.get("content", [])
            if child.get("component") == "span"
        ]
        if len(spans) == 2:
            values[spans[1]] = spans[0]
    assert values == {
        "临时邀请": "2 次",
        "其他邀请": "1 次",
        "彩虹 ID": "14 天",
        "VIP": "1 次",
        "勋章": "1 次",
        "改名卡": "1 次",
        "补签卡": "1 次",
        "上传量": "1.5 GB",
        "其他奖品": "1 次",
    }
    assert "另有 1 次未识别容量" in str(overview)
    assert "神秘奖品" in str(_page_section(page, "🎯 历史抽奖命中明细"))


@pytest.mark.parametrize(
    "cost,magic,expected,color",
    [
        (100, 1000.25, "+900.25 / +900.2%", "success"),
        (100, 0, "-100 / -100.0%", "error"),
        (0, 50, "+50 / +0.0%", "success"),
    ],
)
def test_page_run_records_show_signed_profit_and_safe_zero_cost_rate(
    cost, magic, expected, color
):
    obj, _ = plugin([], cookie="")
    obj.save_data(
        "history",
        [
            {
                "time": "record",
                "count": 1,
                "cost": cost,
                "magic": magic,
                "prizes": [["魔力 50", 1]],
            }
        ],
    )
    card = _page_section(obj.get_page(), "📋 运行记录（最近 20 条）")
    assert _page_table_rows(card) == [
        [
            "record",
            "1",
            module.format_magic(cost),
            module.format_magic(magic),
            expected,
            "魔力 50 ×1",
        ]
    ]
    assert any(
        node.get("text") == expected
        and f"text-{color}" in node.get("props", {}).get("class", "")
        for node in _invite_nodes(card)
    )


def test_page_run_records_keep_latest_twenty_and_wrap_long_prize_names():
    obj, _ = plugin([], cookie="")
    long_name = "限量纪念勋章" * 30
    obj.save_data(
        "history",
        [
            {
                "time": f"record-{index:02}",
                "count": 1,
                "cost": 100,
                "magic": 0,
                "prizes": [[long_name, 1]],
            }
            for index in range(25)
        ],
    )
    page = obj.get_page()
    card = _page_section(page, "📋 运行记录（最近 20 条）")
    rows = _page_table_rows(card)
    assert [row[0] for row in rows] == [
        f"record-{index:02}" for index in range(24, 4, -1)
    ]
    assert all(row[-1] == long_name + " ×1" for row in rows)
    assert any(
        node.get("props", {}).get("style") == "overflow-x:auto"
        for node in _invite_nodes(card)
    )
    assert all(
        "text-wrap" in node["props"]["class"]
        for node in _invite_nodes(card)
        if node.get("component") == "td" and node.get("text") == long_name + " ×1"
    )
    details = [
        node
        for node in _invite_nodes(page)
        if node.get("component") == "VCol" and node.get("props", {}).get("md") == 6
    ]
    assert len(details) == 2 and all(node["props"]["cols"] == 12 for node in details)


def _detail_metrics(card):
    return {
        node["content"][0]["text"]: node["content"][1]["text"]
        for node in _invite_nodes(card)
        if node.get("component") == "VCol" and node.get("props", {}).get("md") == 4
    }


@pytest.mark.parametrize("bulk", [False, True])
def test_statistics_accumulate_beyond_recent_history_and_survive_restart(bulk):
    draw_count = 10 if bulk else 1
    first_prize = "1次 临时邀请<br>9次 魔力 5" if bulk else "临时邀请"
    other_prize = "10次 魔力 5" if bulk else "魔力 5"
    responses = [
        Response(payload={"ret": 0, "data": {"prize_text": name}})
        for name in [first_prize] + [other_prize] * 204
    ]
    obj, session = plugin(
        responses, count=205 * draw_count, mode="bulk" if bulk else "single"
    )
    with patch.object(module, "datetime", wraps=module.datetime) as clock:
        clock.now.return_value = module.datetime(2026, 12, 1, 12, 0)
        result = obj._run()
        assert result["success"] and result["count"] == 205 * draw_count
        assert len(session.posts) == 205 and len(obj.get_data("history")) == 200
        assert all(
            row["prizes"] == [["魔力 5", draw_count]] for row in obj.get_data("history")
        )
        assert obj.get_data("statistics")["last_sequence"] == 205
        obj.init_plugin({})
        before = dict(obj.data)
        page = obj.get_page()
        assert obj.data == before
        for title in ("🎯 今日抽奖命中明细", "🎯 历史抽奖命中明细"):
            card = _page_section(page, title)
            metrics = _detail_metrics(card)
            assert metrics["轮次"] == "205"
            assert metrics["抽奖"] == module.format_magic(205 * draw_count)
            assert metrics["消耗魔力"] == module.format_magic(205 * draw_count * 100)
            assert metrics["获得魔力"] == module.format_magic(
                (205 * draw_count - 1) * 5
            )
            assert metrics["魔力盈亏"] == module.format_magic(
                (205 * draw_count - 1) * 5 - 205 * draw_count * 100
            )
            assert metrics["中奖次数"] == module.format_magic(205 * draw_count)
            rows = {row[0]: row[1] for row in _page_table_rows(card)}
            assert rows == {
                "临时邀请": "1",
                "魔力 5": module.format_magic(205 * draw_count - 1),
            }

        restarted, restarted_session = plugin(
            [Response(payload={"ret": 0, "data": {"prize_text": other_prize}})],
            count=draw_count,
            mode="bulk" if bulk else "single",
        )
        restarted.data = dict(obj.data)
        result = restarted._run()
        assert result["success"] and len(restarted_session.posts) == 1
        totals = restarted.get_data("statistics")["total"]
        assert totals["rounds"] == 206 and totals["count"] == 206 * draw_count
        assert totals["prizes"] == {"临时邀请": 1, "魔力 5": 206 * draw_count - 1}
        assert len(restarted.get_data("history")) == 200


def test_statistics_import_legacy_history_once_and_keep_days_after_eviction():
    responses = [
        Response(payload={"ret": 0, "data": {"prize_text": "魔力 5"}})
        for _ in range(205)
    ]
    obj, _ = plugin(responses, count=205, mode="single")
    legacy = [
        {
            "time": "2026-12-01T12:00:00",
            "count": 1,
            "cost": 100,
            "magic": 5,
            "prizes": [["魔力 5", 1]],
        }
        for _ in range(200)
    ]
    obj.save_data("history", legacy)
    with patch.object(module, "datetime", wraps=module.datetime) as clock:
        clock.now.return_value = module.datetime(2026, 12, 2, 12, 0)
        result = obj._run()
        assert result["success"] and result["count"] == 205
        statistics = obj.get_data("statistics")
        assert statistics["total"]["count"] == 405
        assert statistics["days"]["2026-12-01"]["count"] == 200
        assert statistics["days"]["2026-12-02"]["count"] == 205
        assert all(
            row["time"].startswith("2026-12-02") for row in obj.get_data("history")
        )
        obj.init_plugin({})
        before = dict(obj.data)
        for _ in range(2):
            page = obj.get_page()
            assert (
                _detail_metrics(_page_section(page, "🎯 今日抽奖命中明细"))["抽奖"]
                == "205"
            )
            assert (
                _detail_metrics(_page_section(page, "🎯 历史抽奖命中明细"))["抽奖"]
                == "405"
            )
        assert obj.data == before
        clock.now.return_value = module.datetime(2026, 12, 1, 12, 0)
        page = obj.get_page()
        assert (
            _detail_metrics(_page_section(page, "🎯 今日抽奖命中明细"))["抽奖"] == "200"
        )
        clock.now.return_value = module.datetime(2026, 12, 3, 12, 0)
        page = obj.get_page()
        assert (
            _detail_metrics(_page_section(page, "🎯 今日抽奖命中明细"))["抽奖"] == "0"
        )
        assert (
            _detail_metrics(_page_section(page, "🎯 历史抽奖命中明细"))["抽奖"] == "405"
        )


def test_statistics_keep_separate_days_when_one_run_crosses_midnight():
    obj, session = plugin(
        [
            Response(payload={"ret": 0, "data": {"prize_text": "临时邀请"}}),
            Response(payload={"ret": 0, "data": {"prize_text": "谢谢参与"}}),
        ],
        count=2,
        mode="single",
        notify=False,
    )
    with patch.object(module, "datetime", wraps=module.datetime) as clock:
        clock.now.side_effect = [
            module.datetime(2026, 12, 1, 23, 59, 59),
            module.datetime(2026, 12, 2, 0, 0, 1),
        ]
        result = obj._run()
        assert result["success"] and result["count"] == 2
        assert len(session.posts) == 2
        statistics = obj.get_data("statistics")
        assert statistics["days"]["2026-12-01"]["prizes"] == {"临时邀请": 1}
        assert statistics["days"]["2026-12-02"]["prizes"] == {"谢谢参与": 1}
        assert statistics["total"]["cost"] == 200
        obj.init_plugin({})
        clock.now.side_effect = None
        clock.now.return_value = module.datetime(2026, 12, 2, 0, 1)
        page = obj.get_page()
        today = _page_section(page, "🎯 今日抽奖命中明细")
        assert _detail_metrics(today)["抽奖"] == "1"
        assert _detail_metrics(today)["中奖次数"] == "0"
        assert _detail_metrics(today)["魔力盈亏"] == "-100"
        assert _page_table_rows(today) == [["暂无记录"]]
        history = _page_section(page, "🎯 历史抽奖命中明细")
        assert _detail_metrics(history)["抽奖"] == "2"
        assert _detail_metrics(history)["中奖次数"] == "1"
        assert _page_table_rows(history) == [["临时邀请", "1", "100.0%"]]


@pytest.mark.parametrize("history_size", [0, 200])
@pytest.mark.parametrize("saved_before_error", [False, True])
def test_statistics_save_failure_reconciles_confirmed_record_without_double_count(
    saved_before_error, history_size
):
    obj, session = plugin(
        [Response(payload={"ret": 0, "data": {"prize_text": "魔力 5"}})],
        count=2,
        mode="single",
        clean_mail=True,
    )
    history = [
        {
            "time": "2026-12-01T12:00:00",
            "sequence": index + 1,
            "count": 1,
            "cost": 100,
            "magic": 5,
            "prizes": [["魔力 5", 1]],
        }
        for index in range(history_size)
    ]
    obj.save_data("history", history)
    obj.save_data("statistics", obj._draw_statistics(history))
    original_write = obj._write

    def write(key, value):
        if key == "statistics" and value["last_sequence"] > history_size:
            if saved_before_error:
                original_write(key, value)
            raise RuntimeError("offline storage failure")
        original_write(key, value)

    obj._write = write
    with patch.object(obj, "_clean_messages") as clean:
        result = obj._run()
    assert not result["success"] and result["count"] == 1
    assert "保存失败" in result["message"] and obj.get_data("pending")
    assert len(session.posts) == 1 and len(obj.get_data("history")) == min(
        history_size + 1, 200
    )
    clean.assert_called_once_with(session)
    obj._cookie = ""
    before = dict(obj.data)
    for _ in range(2):
        page = obj.get_page()
        assert _detail_metrics(_page_section(page, "🎯 历史抽奖命中明细"))[
            "抽奖"
        ] == str(history_size + 1)
    assert obj.data == before

    restarted, restarted_session = plugin(
        [Response(payload={"ret": 0, "data": {"prize_text": "临时邀请"}})],
        mode="single",
    )
    restarted.data = dict(obj.data)
    result = restarted._run()
    assert result["success"] and len(restarted_session.posts) == 1
    totals = restarted.get_data("statistics")["total"]
    assert totals == {
        "rounds": history_size + 2,
        "count": history_size + 2,
        "cost": (history_size + 2) * 100,
        "magic": (history_size + 1) * 5,
        "prizes": {"魔力 5": history_size + 1, "临时邀请": 1},
    }
    assert restarted.get_data("statistics")["last_sequence"] == history_size + 2
    assert restarted.get_data("pending") is None


def test_statistics_initial_save_failure_prevents_paid_requests_and_keeps_legacy_history():
    obj, session = plugin(
        [Response(payload={"ret": 0, "data": {"prize_text": "魔力 5"}})]
    )
    history = [
        {
            "time": "2026-12-01T12:00:00",
            "count": 1,
            "cost": 100,
            "magic": 5,
            "prizes": [["魔力 5", 1]],
        }
    ]
    obj.save_data("history", history)
    original_write = obj._write

    def write(key, value):
        if key == "statistics":
            raise RuntimeError("offline storage failure")
        original_write(key, value)

    obj._write = write
    result = obj._run()
    assert not result["success"] and result["count"] == 0
    assert session.posts == [] and obj.get_data("history") == history
    assert obj.get_data("statistics") is None and obj.get_data("pending") is None


def test_statistics_sequence_gap_stops_before_sending_paid_requests():
    obj, session = plugin(
        [Response(payload={"ret": 0, "data": {"prize_text": "魔力 5"}})]
    )
    obj.save_data("statistics", {"total": {}, "days": {}, "last_sequence": 0})
    obj.save_data(
        "history",
        [
            {
                "time": "2026-12-01T12:00:00",
                "sequence": 2,
                "count": 1,
                "cost": 100,
                "magic": 5,
                "prizes": [["魔力 5", 1]],
            }
        ],
    )
    before = dict(obj.data)
    result = obj._run()
    assert not result["success"] and "不连续" in result["message"]
    assert session.posts == [] and obj.data == before


def test_page_nonwinning_rounds_keep_costs_without_fabricating_prize_chart():
    obj, _ = plugin([], cookie="")
    obj.save_data(
        "history",
        [
            {
                "time": "record",
                "count": 10,
                "cost": 1000,
                "magic": 0,
                "prizes": [["谢谢参与", 10]],
            }
        ],
    )
    page = obj.get_page()
    card = _page_section(page, "🎯 历史抽奖命中明细")
    assert "谢谢参与 10 次" in str(card) and "-1,000" in str(card)
    assert not any(
        node.get("component") == "VApexChart" for node in _invite_nodes(page)
    )
    assert _page_table_rows(card) == [["暂无记录"]]


def _reward_invite_response(count, reward="25,000.0"):
    """构造带真实回收行的工作台页面，用于金额解析与入账回归。"""
    html = (
        '<tr class="mybonus-exchange-row"><td>'
        '<form id="bonus-exchange-15" action="?action=exchange" method="post">'
        '<input form="bonus-exchange-15" type="hidden" name="option" value="15"></form></td>'
        '<td><h1>回收1个邀请</h1><select form="bonus-exchange-15" name="invite_type">'
        f'<option value="temporary">临时邀请（可用 {count} 个）</option></select></td>'
        f'<td class="mybonus-reclaim-reward"><strong>+{reward}</strong>'
        "<small>返还</small></td>"
        '<td><input form="bonus-exchange-15" type="submit" name="submit" value="回收"></td>'
        "</tr>"
    )
    return _invite_response(count, text=html)


@pytest.mark.parametrize(
    "html, expected",
    [
        (EMPTY_INVITE_ROW, 25000.0),
        (_reward_invite_response(2, "30,000.5").text, 30000.5),
    ],
)
def test_parse_invite_reward_reads_the_associated_reclaim_row(html, expected):
    assert module.parse_invite_reward(html) == expected


@pytest.mark.parametrize(
    "html",
    [
        _reward_invite_response(0).text.replace(
            'form="bonus-exchange-15" name="invite_type"',
            'form="unrelated" name="invite_type"',
        ),
        _reward_invite_response(0).text.replace(
            "+25,000.0", "+25,000.0 (+10,000.0)"
        ),
        _reward_invite_response(0).text
        + _reward_invite_response(0).text.replace("25,000.0", "30,000.0"),
    ],
)
def test_parse_invite_reward_rejects_unrelated_or_ambiguous_rewards(html):
    with pytest.raises(ValueError):
        module.parse_invite_reward(html)


def test_invite_conversion_is_a_subset_of_draw_magic():
    prizes, magic = module.parse_prizes("临时邀请（已达上限，自动兑换 10,000 魔力）")
    assert prizes == [("临时邀请（已达上限，自动兑换 10,000 魔力）", 1)]
    assert magic == 10000.0
    assert module.invite_conversion(prizes) == (1, 10000.0)
    assert module.invite_conversion([("临时邀请 1 枚（7 天）", 1)]) == (0, 0)


def test_reclaim_settles_one_confirmed_invite_and_reward_per_own_post():
    obj, session = _invite_plugin()
    session.get.side_effect = [
        _reward_invite_response(2),
        _reward_invite_response(1),
        _reward_invite_response(0),
    ]
    session.post.side_effect = None
    session.post.return_value = _invite_response(
        text="", path="/mybonus.php?action=exchange"
    )

    assert obj._reclaim_invites(session, obj._run_generation) == 2
    ledger = obj.get_data("reclaim_ledger")
    assert "pending" not in ledger
    assert ledger["total"] == {
        "reclaim_count": 2,
        "reclaim_magic": 50000.0,
        "reclaim_unconfirmed": 0,
    }
    assert len(ledger["facts"]) == 2
    assert all(
        fact["reclaim_count"] == 1 and fact["reclaim_magic"] == 25000.0
        for fact in ledger["facts"]
    )


def test_reclaim_settlement_is_idempotent_and_requires_matching_pending():
    obj, _ = _invite_plugin()
    fact = {
        "id": 1,
        "before": 2,
        "reward": 25000.0,
        "time": "2026-12-07T09:00:00+08:00",
        "draw_sequence": None,
    }
    obj.save_data(
        "reclaim_ledger",
        {
            "sequence": 1,
            "total": {},
            "days": {},
            "facts": [],
            "pending": fact,
        },
    )
    settled = {
        **fact,
        "reclaim_count": 1,
        "reclaim_magic": 25000.0,
        "reclaim_unconfirmed": 0,
        "after": 1,
    }

    obj._settle_reclaim(settled)
    obj._settle_reclaim(settled)

    ledger = obj.get_data("reclaim_ledger")
    assert ledger["total"] == {
        "reclaim_count": 1,
        "reclaim_magic": 25000.0,
        "reclaim_unconfirmed": 0,
    }
    assert len(ledger["facts"]) == 1
    with pytest.raises(RuntimeError, match="提交事实缺失"):
        obj._settle_reclaim({**settled, "id": 2})


def test_confirm_unknown_clears_reclaim_pending_without_estimating_income():
    obj, _ = _invite_plugin()
    fact = {
        "id": 1,
        "before": 2,
        "reward": 25000.0,
        "time": "2026-12-07T09:00:00+08:00",
        "draw_sequence": None,
    }
    obj.save_data(
        "reclaim_ledger",
        {
            "sequence": 1,
            "total": {},
            "days": {},
            "facts": [],
            "pending": fact,
        },
    )

    obj.init_plugin(
        {"cookie": "test=value", "auto_reclaim": True, "confirm_unknown": True}
    )

    ledger = obj.get_data("reclaim_ledger")
    assert "pending" not in ledger
    assert ledger["total"] == {
        "reclaim_count": 0,
        "reclaim_magic": 0,
        "reclaim_unconfirmed": 1,
    }
    assert len(ledger["facts"]) == 1
    assert ledger["facts"][0]["reclaim_magic"] == 0
    obj.init_plugin(
        {"cookie": "test=value", "auto_reclaim": True, "confirm_unknown": True}
    )
    assert len(obj.get_data("reclaim_ledger")["facts"]) == 1
