"""Real-host offline regressions; every HTTP request is replaced locally."""

import inspect
import json
import threading
from copy import deepcopy
from types import SimpleNamespace
from unittest.mock import Mock

import app.plugins.qingwawheel as module
import pytest
from app.plugins.qingwawheel import QingWaWheel
from app.plugins.qingwawheel.helpers import (
    BATCH_OPTIONS,
    AccountingError,
    load_site_credentials,
    parse_page,
    parse_prizes,
)
from app.sdk.plugin import _PluginBase
from fastapi import FastAPI
from fastapi.testclient import TestClient


def response(payload=None, text="", status=200):
    return Mock(status_code=status, text=text, json=Mock(return_value=payload))


@pytest.fixture
def plugin(monkeypatch):
    obj = QingWaWheel()
    store = {}
    obj.get_data = lambda key: deepcopy(store.get(key))
    obj.save_data = lambda key, value: store.update({key: deepcopy(value)})
    obj.update_config = Mock()
    obj.post_message = Mock()
    obj._site_service = Mock(return_value={"cookie": "test=value", "ua": "test-UA"})
    obj.init_plugin({"notify": False, "grand_stop": False, "max_count": 1})
    client = Mock()
    client.get_res.return_value = response(text="当前用户拥有蝌蚪：153892.3<br>每次抽奖需要蝌蚪：2500")
    client.post_res.return_value = response({"ret": 0, "data": {"prize_text": "蝌蚪 800", "duration": 1200}})
    monkeypatch.setattr(module, "RequestUtils", Mock(return_value=client))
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
    assert plugin.plugin_config_prefix == "qingwawheel_"
    assert plugin.get_render_mode() == ("vue", "dist/assets")
    form, defaults = plugin.get_form()
    assert defaults["clean_mail"] is False
    assert defaults["batch_size"] == 1
    assert defaults["enabled"] is defaults["onlyonce"] is False
    assert defaults["max_count"] == 1
    assert defaults["reserve_beans"] == 2500
    assert plugin._api_workbench()["rules"] == {
        "vip_conversion_bonus": 250000,
        "badge_conversion_bonus": 100000,
        "rename_stacks": False,
        "rainbow_stacks": True,
    }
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
            "title": "青蛙 工作台",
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
        response(text="当前用户拥有蝌蚪：153892.3<br>每次抽奖需要蝌蚪：2500"),
        response(text="当前用户拥有蝌蚪：152192.3<br>每次抽奖需要蝌蚪：2500"),
    ]
    snapshot = run(plugin, deferred)
    client.post_res.assert_called_once_with(
        "https://www.qingwapt.com/plugin/lucky-draw", data={}, allow_redirects=False, timeout=90
    )
    assert snapshot["total"] == {"rounds": 1, "count": 1, "cost": 2500, "earned": 800, "pnl": -1700, "wins": 1}
    assert snapshot["balance"]["value"] == pytest.approx(152192.3)
    assert snapshot["records"][0]["balance"] == pytest.approx(152192.3)
    assert snapshot["records"][0]["balance_final"] is True
    assert client.get_res.call_count == 2
    assert snapshot["cost_per_draw"] == 2500
    assert snapshot["records"][0]["prizes"]["蝌蚪 800"]["count"] == 1
    assert snapshot["outcome_unknown"] is None
    assert snapshot["today"] == snapshot["retained"] == snapshot["total"]
    assert snapshot["daily"][0]["pnl"] == -1700
    assert snapshot["scope"]["rounds"] == 1
    assert snapshot["state"] == "idle"


@pytest.mark.parametrize("size", [5, 10])
def test_all_confirmed_batch_options(plugin, deferred, size):
    plugin.init_plugin({"batch_size": size, "max_count": size, "notify": False, "grand_stop": False})
    client = module.RequestUtils.return_value
    client.post_res.return_value = response({"ret": 0, "data": {"prize_text": "<br>".join(["蝌蚪 800"] * size)}})
    snapshot = run(plugin, deferred)
    client.post_res.assert_called_once_with(
        "https://www.qingwapt.com/plugin/lucky-draw-bulk",
        data={"option": BATCH_OPTIONS[size]},
        allow_redirects=False,
        timeout=90,
    )
    assert snapshot["total"]["count"] == size
    assert snapshot["total"]["cost"] == size * 2500
    assert snapshot["total"]["earned"] == size * 800


def test_batch_mapping_matches_verified_site_options():
    assert BATCH_OPTIONS == {5: "0", 10: "1"}


@pytest.mark.parametrize("size", [5, 10])
def test_bulk_accounts_only_current_response_not_unrelated_records(plugin, deferred, size):
    plugin.init_plugin({"batch_size": size, "max_count": size, "notify": False, "grand_stop": False})
    site = module.RequestUtils.return_value
    raw = "<br>".join(["蝌蚪 2500", "蝌蚪 50000", "徽章 冬(动态)"] + ["谢谢参与"] * (size - 3))
    site.post_res.return_value = response({"ret": 0, "data": {"prize_text": raw}})
    snapshot = run(plugin, deferred)
    assert snapshot["total"] == {
        "rounds": 1,
        "count": size,
        "cost": size * 2500,
        "earned": 52500,
        "wins": 3,
        "pnl": 52500 - size * 2500,
    }
    assert snapshot["outcome_unknown"] is None
    assert site.get_res.call_count == 2
    site.get_res.assert_called_with("https://www.qingwapt.com/plugin/lucky-draw", allow_redirects=False)


