"""HHCLUB workbench and worker lifecycle tests without external requests."""

import importlib.util
import sys
import threading
import time
import types
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[3]
PACKAGE = ROOT / "plugins.v2" / "hhlottery"


class PluginBase:
    """Minimal MoviePilot plugin base for isolated unit tests."""

    def __init__(self):
        self.data = {}
        self.config = {}
        self.messages = []

    def get_data(self, key):
        return self.data.get(key)

    def save_data(self, key, value):
        self.data[key] = value

    def update_config(self, config):
        self.config = config

    def post_message(self, **message):
        self.messages.append(message)


modules = {
    name: types.ModuleType(name)
    for name in (
        "app",
        "app.core",
        "app.core.config",
        "app.log",
        "app.schemas",
        "app.schemas.types",
        "app.utils",
        "app.utils.http",
        "app.plugins",
        "apscheduler",
        "apscheduler.triggers",
        "apscheduler.triggers.cron",
    )
}
modules["app.core.config"].settings = types.SimpleNamespace(TZ=None)
modules["app.log"].logger = types.SimpleNamespace(
    info=lambda *args, **kwargs: None,
    warning=lambda *args, **kwargs: None,
    error=lambda *args, **kwargs: None,
)
modules["app.schemas.types"].EventType = types.SimpleNamespace(PluginAction="plugin")
modules["app.schemas.types"].NotificationType = types.SimpleNamespace(Plugin="plugin")
modules["app.utils.http"].RequestUtils = object
modules["app.plugins"]._PluginBase = PluginBase
modules["apscheduler.triggers.cron"].CronTrigger = type(
    "CronTrigger",
    (),
    {
        "from_crontab": staticmethod(
            lambda expression: types.SimpleNamespace(
                get_next_fire_time=lambda previous, now: None
            )
        )
    },
)
with patch.dict(sys.modules, modules):
    spec = importlib.util.spec_from_file_location(
        "hhlottery", PACKAGE / "__init__.py", submodule_search_locations=[str(PACKAGE)]
    )
    module = importlib.util.module_from_spec(spec)
    sys.modules["hhlottery"] = module
    spec.loader.exec_module(module)
HHLottery = module.HHLottery


def make_plugin():
    plugin = HHLottery()
    plugin._cookie = "private-test-cookie"
    plugin._cookie_source = "manual"
    plugin._site_url = "https://example.invalid"
    plugin._log_lines = 200
    plugin.data["hhlottery_data"] = {"stats": {}, "round_records": []}
    return plugin


def test_workbench_contract_aggregation_allowlist_and_no_network():
    plugin = make_plugin()
    today = module.datetime.now().strftime("%Y-%m-%d")
    plugin.data["hhlottery_data"] = {
        "stats": {
            "last_balance": 8123,
            "last_balance_time": f"{today} 10:02:00",
            "round": {"time": f"{today} 09:00:00"},
        },
        "round_records": [
            {
                "number": 1,
                "time": "2020-01-01 00:00:00",
                "count": 4,
                "cost": 40,
                "earned": 100,
                "wins": 2,
                "balance": 9000,
                "stop_reason": "done",
                "prizes": {
                    "VIP × 2 天": {"type": "vip", "count": 1, "total": 2, "value": 2}
                },
                "cookie": "must-not-leak",
                "request": {"headers": {"Cookie": "secret"}},
            },
            {
                "number": 2,
                "time": f"{today} 10:00:00",
                "count": 2,
                "cost": 20,
                "earned": 3,
                "wins": 1,
                "balance": 7,
                "prizes": {"憨豆": 1},
                "Authorization": "hidden-token",
            },
        ],
    }
    plugin._fetch_balance = lambda: (_ for _ in ()).throw(
        AssertionError("snapshot must not contact site")
    )
    snapshot = plugin._api_workbench()

    assert set(snapshot) == {
        "state",
        "running",
        "pending",
        "error",
        "balance",
        "today",
        "retained",
        "daily",
        "prizes",
        "records",
        "scope",
        "next_run",
    }
    assert snapshot["state"] == "idle"
    assert snapshot["running"] is False and snapshot["pending"] is False
    assert snapshot["balance"] == {"value": 8123, "time": f"{today} 10:02:00"}
    assert snapshot["today"] == {
        "rounds": 1,
        "count": 2,
        "cost": 20,
        "earned": 3,
        "pnl": -17,
        "wins": 1,
    }
    assert snapshot["retained"] == {
        "rounds": 2,
        "count": 6,
        "cost": 60,
        "earned": 103,
        "pnl": 43,
        "wins": 3,
    }
    assert snapshot["records"][0]["number"] == 2
    assert snapshot["scope"] == {
        "limit": 200,
        "rounds": 2,
        "from": "2020-01-01 00:00:00",
        "to": f"{today} 10:00:00",
    }
    assert "cookie" not in str(snapshot).lower()
    assert "authorization" not in str(snapshot).lower()
    assert "request" not in str(snapshot).lower()


