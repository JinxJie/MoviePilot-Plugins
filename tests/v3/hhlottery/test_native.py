"""HHLottery V3 离线回归：真实宿主导入，HTTP 不访问真实站点。"""

import inspect
import json
import threading
from copy import deepcopy
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import app.plugins.hhlottery as module
import pytest
import tomllib
from app.plugins.hhlottery import HHLottery
from app.plugins.hhlottery.helpers import _short_domain
from app.sdk.plugin import _PluginBase
from fastapi import FastAPI
from fastapi.testclient import TestClient

ROOT = Path(__file__).resolve().parents[3]


@pytest.fixture()
def plugin(monkeypatch):
    obj = HHLottery()
    data = {"hhlottery_data": {"stats": {}, "round_records": []}}
    obj.get_data = lambda key: deepcopy(data.get(key))
    obj.save_data = lambda key, value: data.update({key: deepcopy(value)})
    obj.update_config = Mock()
    obj.post_message = Mock()
    obj.init_plugin(
        {"cookie": "test=value", "cookie_source": "manual", "notify": False}
    )
    monkeypatch.setattr(
        module, "RequestUtils", Mock(side_effect=AssertionError("unexpected HTTP"))
    )
    return obj


@pytest.fixture()
def deferred_threads(monkeypatch):
    threads = []

    class DeferredThread:
        def __init__(self, target, args, **kwargs):
            self.target = target
            self.args = args
            self.started = False
            self.finished = False
            threads.append(self)

        def start(self):
            self.started = True

        def is_alive(self):
            return self.started and not self.finished

        def join(self, timeout=None):
            pass

        def run(self):
            try:
                self.target(*self.args)
            finally:
                self.finished = True

    monkeypatch.setattr(module.threading, "Thread", DeferredThread)
    return threads


def test_version_index_dependency_manifest_and_vue_federation_sdk():
    entry = json.loads((ROOT / "package.v3.json").read_text(encoding="utf-8"))[
        "HHLottery"
    ]
    legacy = json.loads((ROOT / "package.v2.json").read_text(encoding="utf-8"))[
        "HHLottery"
    ]
    manifest = tomllib.loads(
        (ROOT / "plugins.v3/hhlottery/pyproject.toml").read_text(encoding="utf-8")
    )
    assert entry["version"] == HHLottery.plugin_version == "3.0.4"
    assert entry["system_version"] == ">=3.0.0"
    assert entry["release"] is True
    assert next(iter(entry["history"])) == "v3.0.4"
    assert legacy["version"] == "1.0.9"
    assert HHLottery.plugin_config_prefix == "hhlottery_"
    assert issubclass(HHLottery, _PluginBase)
    assert manifest["project"]["requires-python"] == ">=3.14"
    assert manifest["project"]["dependencies"] == []
    assert HHLottery().get_render_mode() == ("vue", "dist/assets")
    assert HHLottery.plugin_name == entry["name"] == "HHCLUB幸运大转盘·焕新版"
    assert entry["description"].startswith("HHCLUB 幸运大转盘焕新版")
    icon_file = ROOT / "icons/hhlottery.png"
    assert icon_file.is_file() and icon_file.stat().st_size > 4096
    sidebar = HHLottery().get_sidebar_nav()
    assert sidebar[0]["nav_key"] == "main"
    assert sidebar[0]["title"] == "HHCLUB 工作台"
    assert (ROOT / "plugins.v3/hhlottery/frontend").is_dir()
    remote_entry = (ROOT / "plugins.v3/hhlottery/dist/assets/remoteEntry.js").read_text(
        encoding="utf-8"
    )
    assert "./assets/" not in remote_entry
    # 暴露模块使用固定文件名：宿主按插件版本长期缓存入口，文件名带 hash 会让旧入口 404。
    assert "./__federation_expose_AppPage.js" in remote_entry
    for exposed in ("Page", "Config", "AppPage"):
        stable = ROOT / f"plugins.v3/hhlottery/dist/assets/__federation_expose_{exposed}.js"
        assert stable.is_file()
    # 历史构建写入浏览器缓存的旧入口仍能解析到兼容别名。
    legacy = ROOT / "plugins.v3/hhlottery/dist/assets/__federation_expose_Page-B_P3iNkD.js"
    assert legacy.is_file()
    assert "./__federation_expose_Page.js" in legacy.read_text(encoding="utf-8")


