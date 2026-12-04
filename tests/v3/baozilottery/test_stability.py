"""Regressions for refusal state, request pacing and read-only mail recovery."""
import logging
import types
from itertools import pairwise
from unittest.mock import MagicMock, patch
from urllib.parse import parse_qs

import pytest

from .test_native import Response, _mail_form_page, module, plugin


@pytest.mark.parametrize("after_wait", [False, True])
def test_refused_draw_balance_failure_does_not_leave_unknown_consumption(after_wait):
    obj, session = plugin([Response(payload={"ret": 1, "msg": "操作频繁"})])
    pages = [(100, 2200.0)] * (3 if after_wait else 2)
    obj._read_page = MagicMock(side_effect=[*pages, RuntimeError("balance unavailable"), (100, 2200.0)])
    result = obj._run()
    assert not result["success"] and result["count"] == 0
    assert "余额复核失败" in result["message"] and "待核对" not in result["message"]
    assert obj.get_data("pending") is None and not obj.get_data("unknown_history")
    assert not obj.get_data("history") and len(session.posts) == 1


def test_refusal_clears_pending_during_reads_and_renews_it_before_retry():
    obj, session = plugin([Response(payload={"ret": 1, "msg": "频繁"}),
                           Response(payload={"ret": 0, "data": {"prize_text": "谢谢参与"}})])
    original_post = session.post
    original_read = obj._read_page
    snapshots = []

    def post(*args, **kwargs):
        assert obj.get_data("pending")
        return original_post(*args, **kwargs)

    def read(*args):
        snapshots.append(obj.get_data("pending"))
        return original_read(*args)

    session.post = post
    obj._read_page = read
    assert obj._run()["success"]
    assert all(marker is None for marker in snapshots)
    assert len(session.posts) == 2 and obj.get_data("statistics")["total"]["cost"] == 100


def test_refusal_retry_marker_write_failure_reports_no_unknown_consumption():
    obj, session = plugin([Response(payload={"ret": 1, "msg": "频繁"})])
    original_write = obj._write
    marker_writes = 0

    def write(key, value):
        nonlocal marker_writes
        if key == "pending" and value is not None:
            marker_writes += 1
            if marker_writes == 2:
                raise RuntimeError("storage unavailable")
        original_write(key, value)

    obj._write = write
    result = obj._run()
    assert not result["success"] and "待核对" not in result["message"]
    assert "无法保存重试标记" in result["message"] and len(session.posts) == 1
    assert obj.get_data("pending") is None and not obj.get_data("history")


def test_limit_backoff_survives_success_and_recovers_after_three_confirmations():
    success = Response(payload={"ret": 0, "data": {"prize_text": "谢谢参与", "duration": 1000}})
    obj, session = plugin([Response(payload={"ret": 1, "msg": "太快"}), *[success] * 5],
                          count=5, mode="single", interval=8)
    now = [0.0]
    sent = []
    original_post = session.post

    def wait(seconds):
        now[0] += seconds
        return False

    def post(*args, **kwargs):
        sent.append(now[0])
        now[0] += 0.3
        return original_post(*args, **kwargs)

    session.post = post
    with patch.object(module.time, "monotonic", lambda: now[0]), \
         patch.object(obj._stop_requested, "wait", wait):
        assert obj._run()["success"]
    gaps = [later - earlier for earlier, later in pairwise(sent)]
    assert gaps[0] >= 10 and gaps[1:] == pytest.approx([10, 10, 8, 8])
    assert obj.get_data("statistics")["total"]["count"] == 5


@pytest.mark.parametrize("failure", [TimeoutError("response lost"), Response(status=503)])
def test_mail_verification_retries_reads_without_resubmitting_delete(failure):
    obj, _ = plugin([])
    inbox = _mail_form_page([("17", module.MAIL_SUBJECT), ("18", "其他邮件")])
    after = _mail_form_page([("18", "其他邮件")])
    session = types.SimpleNamespace(
        get=MagicMock(side_effect=[Response(text=inbox), failure, Response(text=after), Response(text=after)]),
        post=MagicMock(return_value=Response(status=302)))
    waits = []
    obj._stop_requested.wait = lambda seconds: waits.append(seconds) or False
    assert obj._clean_messages(session) == 1
    session.post.assert_called_once()
    assert session.get.call_count == 4 and waits == [2]
    assert parse_qs(session.post.call_args.kwargs["data"])["csrf"] == ["token-1"]


@pytest.mark.parametrize("failure", [TimeoutError("connect timed out"), Response(status=503)])
def test_mail_initial_read_retries_before_any_submission(failure):
    obj, _ = plugin([])
    session = types.SimpleNamespace(
        get=MagicMock(side_effect=[failure, Response(text=_mail_form_page([]))]), post=MagicMock())
    assert obj._clean_messages(session) == 0
    assert session.get.call_count == 2
    session.post.assert_not_called()


def test_mail_read_retry_is_bounded_and_does_not_leak_exception_content(caplog):
    obj, _ = plugin([])
    session = types.SimpleNamespace(get=MagicMock(side_effect=TimeoutError("Cookie=secret-test-value")),
                                    post=MagicMock())
    with caplog.at_level(logging.INFO), pytest.raises(module._MailError, match="连续5次失败"):
        obj._clean_messages(session)
    assert session.get.call_count == 5 and "secret-test-value" not in caplog.text
    session.post.assert_not_called()


