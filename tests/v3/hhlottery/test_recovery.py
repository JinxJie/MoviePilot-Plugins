"""付费边界故障回归：生产命名空间加载，全部余额、付费和等待均打桩。"""

from copy import deepcopy
from types import SimpleNamespace
from unittest.mock import Mock

import app.plugins.hhlottery as module
import pytest


@pytest.fixture()
def plugin(monkeypatch):
    obj = module.HHLottery()
    store = {"hhlottery_data": {"stats": {}, "round_records": []}}
    obj.get_data = lambda key: deepcopy(store.get(key))
    obj.save_data = lambda key, value: store.update({key: deepcopy(value)})
    obj.update_config = Mock()
    obj.post_message = Mock()
    monkeypatch.setattr(
        module, "RequestUtils", Mock(side_effect=AssertionError("unexpected HTTP"))
    )
    monkeypatch.setattr(module.logger, "info", Mock())
    obj.init_plugin(
        {
            "cookie": "private-cookie",
            "notify": False,
            "clean_mail": False,
            "grand_stop": False,
            "max_count": 3,
        }
    )
    obj._fetch_balance = Mock(return_value=(100000, 10))
    obj._do_draw = Mock(
        return_value={"ret": 0, "data": {"prize_text": "憨豆 × 20", "duration": 1200}}
    )
    obj._wait_for_stop = Mock(
        side_effect=lambda seconds, token=None: obj._is_cancelled(token)
    )
    obj._test_store = store
    return obj


def aggregate(plugin):
    return plugin.get_data("hhlottery_data")


def journal(plugin):
    return plugin.get_data("hhlottery_journal")


@pytest.mark.parametrize(
    "method",
    [
        "_clean_messages",
        "_send_status_report",
        "_send_notification",
        "_send_jackpot_notification",
        "_format_notification",
        "_build_summary",
        "_build_overview_summary",
        "_is_big_prize",
        "_update_duration",
    ],
)
def test_auxiliary_failure_does_not_stop_confirmed_draws(plugin, method, monkeypatch):
    plugin._notify = True
    plugin._notify_interval = 1
    plugin._clean_mail = True
    plugin.BALANCE_CHECK_INTERVAL = 1
    if method in (
        "_send_notification",
        "_send_jackpot_notification",
        "_format_notification",
    ):
        plugin._is_big_prize = Mock(return_value=True)
    failure = Mock(side_effect=ValueError("auxiliary failed"))
    monkeypatch.setattr(plugin, method, failure)
    plugin._lottery_run()
    assert failure.called
    assert plugin._do_draw.call_count == 3
    assert aggregate(plugin)["totals"]["count"] == 3
    assert aggregate(plugin)["totals"]["cost"] == 30
    assert journal(plugin)["pending"] is None


def test_post_message_failure_is_isolated_by_real_sender(plugin):
    plugin._notify = True
    plugin._notify_interval = 1
    plugin.post_message.side_effect = OSError("message service down")
    plugin._lottery_run()
    assert plugin.post_message.called
    assert aggregate(plugin)["totals"]["count"] == 3


@pytest.mark.parametrize("ret", [-1, "throttle"])
def test_twelve_explicit_throttles_cool_down_and_continue_same_round(plugin, ret):
    plugin._max_count = 1
    plugin._do_draw.side_effect = [{"ret": ret}] * 12 + [
        {"ret": 0, "data": {"prize_text": "憨豆 × 20"}}
    ]
    plugin._lottery_run()
    assert plugin._do_draw.call_count == 13
    assert 60 in [call.args[0] for call in plugin._wait_for_stop.call_args_list]
    assert aggregate(plugin)["totals"]["count"] == 1
    assert aggregate(plugin)["totals"]["cost"] == 10
    assert len(journal(plugin)["confirmed"]) == 1