def walk(nodes):
    for node in nodes:
        yield node
        yield from walk(node.get("content", []))


def test_declarative_form_and_page_are_local_and_cover_legacy_config(plugin):
    form, defaults = plugin.get_form()
    assert form[0]["component"] == "VForm"
    models = {item.get("props", {}).get("model") for item in walk(form)}
    assert {
        "cookie_source",
        "cookie",
        "host",
        "site_url",
        "cron",
        "enabled",
        "onlyonce",
        "stop_current",
        "interval",
        "max_count",
        "reserve_beans",
        "gambler_mode",
        "grand_stop",
        "notify",
        "notify_interval",
        "big_prize_keywords",
        "clean_mail",
    } <= models
    assert defaults["interval"] == 8 and defaults["onlyonce"] is False
    assert defaults["stop_current"] is False
    plugin._resolve_cookie = Mock(
        side_effect=AssertionError("page must not resolve credentials")
    )
    page = plugin.get_page()
    components = {node["component"] for node in walk(page)}
    assert {"VCard", "VTable", "VApexChart"} <= components
    json.dumps((form, defaults, page))


def test_notification_templates_keep_metrics_and_compact_lines(plugin):
    """新版文案保留关键数字，每行不超过 14 字宽且去除长情绪文案。"""
    plugin.init_plugin({"cookie": "test=value", "cookie_source": "manual", "notify": True})

    summary = plugin._build_summary(
        {
            "count": 5,
            "cost": 10000,
            "earned": 4100,
            "wins": 5,
            "prize_detail": {"魔力 2,000": {"type": "beans", "count": 2, "total": 4000, "value": 2000}},
        },
        361162,
        "达到最大抽奖次数（5）",
    )
    assert all(module._notice_len(line) <= 14 for line in summary.splitlines())
    assert "抽完：5 次" in summary
    assert "消耗：10000 憨豆" in summary
    assert "361,162 憨豆" in summary
    assert "盈亏：-5900 憨豆" in summary
    assert "达到上限" in summary
    assert "魔力 2,000 ×2" in summary
    assert "下一次" not in summary and "风向" not in summary

    formatted = plugin._format_notification("🎡 HHCLUB·本轮结束", summary)
    assert formatted.startswith("🕒 ")
    assert all(module._notice_len(line) <= 14 for line in formatted.splitlines())
    assert "💛" not in formatted

    html = plugin.get_page()
    json.dumps(html)


def test_registered_api_handlers_have_no_parameters_and_dispatch_directly(
    plugin, deferred_threads
):
    routes = {route["path"]: route for route in plugin.get_api()}
    assert set(routes) == {
        "/hhlottery/run",
        "/hhlottery/stats",
        "/workbench",
        "/workbench/start",
        "/workbench/stop",
    }
    app = FastAPI()
    for route in routes.values():
        assert not inspect.signature(route["endpoint"]).parameters
        app.add_api_route(route["path"], route["endpoint"], methods=route["methods"])
    with TestClient(app) as client:
        assert client.get("/hhlottery/stats").json()["success"] is True
        assert client.get("/workbench").json()["state"] == "idle"
        assert client.post("/workbench/start").json()["success"] is True
        assert client.post("/hhlottery/run").json()["success"] is False
        assert client.post("/workbench/stop").json()["success"] is True
    deferred_threads[0].run()
    for path in ("/workbench", "/workbench/start", "/workbench/stop"):
        assert routes[path]["auth"] == "bear"
    assert plugin._api_get_stats()["success"] is True
    assert plugin._api_workbench()["state"] == "idle"


@pytest.mark.parametrize(
    "config, expected",
    [
        (
            {"interval": 0, "max_count": -2, "reserve_beans": -3, "notify_interval": 0},
            (1, 0, 0, 0),
        ),
        (
            {
                "interval": "bad",
                "max_count": "bad",
                "reserve_beans": None,
                "notify_interval": "",
            },
            (8, 0, 0, 100),
        ),
        ({"interval": 999, "max_count": 5, "gambler_mode": True}, (30, 0, 0, 100)),
    ],
)
def test_legacy_config_normalization_and_one_shot_reset(plugin, config, expected):
    plugin.init_plugin({"cookie": "test=value", "cookie_source": "manual", **config})
    assert (
        plugin._interval,
        plugin._max_count,
        plugin._reserve_beans,
        plugin._notify_interval,
    ) == expected
    saved = plugin.update_config.call_args.args[0]
    assert saved["cookie"] == "test=value"
    assert saved["onlyonce"] is saved["stop_current"] is False