def test_resolve_does_not_attach_unrelated_recent_prizes(plugin, deferred):
    site = module.RequestUtils.return_value
    site.post_res.side_effect = TimeoutError("lost")
    assert run(plugin, deferred)["outcome_unknown"]
    site.get_res.reset_mock()
    site.get_res.return_value = response({"code": 0, "data": [{"result": "蝌蚪 50000"}]})
    assert plugin._api_workbench_resolve(module.ResolveRequest(consumed=True))["success"]
    snapshot = plugin._api_workbench()
    assert snapshot["total"]["cost"] == 2500
    assert snapshot["total"]["earned"] == 0
    assert snapshot["outcome_unknown"] is None
    site.get_res.assert_not_called()


@pytest.mark.parametrize(
    "bad",
    [None, {}, {"ret": False}, {"ret": "0"}, {"ret": 0, "data": {}}, {"ret": 0, "data": {"prize_text": "未知奖品"}}],
)
def test_ambiguous_response_is_archived_before_later_runs(plugin, deferred, bad):
    client = module.RequestUtils.return_value
    client.post_res.return_value = response(bad)
    snapshot = run(plugin, deferred)
    assert snapshot["outcome_unknown"]["count"] == 1
    assert snapshot["total"]["count"] == 0
    assert snapshot["balance"]["value"] is None
    plugin.init_plugin({"notify": False, "onlyonce": True})
    # 开轮只归档旧请求并放行新轮，旧付费请求绝不重发。
    assert client.post_res.call_count == 1
    data = plugin._load_data()
    assert data.get("pending") is None
    assert data["unknown_history"][-1]["count"] == 1
    assert data["unknown_history"][-1]["reason"].startswith("上次运行结果不明")
    other = QingWaWheel()
    other.get_data = plugin.get_data
    reloaded = other._load_data()
    assert reloaded.get("pending") is None
    assert len(reloaded["unknown_history"]) == 1
    client.post_res.assert_called_once()


def test_lost_post_and_stop_never_retry(plugin, deferred):
    module.RequestUtils.return_value.post_res.side_effect = TimeoutError("Cookie=secret")
    snapshot = run(plugin, deferred)
    assert snapshot["outcome_unknown"]
    assert "secret" not in json.dumps(snapshot)
    plugin._api_workbench_stop()
    # 下一次运行归档旧请求后准入，但旧付费请求不会被重发。
    assert plugin._api_workbench_start()["success"]
    module.RequestUtils.return_value.post_res.assert_called_once()


def test_explicit_refusal_clears_pending_without_false_cost(plugin, deferred):
    module.RequestUtils.return_value.post_res.return_value = response({"ret": 1, "msg": "余额不足"})
    snapshot = run(plugin, deferred)
    assert snapshot["total"]["cost"] == 0
    assert snapshot["outcome_unknown"] is None
    assert "余额不足" in snapshot["error"]
    module.RequestUtils.return_value.post_res.assert_called_once()


def test_manual_resolution_of_unknown_outcome(plugin, deferred):
    plugin.init_plugin({"batch_size": 10, "max_count": 10, "notify": False})
    module.RequestUtils.return_value.post_res.side_effect = TimeoutError("lost")
    snapshot = run(plugin, deferred)
    assert snapshot["outcome_unknown"]["count"] == 10
    # 人工核对入口仍可直接处理当前待核对请求，不需要先跑一轮归档。
    assert plugin._api_workbench_resolve(module.ResolveRequest(consumed=True))["success"]
    after = plugin._api_workbench()
    assert after["outcome_unknown"] is None
    assert after["total"]["count"] == 10
    assert after["total"]["cost"] == 25000
    assert after["total"]["earned"] == 0
    assert after["records"][0]["stop_reason"] == "人工核对：已扣除消耗，奖品未计入"
    assert plugin._api_workbench_start()["success"]


def test_manual_resolution_can_drop_unconsumed_placeholder(plugin, deferred):
    module.RequestUtils.return_value.post_res.side_effect = TimeoutError("lost")
    run(plugin, deferred)
    assert plugin._api_workbench_resolve(module.ResolveRequest(consumed=False))["success"]
    after = plugin._api_workbench()
    assert after["outcome_unknown"] is None
    assert after["total"] == {"rounds": 0, "count": 0, "cost": 0, "earned": 0, "pnl": 0, "wins": 0}
    assert after["records"] == []
    assert not plugin._api_workbench_resolve(module.ResolveRequest(consumed=False))["success"]


