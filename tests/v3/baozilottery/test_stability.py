"""Regressions for refusal state, request pacing and read-only mail recovery."""

import logging
import types
from itertools import pairwise
from unittest.mock import MagicMock, patch
from urllib.parse import parse_qs

import pytest

from .test_native import Response, _mail_form_page, module, plugin


@pytest.mark.parametrize("after_wait", [False, True])
def test_refused_draw_balance_read_failure_keeps_round_going(after_wait):
    """拒绝后余额复核读取失败不中断本轮：继续补试，成功照常计入。"""
    success = Response(payload={"ret": 0, "data": {"prize_text": "谢谢参与"}})
    obj, session = plugin([Response(payload={"ret": 1, "msg": "操作频繁"}), success])
    pages = [(100, 2200.0)] * (3 if after_wait else 2)
    obj._read_page = MagicMock(
        side_effect=[*pages, RuntimeError("balance unavailable"), (100, 2200.0)]
    )
    result = obj._run()
    assert result["success"] and result["count"] == 1
    assert "待核对" not in result["message"]
    assert obj.get_data("pending") is None and not obj.get_data("unknown_history")
    assert len(session.posts) == 2 and len(obj.get_data("history")) == 1


def test_refusal_clears_pending_during_reads_and_renews_it_before_retry():
    obj, session = plugin(
        [
            Response(payload={"ret": 1, "msg": "频繁"}),
            Response(payload={"ret": 0, "data": {"prize_text": "谢谢参与"}}),
        ]
    )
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
    assert (
        len(session.posts) == 2 and obj.get_data("statistics")["total"]["cost"] == 100
    )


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
    success = Response(
        payload={"ret": 0, "data": {"prize_text": "谢谢参与", "duration": 1000}}
    )
    obj, session = plugin(
        [Response(payload={"ret": 1, "msg": "太快"}), *[success] * 5],
        count=5,
        mode="single",
        interval=8,
    )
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
    with (
        patch.object(module.time, "monotonic", lambda: now[0]),
        patch.object(obj._stop_requested, "wait", wait),
    ):
        assert obj._run()["success"]
    gaps = [later - earlier for earlier, later in pairwise(sent)]
    assert gaps[0] >= 10 and gaps[1:] == pytest.approx([10, 10, 8, 8])
    assert obj.get_data("statistics")["total"]["count"] == 5


@pytest.mark.parametrize(
    "failure", [TimeoutError("response lost"), Response(status=503)]
)
def test_mail_verification_retries_reads_without_resubmitting_delete(failure):
    obj, _ = plugin([])
    inbox = _mail_form_page([("17", module.MAIL_SUBJECT), ("18", "其他邮件")])
    after = _mail_form_page([("18", "其他邮件")])
    session = types.SimpleNamespace(
        get=MagicMock(
            side_effect=[
                Response(text=inbox),
                failure,
                Response(text=after),
            ]
        ),
        post=MagicMock(return_value=Response(status=302)),
    )
    waits = []
    obj._stop_requested.wait = lambda seconds: waits.append(seconds) or False
    assert obj._clean_messages(session) == 1
    session.post.assert_called_once()
    # 删除后的核验页面直接复用为下一页扫描起点，不再重复 GET 首页。
    assert session.get.call_count == 3 and waits == [2]
    assert parse_qs(session.post.call_args.kwargs["data"])["csrf"] == ["token-1"]


@pytest.mark.parametrize(
    "failure", [TimeoutError("connect timed out"), Response(status=503)]
)
def test_mail_initial_read_retries_before_any_submission(failure):
    obj, _ = plugin([])
    session = types.SimpleNamespace(
        get=MagicMock(side_effect=[failure, Response(text=_mail_form_page([]))]),
        post=MagicMock(),
    )
    assert obj._clean_messages(session) == 0
    assert session.get.call_count == 2
    session.post.assert_not_called()


def test_mail_read_retry_is_bounded_and_does_not_leak_exception_content(caplog):
    obj, _ = plugin([])
    session = types.SimpleNamespace(
        get=MagicMock(side_effect=TimeoutError("Cookie=secret-test-value")),
        post=MagicMock(),
    )
    with (
        caplog.at_level(logging.INFO),
        pytest.raises(module._MailError, match="连续5次失败"),
    ):
        obj._clean_messages(session)
    assert session.get.call_count == 5 and "secret-test-value" not in caplog.text
    session.post.assert_not_called()