def test_history_old_and_new_prize_shapes_survive_round_save_and_display(plugin):
    data = {
        "stats": {"last_balance": 99},
        "round_count": 2,
        "history": [{"time": "2020-01-01", "prize": "VIP"}],
        "round_records": [
            {
                "time": "2020-01-01 01:00:00",
                "count": 2,
                "cost": 10,
                "earned": 20,
                "wins": 2,
                "prizes": {"VIP × 7 天": 1, "魔力 20": 1},
            },
            {
                "time": "2020-01-02 01:00:00",
                "count": 1,
                "cost": 5,
                "earned": 0,
                "wins": 1,
                "prizes": {
                    "邀请卡": {"type": "invite", "count": 1, "total": 1, "value": 1}
                },
            },
        ],
    }
    plugin.save_data("hhlottery_data", data)
    before = plugin._load_data()
    snapshot = plugin._api_workbench()
    assert snapshot["retained"]["count"] == 3
    assert snapshot["retained"]["pnl"] == 5
    assert snapshot["records"][1]["prizes"]["VIP × 7 天"]["total"] == 7
    json.dumps(plugin.get_page())
    assert plugin._load_data() == before
    plugin._save_round_stats(
        {
            "count": 1,
            "cost": 5,
            "wins": 1,
            "earned": 3,
            "prize_detail": {"魔力 3": 1},
            "history": [],
        },
        97,
        "done",
    )
    stored = plugin._load_data()
    assert stored["stats"]["total_count"] == 4
    assert stored["stats"]["total_pnl"] == 3
    assert stored["round_records"][:2] == before["round_records"]
    assert stored["history"] == before["history"]


def test_totals_accumulate_beyond_retained_record_window(plugin):
    """累计账本独立于 200 轮记录：记录被截断后总量仍保留。"""
    plugin.save_data(
        "hhlottery_data",
        {
            "round_records": [
                {
                    "time": "2020-01-01 01:00:00",
                    "count": 2,
                    "cost": 10,
                    "earned": 20,
                    "wins": 2,
                    "prizes": {"魔力 20": 1},
                }
            ]
        },
    )
    snapshot = plugin._api_workbench()
    assert snapshot["total"] == {
        "rounds": 1,
        "count": 2,
        "cost": 10,
        "earned": 20,
        "pnl": 10,
        "wins": 2,
    }

    for _ in range(3):
        plugin._save_round_stats(
            {"count": 1, "cost": 5, "wins": 1, "earned": 1, "prize_detail": {}, "history": []},
            90,
            "done",
        )

    stored = plugin._load_data()
    # 模拟记录窗口被截断：只留最后一轮，累计账本不应回退。
    stored["round_records"] = stored["round_records"][-1:]
    stored["stats"] = {}
    plugin.save_data("hhlottery_data", stored)

    snapshot = plugin._api_workbench()
    assert snapshot["retained"]["rounds"] == 1
    assert snapshot["total"] == {
        "rounds": 4,
        "count": 5,
        "cost": 25,
        "earned": 23,
        "pnl": -2,
        "wins": 5,
    }
    # 迁移只发生一次，后续保存继续增量累加。
    plugin._save_round_stats(
        {"count": 1, "cost": 2, "wins": 0, "earned": 0, "prize_detail": {}, "history": []},
        88,
        "done",
    )
    assert plugin._api_workbench()["total"]["rounds"] == 5
    assert plugin._api_workbench()["total"]["cost"] == 27


def test_real_host_storage_uses_same_class_name_and_history_key():
    old = HHLottery()
    value = {"stats": {"last_balance": 17}, "round_records": []}
    try:
        old.save_data("hhlottery_data", value)
        assert HHLottery()._load_data() == value
    finally:
        old.del_data("hhlottery_data")


def test_site_cookie_uses_canonical_v3_oper(plugin, monkeypatch):
    from app.db.oper.site import SiteOper
    from app.plugins.hhlottery.helpers import _load_site_oper

    assert _load_site_oper() is SiteOper
    lookup = Mock(return_value=SimpleNamespace(cookie="site=value", name="HHCLUB"))
    monkeypatch.setattr(SiteOper, "get_by_domain", lookup)
    plugin._cookie_source = "site"
    plugin._host = "https://www.hhanclub.net/lucky.php"
    assert _short_domain(plugin._host) == "hhanclub.net"
    assert plugin._resolve_cookie() == ("site=value", "站点管理（HHCLUB）")
    lookup.assert_called_once_with("hhanclub.net")