def test_stop_during_throttle_group_prevents_another_paid_request(plugin):
    plugin._do_draw.return_value = {"ret": -1}

    def wait(seconds, token=None):
        if seconds == 60:
            plugin._stop_requested = True
        return plugin._is_cancelled(token)

    plugin._wait_for_stop.side_effect = wait
    plugin._lottery_run()
    assert plugin._do_draw.call_count == 12
    assert journal(plugin)["pending"] is None
    assert journal(plugin)["confirmed"] == []


def test_persistent_throttle_is_bounded_after_three_cooldowns(plugin):
    plugin._do_draw.return_value = {"ret": -1}
    plugin._lottery_run()
    # 12 次一组、冷却后重来；第 3 组仍全部限流时结束本轮，不会永久占锁。
    assert plugin._do_draw.call_count == 36
    assert [call.args[0] for call in plugin._wait_for_stop.call_args_list].count(60) == 2
    assert journal(plugin)["pending"] is None
    assert journal(plugin)["confirmed"] == []
    assert aggregate(plugin).get("totals", {}).get("count", 0) == 0


def test_real_wait_checks_stop_between_short_slices(plugin, monkeypatch):
    # Test the implementation rather than the fixture's no-wait replacement.
    del plugin._wait_for_stop
    sleeps = []

    def sleep(seconds):
        sleeps.append(seconds)
        plugin._stop_requested = True

    monkeypatch.setattr(module.time, "sleep", sleep)
    assert plugin._wait_for_stop(60)
    assert sleeps == [0.2]


@pytest.mark.parametrize(
    "response", [None, "", "<html>error</html>", "{broken", "[]", "{}"]
)
def test_unknown_paid_response_is_reviewed_and_not_reposted(
    plugin, response, monkeypatch
):
    del plugin._do_draw
    request = Mock()
    request.post_res.return_value = (
        None if response is None else SimpleNamespace(text=response)
    )
    monkeypatch.setattr(module, "RequestUtils", Mock(return_value=request))
    plugin._lottery_run()
    assert request.post_res.call_count == 1
    assert plugin._fetch_balance.call_count >= 2
    pending = journal(plugin)["pending"]
    assert pending["balance_after"] == 100000
    assert journal(plugin)["confirmed"] == []
    old_id = pending["id"]
    plugin._max_count = 1
    plugin._do_draw = Mock(return_value={"ret": 0, "data": {"prize_text": "憨豆 × 20"}})
    plugin._lottery_run()
    assert plugin._do_draw.call_count == 1
    assert journal(plugin)["pending"] is None
    assert journal(plugin)["unknown_history"][-1]["id"] == old_id
    assert aggregate(plugin)["totals"]["count"] == 1


@pytest.mark.parametrize("balance_after", [None, 100000, 99990])
def test_transport_exception_or_balance_change_never_proves_safe_to_resend(
    plugin, balance_after
):
    plugin._do_draw.side_effect = TimeoutError("response lost after send")
    plugin._fetch_balance.side_effect = [(100000, 10), (balance_after, 10), (None, 0)]
    plugin._lottery_run()
    assert plugin._do_draw.call_count == 1
    assert journal(plugin)["pending"]["balance_after"] == balance_after
    assert journal(plugin)["confirmed"] == []


@pytest.mark.parametrize(
    "phase,drop,expected_draws",
    [
        ("pending", False, 0),
        ("pending", True, 0),
        ("confirmed", False, 1),
        ("confirmed", True, 1),
        ("effect", False, 1),
        ("effect", True, 1),
    ],
)
def test_journal_save_or_readback_failure_blocks_next_payment(
    plugin, phase, drop, expected_draws
):
    real_save = plugin.save_data

    def save(key, value):
        hit = False
        if key == "hhlottery_journal":
            if phase == "pending":
                hit = bool(value.get("pending"))
            elif value.get("confirmed"):
                has_effect = "effect" in value["confirmed"][-1]
                hit = has_effect if phase == "effect" else not has_effect
        if hit:
            if drop:
                return  # 模拟底层静默未落盘，必须由读回校验识别。
            raise OSError("disk full")
        real_save(key, value)

    plugin.save_data = save
    plugin._lottery_run()
    assert plugin._do_draw.call_count == expected_draws
    assert "基础流水" in plugin._state_error
    if expected_draws:
        assert journal(plugin)["pending"] or journal(plugin)["confirmed"]