@pytest.mark.parametrize("header", ["120", "Thu, 03 Dec 2026 08:02:00 GMT"])
def test_mail_read_respects_retry_after(header):
    obj, _ = plugin([])
    refusal = Response(status=429)
    refusal.headers = {"Retry-After": header}
    session = types.SimpleNamespace(
        get=MagicMock(side_effect=[refusal, Response(text=_mail_form_page([]))])
    )
    waits = []
    obj._stop_requested.wait = lambda seconds: waits.append(seconds) or False
    with patch.object(module, "datetime", wraps=module.datetime) as clock:
        clock.now.return_value = module.datetime(2026, 12, 3, 8, tzinfo=module.UTC)
        assert obj._clean_messages(session) == 0
    assert waits == [120]


@pytest.mark.parametrize("action", ["stop", "reload"])
def test_mail_read_retry_wait_can_be_interrupted(action):
    obj, _ = plugin([])
    session = types.SimpleNamespace(
        get=MagicMock(side_effect=TimeoutError("unavailable")), post=MagicMock()
    )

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
        get=MagicMock(
            side_effect=[
                Response(text=_mail_form_page([("17", module.MAIL_SUBJECT)])),
                *[TimeoutError("unavailable")] * 5,
            ]
        ),
        post=MagicMock(return_value=Response(status=302)),
    )
    with pytest.raises(module._MailError, match="删除后只读核验失败.*连续5次失败"):
        obj._clean_messages(session)
    assert session.get.call_count == 6
    session.post.assert_called_once()


@pytest.mark.parametrize("after_confirmed", [False, True])
def test_balance_timeout_group_falls_back_to_last_known_balance(after_confirmed):
    success = Response(payload={"ret": 0, "data": {"prize_text": "谢谢参与"}})
    obj, old = plugin([success], count=2 if after_confirmed else 1, mode="single")
    _, replacement = plugin([success])
    reads = [
        Response(
            text='<div class="draw-tip">每次抽奖需要魔力：100</div>'
            '<div class="lucky-hero__balance"><strong>2200</strong></div>'
        )
    ] * 2
    old.get = MagicMock(
        side_effect=[
            *(reads if after_confirmed else []),
            *[TimeoutError("connect")] * 5,
        ]
    )
    old.close = MagicMock()
    obj._session = MagicMock(side_effect=[old, replacement])
    waits = []
    obj._stop_requested.wait = lambda seconds: waits.append(seconds) or False
    result = obj._run()
    assert result["success"] and result["count"] == (2 if after_confirmed else 1)
    # 读取失败后沿用上次余额继续提交，不再进入 30 秒等待。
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
    # 只重建一次会话：初始 + 1 次重建，随后如实报告余额不可用而不提交抽奖。
    assert obj._session.call_count == 2 and obj.get_data("pending") is None
    assert sum(session.get.call_count for session in sessions[:2]) == 10
    for session in sessions[:2]:
        assert not session.posts
    sessions[0].close.assert_called_once()


@pytest.mark.parametrize("action", ["stop", "reload"])
def test_balance_fallback_still_respects_stop_and_reload(action):
    obj, session = plugin([])
    session.get = MagicMock(side_effect=TimeoutError("connect"))
    obj._session = MagicMock(return_value=session)

    def wait(seconds):
        if action == "stop":
            obj._stop_requested.set()
        else:
            obj._run_generation += 1
        return obj._stop_requested.is_set()

    obj._stop_requested.wait = wait
    result = obj._run()
    assert not result["success"] and not session.posts
    assert obj.get_data("pending") is None


def test_experimental_reclaim_failure_never_interrupts_draw_statistics_or_notification():
    success = Response(payload={"ret": 0, "data": {"prize_text": "魔力 5"}})
    obj, session = plugin([success, success], count=2, mode="single", auto_reclaim=True)
    obj._reclaim_invites = MagicMock(
        side_effect=ValueError("unexpected reclaim failure")
    )
    result = obj._run()
    assert result["success"] and result["count"] == 2
    assert len(session.posts) == 2
    assert obj.get_data("statistics")["total"]["count"] == 2
    assert obj._reclaim_invites.call_count == 1
    settlement = next(
        message["text"]
        for message in obj.messages
        if message["title"].endswith("抽奖结束")
    )
    assert "回收已暂停（测试功能异常）" in settlement and "完成次数：2" in settlement