def test_cron_and_manual_entry_share_admission(plugin, deferred_threads):
    plugin.init_plugin({"cookie": "test=value", "enabled": True, "cron": "5 0 * * *"})
    service = plugin.get_service()[0]
    assert service["id"] == "hhlottery"
    assert plugin.get_state() is True
    assert service["func"]()[0] is True
    assert plugin._api_run_lottery()["success"] is False
    plugin.stop_service()
    deferred_threads[0].run()
    assert plugin._api_workbench()["state"] == "idle"


@pytest.mark.parametrize("initial_pending", [True, False])
@pytest.mark.parametrize(
    "cancel", ["stop", "service", "config", "empty_cookie", "stop_config"]
)
def test_queued_one_shot_cancelled_before_old_worker_exits(
    plugin, deferred_threads, initial_pending, cancel
):
    calls = []
    plugin._lottery_run = lambda token: calls.append(token)
    assert plugin._start_worker()[0]
    token = plugin._active_token
    if not initial_pending:
        plugin._pending_start = False
        plugin._running = True
    plugin.init_plugin({"cookie": "new=value", "onlyonce": True})
    assert plugin._queued_start
    if cancel == "stop":
        assert plugin._api_workbench_stop()["success"]
    elif cancel == "service":
        plugin.stop_service()
    else:
        plugin.init_plugin(
            {
                "cookie": "" if cancel == "empty_cookie" else "next=value",
                "stop_current": cancel == "stop_config",
            }
        )
    if initial_pending:
        deferred_threads[0].run()
    else:
        plugin._finish_worker(token)
    assert not plugin._queued_start
    assert plugin._active_token is None
    assert plugin._state_locked() == "idle"
    assert len(deferred_threads) == 1 and not calls


@pytest.mark.parametrize("cancel", ["stop", "service", "config", "new_once"])
def test_cancel_in_exit_to_restart_gap_cannot_revive_stale_queue(
    plugin, deferred_threads, monkeypatch, cancel
):
    calls = []
    plugin._lottery_run = lambda token: calls.append(token)
    assert plugin._start_worker()[0]
    plugin.init_plugin({"cookie": "new=value", "onlyonce": True})
    start = plugin._start_worker
    intercepted = []

    def intercept(source="manual", expected_generation=None):
        if expected_generation is not None and not intercepted:
            intercepted.append(expected_generation)
            if cancel == "stop":
                plugin._api_workbench_stop()
            elif cancel == "service":
                plugin.stop_service()
            else:
                plugin.init_plugin(
                    {"cookie": "latest=value", "onlyonce": cancel == "new_once"}
                )
        return start(source, expected_generation)

    monkeypatch.setattr(plugin, "_start_worker", intercept)
    deferred_threads[0].run()
    assert len(deferred_threads) == (2 if cancel == "new_once" else 1)
    if cancel == "new_once":
        deferred_threads[1].run()
    assert len(calls) == (1 if cancel == "new_once" else 0)
    assert plugin._state_locked() == "idle"


def test_pending_takeover_runs_only_latest_once(plugin, deferred_threads):
    calls = []
    plugin._lottery_run = lambda token: calls.append(token)
    plugin._start_worker()
    plugin.init_plugin({"cookie": "first=value", "onlyonce": True})
    plugin.init_plugin({"cookie": "latest=value", "onlyonce": True})
    deferred_threads[0].run()
    assert len(deferred_threads) == 2
    deferred_threads[1].run()
    assert len(calls) == 1
    assert not plugin._running and not plugin._pending_start


def test_real_thread_failure_cleanup_without_none_join_race(plugin, monkeypatch):
    threads = []
    factory = threading.Thread

    def record_thread(*args, **kwargs):
        thread = factory(*args, **kwargs)
        threads.append(thread)  # 启动前捕获句柄；worker 清空 _thread 也不影响 join。
        return thread

    monkeypatch.setattr(module.threading, "Thread", record_thread)
    plugin._resolve_cookie = Mock(side_effect=RuntimeError("site lookup failed"))
    assert plugin._start_worker()[0]
    thread = threads[0]
    thread.join(5)
    assert not thread.is_alive()
    assert plugin._thread is None and plugin._active_token is None
    assert not plugin._running and not plugin._pending_start
    assert plugin._state_error == "抽奖任务异常停止"


