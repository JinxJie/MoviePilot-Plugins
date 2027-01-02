from types import SimpleNamespace
from unittest.mock import Mock

import app.plugins.siteinsights as plugin
from app.plugins.siteinsights import SiteInsights
from app.plugins.siteinsights.diagnostics import (
    build_diagnosis_message,
    check_network_connectivity,
    check_system_modules,
)


class FakeResponse:
    def __init__(self, status=200):
        self.status_code = status
        self.closed = False

    def close(self):
        self.closed = True


def test_check_system_modules_uses_lifecycle_issues_and_redacts_errors():
    class Manager:
        def get_unhealthy_module_issues(self):
            return [
                {
                    "id": "downloader",
                    "name": "下载器",
                    "error": "Cookie: sid=secret",
                    "instance_errors": {"qb": "token=secret"},
                }
            ]

    results = check_system_modules(Manager())
    assert len(results) == 1
    assert results[0]["ok"] is False and results[0]["name"] == "下载器"
    assert "secret" not in results[0]["detail"]

    class Healthy:
        def get_unhealthy_module_issues(self):
            return []

    healthy = check_system_modules(Healthy())
    assert healthy == [
        {"id": "host-modules", "name": "宿主模块", "ok": True, "detail": "正常"}
    ]

    class Legacy:
        def get_modules(self):
            return {"a": object(), "b": object()}

    legacy = check_system_modules(Legacy())
    assert legacy[0]["ok"] is True and "2 个模块" in legacy[0]["detail"]


def test_check_network_connectivity_uses_proxy_only_for_proxy_targets():
    calls = []

    class Client:
        def __init__(self, **kwargs):
            calls.append(kwargs)

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def close(self):
            pass

        def get_res(self, url, allow_redirects=True):
            if "telegram" in url:
                return FakeResponse(502)
            if "github" in url:
                raise RuntimeError("Bearer secret")
            return FakeResponse(200)

    results = check_network_connectivity(
        proxies={"https": "http://proxy"}, ua="ua", client_factory=Client
    )
    by_name = {item["name"]: item for item in results}
    assert by_name["api.themoviedb.org"]["ok"] is True
    assert by_name["api.telegram.org"]["ok"] is False
    assert by_name["github.com"]["ok"] is False
    assert "secret" not in by_name["github.com"]["detail"]
    assert calls[0]["proxies"] == {"https": "http://proxy"}
    assert calls[2]["proxies"] is None


def test_build_diagnosis_message_reports_only_failures():
    ok, message = build_diagnosis_message(
        [{"name": "模块A", "ok": True}],
        [{"name": "github.com", "ok": True, "detail": "10ms"}],
    )
    assert ok is False
    assert message == "系统健康检查：正常\n网络连通性测试：正常"

    ok, message = build_diagnosis_message(
        [{"name": "下载器", "ok": False, "detail": "连接失败"}],
        [{"name": "github.com", "ok": False, "detail": "HTTP 502"}],
    )
    assert ok is True
    assert "系统健康检查：异常" in message and "- 下载器：连接失败" in message
    assert "网络连通性测试：异常" in message and "- github.com" in message
    assert "  HTTP 502" in message
    assert all(len(line) <= 14 for line in message.splitlines())


def test_diagnosis_service_registration_and_notification(monkeypatch):
    instance = SiteInsights()
    instance.init_plugin({"diagnose_enabled": True, "diagnose_notify": True})
    assert instance.get_state() is True
    (service,) = [s for s in instance.get_service() if s["id"].endswith(".diagnose")]
    assert service["func"] == instance._run_diagnosis
    assert service["trigger"] == "interval"
    assert service["kwargs"]["minutes"] == 60
    assert instance._cfg.diagnose_interval_minutes == 60

    custom = SiteInsights()
    custom.init_plugin({"diagnose_enabled": True, "diagnose_interval_minutes": 30})
    (custom_service,) = [
        s for s in custom.get_service() if s["id"].endswith(".diagnose")
    ]
    assert custom_service["kwargs"]["minutes"] == 30

    monkeypatch.setattr(plugin, "ModuleManager", lambda: object())
    monkeypatch.setattr(
        plugin,
        "settings",
        SimpleNamespace(PROXY="http://proxy.invalid:8080", USER_AGENT="ua"),
    )
    monkeypatch.setattr(
        plugin,
        "check_system_modules",
        lambda _manager: [{"name": "下载器", "ok": False, "detail": "连接失败"}],
    )
    network_kwargs = {}

    def fake_network(**kwargs):
        network_kwargs.update(kwargs)
        return [{"name": "github.com", "ok": True, "detail": "10ms"}]

    monkeypatch.setattr(plugin, "check_network_connectivity", fake_network)
    assert instance._cfg.use_system_proxy is False
    deliver = Mock()
    monkeypatch.setattr(instance, "_deliver_notice", deliver)
    instance._run_diagnosis(instance._generation)
    assert network_kwargs["proxies"] == "http://proxy.invalid:8080"
    assert deliver.call_count == 1
    args = deliver.call_args.args
    assert args[0] == "🩺 站点数仓·系统诊断"
    assert "系统健康检查：异常" in args[1]
    assert args[3] == "siteinsights_diagnose"

    deliver.reset_mock()
    monkeypatch.setattr(
        plugin,
        "check_system_modules",
        lambda _manager: [{"name": "下载器", "ok": True, "detail": "正常"}],
    )
    instance._run_diagnosis(instance._generation)
    deliver.assert_not_called()


def test_diagnosis_items_gate_checks_and_notification(monkeypatch):
    instance = SiteInsights()
    instance.init_plugin(
        {
            "diagnose_enabled": True,
            "diagnose_notify": True,
            "diagnose_items": ["network"],
        }
    )
    monkeypatch.setattr(plugin, "ModuleManager", lambda: object())
    monkeypatch.setattr(
        plugin, "settings", SimpleNamespace(PROXY=None, USER_AGENT="ua")
    )
    module_check = Mock(
        return_value=[{"name": "下载器", "ok": False, "detail": "连接失败"}]
    )
    network_calls = []

    def fake_network(**kwargs):
        network_calls.append(kwargs)
        return [{"name": "github.com", "ok": True, "detail": "10ms"}]

    monkeypatch.setattr(plugin, "check_system_modules", module_check)
    monkeypatch.setattr(plugin, "check_network_connectivity", fake_network)
    deliver = Mock()
    monkeypatch.setattr(instance, "_deliver_notice", deliver)
    instance._run_diagnosis(instance._generation)
    assert len(network_calls) == 1
    module_check.assert_not_called()
    deliver.assert_not_called()

    instance.init_plugin(
        {
            "diagnose_enabled": True,
            "diagnose_notify": True,
            "diagnose_items": ["modules"],
        }
    )
    network_calls.clear()
    monkeypatch.setattr(instance, "_deliver_notice", deliver)
    instance._run_diagnosis(instance._generation)
    assert network_calls == []
    assert deliver.call_count == 1
    text = deliver.call_args.args[1]
    assert "下载器" in text and "网络连通性" not in text

    instance.init_plugin(
        {
            "diagnose_enabled": True,
            "diagnose_notify": True,
            "diagnose_items": [],
        }
    )
    deliver.reset_mock()
    instance._run_diagnosis(instance._generation)
    assert deliver.call_count == 0