def test_workbench_caps_retained_records_at_200():
    plugin = make_plugin()
    plugin.data["hhlottery_data"]["round_records"] = [
        {
            "time": f"2026-01-{(index % 28) + 1:02} 00:00:00",
            "count": index,
            "cost": 1,
            "earned": 0,
        }
        for index in range(250)
    ]
    snapshot = plugin._build_workbench_snapshot()
    assert snapshot["scope"]["limit"] == 200
    assert snapshot["scope"]["rounds"] == 200
    assert len(snapshot["records"]) == 200
    assert snapshot["records"][0]["count"] == 249


def test_workbench_data_error_is_visible():
    plugin = make_plugin()
    plugin.get_data = lambda key: (_ for _ in ()).throw(RuntimeError("backend detail"))
    snapshot = plugin._api_workbench()
    assert snapshot["error"] == "读取抽奖数据失败"
    assert snapshot["retained"]["rounds"] == 0


def test_api_registration_render_mode_sidebar_and_legacy_contracts():
    plugin = make_plugin()
    assert plugin.get_render_mode() == ("vue", "dist/assets")
    assert plugin.get_sidebar_nav()[0]["nav_key"] == "main"
    routes = {route["path"]: route for route in plugin.get_api()}
    assert routes["/hhlottery/run"]["methods"] == ["POST"]
    assert routes["/hhlottery/stats"]["methods"] == ["GET"]
    for path in ("/workbench", "/workbench/start", "/workbench/stop"):
        assert routes[path]["auth"] == "bear"
    assert routes["/workbench"]["methods"] == ["GET"]
    assert routes["/workbench/start"]["methods"] == ["POST"]
    assert routes["/workbench/stop"]["methods"] == ["POST"]


def test_config_normalization_includes_zero_notify_and_gambler_constraints():
    plugin = make_plugin()
    plugin.init_plugin(
        {
            "cookie": "cookie",
            "cookie_source": "manual",
            "interval": 0,
            "max_count": -3,
            "reserve_beans": -4,
            "notify_interval": 0,
            "gambler_mode": True,
            "onlyonce": False,
        }
    )
    assert plugin._interval == 1
    assert plugin._max_count == 0
    assert plugin._reserve_beans == 0
    assert plugin._notify_interval == 0
    assert plugin._gambler_mode is True
    assert plugin.config["onlyonce"] is False


def test_config_invalid_numeric_values_fall_back_to_safe_defaults():
    plugin = make_plugin()
    plugin.init_plugin(
        {
            "cookie": "cookie",
            "cookie_source": "manual",
            "interval": "bad",
            "max_count": "bad",
            "reserve_beans": None,
            "notify_interval": "bad",
        }
    )
    assert plugin._interval == plugin.DEFAULT_INTERVAL
    assert plugin._max_count == plugin._reserve_beans == 0
    assert plugin._notify_interval == 100