def test_stop_service_waits_for_ledger_and_worker_cleanup(plugin, monkeypatch):
    entered = threading.Event()
    release = threading.Event()
    plugin.init_plugin(
        {
            "cookie": "test=value",
            "max_count": 2,
            "notify": False,
            "clean_mail": False,
            "grand_stop": False,
        }
    )

    def draw():
        entered.set()
        if release.wait(5):
            return {"ret": 0, "data": {"prize_text": "憨豆 × 20"}}
        return None

    plugin._do_draw = Mock(side_effect=draw)
    plugin._fetch_balance = lambda: (100, 10)
    monkeypatch.setattr(module.time, "sleep", Mock())
    assert plugin._start_worker()[0]
    worker = plugin._thread
    join = worker.join
    waits = []

    def release_and_join(timeout=None):
        waits.append(timeout)
        release.set()
        join(timeout)

    monkeypatch.setattr(worker, "join", release_and_join)
    try:
        assert entered.wait(3)
        assert plugin.stop_service() is None
        assert waits and 0 <= waits[0] <= plugin.STOP_TIMEOUT
        assert plugin._do_draw.call_count == 1
        record = plugin._load_data()["round_records"][-1]
        assert record["count"] == 1 and record["cost"] == 10 and record["earned"] == 20
        assert not worker.is_alive()
        assert plugin._thread is None and plugin._active_token is None
    finally:
        release.set()
        join(5)


def test_service_stop_signal_before_stop_lock_preserves_confirmed_draw(
    plugin, deferred_threads, monkeypatch
):
    plugin.init_plugin(
        {
            "cookie": "test=value",
            "notify": False,
            "clean_mail": False,
            "grand_stop": False,
        }
    )

    def draw():
        plugin._service_stopping = True
        return {"ret": 0, "data": {"prize_text": "憨豆 × 20"}}

    plugin._do_draw = Mock(side_effect=draw)
    plugin._fetch_balance = lambda: (100, 10)
    monkeypatch.setattr(module.time, "sleep", Mock())
    assert plugin._start_worker()[0]
    deferred_threads[0].run()
    assert plugin._do_draw.call_count == 1
    record = plugin._load_data()["round_records"][-1]
    assert record["count"] == 1 and record["cost"] == 10 and record["earned"] == 20
    assert plugin.stop_service() is None


def test_stop_service_timeout_retains_worker_and_can_retry(plugin, monkeypatch):
    entered = threading.Event()
    release = threading.Event()
    monkeypatch.setattr(plugin, "STOP_TIMEOUT", 0.01, raising=False)

    def work(token):
        entered.set()
        release.wait(5)

    plugin._lottery_run = work
    assert plugin._start_worker()[0]
    worker = plugin._thread
    try:
        assert entered.wait(3)
        plugin.init_plugin({"cookie": "new=value", "onlyonce": True})
        assert plugin._queued_start
        assert plugin.stop_service() is False
        assert worker.is_alive() and plugin._thread is worker
        assert plugin._active_token is not None
        assert not plugin._queued_start
        assert plugin._api_workbench()["state"] == "stopping"
        assert not plugin._api_workbench_start()["success"]
    finally:
        release.set()
        worker.join(5)
    assert not worker.is_alive()
    assert plugin.stop_service() is None
    assert not plugin._start_worker()[0]


def test_stop_service_tracks_worker_after_active_handle_is_cleared(plugin, monkeypatch):
    exiting = threading.Event()
    release = threading.Event()
    finish = plugin._finish_worker
    monkeypatch.setattr(plugin, "STOP_TIMEOUT", 0.01, raising=False)

    def finish_and_wait(token):
        finish(token)
        exiting.set()
        release.wait(5)

    monkeypatch.setattr(plugin, "_finish_worker", finish_and_wait)
    plugin._lottery_run = Mock()
    with plugin._submit_lock:
        assert plugin._start_worker()[0]
        worker = plugin._thread
    try:
        assert exiting.wait(3)
        assert plugin._thread is None and worker.is_alive()
        assert plugin.stop_service() is False
    finally:
        release.set()
        worker.join(5)
    assert plugin.stop_service() is None