def test_resolve_clears_archived_unknown_history_without_touching_ledger(plugin):
    data = plugin._load_data()
    data["unknown_history"] = [
        {"time": "2026-12-05 20:00:00", "count": 1, "cost": 2500, "reason": "unknown"}
    ]
    data["balance"] = {"value": 100, "time": "2026-12-05T20:00:00+08:00"}
    plugin.save_data(plugin.DATA_KEY, data)
    before = plugin._api_workbench()
    result = plugin._api_workbench_resolve(module.ResolveRequest(consumed=False))
    assert result["success"] and "清除" in result["message"]
    after = plugin._api_workbench()
    assert after["unknown_history"] == []
    assert after["total"] == before["total"]
    assert after["balance"] == before["balance"]
    assert not plugin._api_workbench_resolve(module.ResolveRequest(consumed=False))["success"]


def test_refresh_reports_actionable_credential_error(plugin):
    plugin._site_service.side_effect = RuntimeError("请在 MoviePilot 站点管理配置 qingwapt.com Cookie")
    result = plugin._api_workbench_refresh()
    assert not result["success"]
    assert "站点管理" in result["message"]
    assert plugin._api_workbench()["site_records"]["error"] == result["message"]
    plugin._site_service.side_effect = RuntimeError("Cookie=secret123 失效")
    result = plugin._api_workbench_refresh()
    assert "secret123" not in json.dumps(result)
    assert "secret123" not in json.dumps(plugin._api_workbench())


@pytest.mark.parametrize(
    "raw",
    [
        "总计蝌蚪 8000<br>VIP 7天",
        "3 次 蝌蚪 50000<br>7 次 谢谢参与",
        "蝌蚪 800 × 9次<br>VIP 7天",
    ],
)
def test_bulk_incomplete_or_unverified_money_aggregate_fails_closed(plugin, deferred, raw):
    plugin.init_plugin({"batch_size": 10, "max_count": 10, "notify": False})
    module.RequestUtils.return_value.post_res.return_value = response({"ret": 0, "data": {"prize_text": raw}})
    snapshot = run(plugin, deferred)
    assert snapshot["total"]["count"] == 0
    assert snapshot["outcome_unknown"]["count"] == 10
    # 解析失败的已扣费批次按未知归档，下一轮准入但不重发旧请求。
    assert plugin._api_workbench_start()["success"]
    assert plugin._api_workbench()["unknown_history"][-1]["count"] == 10
    module.RequestUtils.return_value.post_res.assert_called_once()


def test_journal_precedes_post_and_silent_storage_failure_prevents_post(plugin, deferred):
    def paid(*args, **kwargs):
        assert plugin._load_data()["pending"]["status"] == "outcome_unknown"
        return response({"ret": 0, "data": {"prize_text": "蝌蚪 800"}})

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


def test_core_journal_write_failure_preserves_pending_and_does_not_retry(plugin, deferred):
    original = plugin.save_data

    def fail_commit(key, data):
        # 已确认流水写不进去时，必须先保住 pending，禁止下一笔付费。
        if data.get("confirmed"):
            raise OSError("disk full")
        original(key, data)

    plugin.save_data = fail_commit
    snapshot = run(plugin, deferred)
    assert snapshot["outcome_unknown"]
    assert snapshot["total"]["count"] == 0
    assert not plugin._api_workbench_start()["success"]
    module.RequestUtils.return_value.post_res.assert_called_once()


def test_derived_statistics_failure_keeps_round_going_then_recovers_once(plugin, deferred):
    original = plugin.save_data

    def fail_derived(key, data):
        # 只让派生的累计统计写失败；基础流水已单独持久化成功。
        if not data.get("confirmed") and data["totals"].get("count"):
            raise OSError("disk full")
        original(key, data)

    plugin.init_plugin({"max_count": 2, "notify": False, "grand_stop": False})
    plugin.save_data = fail_derived
    snapshot = run(plugin, deferred)
    assert snapshot["outcome_unknown"] is None
    assert snapshot["state"] == "idle"
    assert snapshot["statistics_dirty"] is True
    assert snapshot["statistics_pending"] == 2
    assert module.RequestUtils.return_value.post_res.call_count == 2

    plugin.save_data = original
    recovered = plugin._api_workbench()
    assert recovered["statistics_dirty"] is False
    assert recovered["statistics_pending"] == 0
    assert recovered["total"]["count"] == 2
    assert recovered["total"]["cost"] == 5000
    # 补算必须幂等：再次读取不能重复累计。
    assert plugin._api_workbench()["total"] == recovered["total"]


def test_stop_during_post_still_commits_confirmed_result(plugin, deferred):
    plugin.init_plugin({"max_count": 2, "notify": False, "grand_stop": False})

    def paid(*args, **kwargs):
        plugin._api_workbench_stop()
        return response({"ret": 0, "data": {"prize_text": "蝌蚪 800"}})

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
    assert plugin.get_service()[0]["id"] == "qingwawheel"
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


@pytest.mark.parametrize("max_count,reserve,batch,expected", [(1, 153892.3, 1, 0), (1, 151392.3, 1, 1)])
def test_count_reserve_and_batch_remainder(plugin, deferred, max_count, reserve, batch, expected):
    plugin.init_plugin({"max_count": max_count, "reserve_beans": reserve, "batch_size": batch, "notify": False})
    snapshot = run(plugin, deferred)
    assert snapshot["total"]["count"] == expected
    assert module.RequestUtils.return_value.post_res.call_count == expected


