"""癫影娱乐工作台后端接口的离线契约测试。"""

import importlib.util
import sys
import types
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import patch

import pytest


class _Base:
    """为插件测试提供最小的 MoviePilot 持久化接口。"""

    def __init__(self):
        self.data = {}
        self.raw_config = {}
        self.saved_config = None
        self.notices = []

    def get_data(self, key):
        return self.data.get(key)

    def save_data(self, key, value):
        self.data[key] = value

    def post_message(self, **kwargs):
        self.notices.append(kwargs)

    def get_config(self):
        return dict(self.raw_config)

    def update_config(self, config):
        self.saved_config = dict(config)
        self.raw_config = dict(config)


def _load_module():
    """在不导入 MoviePilot 主程序的情况下加载目标插件。"""
    modules = {
        key: types.ModuleType(key)
        for key in (
            "apscheduler",
            "apscheduler.triggers",
            "apscheduler.triggers.cron",
        "app",
        "app.sdk.plugin",
        "app.sdk",
        "app.sdk.config",
        "app.sdk.logging",
        "app.schemas",
        "app.schemas.types",
        )
    }
    modules["apscheduler.triggers.cron"].CronTrigger = types.SimpleNamespace(
        from_crontab=lambda value: value
    )
    modules["app.sdk.plugin"]._PluginBase = _Base

    modules["app.sdk.config"].settings = types.SimpleNamespace(
        PROXY=types.SimpleNamespace(host="")
    )
    modules["app.sdk.logging"].logger = types.SimpleNamespace(
        info=lambda *args, **kwargs: None,
        warning=lambda *args, **kwargs: None,
    )
    modules["app.schemas.types"].MessageType = types.SimpleNamespace(
        Plugin="Plugin"
    )
    plugin_file = (
        Path(__file__).resolve().parents[3] / "plugins.v3/dian115wheel/__init__.py"
    )
    spec = importlib.util.spec_from_file_location(
        "dian115wheel_workbench_test", plugin_file
    )
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    with patch.dict(sys.modules, modules):
        spec.loader.exec_module(module)
    return module


module = _load_module()
Dian115Wheel = module.Dian115Wheel


@pytest.fixture
def plugin():
    """返回一个不带登录凭据、不会触发网络的插件实例。"""
    return Dian115Wheel()


def test_render_mode_selects_vue_bundle_or_vuetify_fallback(monkeypatch):
    """渲染模式应由联邦 dist 入口是否存在决定。"""

    class _FakePath:
        def __init__(self, exists):
            self.exists = exists

        @property
        def parent(self):
            return self

        def __truediv__(self, value):
            return self

        def is_file(self):
            return self.exists

    for exists, expected in ((True, ("vue", "dist/assets")), (False, ("vuetify", ""))):
        monkeypatch.setattr(
            module, "Path", lambda value, exists=exists: _FakePath(exists)
        )
        assert Dian115Wheel.get_render_mode() == expected


def test_sidebar_and_api_routes_expose_workbench_without_removing_spin(plugin):
    """工作台导航和四个后端路由应同时注册，保留原 POST /spin。"""
    sidebar = plugin.get_sidebar_nav()
    assert sidebar and sidebar[0]["nav_key"] == "main"
    assert sidebar[0]["title"] == "癫影娱乐工作台"

    routes = {
        (route["path"], tuple(route["methods"])): route for route in plugin.get_api()
    }
    assert ("/spin", ("POST",)) in routes
    assert routes[("/spin", ("POST",))]["endpoint"] == plugin._run
    assert ("/stop", ("POST",)) in routes
    assert routes[("/stop", ("POST",))]["endpoint"] == plugin._api_stop
    assert routes[("/workbench", ("GET",))]["endpoint"] == plugin.workbench
    assert routes[("/config", ("GET",))]["endpoint"] == plugin._api_config
    assert routes[("/config", ("PUT",))]["endpoint"] == plugin.save_config
    assert all(route["auth"] == "bear" for route in routes.values())


def test_api_config_is_safe_and_base_get_config_stays_raw(plugin):
    """配置读取只暴露凭据存在标志，基类 get_config 仍可读取原始持久化值。"""
    secret = "portal-secret-value"
    proxy = "http://user:password@example.test:8080"
    raw = {
        "enabled": True,
        "token": secret,
        "proxy": proxy,
        "future_option": {"kept": True},
    }
    plugin.raw_config = dict(raw)
    plugin.init_plugin(raw)

    safe = plugin._api_config()
    assert "token" not in safe
    assert safe["has_token"] is True
    assert safe["proxy"] == ""
    assert safe["has_proxy"] is True
    assert secret not in repr(safe)
    assert proxy not in repr(safe)
    assert plugin.get_config()["token"] == secret
    assert plugin.get_config()["future_option"] == {"kept": True}