@pytest.mark.parametrize("failure", ["construct", "start"])
def test_thread_start_failure_does_not_leave_shutdown_handles(
    plugin, monkeypatch, failure
):
    class FailedThread:
        def __init__(self, **kwargs):
            if failure == "construct":
                raise RuntimeError("thread construction failed")

        def start(self):
            raise RuntimeError("thread start failed")

    monkeypatch.setattr(module.threading, "Thread", FailedThread)
    assert not plugin._start_worker()[0]
    assert not plugin._workers
    assert plugin._thread is None and plugin._active_token is None
    assert plugin.stop_service() is None


def test_stop_service_never_joins_its_own_thread(plugin):
    entered = threading.Event()
    release = threading.Event()
    results = []

    def work(token):
        entered.set()
        if release.wait(5):
            results.append(plugin.stop_service())

    plugin._lottery_run = work
    assert plugin._start_worker()[0]
    worker = plugin._thread
    try:
        assert entered.wait(3)
        release.set()
        worker.join(5)
        assert not worker.is_alive()
        assert results == [False]
        assert plugin._state_error is None
    finally:
        release.set()
        worker.join(5)
    assert plugin.stop_service() is None


def test_stop_service_lock_timeout_still_closes_admission(plugin, monkeypatch):
    entered = threading.Event()
    release = threading.Event()
    monkeypatch.setattr(plugin, "STOP_TIMEOUT", 0.01, raising=False)

    def hold_lock():
        with plugin._submit_lock:
            entered.set()
            release.wait(5)

    holder = threading.Thread(target=hold_lock)
    holder.start()
    try:
        assert entered.wait(3)
        assert plugin.stop_service() is False
    finally:
        release.set()
        holder.join(5)
    assert not holder.is_alive()
    assert not plugin._start_worker()[0]
    assert plugin.stop_service() is None


def test_stopped_instance_rejects_all_entrypoints_and_configuration(plugin):
    plugin.init_plugin({"cookie": "test=value", "enabled": True})
    assert plugin.stop_service() is None
    assert not plugin._start_worker()[0]
    assert not plugin._api_run_lottery()["success"]
    assert not plugin._api_workbench_start()["success"]
    assert not plugin._lottery_job()[0]
    plugin.init_plugin({"cookie": "new=value", "onlyonce": True, "enabled": True})
    assert plugin._cookie == "test=value"
    assert not plugin._queued_start and plugin._thread is None
    assert not plugin.get_state() and plugin.get_service() == []
    assert plugin.stop_service() is None


def test_manual_stop_allows_a_new_task_after_worker_cleanup(plugin, deferred_threads):
    calls = []
    plugin._lottery_run = lambda token: calls.append(token)
    assert plugin._start_worker()[0]
    assert plugin._api_workbench_stop()["success"]
    deferred_threads[0].run()
    assert plugin._api_workbench_start()["success"]
    deferred_threads[1].run()
    assert len(calls) == 1
    assert plugin._state_locked() == "idle"


def test_draw_logic_dynamic_cooldown_count_and_legacy_ledger(plugin, monkeypatch):
    plugin.init_plugin(
        {
            "cookie": "test=value",
            "max_count": 2,
            "notify_interval": 0,
            "notify": False,
            "clean_mail": False,
            "grand_stop": False,
        }
    )
    draws = Mock(
        return_value={"ret": 0, "data": {"prize_text": "憨豆 × 20", "duration": 1200}}
    )
    plugin._do_draw = draws
    plugin._fetch_balance = lambda: (100, 10)
    sleeps = Mock()
    waits = Mock(wraps=plugin._wait_for_stop)
    monkeypatch.setattr(module.time, "sleep", sleeps)
    monkeypatch.setattr(plugin, "_wait_for_stop", waits)
    plugin._lottery_run()
    record = plugin._load_data()["round_records"][-1]
    assert draws.call_count == 2
    assert waits.call_args_list[0].args[0] == 8
    assert 0 < waits.call_args_list[1].args[0] <= 1.2
    assert all(0 < call.args[0] <= 0.2 for call in sleeps.call_args_list)
    assert sum(call.args[0] for call in sleeps.call_args_list) == pytest.approx(
        sum(call.args[0] for call in waits.call_args_list)
    )
    assert record["count"] == 2 and record["cost"] == 20 and record["earned"] == 40
    assert record["prizes"]["魔力 20"]["count"] == 2