def test_batch_larger_than_round_limit_refuses_before_any_request(plugin, deferred):
    plugin.init_plugin({"max_count": 1, "reserve_beans": 0, "batch_size": 10, "notify": False})
    result = plugin._api_workbench_start()
    assert not result["success"]
    assert "10" in result["message"] and "1" in result["message"]
    assert deferred == []
    assert not module.RequestUtils.called
    snapshot = plugin._api_workbench()
    assert snapshot["total"]["count"] == 0
    assert snapshot["error"] == result["message"]


def test_batch_remainder_fills_limit_with_single_draws(plugin, deferred):
    plugin.init_plugin({"max_count": 7, "reserve_beans": 0, "batch_size": 5, "notify": False, "grand_stop": False})
    site = module.RequestUtils.return_value
    site.post_res.side_effect = [
        response({"ret": 0, "data": {"prize_text": "<br>".join(["谢谢参与"] * 5)}}),
        response({"ret": 0, "data": {"prize_text": "谢谢参与"}}),
        response({"ret": 0, "data": {"prize_text": "谢谢参与"}}),
    ]
    snapshot = run(plugin, deferred)
    assert snapshot["total"]["count"] == 7
    assert snapshot["total"]["cost"] == 7 * 2500
    calls = site.post_res.call_args_list
    assert len(calls) == 3
    assert calls[0].kwargs["data"] == {"option": "0"}
    assert calls[1].kwargs["data"] == {}
    assert calls[2].kwargs["data"] == {}


def test_run_emits_progress_logs_without_credentials(plugin, deferred, monkeypatch):
    logs = Mock()
    monkeypatch.setattr(module, "logger", logs)
    run(plugin, deferred)
    messages = " ".join(str(call.args[0]) for call in logs.info.call_args_list)
    assert "开始抽奖" in messages
    assert "提交抽奖" in messages
    assert "抽奖确认" in messages
    assert "本轮结束" in messages
    assert "test=value" not in messages


def test_account_history_refresh_is_read_only_and_preserves_guard(plugin, deferred):
    module.RequestUtils.return_value.post_res.side_effect = TimeoutError()
    before = run(plugin, deferred)
    client = module.RequestUtils.return_value
    client.get_res.side_effect = [
        response(text="当前用户拥有蝌蚪：8000<br>每次抽奖需要蝌蚪：2500"),
        response(
            {
                "code": 0,
                "msg": "luckydraw.winningrecords",
                "draw": 1,
                "recordsTotal": 200,
                "recordsFiltered": 200,
                "data": [{"created_at": "2026-12-05 10:00:00", "cost_bonus": "2500", "result": "<b>VIP 7天</b>"}],
            }
        ),
    ]
    assert plugin._api_workbench_refresh()["success"]
    client.get_res.assert_called_with(
        "https://www.qingwapt.com/plugin/lucky-draw/winning-records",
        params={"__format": "data-table", "draw": 1, "start": 0, "length": 50},
        allow_redirects=False,
    )
    after = plugin._api_workbench()
    assert after["total"] == before["total"]
    assert after["outcome_unknown"] == before["outcome_unknown"]
    assert after["site_records"]["total"] == 200
    assert after["site_records"]["records"][0]["result"] == "VIP 7天"
    client.post_res.assert_called_once()
    # 刷新不消费待核对请求；下一轮归档后准入，旧请求仍不重发。
    assert plugin._api_workbench_start()["success"]
    assert plugin._api_workbench()["unknown_history"][-1]["count"] == 1
    client.post_res.assert_called_once()


def test_totals_outlive_retained_window(plugin, deferred):
    data = plugin._load_data()
    data["totals"] = {"rounds": 500, "count": 5000, "cost": 10000000, "earned": 6000000, "wins": 4000}
    plugin.save_data(plugin.DATA_KEY, data)
    snapshot = run(plugin, deferred)
    assert snapshot["retained"]["count"] == 1
    assert snapshot["total"]["rounds"] == 501
    assert snapshot["total"]["count"] == 5001
    assert snapshot["total"]["pnl"] == -4001700


@pytest.mark.parametrize(
    "raw,expected",
    [
        ("蝌蚪 5,000", 5000),
        ("5000蝌蚪", 5000),
        ("VIP 7天", 0),
        ("VIP已兑换250000蝌蚪", 250000),
        ("邀请卡 1张", 0),
        ("彩虹ID 7天", 0),
    ],
)
def test_prize_economics(raw, expected):
    assert parse_prizes(raw, 1)["earned"] == expected


def test_aggregate_counts_and_sanitization():
    result = parse_prizes("<b>上传量 5 GB</b> × 9次<br>VIP 7天", 10)
    assert result["earned"] == 0 and result["count"] == 10
    assert result["prizes"]["上传量 5 GB"]["total"] == 45
    with pytest.raises(AccountingError):
        parse_prizes("VIP已折算蝌蚪", 1)
    with pytest.raises(AccountingError):
        parse_prizes("蝌蚪 800 × 9次", 10)
    assert parse_page("<script>bad</script>当前用户拥有蝌蚪：153,892.3<br>每次抽奖需要蝌蚪：2500") == (153892.3, 2500)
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
    plugin._site_service.assert_called_with("qingwapt.com")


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
    assert (saved["interval"], saved["max_count"], saved["reserve_beans"], saved["batch_size"]) == (8, 1, 0, 1)
    assert plugin.get_service() == []
    assert plugin._api_workbench()["next_run"] is None