def test_save_config_preserves_credentials_and_unknown_fields(monkeypatch, plugin):
    """空凭据字段保留原值，显式 clear 才清除，并保留未知配置字段。"""
    secret = "portal-secret-value"
    proxy = "socks5://user:password@example.test:1080"
    raw = {
        "enabled": True,
        "token": secret,
        "proxy": proxy,
        "game": "monopoly",
        "spin_mode": "maximum",
        "maximum_spins": True,
        "future_option": "keep-me",
        "onlyonce": False,
    }
    plugin.raw_config = dict(raw)
    plugin.init_plugin(raw)
    refreshed = []
    monkeypatch.setattr(plugin, "_refresh_ui_runtime", lambda: refreshed.append(True))

    result = plugin.save_config(
        {"notify": False, "token": "", "proxy": "", "onlyonce": True}
    )
    assert result["code"] == 0
    assert result["config"]["has_token"] is True
    assert result["config"]["has_proxy"] is True
    assert plugin._token == secret
    assert plugin._proxy == proxy
    assert plugin.saved_config["future_option"] == "keep-me"
    assert plugin.saved_config["game"] == "monopoly"
    assert plugin.saved_config["spin_mode"] == "maximum"
    assert plugin.saved_config["onlyonce"] is False
    assert refreshed == [True]

    result = plugin.save_config({"clear_token": True, "clear_proxy": True})
    assert result["code"] == 0
    assert result["config"]["has_token"] is False
    assert result["config"]["has_proxy"] is False
    assert plugin._token == ""
    assert plugin._proxy == ""
    assert refreshed == [True, True]


def test_save_config_is_rejected_while_run_lock_is_held(plugin):
    """配置保存不能在消费任务持锁期间接管运行配置。"""
    assert plugin._lock.acquire(blocking=False)
    try:
        result = plugin.save_config({"notify": False})
    finally:
        plugin._lock.release()
    assert result["code"] != 0
    assert plugin.saved_config is None


def test_workbench_is_read_only_without_token_and_reports_running(plugin):
    """无 Token 打开工作台不得请求站点；持有现有锁时只返回运行状态。"""
    calls = []
    plugin._request = lambda *args, **kwargs: calls.append((args, kwargs))
    snapshot = plugin.workbench()
    assert calls == []
    assert snapshot["running"] is False
    assert snapshot["summary"]["balance"] is None
    assert "Token" in snapshot["summary"]["balance_error"]

    assert plugin._lock.acquire(blocking=False)
    try:
        running = plugin.workbench()
    finally:
        plugin._lock.release()
    assert running["running"] is True
    assert "运行中" in running["summary"]["balance_error"]
    assert calls == []


def test_workbench_aggregates_signed_zero_and_negative_rewards(plugin):
    """明确记录的正、负、零奖励都应参与有符号净积分聚合。"""
    today = datetime.now(tz=timezone.utc).astimezone().date().isoformat()
    plugin.save_data(
        "wheel_records",
        [
            {
                "date": today + "T10:00:00",
                "label": "正奖励",
                "cost": 5,
                "points": 3,
                "vip_days": 1,
            },
            {
                "date": "2026-01-01T10:00:00",
                "label": "负奖励",
                "game": "monopoly",
                "cost": 5,
                "points": -4,
                "vip_days": 0,
            },
            {
                "date": today + "T11:00:00",
                "label": "零奖励",
                "cost": 5,
                "points": 0,
                "vip_days": 2,
            },
        ],
    )

    snapshot = plugin.workbench()
    summary = snapshot["summary"]
    assert summary["total_plays"] == 3
    assert summary["total_cost"] == 15
    assert summary["total_points"] == -1
    assert summary["net_points"] == -16
    assert summary["vip_days"] == 3
    assert summary["today_plays"] == 2
    assert summary["unknown_records"] == 0
    assert summary["pending_count"] == 0
    assert [row["points"] for row in snapshot["records"]] == [0, -4, 3]
    assert snapshot["records"][1]["game"] == "monopoly"


def test_workbench_marks_unknown_records_and_pending_as_nullable(plugin):
    """未知结果与待核对消费不能被当成零收益或自动核对。"""
    today = datetime.now(tz=timezone.utc).astimezone().date().isoformat()
    plugin.save_data(
        "wheel_records",
        [
            {"date": today + "T10:00:00", "label": "未知奖励", "cost": 5},
            {"date": today + "T11:00:00", "label": "已知奖励", "cost": 5, "points": 2},
        ],
    )
    plugin.save_data("wheel_pending", today)
    plugin.save_data("monopoly_pending", {"date": today, "expected_used": 1})
    plugin._request = lambda *args, **kwargs: pytest.fail(
        "workbench must not reconcile pending consumption"
    )

    snapshot = plugin.workbench()
    summary = snapshot["summary"]
    assert summary["total_plays"] == 2
    assert summary["total_cost"] == 10
    assert summary["total_points"] is None
    assert summary["net_points"] is None
    assert summary["unknown_records"] == 1
    assert summary["pending_count"] == 2
    assert snapshot["records"][1]["points"] is None
    assert snapshot["records"][0]["points"] == 2


def test_workbench_reads_realtime_points_only_with_token(plugin):
    """有 Token 时工作台可读取实时积分，但仍不发送任何消费 POST。"""
    plugin._token = "portal-secret-value"
    calls = []

    def request(method, path, **kwargs):
        calls.append((method, path))
        return {"user": {"points": 123}}

    plugin._request = request
    snapshot = plugin.workbench()
    assert snapshot["summary"]["balance"] == 123
    assert snapshot["summary"]["balance_error"] == ""
    assert calls == [("GET", plugin.ME)]


if __name__ == "__main__":
    pytest.main([__file__])