@pytest.mark.parametrize("controlled", [True, False])
def test_cleanup_failure_notification_preserves_safe_stage_only(controlled, caplog):
    obj, _ = plugin(
        [Response(payload={"ret": 0, "data": {"prize_text": "谢谢参与"}})],
        clean_mail=True,
    )
    error = (
        module._MailError("站内信删除提交被拒绝（HTTP 403）")
        if controlled
        else RuntimeError("Cookie=secret-test-value")
    )
    obj._clean_messages = MagicMock(side_effect=error)
    with caplog.at_level(logging.WARNING):
        assert obj._run()["success"]
    text = "\n".join(message["text"] for message in obj.messages)
    assert "secret-test-value" not in text + caplog.text
    assert (
        "删除提交被拒绝（HTTP 403）" if controlled else "清理处理异常（RuntimeError）"
    ) in text


def test_balance_readout_failure_mid_round_uses_last_known_balance():
    """余额只读失败沿用上次已知值继续抽，下一笔确认后自然重新同步。"""
    ok = Response(payload={"ret": 0, "data": {"prize_text": "谢谢参与"}})
    obj, session = plugin([ok, ok], count=2, mode="single")
    obj._read_page = MagicMock(
        side_effect=[
            (100, 2200.0),  # 预检
            (100, 2200.0),  # 第一抽
            module._BalanceReadUnavailable("balance down"),  # 第二抽前连续失败
            module._BalanceReadUnavailable("still down"),
            (100, 2200.0),  # 恢复后继续
        ]
    )
    waits = []
    obj._stop_requested.wait = lambda seconds: waits.append(seconds) or False
    result = obj._run()
    assert result["success"] and result["count"] == 2
    assert len(session.posts) == 2
    assert obj.get_data("pending") is None and not obj.get_data("unknown_history")
    # 不再为余额读取引入额外冷却等待，节奏只由抽奖间隔决定。
    assert obj.BALANCE_RECOVER_COOLDOWN not in waits


def test_unit_cost_change_continues_round_with_new_cost():
    """站点调整单次消耗：按新值继续本轮，不再直接停止。"""
    obj, session = plugin(
        [Response(payload={"ret": 0, "data": {"prize_text": "谢谢参与"}})],
        count=1,
        mode="single",
    )
    obj._read_page = MagicMock(
        side_effect=[(100, 2200.0), (200, 2200.0), (200, 2200.0)]
    )
    result = obj._run()
    assert result["success"] and result["count"] == 1
    assert len(session.posts) == 1
    assert obj.get_data("history")[0]["cost"] == 200


def test_bulk_mode_degrades_to_single_when_bulk_unaffordable():
    """优先十连但余额不够十连时降级单抽，而不是结束本轮。"""
    obj, session = plugin(
        [Response(payload={"ret": 0, "data": {"prize_text": "谢谢参与"}})],
        count=10,
        mode="bulk",
    )
    # 950 不够十连（需 1000）→ 降级单抽；抽完后 50 低于单抽成本自然结束。
    obj._read_page = MagicMock(
        side_effect=[
            (100, 2200.0),
            (100, 950.0),
            (100, 50.0),
            (100, 50.0),
        ]
    )
    result = obj._run()
    assert result["count"] == 1 and "魔力不足" in result["message"]
    assert len(session.posts) == 1 and "lucky-draw-bulk" not in session.posts[0][0]


def test_balance_resyncs_from_confirmed_draw_after_readout_failure():
    """读取失败期间沿用旧余额；下一笔确认后改用新余额继续判定。"""
    ok = Response(payload={"ret": 0, "data": {"prize_text": "谢谢参与"}})
    obj, session = plugin([ok] * 4, count=20, mode="single")
    obj._read_page = MagicMock(
        side_effect=[
            (100, 3000.0),  # 预检
            (100, 3000.0),  # 第一抽
            module._BalanceReadUnavailable("down"),  # 第二抽前读不到
            module._BalanceReadUnavailable("down"),
            (100, 2700.0),  # 第三抽前恢复：按新余额判定
            (100, 2700.0),
            (100, 0.0),  # 之后余额耗尽，正常结束
        ]
    )
    waits = []
    obj._stop_requested.wait = lambda seconds: waits.append(seconds) or False
    result = obj._run()
    # 失败期间沿用旧余额（3000）继续抽，恢复后按 2700 判定，余额归零才停。
    assert result["count"] == 4 and len(session.posts) == 4
    assert obj.get_data("pending") is None
    # 失败期间没有额外冷却，节奏仍由抽奖间隔决定
    assert obj.BALANCE_RECOVER_COOLDOWN not in waits