def test_real_thread_shutdown_waits_for_paid_result(plugin):
    entered = threading.Event()
    release = threading.Event()

    def paid(*args, **kwargs):
        entered.set()
        assert release.wait(3)
        return response({"ret": 0, "data": {"prize_text": "蝌蚪 800"}})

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
    assert "余额估" in text and "15,000 蝌蚪" in text
    assert "⏹️ 达到上限" in text
    assert "非实时" not in text and "荷叶" not in text and "翻盘" not in text
    final_text = plugin._build_summary({**record, "balance_final": True}, "达到最大抽奖次数")
    assert "余额估" not in final_text and "余额：" in final_text and "15000 蝌蚪" in final_text


def test_unknown_history_notification_warns_once_then_hides_from_workbench(plugin):
    data = plugin._load_data()
    data["unknown_history"] = [
        {"time": "2026-12-05 20:00:00", "count": 1, "cost": 2500, "reason": "unknown"}
    ]
    plugin.save_data(plugin.DATA_KEY, data)
    plugin._notify({"notify": True}, "🐸 荷塘收报·本轮结束", "🎲 已确认：1 抽\n🟢 盈亏：+0 蝌蚪")
    first = plugin.post_message.call_args.kwargs["text"]
    assert "⚠️ 历史待核对1笔" in first
    assert all(module._notice_len(line) <= 14 for line in first.splitlines())
    saved = plugin._load_data()["unknown_history"]
    assert saved[0]["handled"] is True and saved[0]["handled_at"]
    assert plugin._api_workbench()["unknown_history"] == []
    plugin.post_message.reset_mock()
    plugin._notify({"notify": True}, "🐸 荷塘收报·本轮结束", "🎲 已确认：1 抽\n🟢 盈亏：+0 蝌蚪")
    second = plugin.post_message.call_args.kwargs["text"]
    assert "历史待核对" not in second


