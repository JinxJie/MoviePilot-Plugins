"""Real-host offline regressions; every HTTP request is replaced locally."""

import inspect
import json
import threading
from copy import deepcopy
from types import SimpleNamespace
from unittest.mock import Mock

import app.plugins.pandaptwheel as module
import pytest
from app.plugins.pandaptwheel import PandaPTWheel
from app.plugins.pandaptwheel.helpers import (
    BATCH_OPTIONS,
    AccountingError,
    load_site_credentials,
    parse_page,
    parse_prizes,
    parse_record_prizes,
)
from app.sdk.plugin import _PluginBase
from fastapi import FastAPI
from fastapi.testclient import TestClient


def response(payload=None, text="", status=200):
    return Mock(status_code=status, text=text, json=Mock(return_value=payload))


@pytest.fixture
def plugin(monkeypatch):
    obj = PandaPTWheel()
    store = {}
    obj.get_data = lambda key: deepcopy(store.get(key))
    obj.save_data = lambda key, value: store.update({key: deepcopy(value)})
    obj.update_config = Mock()
    obj.post_message = Mock()
    obj._site_service = Mock(return_value={"cookie": "test=value", "ua": "test-UA"})
    obj.init_plugin({"notify": False, "grand_stop": False, "max_count": 1})
    client = Mock()
    client.get_res.return_value = response(text="当前用户拥有魔力：2363777.0<br>每次抽奖需要魔力：2000")
    client.post_res.return_value = response({"ret": 0, "data": {"prize_text": "魔力 1000", "duration": 1200}})
    monkeypatch.setattr(module, "RequestUtils", Mock(return_value=client))
    # 重试与核对等待不应真的睡满；否则单个用例要跑几十秒。
    monkeypatch.setattr(module.time, "sleep", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(obj._stop, "wait", lambda *_args, **_kwargs: False)
    return obj


@pytest.fixture
def deferred(monkeypatch):
    threads = []

    class Thread:
        def __init__(self, target, args, **kwargs):
            self.target, self.args = target, args
            self.live = False
            threads.append(self)

        def start(self):
            self.live = True

        def is_alive(self):
            return self.live

        def join(self, timeout=None):
            pass

        def run(self):
            try:
                self.target(*self.args)
            finally:
                self.live = False

    monkeypatch.setattr(module.threading, "Thread", Thread)
    return threads


def run(plugin, deferred):
    assert plugin._api_workbench_start()["success"]
    deferred[-1].run()
    return plugin._api_workbench()


def test_metadata_and_local_contract(plugin):
    assert isinstance(plugin, _PluginBase)
    assert plugin.plugin_version == "3.0.5"
    assert plugin.plugin_config_prefix == "pandaptwheel_"
    assert plugin.get_render_mode() == ("vue", "dist/assets")
    form, defaults = plugin.get_form()
    assert defaults["clean_mail"] is False
    assert defaults["batch_size"] == 1
    assert defaults["cookie_source"] == "site"
    assert defaults["cookie"] == ""
    assert set(defaults) >= {
        "enabled",
        "cron",
        "interval",
        "max_count",
        "reserve_beans",
        "notify",
        "notify_interval",
        "grand_stop",
        "gambler_mode",
        "big_prize_keywords",
        "onlyonce",
        "stop_current",
        "batch_size",
        "cookie_source",
        "cookie",
    }
    plugin._site_service.side_effect = AssertionError("Local GET must not resolve credentials")
    json.dumps((form, defaults, plugin.get_page(), plugin._api_workbench()))
    assert not module.RequestUtils.called
    assert plugin._api_workbench()["total"] == {"rounds": 0, "count": 0, "cost": 0, "earned": 0, "pnl": 0, "wins": 0}
    assert plugin.get_sidebar_nav() == [
        {
            "nav_key": "main",
            "title": "PANDA 工作台",
            "icon": "mdi-ferris-wheel",
            "section": "organize",
            "permission": "manage",
            "order": 23,
        }
    ]


def test_api_registration_and_dispatch(plugin, deferred):
    app = FastAPI()
    routes = plugin.get_api()
    assert {route["path"] for route in routes} == {
        "/workbench",
        "/workbench/start",
        "/workbench/stop",
        "/workbench/refresh",
        "/workbench/resolve",
    }
    for route in routes:
        assert route["auth"] == "bear"
        if route["path"] not in ("/workbench/refresh", "/workbench/resolve"):
            assert not inspect.signature(route["endpoint"]).parameters
        app.add_api_route(route["path"], route["endpoint"], methods=route["methods"])
    with TestClient(app) as client:
        assert client.get("/workbench").json()["state"] == "idle"
        assert client.post("/workbench/start").json()["success"]
        assert not client.post("/workbench/start").json()["success"]
        assert client.get("/workbench/start").status_code == 405
        assert client.post("/workbench/stop").json()["success"]
    deferred[0].run()
    assert not module.RequestUtils.called


def test_single_exact_request_and_ledger(plugin, deferred):
    client = module.RequestUtils.return_value
    client.get_res.side_effect = [
        response(text=BALANCE_TEXT),
        response(records_payload([])),
        response(text="当前用户拥有魔力：2362777.0<br>每次抽奖需要魔力：2000"),
    ]
    snapshot = run(plugin, deferred)
    client.post_res.assert_called_once_with(
        "https://pandapt.net/plugin/lucky-draw", data={}, allow_redirects=False, timeout=plugin.DRAW_TIMEOUT
    )
    assert snapshot["total"] == {"rounds": 1, "count": 1, "cost": 2000, "earned": 1000, "pnl": -1000, "wins": 1}
    assert snapshot["balance"]["value"] == 2362777
    assert snapshot["records"][0]["balance"] == 2362777
    assert snapshot["records"][0]["balance_final"] is True
    assert client.get_res.call_count == 3
    assert snapshot["cost_per_draw"] == 2000
    assert snapshot["records"][0]["prizes"]["魔力 1000"]["count"] == 1
    assert snapshot["outcome_unknown"] is None
    assert snapshot["today"] == snapshot["retained"] == snapshot["total"]
    assert snapshot["daily"][0]["pnl"] == -1000
    assert snapshot["scope"]["rounds"] == 1
    assert snapshot["state"] == "idle"


@pytest.mark.parametrize("size", [10, 20, 50, 100])
def test_all_confirmed_batch_options(plugin, deferred, size):
    plugin.init_plugin({"batch_size": size, "max_count": size, "notify": False, "grand_stop": False})
    client = module.RequestUtils.return_value
    client.post_res.return_value = response({"ret": 0, "data": {"prize_text": "<br>".join(["魔力 1000"] * size)}})
    snapshot = run(plugin, deferred)
    client.post_res.assert_called_once_with(
        "https://pandapt.net/plugin/lucky-draw-bulk",
        data={"option": BATCH_OPTIONS[size]},
        allow_redirects=False,
        timeout=plugin.DRAW_TIMEOUT,
    )
    assert snapshot["total"]["count"] == size
    assert snapshot["total"]["cost"] == size * 2000
    assert snapshot["total"]["earned"] == size * 1000


PANDA_BULK_TEXT = "2 次 补签卡 1 <br>3 次 魔力 1000 <br>1 次 上传量 20 GB<br>4 次 谢谢参与"
PANDA_ROWS = [
    "谢谢参与",
    "补签卡 1",
    "谢谢参与",
    "魔力 500",
    "谢谢参与",
    "谢谢参与",
    "上传量 20 GB",
    "魔力 200",
    "魔力 1000",
    "补签卡 1",
]


def records_payload(results, total=222, first_id=101):
    return {
        "code": 0,
        "msg": "luckydraw.winningrecords",
        "draw": 1,
        "recordsTotal": total,
        "recordsFiltered": total,
        "data": [
            {
                "id": first_id + index,
                "created_at": "2026-12-05 19:56",
                "cost_bonus": "2000",
                "result": result,
            }
            for index, result in enumerate(results)
        ],
    }


BALANCE_TEXT = "当前用户拥有魔力：2363777.0<br>每次抽奖需要魔力：2000"


def records_aware_get(records=None, text=BALANCE_TEXT):
    """余额页与可读的中奖明细；默认明细为空，用于“确认无新记录才重试”的判定。"""

    def get(url, *args, **kwargs):
        if url.endswith("/winning-records"):
            return response(records_payload(records or []))
        return response(text=text)

    return get


def test_real_panda_bulk_text_is_fully_accounted():
    result = parse_prizes(PANDA_BULK_TEXT, 10)
    assert result["count"] == 10
    assert result["wins"] == 6
    assert result["earned"] == 3000
    assert result["prizes"]["补签卡 1"] == {"type": "makeup", "count": 2, "total": 2, "value": 1}
    assert result["prizes"]["上传量 20 GB"] == {"type": "upload", "count": 1, "total": 20, "value": 20}
    assert result["prizes"]["谢谢参与"]["count"] == 4


def test_site_rows_are_authoritative_for_magic_amounts():
    result = parse_record_prizes(PANDA_ROWS)
    assert result["count"] == 10
    assert result["wins"] == 6
    # 聚合文本把 500/200/1000 合并显示成「3 次 魔力 1000」，逐条明细才是真实收益。
    assert result["earned"] == 1700
    assert result["prizes"]["魔力 500"]["count"] == 1
    assert result["prizes"]["魔力 200"]["count"] == 1


def test_bulk_accounting_uses_site_details(plugin, deferred):
    plugin.init_plugin({"batch_size": 10, "max_count": 10, "notify": False, "grand_stop": False})
    client = module.RequestUtils.return_value
    client.post_res.return_value = response({"ret": 0, "data": {"prize_text": PANDA_BULK_TEXT}})
    client.get_res.side_effect = [
        response(text="当前用户拥有魔力：2363777.0<br>每次抽奖需要魔力：2000"),
        response(records_payload(["谢谢参与"], first_id=100)),
        response(records_payload(PANDA_ROWS, first_id=101)),
    ]
    snapshot = run(plugin, deferred)
    assert snapshot["total"] == {"rounds": 1, "count": 10, "cost": 20000, "earned": 1700, "wins": 6, "pnl": -18300}
    assert snapshot["prizes"][0]["name"] == "谢谢参与"
    assert snapshot["outcome_unknown"] is None


def test_bulk_falls_back_to_text_when_details_unavailable(plugin, deferred):
    plugin.init_plugin({"batch_size": 10, "max_count": 10, "notify": False, "grand_stop": False})
    client = module.RequestUtils.return_value
    client.post_res.return_value = response({"ret": 0, "data": {"prize_text": PANDA_BULK_TEXT}})
    client.get_res.side_effect = [
        response(text="当前用户拥有魔力：2363777.0<br>每次抽奖需要魔力：2000"),
        response({"code": 1, "msg": "error"}),
    ]
    snapshot = run(plugin, deferred)
    assert snapshot["total"]["count"] == 10
    assert snapshot["total"]["earned"] == 3000
    assert snapshot["outcome_unknown"] is None


def test_resolve_recovers_prizes_from_site_details(plugin, deferred):
    plugin.init_plugin({"batch_size": 10, "max_count": 10, "notify": False, "grand_stop": False})
    client = module.RequestUtils.return_value
    client.post_res.side_effect = TimeoutError("lost")
    # 明细读不到时不能证明未扣费：只提交一次，按已消耗归档并继续，不重发本批。
    client.get_res.side_effect = lambda *a, **k: response(text=BALANCE_TEXT)
    run(plugin, deferred)
    assert client.post_res.call_count == 1
    assert plugin._api_workbench()["unknown_history"][-1]["count"] == 10
    plugin.init_plugin({"batch_size": 10, "max_count": 10, "notify": False, "grand_stop": False})
    client.post_res.reset_mock()
    client.post_res.return_value = response({"ret": 0, "data": {"prize_text": "魔力 1000"}})
    client.get_res.side_effect = [
        response(text=BALANCE_TEXT),
        response(records_payload(["谢谢参与"], first_id=100)),
        response(records_payload(["魔力 1000"] * 10, first_id=101)),
    ]
    snapshot = run(plugin, deferred)
    assert snapshot["total"]["count"] == 10
    assert snapshot["total"]["cost"] == 20000


@pytest.mark.parametrize(
    "bad",
    [{"ret": 0, "data": {}}, {"ret": 0, "data": {"prize_text": "未知奖品"}}],
)
def test_executed_but_unparsable_is_archived_and_round_advances(plugin, deferred, bad):
    client = module.RequestUtils.return_value
    client.post_res.return_value = response(bad)
    snapshot = run(plugin, deferred)
    # 站点已确认执行：归档、按已消耗推进，绝不重发本批。
    assert snapshot["outcome_unknown"] is None
    assert snapshot["unknown_history"]
    assert snapshot["unknown_history"][-1]["count"] == 1
    # 已执行即计入本轮进度：达到每轮上限后正常结束，不会重复提交同一批。
    assert client.post_res.call_count == 1
    assert snapshot["records"] == []
    assert snapshot["total"]["count"] == 0


@pytest.mark.parametrize("bad", [None, {}, {"ret": False}, {"ret": "0"}])
def test_invalid_response_is_verified_unbilled_before_retry(plugin, deferred, bad):
    client = module.RequestUtils.return_value
    client.get_res.side_effect = records_aware_get()
    client.post_res.return_value = response(bad)
    snapshot = run(plugin, deferred)
    # 响应无效不代表已执行；确认无新记录且余额未变 → 允许有界重试。
    assert client.post_res.call_count == plugin.MAX_CONSECUTIVE_ERRORS
    assert snapshot["unknown_history"] == []
    assert snapshot["total"]["cost"] == 0


def test_lost_post_is_verified_unbilled_and_bounded(plugin, deferred):
    module.RequestUtils.return_value.get_res.side_effect = records_aware_get()
    module.RequestUtils.return_value.post_res.side_effect = TimeoutError("Cookie=secret")
    snapshot = run(plugin, deferred)
    assert "secret" not in json.dumps(snapshot)
    assert snapshot["outcome_unknown"] is None
    assert snapshot["total"]["cost"] == 0
    # 确认未扣费才重试，且重试有上限。
    assert module.RequestUtils.return_value.post_res.call_count == plugin.MAX_CONSECUTIVE_ERRORS


def test_unreadable_record_baseline_is_archived_instead_of_retried(plugin, deferred):
    # 明细接口读不到时无法证明“无新记录”，不能仅凭余额相同就补发付费请求。
    module.RequestUtils.return_value.post_res.side_effect = TimeoutError("lost")
    run(plugin, deferred)
    snapshot = plugin._api_workbench()
    assert module.RequestUtils.return_value.post_res.call_count == 1
    assert snapshot["unknown_history"][-1]["count"] == 1


def test_explicit_refusal_clears_pending_without_false_cost(plugin, deferred):
    module.RequestUtils.return_value.post_res.return_value = response({"ret": 1, "msg": "余额不足"})
    snapshot = run(plugin, deferred)
    assert snapshot["total"]["cost"] == 0
    assert snapshot["outcome_unknown"] is None
    assert "余额不足" in snapshot["error"]
    module.RequestUtils.return_value.post_res.assert_called_once()


def test_clearing_archived_unknown_history(plugin, deferred):
    plugin.init_plugin({"batch_size": 10, "max_count": 10, "notify": False, "grand_stop": False})
    module.RequestUtils.return_value.post_res.return_value = response({"ret": 0, "data": {"prize_text": "未知奖品"}})
    snapshot = run(plugin, deferred)
    assert snapshot["unknown_history"]
    result = plugin._api_workbench_resolve(module.ResolveRequest(consumed=False))
    assert result["success"] and "历史待核对" in result["message"]
    assert plugin._api_workbench()["unknown_history"] == []
    assert not plugin._api_workbench_resolve(module.ResolveRequest(consumed=False))["success"]


def test_round_start_archives_leftover_pending(plugin):
    with plugin._data_lock:
        data = plugin._load_data()
        data["pending"] = {
            "id": "leftover",
            "time": "2026-12-01T00:00:00+08:00",
            "count": 10,
            "cost": 20000,
            "round_id": "leftover-round",
            "status": "outcome_unknown",
        }
        plugin.save_data(plugin.DATA_KEY, data)
    assert plugin._api_workbench_start()["success"]
    assert plugin._load_data().get("pending") is None
    assert plugin._api_workbench()["unknown_history"][-1]["count"] == 10


def test_refresh_reports_actionable_credential_error(plugin):
    plugin._site_service.side_effect = RuntimeError("请在 MoviePilot 站点管理配置 pandapt.net Cookie")
    result = plugin._api_workbench_refresh()
    assert not result["success"]
    assert "站点管理" in result["message"]
    assert plugin._api_workbench()["site_records"]["error"] == result["message"]
    plugin._site_service.side_effect = RuntimeError("Cookie=secret123 失效")
    result = plugin._api_workbench_refresh()
    assert "secret123" not in json.dumps(result)
    assert "secret123" not in json.dumps(plugin._api_workbench())


def test_bulk_incomplete_aggregate_is_archived_not_counted(plugin, deferred):
    plugin.init_plugin({"batch_size": 10, "max_count": 10, "notify": False})
    module.RequestUtils.return_value.post_res.return_value = response(
        {"ret": 0, "data": {"prize_text": "总计魔力 10000<br>VIP 7天"}}
    )
    snapshot = run(plugin, deferred)
    assert snapshot["total"]["count"] == 0
    assert snapshot["unknown_history"]
    assert snapshot["unknown_history"][-1]["count"] == 10
    assert snapshot["outcome_unknown"] is None


def test_journal_precedes_post_and_silent_storage_failure_prevents_post(plugin, deferred):
    def paid(*args, **kwargs):
        assert plugin._load_data()["pending"]["status"] == "outcome_unknown"
        return response({"ret": 0, "data": {"prize_text": "魔力 1000"}})

    module.RequestUtils.return_value.post_res.side_effect = paid
    assert run(plugin, deferred)["total"]["count"] == 1
    module.RequestUtils.return_value.post_res.reset_mock()
    original = plugin.save_data

    def drop_pending(key, value):
        if not value.get("pending"):
            original(key, value)

    plugin.save_data = drop_pending
    run(plugin, deferred)
    module.RequestUtils.return_value.post_res.assert_not_called()
    assert not plugin._api_workbench_start()["success"]


def test_commit_failure_does_not_resubmit_when_balance_dropped(plugin, deferred):
    original = plugin.save_data
    balances = iter([2363777, 2361777, 2361777, 2361777])

    def fail_commit(key, data):
        if data["totals"].get("count"):
            raise OSError("disk full")
        original(key, data)

    plugin.save_data = fail_commit
    module.RequestUtils.return_value.get_res.side_effect = lambda *a, **k: response(
        text=f"当前用户拥有魔力：{next(balances, 2361777)}.0<br>每次抽奖需要魔力：2000"
    )
    snapshot = run(plugin, deferred)
    # 余额已减少说明站点已扣费：只补记消耗且失败时不重发，避免重复消费。
    assert snapshot["total"]["count"] == 0
    module.RequestUtils.return_value.post_res.assert_called_once()


def test_stop_during_post_still_commits_confirmed_result(plugin, deferred):
    plugin.init_plugin({"max_count": 2, "notify": False, "grand_stop": False})

    def paid(*args, **kwargs):
        plugin._api_workbench_stop()
        return response({"ret": 0, "data": {"prize_text": "魔力 1000"}})

    module.RequestUtils.return_value.post_res.side_effect = paid
    snapshot = run(plugin, deferred)
    assert snapshot["total"]["count"] == 1
    assert snapshot["records"][0]["stop_reason"] == "已停止"
    assert snapshot["outcome_unknown"] is None
    module.RequestUtils.return_value.post_res.assert_called_once()


def test_config_takeover_cancel_and_latest_once(plugin, deferred):
    assert plugin._start_worker()[0]
    plugin.init_plugin({"onlyonce": True, "notify": False, "max_count": 1})
    plugin.init_plugin({"onlyonce": True, "notify": False, "max_count": 1})
    deferred[0].run()
    assert len(deferred) == 2
    deferred[1].run()
    assert plugin._api_workbench()["total"]["count"] == 1
    assert plugin._start_worker()[0]
    plugin.init_plugin({"onlyonce": True})
    plugin._api_workbench_stop()
    deferred[2].run()
    assert len(deferred) == 3


def test_cron_shared_admission_and_shutdown(plugin, deferred):
    plugin.init_plugin({"enabled": True, "cron": "5 0 * * *"})
    assert plugin.get_service()[0]["id"] == "pandaptwheel"
    assert plugin._api_workbench()["next_run"]
    assert plugin.get_service()[0]["func"]()[0]
    assert not plugin._api_workbench_start()["success"]
    assert plugin.stop_service() is False
    deferred[0].run()
    assert plugin.stop_service() is None
    plugin.init_plugin({"enabled": True, "onlyonce": True})
    assert not plugin.get_state()
    assert not plugin.get_service()
    assert not plugin._api_workbench_start()["success"]


@pytest.mark.parametrize("grand_stop", [True, False])
@pytest.mark.parametrize("extra_prizes", [[], ["邀请卡 1张"]])
@pytest.mark.parametrize("live_balance", [0, 1234567.25])
def test_big_prize_notification_lists_only_triggering_prizes(
    plugin, deferred, monkeypatch, grand_stop, extra_prizes, live_balance
):
    plugin.init_plugin({"batch_size": 10, "max_count": 10, "notify": True, "grand_stop": grand_stop, "interval": 1})
    monkeypatch.setattr(module, "_now", lambda: "2026-12-07 14:13:31")
    plugin._stop = Mock()
    plugin._stop.wait.return_value = False
    plugin._stop.is_set.return_value = False
    client = module.RequestUtils.return_value
    client.post_res.return_value = response({"ret": 0, "data": {"prize_text": PANDA_BULK_TEXT}})
    client.get_res.side_effect = [
        response(text="当前用户拥有魔力：2363777.0<br>每次抽奖需要魔力：2000"),
        response(records_payload(["谢谢参与"], first_id=100)),
        response(records_payload(["谢谢参与", "补签卡 1", "VIP 7 Day(s)"] + extra_prizes
                                 + ["谢谢参与"] * (7 - len(extra_prizes)), first_id=101)),
        response(text=f"当前用户拥有魔力：{live_balance}<br>每次抽奖需要魔力：2000"),
        response(text=f"当前用户拥有魔力：{live_balance}<br>每次抽奖需要魔力：2000"),
    ]
    snapshot = run(plugin, deferred)
    big = [call for call in plugin.post_message.call_args_list if "命中大奖" in call.kwargs["title"]]
    assert len(big) == 1
    text = big[0].kwargs["text"]
    preview = [big[0].kwargs["title"], *text.splitlines()]
    prize_line = "🏆 VIP 7 D…等2项" if extra_prizes else "🏆VIP7Day(s)×1"
    balance_line = "💰 余额：0 魔力" if live_balance == 0 else "💰1234567.25魔力"
    assert preview[1:6] == [
        "🕒 12-07 14:13",
        prize_line,
        "🎲 已抽：10 次",
        balance_line,
        "",
    ]
    assert preview[6] == ("🛑 已按设置停止" if grand_stop else "🎲 继续抽奖")
    assert all(module._notice_len(line) <= 14 for line in preview)
    if extra_prizes:
        assert "🎁 完整奖品" in text and "VIP 7 Day(s)" in text and "邀请卡 1张" in text
    # 普通奖品不得出现在大奖播报里。
    assert "谢谢参与" not in text
    assert "补签卡" not in text
    assert client.get_res.call_count == 5
    client.post_res.assert_called_once()
    assert snapshot["total"]["count"] == 10
    assert snapshot["total"]["cost"] == 20000
    assert snapshot["total"]["earned"] == 0
    assert snapshot["records"][0]["balance"] == live_balance
    assert snapshot["records"][0]["balance_final"] is True


@pytest.mark.parametrize("notify", [True, False])
@pytest.mark.parametrize("grand_stop", [True, False])
@pytest.mark.parametrize("failure", ["network", "http", "parse"])
def test_jackpot_balance_failure_does_not_stop_or_repeat_draws(
    plugin, deferred, monkeypatch, notify, grand_stop, failure
):
    logs = Mock()
    monkeypatch.setattr(module, "logger", logs)
    plugin.init_plugin({"max_count": 2, "notify": notify, "grand_stop": grand_stop})
    monkeypatch.setattr(plugin, "_latest_record_id", lambda _client: None)
    client = module.RequestUtils.return_value
    unavailable = {
        "network": OSError("offline"),
        "http": response(status=503),
        "parse": response(text="请登录"),
    }[failure]
    client.get_res.side_effect = (
        [response(text=BALANCE_TEXT)]
        + ([unavailable] if notify else [])
        + [response(text=BALANCE_TEXT), response(text=BALANCE_TEXT)]
    )
    client.post_res.side_effect = [
        response({"ret": 0, "data": {"prize_text": "VIP 7天"}}),
        response({"ret": 0, "data": {"prize_text": "谢谢参与"}}),
    ]
    snapshot = run(plugin, deferred)
    draws = 1 if grand_stop else 2
    assert client.post_res.call_count == draws
    assert client.get_res.call_count == draws + 1 + int(notify)
    assert snapshot["total"]["count"] == draws
    assert snapshot["total"]["cost"] == draws * 2000
    assert snapshot["total"]["earned"] == 0
    assert snapshot["outcome_unknown"] is None
    assert not plugin._storage_failed
    if notify:
        jackpot = next(call.kwargs for call in plugin.post_message.call_args_list if "命中大奖" in call.kwargs["title"])
        assert jackpot["text"].splitlines()[3] == "💰 余额：获取失败 魔力"
        assert any("大奖通知余额读取失败" in call.args[0] for call in logs.warning.call_args_list)
    else:
        client.post_res.assert_called()
        plugin.post_message.assert_not_called()
        assert not any("大奖通知余额读取失败" in call.args[0] for call in logs.warning.call_args_list)


def test_notification_balance_read_does_not_write_storage(plugin, monkeypatch):
    store = Mock(side_effect=AssertionError("notification must be read-only"))
    monkeypatch.setattr(plugin, "_store", store)
    assert plugin._read_balance(module.RequestUtils.return_value) == (2363777, 2000)
    store.assert_not_called()


@pytest.mark.parametrize("max_count,reserve,batch,expected", [(1, 2363777, 1, 0), (1, 2361777, 1, 1)])
def test_count_reserve_and_batch_remainder(plugin, deferred, max_count, reserve, batch, expected):
    plugin.init_plugin({"max_count": max_count, "reserve_beans": reserve, "batch_size": batch, "notify": False})
    snapshot = run(plugin, deferred)
    assert snapshot["total"]["count"] == expected
    assert module.RequestUtils.return_value.post_res.call_count == expected


def test_batch_larger_than_round_cap_is_rejected_not_downgraded(plugin):
    plugin.init_plugin({"max_count": 1, "batch_size": 10, "notify": False})
    result = plugin._api_workbench_start()
    assert not result["success"]
    assert "每轮上限" in result["message"] and "10" in result["message"]
    assert plugin._api_workbench()["total"]["count"] == 0


def test_partial_remainder_stops_without_single_draw_downgrade(plugin, deferred, monkeypatch):
    plugin.init_plugin({"max_count": 15, "batch_size": 10, "notify": False, "grand_stop": False, "interval": 1})
    monkeypatch.setattr(plugin._stop, "wait", Mock(return_value=False))
    client = module.RequestUtils.return_value
    client.post_res.return_value = response({"ret": 0, "data": {"prize_text": "魔力 1000"}})
    client.get_res.side_effect = [
        response(text="当前用户拥有魔力：2363777.0<br>每次抽奖需要魔力：2000"),
        response(records_payload(["谢谢参与"], first_id=100)),
        response(records_payload(["魔力 1000"] * 10, first_id=101)),
    ]
    snapshot = run(plugin, deferred)
    # 只做完整的 10 连，剩余 5 抽不静默降级成单抽。
    assert snapshot["total"]["count"] == 10
    client.post_res.assert_called_once()
    assert "剩余 5 抽不足一批 10 抽" in snapshot["records"][0]["stop_reason"]


def test_account_history_refresh_is_read_only_and_keeps_unknown_history(plugin, deferred):
    module.RequestUtils.return_value.post_res.side_effect = TimeoutError()
    before = run(plugin, deferred)
    calls_before_refresh = module.RequestUtils.return_value.post_res.call_count
    client = module.RequestUtils.return_value
    client.get_res.side_effect = [
        response(text="当前用户拥有魔力：10000<br>每次抽奖需要魔力：2000"),
        response(
            {
                "code": 0,
                "msg": "luckydraw.winningrecords",
                "draw": 1,
                "recordsTotal": 200,
                "recordsFiltered": 200,
                "data": [{"created_at": "2026-12-05 10:00:00", "cost_bonus": "2000", "result": "<b>VIP 7天</b>"}],
            }
        ),
    ]
    assert plugin._api_workbench_refresh()["success"]
    client.get_res.assert_called_with(
        "https://pandapt.net/plugin/lucky-draw/winning-records",
        params={"__format": "data-table", "draw": 1, "start": 0, "length": 50},
        allow_redirects=False,
    )
    after = plugin._api_workbench()
    assert after["total"] == before["total"]
    assert after["unknown_history"] == before["unknown_history"]
    assert after["site_records"]["total"] == 200
    assert after["site_records"]["records"][0]["result"] == "VIP 7天"
    # 只读刷新不应产生新的付费提交。
    assert client.post_res.call_count == calls_before_refresh
    assert plugin._api_workbench_start()["success"]


def test_totals_outlive_retained_window(plugin, deferred):
    data = plugin._load_data()
    data["totals"] = {"rounds": 500, "count": 5000, "cost": 10000000, "earned": 6000000, "wins": 4000}
    plugin.save_data(plugin.DATA_KEY, data)
    snapshot = run(plugin, deferred)
    assert snapshot["retained"]["count"] == 1
    assert snapshot["total"]["rounds"] == 501
    assert snapshot["total"]["count"] == 5001
    assert snapshot["total"]["pnl"] == -4001000


@pytest.mark.parametrize(
    "raw,expected",
    [
        ("魔力 5,000", 5000),
        ("5000魔力", 5000),
        ("VIP 7天", 0),
        ("VIP已兑换50000魔力", 50000),
        ("邀请卡 1张", 0),
        ("彩虹ID 7天", 0),
    ],
)
def test_prize_economics(raw, expected):
    assert parse_prizes(raw, 1)["earned"] == expected


def test_aggregate_counts_and_sanitization():
    result = parse_prizes("<b>魔力 1000</b> × 9次<br>VIP 7天", 10)
    assert result["earned"] == 9000 and result["count"] == 10
    with pytest.raises(AccountingError):
        parse_prizes("VIP已折算魔力", 1)
    with pytest.raises(AccountingError):
        parse_prizes("魔力 1000 × 9次", 10)
    assert parse_page("<script>bad</script>当前用户拥有魔力：2,363,777.0<br>每次抽奖需要魔力：2000") == (2363777, 2000)
    with pytest.raises(AccountingError):
        parse_page("请登录")


def test_manual_cookie_source_is_saved_masked_and_used(plugin):
    plugin.init_plugin(
        {
            "cookie": "  Cookie: a=1; b=2;\n c=3  ",
            "cookie_source": "manual",
            "host": "evil.example",
            "clean_mail": True,
        }
    )
    saved = plugin.update_config.call_args.args[0]
    assert saved["cookie_source"] == "manual"
    assert saved["cookie"] == "a=1; b=2; c=3"
    assert "host" not in saved
    assert saved["clean_mail"] is True
    plugin._site_service.side_effect = AssertionError("手动模式不得读取站点管理")
    assert load_site_credentials(None, "manual", saved["cookie"])["cookie"] == "a=1; b=2; c=3"
    snapshot = plugin._api_workbench()
    assert "a=1" not in json.dumps(snapshot)


def test_site_cookie_source_ignores_manual_value(plugin):
    plugin.init_plugin({"cookie": "manual=1", "cookie_source": "site"})
    saved = plugin.update_config.call_args.args[0]
    assert saved["cookie_source"] == "site"
    assert saved["cookie"] == ""
    plugin._site_service.assert_not_called()
    assert load_site_credentials(plugin._site_service)["cookie"] == "test=value"
    plugin._site_service.assert_called_with("pandapt.net")


def test_manual_cookie_requires_value(plugin):
    plugin.init_plugin({"cookie_source": "manual", "cookie": "  "})
    with pytest.raises(RuntimeError, match="填写"):
        plugin._client()


@pytest.mark.parametrize(
    "status,fragment",
    [
        (302, "Cookie 已失效"),
        (401, "Cookie 已失效"),
        (403, "Cookie 已失效"),
        (500, "HTTP 500"),
    ],
)
def test_expired_or_failed_session_reports_actionable_reason(plugin, status, fragment):
    plugin.init_plugin({"cookie_source": "manual", "cookie": "uid=1", "notify": False})
    module.RequestUtils.return_value.get_res.return_value = response(status=status, text="<html>login</html>")
    result = plugin._api_workbench_refresh()
    assert not result["success"]
    assert fragment in result["message"]
    assert "uid=1" not in json.dumps(result)
    module.RequestUtils.return_value.post_res.assert_not_called()


def test_invalid_config_and_cron_fail_safe(plugin):
    plugin.init_plugin(
        {
            "interval": "nan",
            "max_count": "bad",
            "reserve_beans": -1,
            "batch_size": 99,
            "notify_interval": -2,
            "enabled": True,
            "cron": "bad",
        }
    )
    saved = plugin.update_config.call_args.args[0]
    assert (saved["interval"], saved["max_count"], saved["reserve_beans"], saved["batch_size"]) == (8, 0, 0, 1)
    assert plugin.get_service() == []
    assert plugin._api_workbench()["next_run"] is None


def test_real_thread_shutdown_waits_for_paid_result(plugin):
    entered = threading.Event()
    release = threading.Event()

    def paid(*args, **kwargs):
        entered.set()
        assert release.wait(3)
        return response({"ret": 0, "data": {"prize_text": "魔力 1000"}})

    module.RequestUtils.return_value.post_res.side_effect = paid
    assert plugin._start_worker()[0]
    worker = plugin._thread
    try:
        assert entered.wait(3)
        plugin.STOP_TIMEOUT = 0.01
        assert plugin.stop_service() is False
        assert plugin._api_workbench()["state"] == "stopping"
        assert not plugin._api_workbench_start()["success"]
        release.set()
        worker.join(3)
        assert not worker.is_alive()
        assert plugin._api_workbench()["total"]["count"] == 1
        assert plugin.stop_service() is None
    finally:
        release.set()
        worker.join(3)


@pytest.mark.parametrize(
    ("earned", "color"),
    [
        (4000, "🟢"),
        (2001, "🟢"),
        (2000, "🟢"),
        (1999, "🔴"),
        (1000, "🔴"),
        (0, "🔴"),
    ],
)
def test_summary_matches_result_and_keeps_non_currency_prizes_separate(
    plugin, earned, color
):
    record = {
        "count": 1,
        "cost": 2000,
        "earned": earned,
        "pnl": earned - 2000,
        "balance": 15000,
        "prizes": {"VIP 7天": {"count": 1}},
    }
    text = plugin._build_summary(record, "达到最大抽奖次数")
    assert all(module._notice_len(line) <= 14 for line in text.splitlines())
    assert f"{color} 盈亏" in text
    assert "VIP 7天" in text and "×1" in text
    assert "余额估" in text and "15,000 魔力" in text
    assert "⏹️ 达到上限" in text
    assert "非实时" not in text and "抱抱" not in text and "翻盘" not in text
    final_text = plugin._build_summary({**record, "balance_final": True}, "达到最大抽奖次数")
    assert "余额估" not in final_text and "余额：" in final_text and "15000 魔力" in final_text


@pytest.mark.parametrize(
    "field", ["pending", "unknown_history", "confirmed", "statistics_dirty"]
)
def test_notification_marks_incomplete_results_without_celebrating(plugin, field):
    data = plugin._load_data()
    data[field] = True if field == "statistics_dirty" else [{"id": "unresolved"}]
    plugin.save_data(plugin.DATA_KEY, data)
    plugin._notify(
        {"notify": True}, "🐼 竹篮盘点·本轮结束", "🎲 已确认：1 抽\n🟢 盈亏：+2000 魔力"
    )
    text = plugin.post_message.call_args.kwargs["text"]
    assert text.startswith("🕒 ")
    assert all(module._notice_len(line) <= 14 for line in text.splitlines())
    assert "🎲 已确认：1 抽" in text
    if field == "pending":
        assert "⚠️ 有1笔待核对" in text and "以下仅计已确认" in text
    elif field == "unknown_history":
        assert "⚠️ 历史待核对1笔" in text
    else:
        assert "ℹ️ 统计待补算" in text


def test_unknown_history_notification_warns_once_then_hides_from_workbench(plugin):
    data = plugin._load_data()
    data["unknown_history"] = [
        {"time": "2026-12-05 20:00:00", "count": 1, "cost": 2000, "reason": "unknown"}
    ]
    plugin.save_data(plugin.DATA_KEY, data)
    plugin._notify({"notify": True}, "🐼 竹篮盘点·本轮结束", "🎲 已确认：1 抽\n🟢 盈亏：+0 魔力")
    first = plugin.post_message.call_args.kwargs["text"]
    assert "⚠️ 历史待核对1笔" in first
    assert all(module._notice_len(line) <= 14 for line in first.splitlines())
    saved = plugin._load_data()["unknown_history"]
    assert saved[0]["handled"] is True and saved[0]["handled_at"]
    assert plugin._api_workbench()["unknown_history"] == []
    plugin.post_message.reset_mock()
    plugin._notify({"notify": True}, "🐼 竹篮盘点·本轮结束", "🎲 已确认：1 抽\n🟢 盈亏：+0 魔力")
    second = plugin.post_message.call_args.kwargs["text"]
    assert "历史待核对" not in second


def test_zero_draw_notification_explains_reserve_without_claiming_a_win(
    plugin, deferred
):
    plugin.init_plugin({"notify": True, "reserve_beans": 9999999})
    assert run(plugin, deferred)["total"]["count"] == 0
    module.RequestUtils.return_value.post_res.assert_not_called()
    text = plugin.post_message.call_args.kwargs["text"]
    assert all(module._notice_len(line) <= 14 for line in text.splitlines())
    assert "⏹️ 余额不足" in text
    assert "ℹ️ 暂无可盘点记录" in text
    assert "竹林大丰收" not in text


def test_failed_run_notification_explains_failure_without_celebrating(plugin, deferred):
    plugin.init_plugin({"notify": True})
    module.RequestUtils.return_value.get_res.return_value = response(text="请登录")
    assert run(plugin, deferred)["total"]["count"] == 0
    module.RequestUtils.return_value.post_res.assert_not_called()
    assert "任务停止" in plugin.post_message.call_args.kwargs["title"]
    text = plugin.post_message.call_args.kwargs["text"]
    assert "⏹️ 读取失败" in text
    assert "ℹ️ 暂无可盘点记录" in text
    assert "竹林大丰收" not in text


def test_progress_notifications_and_adaptive_wait(plugin, deferred, monkeypatch):
    plugin.init_plugin({"max_count": 2, "notify": True, "notify_interval": 1, "grand_stop": False, "interval": 1})
    monkeypatch.setattr(plugin._stop, "wait", Mock(return_value=False))
    snapshot = run(plugin, deferred)
    assert snapshot["total"]["count"] == 2
    plugin._stop.wait.assert_called_once_with(1.2)
    titles = [call.kwargs["title"] for call in plugin.post_message.call_args_list]
    assert sum("运行播报" in title for title in titles) == 2
    assert "本轮结束" in titles[-1]
    text = plugin.post_message.call_args.kwargs["text"]
    assert "-2000 魔力" in text
    assert all(module._notice_len(line) <= 14 for line in text.splitlines())


def test_grand_stop_waits_until_entire_batch_accounted(plugin, deferred):
    plugin.init_plugin({"batch_size": 10, "max_count": 20, "grand_stop": True, "notify": True})
    module.RequestUtils.return_value.post_res.return_value = response(
        {"ret": 0, "data": {"prize_text": "VIP 7天<br>魔力 1000 × 9次"}}
    )
    snapshot = run(plugin, deferred)
    assert snapshot["total"]["count"] == 10
    assert snapshot["records"][0]["stop_reason"] == "命中大奖后停止"
    assert snapshot["total"]["earned"] == 9000
    assert plugin.post_message.call_count == 2
    module.RequestUtils.return_value.post_res.assert_called_once()


@pytest.mark.parametrize("status", [302, 307, 403, 500])
def test_non_success_paid_http_status_retries_only_when_unbilled(plugin, deferred, status):
    module.RequestUtils.return_value.get_res.side_effect = records_aware_get()
    module.RequestUtils.return_value.post_res.return_value = response(status=status)
    snapshot = run(plugin, deferred)
    # 非 200 不代表已执行；确认无新记录且余额未变 → 有界重试，不记消费。
    assert snapshot["total"]["cost"] == 0
    assert module.RequestUtils.return_value.post_res.call_count == plugin.MAX_CONSECUTIVE_ERRORS


def test_bad_balance_or_credentials_prevent_paid_request(plugin, deferred):
    module.RequestUtils.return_value.get_res.return_value = response(text="请登录")
    assert run(plugin, deferred)["total"]["count"] == 0
    module.RequestUtils.return_value.post_res.assert_not_called()
    module.RequestUtils.reset_mock()
    plugin._site_service.return_value = None
    assert run(plugin, deferred)["total"]["count"] == 0
    module.RequestUtils.assert_not_called()


@pytest.mark.parametrize("failure", ["construct", "start"])
def test_thread_creation_failure_releases_admission(plugin, monkeypatch, failure):
    class FailedThread:
        def __init__(self, **kwargs):
            if failure == "construct":
                raise RuntimeError()

        def start(self):
            raise RuntimeError()

    monkeypatch.setattr(module.threading, "Thread", FailedThread)
    assert not plugin._api_workbench_start()["success"]
    assert plugin._active_token is None and not plugin._workers
    assert plugin.stop_service() is None


def test_malformed_storage_fails_closed(plugin):
    plugin.save_data(plugin.DATA_KEY, "broken")
    assert not plugin._api_workbench_start()["success"]
    snapshot = plugin._api_workbench()
    assert snapshot["error"]
    assert snapshot["total"]["count"] == 0
    module.RequestUtils.assert_not_called()


def test_refresh_failure_preserves_cached_account_history(plugin):
    before = plugin._load_data()
    before["site_records"]["records"] = [{"created_at": "2026-12-05", "cost_bonus": 2000, "result": "VIP"}]
    plugin.save_data(plugin.DATA_KEY, before)
    module.RequestUtils.return_value.get_res.side_effect = TimeoutError()
    assert not plugin._api_workbench_refresh()["success"]
    snapshot = plugin._api_workbench()
    assert snapshot["site_records"]["records"] == before["site_records"]["records"]
    assert snapshot["site_records"]["error"]
    assert snapshot["total"]["count"] == 0
    module.RequestUtils.return_value.post_res.assert_not_called()


@pytest.mark.parametrize("raw", ["VIP未兑换50000魔力", "VIP已兑换500000魔力", "VIP已兑换魔力500000"])
def test_vip_conversion_is_not_inferred_from_partial_text(raw):
    with pytest.raises(AccountingError):
        parse_prizes(raw, 1)


def test_canonical_v3_site_credentials_are_lazy_and_fixed_domain(plugin, monkeypatch):
    from app.db.oper.site import SiteOper

    lookup = Mock(
        return_value=SimpleNamespace(domain="https://pandapt.net/", cookie="site=value", ua="site-UA", proxy=1)
    )
    monkeypatch.setattr(SiteOper, "get_by_domain", lookup)
    plugin._site_service = None
    plugin._api_workbench()
    lookup.assert_not_called()
    assert load_site_credentials() == {"cookie": "site=value", "ua": "site-UA", "proxy": True}
    lookup.assert_called_once_with("pandapt.net")
    lookup.return_value.domain = "https://evilpandapt.net/"
    with pytest.raises(RuntimeError, match="域名"):
        load_site_credentials()
    lookup.return_value = None
    with pytest.raises(RuntimeError, match="站点管理"):
        load_site_credentials()


@pytest.mark.parametrize("page,limit", [(3, 10), (2, 25), (1, 50), (4, 100), (-2, 10)])
def test_refresh_pagination_route(plugin, page, limit):
    app = FastAPI()
    app.add_api_route("/workbench/refresh", plugin._api_workbench_refresh, methods=["POST"])
    site = module.RequestUtils.return_value
    site.get_res.side_effect = [
        response(text="当前用户拥有魔力：10000<br>每次抽奖需要魔力：2000"),
        response({"code": 0, "draw": 1, "data": [], "recordsTotal": 200, "recordsFiltered": 200}),
    ]
    with TestClient(app) as client:
        result = client.post("/workbench/refresh", json={"page": page, "limit": limit})
        assert result.status_code == 200
        assert result.json()["success"]
    actual_page = max(1, page)
    site.get_res.assert_called_with(
        "https://pandapt.net/plugin/lucky-draw/winning-records",
        params={"__format": "data-table", "draw": 1, "start": (actual_page - 1) * limit, "length": limit},
        allow_redirects=False,
    )
    records = plugin._api_workbench()["site_records"]
    assert records["page"] == actual_page and records["limit"] == limit
    site.post_res.assert_not_called()


@pytest.mark.parametrize("body", [{"page": "bad"}, {"page": True}, {"limit": 7}, {"limit": "50"}, {"unknown": 1}])
def test_refresh_pagination_rejects_invalid_body_before_network(plugin, body):
    app = FastAPI()
    app.add_api_route("/workbench/refresh", plugin._api_workbench_refresh, methods=["POST"])
    with TestClient(app) as client:
        assert client.post("/workbench/refresh", json=body).status_code == 422
    module.RequestUtils.assert_not_called()


@pytest.mark.parametrize(
    "value, expected", [(True, True), (False, False), ("false", False), ("true", True)]
)
def test_mail_option_normalization_and_one_shot_default(plugin, value, expected):
    plugin.init_plugin({"clean_mail": value})
    saved = plugin.update_config.call_args.args[0]
    assert saved["clean_mail"] is expected
    assert saved["confirm_unknown_mail"] is False


def test_unknown_mail_confirmation_preserves_history_and_accounts(plugin, monkeypatch):
    data = plugin._load_data()
    data["unknown_history"] = [
        {"time": "2026-12-07", "count": 1, "cost": 2000, "reason": "unknown"}
    ]
    plugin._store(data)
    client = Mock()
    plugin._cleanup_mail(client, {"clean_mail": True})
    assert plugin._mail_status["state"] == "protected"
    assert not client.mock_calls
    plugin.init_plugin({"clean_mail": True, "confirm_unknown_mail": True})
    saved = deepcopy(plugin.update_config.call_args.args[0])
    after = plugin._load_data()
    assert after["unknown_history"] == [
        {**data["unknown_history"][0], "mail_reviewed": True}
    ]
    assert after["totals"] == data["totals"]
    assert not plugin._api_workbench()["mail_cleanup"]["blocked_unknown"]
    assert saved["confirm_unknown_mail"] is False
    cleaner = Mock(deleted=2)
    cleaner.clean.return_value = 2
    monkeypatch.setattr(module, "MailboxCleaner", Mock(return_value=cleaner))
    plugin._cleanup_mail(client, plugin._config)
    cleaner.clean.assert_called_once()
    assert plugin._mail_status == {"state": "completed", "deleted": 2}
    again = plugin.__class__()
    again.get_data = plugin.get_data
    again.save_data = plugin.save_data
    again.update_config = Mock()
    again.init_plugin(saved)
    assert not again._api_workbench()["mail_cleanup"]["blocked_unknown"]
    after["pending"] = {"id": "new", "count": 1, "cost": 2000}
    plugin._store(after)
    plugin._archive_pending()
    plugin.init_plugin(saved)
    assert plugin._api_workbench()["mail_cleanup"]["blocked_unknown"]
    assert len(plugin._load_data()["unknown_history"]) == 2
    cleaner.clean.reset_mock()
    plugin._cleanup_mail(client, plugin._config)
    cleaner.clean.assert_not_called()
    assert plugin._mail_status["state"] == "protected"


def test_pending_is_not_resolved_by_mail_confirmation(plugin):
    data = plugin._load_data()
    data["pending"] = {"id": "pending", "count": 1, "cost": 2000}
    data["unknown_history"] = [{"count": 1}]
    plugin._store(data)
    plugin.init_plugin({"clean_mail": True, "confirm_unknown_mail": True})
    assert plugin._load_data() == data
    client = Mock()
    plugin._cleanup_mail(client, plugin._config)
    assert plugin._mail_status["state"] == "protected"
    assert not client.mock_calls
    assert plugin.update_config.call_args.args[0]["confirm_unknown_mail"] is False


def test_failed_mail_confirmation_does_not_poison_accounting(plugin):
    data = plugin._load_data()
    data["unknown_history"] = [{"count": 1}]
    plugin._store(data)
    plugin.save_data = lambda *_args: None
    plugin.init_plugin({"confirm_unknown_mail": True})
    assert plugin._api_workbench()["mail_cleanup"]["blocked_unknown"]
    assert plugin._load_data() == data
    assert not plugin._storage_failed


def test_mail_failure_is_isolated_from_ledger_notification_and_close(
    plugin, deferred, monkeypatch
):
    plugin.init_plugin(
        {"clean_mail": True, "notify": True, "grand_stop": False, "max_count": 1}
    )
    cleaner = Mock(deleted=0)
    cleaner.clean.side_effect = RuntimeError("synthetic mail failure")
    monkeypatch.setattr(module, "MailboxCleaner", Mock(return_value=cleaner))
    snapshot = run(plugin, deferred)
    assert snapshot["total"]["count"] == 1
    assert snapshot["outcome_unknown"] is None
    assert snapshot["mail_cleanup"] == {
        "state": "failed",
        "deleted": 0,
        "blocked_unknown": False,
    }
    assert snapshot["state"] == "idle"
    assert snapshot["error"] is None
    plugin.post_message.assert_called_once()
    module.RequestUtils.return_value.close.assert_called_once()


def test_mail_runs_with_lock_before_close_and_end_notification(
    plugin, deferred, monkeypatch
):
    plugin.init_plugin(
        {"clean_mail": True, "notify": True, "grand_stop": False, "max_count": 1}
    )
    client = module.RequestUtils.return_value
    cleaner = Mock(deleted=2)

    def clean():
        assert plugin._active_token is not None and plugin._running
        assert not plugin._api_workbench_start()["success"]
        client.close.assert_not_called()
        plugin.post_message.assert_not_called()
        return 2

    cleaner.clean.side_effect = clean
    monkeypatch.setattr(module, "MailboxCleaner", Mock(return_value=cleaner))
    snapshot = run(plugin, deferred)
    assert snapshot["mail_cleanup"]["state"] == "completed"
    assert snapshot["mail_cleanup"]["deleted"] == 2
    plugin.post_message.assert_called_once()
    client.close.assert_called_once()


@pytest.mark.parametrize("cause", ["reload", "service", "manual", "stop_current"])
def test_mail_lifecycle_distinguishes_manual_stop_and_reload(
    plugin, deferred, monkeypatch, cause
):
    plugin.init_plugin(
        {"clean_mail": True, "notify": True, "grand_stop": False, "max_count": 1}
    )
    client = module.RequestUtils.return_value
    paid_response = client.post_res.return_value

    def paid(*_args, **_kwargs):
        if cause == "service":
            plugin.stop_service()
        elif cause == "reload":
            plugin.init_plugin(deepcopy(plugin._config))
        elif cause == "stop_current":
            plugin.init_plugin({**plugin._config, "stop_current": True})
        else:
            plugin._api_workbench_stop()
        return paid_response

    client.post_res.side_effect = paid
    cleaner = Mock(deleted=1)
    cleaner.clean.return_value = 1
    factory = Mock(return_value=cleaner)
    monkeypatch.setattr(module, "MailboxCleaner", factory)
    snapshot = run(plugin, deferred)
    assert snapshot["total"]["count"] == 1
    if cause in ("manual", "stop_current"):
        cleaner.clean.assert_called_once()
        plugin.post_message.assert_called_once()
    else:
        factory.assert_not_called()
        plugin.post_message.assert_not_called()
        assert snapshot["mail_cleanup"]["state"] == "skipped"
    client.close.assert_called_once()


def test_cleanup_rechecks_protection_before_each_network_request(plugin):
    plugin.init_plugin({"clean_mail": True})
    client = Mock()

    def new_unknown(*_args, **_kwargs):
        data = plugin._load_data()
        data["pending"] = {"id": "new"}
        plugin._store(data)
        return SimpleNamespace(
            status_code=200,
            url=plugin.HOST + "/messages.php?action=viewmailbox&box=1",
            text='<form action="messages.php" method="post"><input type="hidden" name="action" '
            'value="moveordel"><input type="submit" name="delete" value="删除"></form>'
            '<a href="?action=viewmailbox&amp;box=1&amp;page=1">下一页</a>',
        )

    client.get_res.side_effect = new_unknown
    plugin._cleanup_mail(client, plugin._config)
    client.get_res.assert_called_once()
    client.post_res.assert_not_called()
    assert plugin._mail_status["state"] == "failed"


def test_reload_cannot_be_downgraded_by_a_later_manual_stop(
    plugin, deferred, monkeypatch
):
    plugin.init_plugin(
        {"clean_mail": True, "notify": True, "grand_stop": False, "max_count": 1}
    )
    client = module.RequestUtils.return_value
    paid_response = client.post_res.return_value

    def paid(*_args, **_kwargs):
        plugin.init_plugin(deepcopy(plugin._config))
        plugin.init_plugin({**plugin._config, "stop_current": True})
        plugin._api_workbench_stop()
        return paid_response

    client.post_res.side_effect = paid
    factory = Mock()
    monkeypatch.setattr(module, "MailboxCleaner", factory)
    snapshot = run(plugin, deferred)
    assert snapshot["total"]["count"] == 1
    assert snapshot["mail_cleanup"]["state"] == "skipped"
    factory.assert_not_called()
    plugin.post_message.assert_not_called()


@pytest.mark.parametrize("cause", ["reload", "service"])
def test_cleanup_stops_between_inbox_requests(plugin, deferred, cause):
    plugin.init_plugin(
        {"clean_mail": True, "notify": True, "grand_stop": False, "max_count": 1}
    )
    client = module.RequestUtils.return_value
    balance_response = client.get_res.return_value
    mail_reads = []

    def read(url, **_kwargs):
        if "/messages.php" not in url:
            return balance_response
        mail_reads.append(url)
        if cause == "reload":
            plugin.init_plugin(deepcopy(plugin._config))
        else:
            plugin.stop_service()
        return SimpleNamespace(
            status_code=200,
            url=url,
            text='<form action="messages.php" method="post"><input type="hidden" name="action" '
            'value="moveordel"><input type="submit" name="delete" value="删除"></form>'
            '<a href="?action=viewmailbox&amp;box=1&amp;page=1">下一页</a>',
        )

    client.get_res.side_effect = read
    snapshot = run(plugin, deferred)
    assert len(mail_reads) == 1
    assert client.post_res.call_count == 1  # Paid request only; no deletion POST.
    assert snapshot["total"]["count"] == 1
    assert snapshot["mail_cleanup"]["deleted"] == 0
    plugin.post_message.assert_not_called()


@pytest.mark.parametrize(
    "change",
    [
        {"clean_mail": False},
        {"cookie_source": "manual", "cookie": "new-session=value"},
        {"cookie": "rotated=value"},
    ],
)
def test_configuration_change_with_stop_current_skips_old_session_cleanup(
    plugin, deferred, monkeypatch, change
):
    plugin.init_plugin(
        {
            "clean_mail": True,
            "notify": True,
            "grand_stop": False,
            "max_count": 1,
            "cookie_source": "manual",
            "cookie": "old-session=value",
        }
    )
    client = module.RequestUtils.return_value
    paid_response = client.post_res.return_value

    def paid(*_args, **_kwargs):
        plugin.init_plugin({**plugin._config, **change, "stop_current": True})
        return paid_response

    client.post_res.side_effect = paid
    factory = Mock()
    monkeypatch.setattr(module, "MailboxCleaner", factory)
    snapshot = run(plugin, deferred)
    assert snapshot["total"]["count"] == 1
    assert snapshot["mail_cleanup"]["state"] == "skipped"
    factory.assert_not_called()
    plugin.post_message.assert_not_called()
    client.close.assert_called_once()