def test_pending_is_persisted_before_each_paid_request(plugin):
    responses = []

    def paid():
        pending = journal(plugin)["pending"]
        assert pending and pending["cost"] == 10
        assert pending["id"] not in responses
        responses.append(pending["id"])
        return {"ret": 0, "data": {"prize_text": "憨豆 × 20"}}

    plugin._do_draw.side_effect = paid
    plugin._lottery_run()
    assert len(set(responses)) == 3
    assert "private-cookie" not in repr(journal(plugin))


def test_stop_while_preparing_journal_prevents_payment(plugin):
    original_save = plugin.save_data

    def save(key, value):
        original_save(key, value)
        if key == "hhlottery_journal" and value.get("pending"):
            plugin._stop_requested = True

    plugin.save_data = save
    plugin._lottery_run()
    assert plugin._do_draw.call_count == 0
    assert journal(plugin)["pending"] is None
    assert journal(plugin)["confirmed"] == []


def test_failed_statistics_preserve_full_backlog_then_replay_once(plugin):
    plugin._max_count = 30
    real_save = plugin.save_data

    def save(key, value):
        if key == "hhlottery_data" and value.get("journal_applied_sequence", 0):
            raise ValueError("aggregate unavailable")
        real_save(key, value)

    plugin.save_data = save
    plugin._lottery_run()
    assert plugin._do_draw.call_count == 30
    assert len(journal(plugin)["confirmed"]) == 30
    assert "统计待更新" in plugin._state_error
    plugin.save_data = real_save
    plugin._max_count = 1
    plugin._lottery_run()
    data = aggregate(plugin)
    assert data["totals"]["count"] == 31
    assert data["totals"]["cost"] == 310
    assert data["totals"]["earned"] == 620
    assert len(journal(plugin)["confirmed"]) <= 21
    assert plugin._sync_journal()
    assert aggregate(plugin) == data


@pytest.mark.parametrize("failure", ["calculate", "read"])
def test_aggregate_calculation_or_read_failure_does_not_stop_payment(plugin, failure):
    original_apply = plugin._apply_receipt
    original_read = plugin._read_aggregate
    if failure == "calculate":
        plugin._apply_receipt = Mock(
            side_effect=ValueError("statistics calculation failed")
        )
    else:
        plugin._read_aggregate = Mock(side_effect=OSError("statistics read failed"))
    plugin._lottery_run()
    assert plugin._do_draw.call_count == 3
    assert len(journal(plugin)["confirmed"]) == 3
    assert "统计待更新" in plugin._state_error
    plugin._apply_receipt = original_apply
    plugin._read_aggregate = original_read
    assert plugin._sync_journal()
    assert aggregate(plugin)["totals"]["count"] == 3
    assert aggregate(plugin)["totals"]["cost"] == 30


def test_aggregate_committed_but_acknowledgement_lost_never_double_counts(plugin):
    real_save = plugin.save_data
    lost = []

    def save(key, value):
        real_save(key, value)
        if key == "hhlottery_data" and value.get("journal_applied_sequence", 0):
            lost.append(value["journal_applied_sequence"])
            raise OSError("write acknowledgement lost")

    plugin.save_data = save
    plugin._lottery_run()
    assert lost
    assert aggregate(plugin)["totals"]["count"] == 3
    plugin.save_data = real_save
    assert plugin._sync_journal()
    assert aggregate(plugin)["totals"]["count"] == 3
    assert aggregate(plugin)["totals"]["cost"] == 30


def test_exception_after_confirmation_keeps_previously_confirmed_statistics(
    plugin, monkeypatch
):
    monkeypatch.setattr(
        plugin,
        "_journal_outcome",
        Mock(side_effect=RuntimeError("unexpected calculation failure")),
    )
    plugin._lottery_run()
    assert plugin._do_draw.call_count == 3
    assert journal(plugin)["confirmed"][0]["raw_result"]["ret"] == 0
    assert aggregate(plugin)["totals"]["count"] == 3
    assert aggregate(plugin)["totals"]["cost"] == 30