@pytest.mark.parametrize(
    "field", ["pending", "unknown_history", "confirmed", "statistics_dirty"]
)
def test_notification_marks_incomplete_results_without_celebrating(plugin, field):
    data = plugin._load_data()
    data[field] = True if field == "statistics_dirty" else [{"id": "unresolved"}]
    plugin.save_data(plugin.DATA_KEY, data)
    plugin._notify(
        {"notify": True}, "🐸 荷塘收报·本轮结束", "🎲 已确认：1 抽\n🟢 盈亏：+2000 蝌蚪"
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


def test_zero_draw_notification_explains_reserve_without_claiming_a_win(
    plugin, deferred
):
    plugin.init_plugin({"notify": True, "reserve_beans": 9999999})
    assert run(plugin, deferred)["total"]["count"] == 0
    module.RequestUtils.return_value.post_res.assert_not_called()
    text = plugin.post_message.call_args.kwargs["text"]
    assert all(module._notice_len(line) <= 14 for line in text.splitlines())
    assert "⏹️ 余额不足" in text
    assert "ℹ️ 暂无可汇总记录" in text
    assert "荷塘开席" not in text


def test_failed_run_notification_explains_failure_without_celebrating(plugin, deferred):
    plugin.init_plugin({"notify": True})
    module.RequestUtils.return_value.get_res.return_value = response(text="请登录")
    assert run(plugin, deferred)["total"]["count"] == 0
    module.RequestUtils.return_value.post_res.assert_not_called()
    assert "任务停止" in plugin.post_message.call_args.kwargs["title"]
    text = plugin.post_message.call_args.kwargs["text"]
    assert "⏹️ 读取失败" in text
    assert "ℹ️ 暂无可汇总记录" in text
    assert "荷塘开席" not in text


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
    assert "-3400 蝌蚪" in text
    assert all(module._notice_len(line) <= 14 for line in text.splitlines())


@pytest.mark.parametrize("grand_stop", [True, False])
@pytest.mark.parametrize("extra_prizes", [[], ["徽章 冬(动态)"]])
@pytest.mark.parametrize("live_balance", [0, 1234567.25])
def test_jackpot_keeps_prizes_count_and_balance_in_ios_preview(
    plugin, deferred, monkeypatch, grand_stop, extra_prizes, live_balance
):
    plugin.init_plugin({"batch_size": 10, "max_count": 10, "grand_stop": grand_stop, "notify": True})
    monkeypatch.setattr(module, "_now", lambda: "2026-12-07 14:13:31")
    prizes = ["VIP 7天", *extra_prizes, *(["蝌蚪 800"] * (9 - len(extra_prizes)))]
    balance = 153892.3 - 25000 + 800 * (9 - len(extra_prizes))
    module.RequestUtils.return_value.get_res.side_effect = [
        response(text="当前用户拥有蝌蚪：153892.3<br>每次抽奖需要蝌蚪：2500"),
        response(text=f"当前用户拥有蝌蚪：{live_balance}<br>每次抽奖需要蝌蚪：2500"),
        response(text=f"当前用户拥有蝌蚪：{balance}<br>每次抽奖需要蝌蚪：2500"),
    ]
    module.RequestUtils.return_value.post_res.return_value = response(
        {"ret": 0, "data": {"prize_text": "<br>".join(prizes)}}
    )
    snapshot = run(plugin, deferred)
    jackpot = next(call.kwargs for call in plugin.post_message.call_args_list if "命中大奖" in call.kwargs["title"])
    preview = [jackpot["title"], *jackpot["text"].splitlines()]
    prize_line = "🏆 VIP 7天等2项" if extra_prizes else "🏆 VIP 7天×1"
    balance_line = "💰 余额：0 蝌蚪" if live_balance == 0 else "💰1234567.25蝌蚪"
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
        assert "🎁 完整奖品" in jackpot["text"] and "徽章 冬(动态)" in jackpot["text"]
    assert "蝌蚪 800" not in jackpot["text"]
    assert snapshot["total"]["count"] == 10
    assert snapshot["total"]["cost"] == 25000
    assert snapshot["total"]["earned"] == 800 * (9 - len(extra_prizes))
    assert snapshot["records"][0]["balance"] == pytest.approx(balance)
    assert snapshot["records"][0]["balance_final"] is True
    assert module.RequestUtils.return_value.get_res.call_count == 3
    module.RequestUtils.return_value.post_res.assert_called_once()


@pytest.mark.parametrize("notify", [True, False])
@pytest.mark.parametrize("grand_stop", [True, False])
@pytest.mark.parametrize("failure", ["network", "http", "parse"])
def test_jackpot_balance_failure_does_not_stop_or_repeat_draws(
    plugin, deferred, monkeypatch, notify, grand_stop, failure
):
    logs = Mock()
    monkeypatch.setattr(module, "logger", logs)
    plugin.init_plugin({"max_count": 2, "notify": notify, "grand_stop": grand_stop})
    client = module.RequestUtils.return_value
    page = response(text="当前用户拥有蝌蚪：153892.3<br>每次抽奖需要蝌蚪：2500")
    unavailable = {
        "network": OSError("offline"),
        "http": response(status=503),
        "parse": response(text="请登录"),
    }[failure]
    client.get_res.side_effect = [page] + ([unavailable] if notify else []) + [page, page]
    client.post_res.side_effect = [
        response({"ret": 0, "data": {"prize_text": "VIP 7天"}}),
        response({"ret": 0, "data": {"prize_text": "谢谢参与"}}),
    ]
    snapshot = run(plugin, deferred)
    draws = 1 if grand_stop else 2
    assert client.post_res.call_count == draws
    assert client.get_res.call_count == draws + 1 + int(notify)
    assert snapshot["total"]["count"] == draws
    assert snapshot["total"]["cost"] == draws * 2500
    assert snapshot["total"]["earned"] == 0
    assert snapshot["outcome_unknown"] is None
    assert not plugin._storage_failed
    if notify:
        jackpot = next(call.kwargs for call in plugin.post_message.call_args_list if "命中大奖" in call.kwargs["title"])
        assert jackpot["text"].splitlines()[3] == "💰 余额：获取失败 蝌蚪"
        assert any("大奖通知余额读取失败" in call.args[0] for call in logs.warning.call_args_list)
    else:
        plugin.post_message.assert_not_called()
        assert not any("大奖通知余额读取失败" in call.args[0] for call in logs.warning.call_args_list)


def test_notification_balance_read_does_not_write_storage(plugin, monkeypatch):
    store = Mock(side_effect=AssertionError("notification must be read-only"))
    monkeypatch.setattr(plugin, "_store", store)
    assert plugin._read_balance(module.RequestUtils.return_value) == (153892.3, 2500)
    store.assert_not_called()


def test_grand_stop_waits_until_entire_batch_accounted(plugin, deferred):
    plugin.init_plugin({"batch_size": 10, "max_count": 20, "grand_stop": True, "notify": True})
    module.RequestUtils.return_value.post_res.return_value = response(
        {"ret": 0, "data": {"prize_text": "<br>".join(["VIP 7天"] + ["蝌蚪 800"] * 9)}}
    )
    snapshot = run(plugin, deferred)
    assert snapshot["total"]["count"] == 10
    assert snapshot["records"][0]["stop_reason"] == "命中大奖后停止"
    assert snapshot["total"]["earned"] == 7200
    assert plugin.post_message.call_count == 2
    module.RequestUtils.return_value.post_res.assert_called_once()


@pytest.mark.parametrize("prize", ["VIP 7 Day(s)", "徽章 冬(动态)"])
@pytest.mark.parametrize("continuous", [False, True])
def test_continuous_mode_bypasses_grand_stop_and_count_but_honors_reserve(
    plugin, deferred, monkeypatch, prize, continuous
):
    plugin.init_plugin(
        {"gambler_mode": continuous, "grand_stop": True, "max_count": 1, "reserve_beans": 2500, "notify": True}
    )
    site = module.RequestUtils.return_value
    site.get_res.side_effect = [
        response(text=f"当前用户拥有蝌蚪：{balance}<br>每次抽奖需要蝌蚪：2500")
        for balance in ((10000, 7500, 7500, 5000, 5000, 2500, 2500, 2500) if continuous else (10000, 7500, 7500))
    ]
    site.post_res.return_value = response({"ret": 0, "data": {"prize_text": prize}})
    monkeypatch.setattr(plugin._stop, "wait", Mock(return_value=False))
    snapshot = run(plugin, deferred)
    count = 3 if continuous else 1
    assert site.post_res.call_count == count
    assert site.get_res.call_count == (8 if continuous else 3)
    assert snapshot["total"]["count"] == count
    assert snapshot["total"]["cost"] == count * 2500
    assert snapshot["total"]["earned"] == 0
    assert snapshot["outcome_unknown"] is None
    assert snapshot["records"][0]["stop_reason"] == ("达到保留蝌蚪或余额不足" if continuous else "命中大奖后停止")
    assert plugin._stop.wait.call_count == (3 if continuous else 0)
    titles = [call.kwargs["title"] for call in plugin.post_message.call_args_list]
    assert sum("命中大奖" in title for title in titles) == count
    if continuous:
        assert snapshot["balance"]["value"] == 2500


def test_continuous_mode_form_label_and_description(plugin):
    form, defaults = plugin.get_form()
    fields = [column["content"][0]["props"] for column in form[0]["content"][1]["content"]]
    assert next(item for item in fields if item["model"] == "gambler_mode")["label"] == "持续抽奖"
    assert "持续抽奖忽略次数上限和命中大奖后停止" in form[0]["content"][0]["text"]
    assert defaults["gambler_mode"] is False


@pytest.mark.parametrize("status", [302, 307, 403, 500])
def test_non_success_paid_http_status_never_retried(plugin, deferred, status):
    module.RequestUtils.return_value.post_res.return_value = response(status=status)
    assert run(plugin, deferred)["outcome_unknown"]
    module.RequestUtils.return_value.post_res.assert_called_once()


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
    before["site_records"]["records"] = [{"created_at": "2026-12-05", "cost_bonus": 2500, "result": "VIP"}]
    plugin.save_data(plugin.DATA_KEY, before)
    module.RequestUtils.return_value.get_res.side_effect = TimeoutError()
    assert not plugin._api_workbench_refresh()["success"]
    snapshot = plugin._api_workbench()
    assert snapshot["site_records"]["records"] == before["site_records"]["records"]
    assert snapshot["site_records"]["error"]
    assert snapshot["total"]["count"] == 0
    module.RequestUtils.return_value.post_res.assert_not_called()


@pytest.mark.parametrize("raw", ["VIP未兑换50000蝌蚪", "VIP已兑换500000蝌蚪", "VIP已兑换蝌蚪500000"])
def test_vip_conversion_is_not_inferred_from_partial_text(raw):
    with pytest.raises(AccountingError):
        parse_prizes(raw, 1)


def test_canonical_v3_site_credentials_are_lazy_and_fixed_domain(plugin, monkeypatch):
    from app.db.oper.site import SiteOper

    lookup = Mock(
        return_value=SimpleNamespace(domain="https://qingwapt.com/", cookie="site=value", ua="site-UA", proxy=1)
    )
    monkeypatch.setattr(SiteOper, "get_by_domain", lookup)
    plugin._site_service = None
    plugin._api_workbench()
    lookup.assert_not_called()
    assert load_site_credentials() == {"cookie": "site=value", "ua": "site-UA", "proxy": True}
    lookup.assert_called_once_with("qingwapt.com")
    lookup.return_value.domain = "https://evilqingwapt.com/"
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
        response(text="当前用户拥有蝌蚪：8000<br>每次抽奖需要蝌蚪：2500"),
        response({"code": 0, "draw": 1, "data": [], "recordsTotal": 200, "recordsFiltered": 200}),
    ]
    with TestClient(app) as client:
        result = client.post("/workbench/refresh", json={"page": page, "limit": limit})
        assert result.status_code == 200
        assert result.json()["success"]
    actual_page = max(1, page)
    site.get_res.assert_called_with(
        "https://www.qingwapt.com/plugin/lucky-draw/winning-records",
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
    "raw,kind,value,earned",
    [
        ("谢谢参与", "none", 0, 0),
        ("徽章 冬(动态)", "badge", 1, 0),
        ("上传量 100 GB", "upload", 100, 0),
        ("上传量 10 GB", "upload", 10, 0),
        ("上传量 5 GB", "upload", 5, 0),
        ("补签卡 1", "makeup", 1, 0),
        ("蝌蚪 2500", "beans", 2500, 2500),
        ("蝌蚪 50000", "beans", 50000, 50000),
        ("蝌蚪 800", "beans", 800, 800),
        ("彩虹ID 30 Day(s)", "rainbow", 1, 0),
        ("VIP 7 Day(s)", "vip", 7, 0),
        ("VIP已兑换250000蝌蚪", "vip", 250000, 250000),
        ("VIP 7 Day(s)已转为蝌蚪250,000", "vip", 250000, 250000),
        ("徽章已转换100000蝌蚪", "badge", 100000, 100000),
        ("徽章 冬(动态)已转换为蝌蚪100,000", "badge", 100000, 100000),
    ],
)
def test_verified_prize_pool_and_explicit_conversions(raw, kind, value, earned):
    result = parse_prizes(raw, 1)
    assert result["earned"] == earned
    prize = next(iter(result["prizes"].values()))
    assert prize == {"type": kind, "count": 1, "total": value, "value": value}