def test_start_admission_prevents_duplicate_and_stop_cannot_be_cleared(monkeypatch):
    plugin = make_plugin()
    entered = threading.Event()
    release = threading.Event()

    def worker(token):
        entered.set()
        release.wait(2)

    plugin._lottery_run = worker
    started, _ = plugin._start_worker("test")
    assert started and entered.wait(2)
    assert plugin._start_worker("duplicate")[0] is False
    stopped = plugin._api_workbench_stop()
    assert stopped["success"] is True
    assert plugin._api_workbench()["state"] == "stopping"
    assert plugin._api_workbench_start()["success"] is False
    release.set()
    plugin._thread.join(2)
    assert plugin._running is False
    assert plugin._pending_start is False
    assert plugin._api_workbench()["state"] == "idle"


def test_config_takeover_queues_one_shot_until_old_worker_exits():
    plugin = make_plugin()
    entered = threading.Event()
    release = threading.Event()
    next_entered = threading.Event()
    next_release = threading.Event()
    starts = []

    def worker(token):
        starts.append(token)
        if len(starts) == 1:
            entered.set()
            release.wait(2)
        else:
            next_entered.set()
            next_release.wait(2)

    plugin._lottery_run = worker
    assert plugin._start_worker("initial")[0]
    old_thread = plugin._thread
    assert entered.wait(2)
    plugin.init_plugin(
        {"cookie": "new-cookie", "cookie_source": "manual", "onlyonce": True}
    )
    assert plugin._queued_start is True
    assert plugin._running is True
    assert len(starts) == 1
    release.set()
    old_thread.join(2)
    assert next_entered.wait(2)
    next_thread = plugin._thread
    assert next_thread is not None
    assert len(starts) == 2
    assert starts[0] != starts[1]
    next_release.set()
    next_thread.join(2)
    assert plugin._running is False


def test_pending_worker_config_takeover_launches_queued_one_shot(monkeypatch):
    plugin = make_plugin()
    threads = []
    runs = []

    class DelayedThread:
        def __init__(self, target, args, **kwargs):
            self.target = target
            self.args = args
            threads.append(self)

        def start(self):
            return None

        def run(self):
            self.target(*self.args)

    monkeypatch.setattr(module.threading, "Thread", DelayedThread)
    plugin._lottery_run = lambda token: runs.append(token)
    assert plugin._start_worker("queued")[0]
    plugin.init_plugin({"cookie": "new-cookie", "cookie_source": "manual", "onlyonce": True})
    assert plugin._queued_start is True
    threads[0].run()
    assert len(threads) == 2
    assert plugin._pending_start is True
    threads[1].run()
    assert len(runs) == 1
    assert plugin._running is False
    assert plugin._pending_start is False


    plugin = make_plugin()

    class BrokenThread:
        def __init__(self, *args, **kwargs):
            pass

        def start(self):
            raise RuntimeError("no thread")

    monkeypatch.setattr(module.threading, "Thread", BrokenThread)
    ok, message = plugin._start_worker("test")
    assert ok is False
    assert "启动失败" in message
    assert plugin._pending_start is False
    assert plugin._active_token is None
    assert plugin._state_error == "任务启动失败"


def test_worker_cookie_resolution_failure_cleans_all_state():
    plugin = make_plugin()
    plugin._resolve_cookie = lambda: (_ for _ in ()).throw(
        RuntimeError("site lookup failed")
    )
    plugin._send_notification = lambda message: None
    ok, _ = plugin._start_worker("test")
    assert ok
    plugin._thread.join(2)
    assert plugin._pending_start is False
    assert plugin._running is False
    assert plugin._active_token is None
    assert plugin._state_error == "抽奖任务异常停止"


def test_legacy_entry_points_share_worker_admission():
    plugin = make_plugin()
    entered = threading.Event()
    release = threading.Event()
    plugin._lottery_run = lambda token: (entered.set(), release.wait(2))
    assert plugin._api_run_lottery()["success"] is True
    assert entered.wait(2)
    assert plugin._lottery_job()[0] is False
    assert plugin._api_run_lottery()["success"] is False
    release.set()
    plugin._thread.join(2)