@pytest.mark.parametrize("data", [None, [], {"prize_text": 42}])
def test_malformed_success_prize_still_accounts_cost_and_allows_next_event(
    plugin, data
):
    plugin._max_count = 2
    plugin._do_draw.side_effect = [
        {"ret": 0, "data": data},
        {"ret": 0, "data": {"prize_text": "憨豆 × 20"}},
    ]
    plugin._lottery_run()
    result = aggregate(plugin)
    assert plugin._do_draw.call_count == 2
    assert result["totals"]["count"] == 2
    assert result["totals"]["cost"] == 20
    assert result["totals"]["earned"] == 20
    assert result["journal_applied_sequence"] == 2
    assert result["journal_unknown_prizes"] == 1
    assert result["journal_prize_review"][0]["raw_result"]["data"] == data
    assert "奖品待核对" in plugin._state_error
    assert plugin._sync_journal()
    assert aggregate(plugin)["journal_unknown_prizes"] == 1


def test_normal_journal_is_bounded_and_totals_survive_more_than_200_rounds(plugin):
    plugin._max_count = 1
    for _ in range(205):
        plugin._lottery_run()
    data = aggregate(plugin)
    assert len(journal(plugin)["confirmed"]) <= 21
    assert len(data["round_records"]) == len(data["history"]) == 200
    assert data["totals"]["count"] == data["stats"]["total_count"] == 205
    assert data["totals"]["cost"] == 2050
    assert data["round_count"] == data["totals"]["rounds"] == 205
    rebuilt = plugin._rebuild_stats_from_round_records(deepcopy(data))
    assert rebuilt["stats"]["total_count"] == 205


def test_balance_read_failures_keep_conservative_budget_and_reserve_stop(plugin):
    plugin._max_count = 0
    plugin._reserve_beans = 15
    plugin.BALANCE_CHECK_INTERVAL = 1
    plugin._do_draw.return_value = {"ret": 0, "data": {"prize_text": "谢谢参与"}}
    balances = iter([(45, 10)])
    plugin._fetch_balance.side_effect = lambda: next(balances, (None, 0))
    plugin._lottery_run()
    assert plugin._do_draw.call_count == 3
    assert aggregate(plugin)["totals"]["cost"] == 30
    record = aggregate(plugin)["round_records"][-1]
    assert record["balance"] == 15
    assert "保留线" in record["stop_reason"]


def test_grand_prize_stop_is_preserved_and_notification_failure_is_harmless(plugin):
    plugin._notify = True
    plugin._grand_stop = True
    plugin._do_draw.return_value = {"ret": 0, "data": {"prize_text": "邀请卡"}}
    plugin.post_message.side_effect = OSError("notification failed")
    plugin._lottery_run()
    assert plugin.post_message.called
    assert plugin._do_draw.call_count == 1
    assert aggregate(plugin)["totals"]["count"] == 1
    assert "命中大奖" in aggregate(plugin)["round_records"][-1]["stop_reason"]