@pytest.mark.parametrize(
    "raw",
    [
        "VIP已兑换50000蝌蚪",
        "VIP未兑换250000蝌蚪",
        "已有VIP或以上中奖VIP转250000蝌蚪",
        "已有徽章转100000蝌蚪",
        "徽章已转换蝌蚪",
        "徽章已转换100001蝌蚪",
        "VIP已转换250000蝌蚪或徽章转100000蝌蚪",
    ],
)
def test_rules_and_incomplete_conversions_are_not_actual_income(plugin, deferred, raw):
    module.RequestUtils.return_value.post_res.return_value = response({"ret": 0, "data": {"prize_text": raw}})
    snapshot = run(plugin, deferred)
    assert snapshot["outcome_unknown"]
    assert snapshot["total"]["earned"] == snapshot["total"]["cost"] == 0
    # 已扣费但收益无法确认：归档为未知，后续运行准入且不重发该笔。
    assert plugin._api_workbench_start()["success"]
    assert plugin._api_workbench()["unknown_history"][-1]["count"] == 1
    module.RequestUtils.return_value.post_res.assert_called_once()


@pytest.mark.parametrize(
    "raw,earned",
    [("VIP 7 Day(s)", 0), ("徽章 冬(动态)", 0), ("VIP已转换250000蝌蚪", 250000), ("徽章已转换100000蝌蚪", 100000)],
)
def test_paid_ledger_uses_actual_conversion_only(plugin, deferred, raw, earned):
    existing = module.RequestUtils.return_value.get_res.return_value
    module.RequestUtils.return_value.get_res.side_effect = [
        existing,
        response(text=f"当前用户拥有蝌蚪：{153892.3 - 2500 + earned}<br>每次抽奖需要蝌蚪：2500"),
    ]
    module.RequestUtils.return_value.post_res.return_value = response({"ret": 0, "data": {"prize_text": raw}})
    snapshot = run(plugin, deferred)
    assert snapshot["outcome_unknown"] is None
    assert snapshot["total"]["earned"] == earned
    assert snapshot["total"]["pnl"] == earned - 2500
    assert snapshot["balance"]["value"] == pytest.approx(153892.3 - 2500 + earned)