def test_round_aggregation_keeps_summary_and_newest_order_consistent():
    plugin = make_plugin()
    rows = [
        {"time": "2026-01-01 01:00:00", "count": 2, "cost": 10, "earned": 3, "wins": 1},
        {"time": "2026-01-02 01:00:00", "count": 5, "cost": 20, "earned": 9, "wins": 3},
    ]
    assert plugin._summary_for_records(rows) == {
        "rounds": 2,
        "count": 7,
        "cost": 30,
        "earned": 12,
        "pnl": -18,
        "wins": 4,
    }


def test_balance_timestamp_is_updated_with_balance_and_legacy_fallback_uses_latest_record():
    plugin = make_plugin()
    plugin.data["hhlottery_data"]["stats"] = {
        "last_balance": 10,
        "round": {"time": "2020-01-01 00:00:00"},
    }
    plugin.data["hhlottery_data"]["round_records"] = [
        {"time": "2026-12-02 12:30:00", "balance": 9}
    ]
    assert plugin._api_workbench()["balance"]["time"] == "2026-12-02 12:30:00"

    plugin._update_stats_field("last_balance", 77)
    snapshot = plugin._api_workbench()
    assert snapshot["balance"]["value"] == 77
    assert (
        snapshot["balance"]["time"]
        == plugin.data["hhlottery_data"]["stats"]["last_balance_time"]
    )
    assert snapshot["balance"]["time"] != "2020-01-01 00:00:00"


def test_failed_balance_validation_keeps_worker_running_until_cleanup():
    plugin = make_plugin()
    notification_entered = threading.Event()
    notification_release = threading.Event()

    plugin._fetch_balance = lambda: (None, 0)

    def notify(message):
        notification_entered.set()
        notification_release.wait(2)

    plugin._send_notification = notify
    assert plugin._start_worker("balance-failure")[0]
    thread = plugin._thread
    assert notification_entered.wait(2)
    assert plugin._running is True
    assert plugin._api_run_lottery()["success"] is False
    notification_release.set()
    thread.join(2)
    assert plugin._running is False
    assert plugin._api_workbench()["error"] is not None


def test_config_takeover_does_not_save_old_round_result(monkeypatch):
    plugin = make_plugin()
    sleep_entered = threading.Event()
    sleep_release = threading.Event()
    draw_calls = []
    plugin._enabled = False
    plugin._max_count = 0
    plugin._interval = 1
    plugin._clean_mail = False
    plugin._notify = False
    plugin._resolve_cookie = lambda: ("test-cookie", "mock")
    plugin._fetch_balance = lambda: (100, 1)
    plugin._do_draw = lambda: (
        draw_calls.append("draw") or {"ret": 0, "data": {"prize_text": "谢谢参与"}}
    )

    def blocked_sleep(_seconds):
        sleep_entered.set()
        sleep_release.wait(2)

    monkeypatch.setattr(module.time, "sleep", blocked_sleep)
    assert plugin._start_worker("old-round")[0]
    thread = plugin._thread
    assert sleep_entered.wait(2), (
        plugin._state_error,
        plugin._running,
        plugin._pending_start,
    )
    plugin.init_plugin(
        {
            "cookie": "new-cookie",
            "cookie_source": "manual",
            "onlyonce": False,
            "config_seq": plugin._config_seq,
        }
    )
    sleep_release.set()
    thread.join(2)
    assert not thread.is_alive()
    assert draw_calls == []
    assert plugin.data["hhlottery_data"].get("round_records", []) == []


def test_notify_interval_zero_disables_status_reports(monkeypatch):
    monkeypatch.setattr(module.time, "sleep", lambda seconds: None)
    plugin = make_plugin()
    plugin._resolve_cookie = lambda: ("test-cookie", "mock")
    plugin._fetch_balance = lambda: (100, 1)
    plugin._do_draw = lambda: {
        "ret": 0,
        "data": {"prize_text": "谢谢参与", "duration": 1},
    }
    plugin._max_count = 1
    plugin._notify_interval = 0
    plugin._clean_mail = False
    plugin._notify = False
    reports = []
    plugin._send_status_report = lambda *args: reports.append(args)

    plugin._lottery_run()

    assert reports == []
    assert plugin.data["hhlottery_data"]["round_records"][-1]["count"] == 1