@pytest.mark.parametrize("header", ["120", "Thu, 03 Dec 2026 08:02:00 GMT"])
def test_mail_read_respects_retry_after(header):
    obj, _ = plugin([])
    refusal = Response(status=429)
    refusal.headers = {"Retry-After": header}
    session = types.SimpleNamespace(get=MagicMock(side_effect=[refusal, Response(text=_mail_form_page([]))]))
    waits = []
    obj._stop_requested.wait = lambda seconds: waits.append(seconds) or False
    with patch.object(module, "datetime", wraps=module.datetime) as clock:
        clock.now.return_value = module.datetime(2026, 12, 3, 8, tzinfo=module.UTC)
        assert obj._clean_messages(session) == 0
    assert waits == [120]


@pytest.mark.parametrize("action", ["stop", "reload"])
def test_mail_read_retry_wait_can_be_interrupted(action):
    obj, _ = plugin([])
    session = types.SimpleNamespace(get=MagicMock(side_effect=TimeoutError("unavailable")), post=MagicMock())

    def wait(_):
        if action == "stop":
            obj._stop_requested.set()
        else:
            obj._run_generation += 1
        return False

    obj._stop_requested.wait = wait
    with pytest.raises(module._MailError, match="已中止"):
        obj._clean_messages(session)
    session.get.assert_called_once()
    session.post.assert_not_called()


def test_mail_verification_read_exhaustion_never_resubmits_delete():
    obj, _ = plugin([])
    session = types.SimpleNamespace(
        get=MagicMock(side_effect=[Response(text=_mail_form_page([("17", module.MAIL_SUBJECT)])),
                                  *[TimeoutError("unavailable")] * 5]),
        post=MagicMock(return_value=Response(status=302)))
    with pytest.raises(module._MailError, match="删除后只读核验失败.*连续5次失败"):
        obj._clean_messages(session)
    assert session.get.call_count == 6
    session.post.assert_called_once()


@pytest.mark.parametrize("after_confirmed", [False, True])
def test_balance_timeout_group_recovers_in_fresh_session_before_further_consumption(after_confirmed):
    success = Response(payload={"ret": 0, "data": {"prize_text": "谢谢参与"}})
    obj, old = plugin([success], count=2 if after_confirmed else 1, mode="single")
    _, replacement = plugin([success])
    reads = [Response(text='<div class="draw-tip">每次抽奖需要魔力：100</div>'
                                 '<div class="lucky-hero__balance"><strong>2200</strong></div>')] * 2
    old.get = MagicMock(side_effect=[*(reads if after_confirmed else []), *[TimeoutError("connect")] * 5])
    old.close = MagicMock()
    obj._session = MagicMock(side_effect=[old, replacement])
    waits = []
    obj._stop_requested.wait = lambda seconds: waits.append(seconds) or False
    result = obj._run()
    assert result["success"] and result["count"] == (2 if after_confirmed else 1)
    assert len(old.posts) == int(after_confirmed) and len(replacement.posts) == 1
    assert obj._session.call_count == 2 and 30 in waits
    old.close.assert_called_once()
    assert obj.get_data("pending") is None
    assert obj.get_data("statistics")["total"]["cost"] == result["count"] * 100


def test_balance_session_recovery_is_bounded_without_any_paid_submission():
    obj, old = plugin([])
    sessions = [old, plugin([])[1], plugin([])[1]]
    for session in sessions:
        session.get = MagicMock(side_effect=TimeoutError("connect"))
        session.close = MagicMock()
    obj._session = MagicMock(side_effect=sessions)
    result = obj._run()
    assert not result["success"] and "连续5次失败" in result["message"]
    assert obj._session.call_count == 3 and obj.get_data("pending") is None
    assert sum(session.get.call_count for session in sessions) == 15
    for session in sessions:
        assert not session.posts
        session.close.assert_called_once()


@pytest.mark.parametrize("action", ["stop", "reload"])
def test_balance_session_recovery_can_be_interrupted_before_opening_new_session(action):
    obj, session = plugin([])
    session.get = MagicMock(side_effect=TimeoutError("connect"))
    obj._session = MagicMock(return_value=session)

    def wait(seconds):
        if seconds == 30:
            if action == "stop":
                obj._stop_requested.set()
            else:
                obj._run_generation += 1
        return False

    obj._stop_requested.wait = wait
    result = obj._run()
    assert not result["success"] and "取消余额只读恢复" in result["message"]
    assert session.get.call_count == 5 and not session.posts
    obj._session.assert_called_once()
    assert obj.get_data("pending") is None


def test_experimental_reclaim_failure_never_interrupts_draw_statistics_or_notification():
    success = Response(payload={"ret": 0, "data": {"prize_text": "魔力 5"}})
    obj, session = plugin([success, success], count=2, mode="single", auto_reclaim=True)
    obj._reclaim_invites = MagicMock(side_effect=ValueError("unexpected reclaim failure"))
    result = obj._run()
    assert result["success"] and result["count"] == 2
    assert len(session.posts) == 2
    assert obj.get_data("statistics")["total"]["count"] == 2
    assert obj._reclaim_invites.call_count == 1
    settlement = next(message["text"] for message in obj.messages
                      if message["title"].endswith("抽奖结束"))
    assert "回收已暂停（测试功能异常）" in settlement and "完成次数：2" in settlement


@pytest.mark.parametrize("controlled", [True, False])
def test_cleanup_failure_notification_preserves_safe_stage_only(controlled, caplog):
    obj, _ = plugin([Response(payload={"ret": 0, "data": {"prize_text": "谢谢参与"}})], clean_mail=True)
    error = (module._MailError("站内信删除提交被拒绝（HTTP 403）") if controlled
             else RuntimeError("Cookie=secret-test-value"))
    obj._clean_messages = MagicMock(side_effect=error)
    with caplog.at_level(logging.WARNING):
        assert obj._run()["success"]
    text = "\n".join(message["text"] for message in obj.messages)
    assert "secret-test-value" not in text + caplog.text
    assert ("删除提交被拒绝（HTTP 403）" if controlled else "清理处理异常（RuntimeError）") in text