def test_records_http_500_preserves_local_ledger_cached_records_and_pending(plugin, deferred):
    run(plugin, deferred)
    site = module.RequestUtils.return_value
    site.post_res.side_effect = TimeoutError()
    run(plugin, deferred)
    data = plugin._load_data()
    data["site_records"] = {
        "records": [{"created_at": "2026-12-04", "cost_bonus": 2500, "result": "徽章 冬(动态)"}],
        "total": 17,
        "page": 2,
        "limit": 10,
        "refreshed_at": "2026-12-04T12:00:00",
        "error": None,
    }
    plugin.save_data(plugin.DATA_KEY, data)
    before = plugin._api_workbench()
    site.get_res.side_effect = [
        response(text="当前用户拥有蝌蚪：153892.3<br>每次抽奖需要蝌蚪：2500"),
        response(status=500, text="Internal Server Error"),
    ]
    result = plugin._api_workbench_refresh(module.RefreshRequest(page=3, limit=25))
    assert result["success"] is False
    assert "HTTP 500" in result["message"]
    after = plugin._api_workbench()
    assert after["records"] == before["records"]
    assert after["total"] == before["total"]
    assert after["outcome_unknown"] == before["outcome_unknown"]
    assert after["site_records"] == {**before["site_records"], "error": result["message"]}
    assert after["balance"]["value"] == 153892.3
    assert site.post_res.call_count == 2
    # 刷新失败只影响站点记录展示，不重发付费请求；下一轮归档未知后准入。
    assert plugin._api_workbench_start()["success"]
    assert plugin._api_workbench()["unknown_history"][-1]["count"] == 1
    assert site.post_res.call_count == 2


def test_resolution_write_failure_keeps_guard(plugin, deferred):
    module.RequestUtils.return_value.post_res.side_effect = TimeoutError()
    before = run(plugin, deferred)
    original = plugin.save_data

    def drop_resolution(key, data):
        if data.get("pending"):
            original(key, data)

    plugin.save_data = drop_resolution
    result = plugin._api_workbench_resolve(module.ResolveRequest(consumed=True))
    assert result["success"] is False
    assert "写入失败" in result["message"]
    after = plugin._api_workbench()
    assert after["outcome_unknown"] == before["outcome_unknown"]
    assert after["total"] == before["total"]
    assert not plugin._api_workbench_start()["success"]


def test_form_exposes_only_verified_batches_and_tadpole_currency(plugin):
    form, _ = plugin.get_form()
    fields = [column["content"][0]["props"] for column in form[0]["content"][1]["content"]]
    batches = next(item for item in fields if item["model"] == "batch_size")
    assert [item["value"] for item in batches["items"]] == [1, 5, 10]
    assert next(item for item in fields if item["model"] == "reserve_beans")["label"] == "保留蝌蚪"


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