@pytest.mark.parametrize(
    "balance,expected_balance", [(1234567, "1,234,567"), (0, "0"), (None, "获取失败")]
)
@pytest.mark.parametrize(
    "prize_text,expected_line",
    [
        ("邀请卡", "🏆 邀请卡 ×1"),
        ("VIP × 7 天", "🏆VIP×7天×1"),
        ("憨豆 × 780,000", "🏆憨豆×780,000×1"),
        (" \n邀请卡\t ", "🏆 邀请卡 ×1"),
    ],
)
def test_jackpot_first_five_logical_lines(
    plugin, monkeypatch, balance, expected_balance, prize_text, expected_line
):
    plugin._notify = True
    instant = module.datetime(2026, 12, 7, 14, 13, 31, tzinfo=module.timezone.utc)
    clock = Mock()
    clock.now.return_value = instant
    monkeypatch.setattr(module, "datetime", clock)

    plugin._send_jackpot_notification(prize_text, 3590, balance)

    message = plugin.post_message.call_args.kwargs
    lines = [message["title"], *message["text"].splitlines()]
    if balance is None:
        balance_line = "💰 余额：获取失败 憨豆"
    elif balance == 0:
        balance_line = "💰 余额：0 憨豆"
    else:
        balance_line = "💰 余额1234567憨豆"
    assert lines[:5] == [
        "🎊 HHCLUB·命中大奖",
        f"🕒 {instant.astimezone():%m-%d %H:%M}",
        expected_line,
        "🎲 已抽：3590 次",
        balance_line,
    ]
    assert lines[5] == ""
    assert lines[6] == "🎲 未止损·继续"
    assert all(module._notice_len(line) <= 14 for line in lines)
    assert message["mtype"] == module.MessageType.Plugin
    assert message["title"] not in message["text"]
    plugin._fetch_balance.assert_not_called()


@pytest.mark.parametrize(
    "grand_stop,gambler_mode",
    [(True, False), (False, False), (True, True), (False, True)],
)
def test_jackpot_footer_matches_actual_stop_or_continue(plugin, grand_stop, gambler_mode):
    plugin._notify = True
    plugin._grand_stop = grand_stop
    plugin._gambler_mode = gambler_mode
    plugin._reserve_beans = 99970
    plugin._do_draw.side_effect = [
        {"ret": 0, "data": {"prize_text": "谢谢参与"}},
        {"ret": 0, "data": {"prize_text": "邀请卡"}},
        {"ret": 0, "data": {"prize_text": "谢谢参与"}},
    ]

    plugin._lottery_run()

    jackpot = [
        call.kwargs
        for call in plugin.post_message.call_args_list
        if "命中大奖" in call.kwargs["title"]
    ]
    assert len(jackpot) == 1
    lines = [jackpot[0]["title"], *jackpot[0]["text"].splitlines()]
    module.datetime.strptime("🕒 2026-" + lines[1][2:], "🕒 %Y-%m-%d %H:%M")
    assert lines[2:6] == [
        "🏆 邀请卡 ×1",
        "🎲 已抽：2 次",
        "💰 余额：99980 憨豆",
        "",
    ]
    expected_action = (
        "🎲 赌徒模式·继续"
        if gambler_mode
        else ("🛑 已按设置停止" if grand_stop else "🎲 未止损·继续")
    )
    assert lines[-1] == expected_action
    assert all(module._notice_len(line) <= 14 for line in lines)
    stops = grand_stop and not gambler_mode
    expected_draws = 2 if stops else 3
    assert plugin._do_draw.call_count == expected_draws
    assert aggregate(plugin)["totals"]["count"] == expected_draws
    assert aggregate(plugin)["totals"]["cost"] == expected_draws * 10
    assert plugin._fetch_balance.call_count == 2  # 初始与最终校准，无通知额外请求。


def test_jackpot_uses_existing_vip_balance_calibration(plugin):
    plugin._notify = True
    plugin._grand_stop = True
    plugin._do_draw.return_value = {"ret": 0, "data": {"prize_text": "VIP × 7 天"}}
    plugin._fetch_balance.side_effect = [(100000, 10), (1099990, 10), (1099990, 10)]

    plugin._lottery_run()

    jackpot = plugin.post_message.call_args_list[0].kwargs
    assert jackpot["title"] == "🎊 HHCLUB·命中大奖"
    assert jackpot["text"].splitlines()[3] == "💰 余额1099990憨豆"
    assert plugin._fetch_balance.call_count == 3  # 只保留原有的 VIP 校准请求。
    assert aggregate(plugin)["totals"]["earned"] == 1000000
    assert plugin._do_draw.call_count == 1


def test_jackpot_notification_respects_disabled_switch(plugin):
    plugin._send_jackpot_notification("邀请卡", 1, 99990)
    plugin.post_message.assert_not_called()
    plugin._fetch_balance.assert_not_called()
