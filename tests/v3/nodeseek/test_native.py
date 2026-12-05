"""NodeSeek V3 离线回归：只读工作台、渲染回退与发布基线。

不访问 NodeSeek，也不触发签到；历史记录全部来自内存。
"""

import json
from copy import deepcopy
from datetime import datetime
from pathlib import Path
from unittest.mock import Mock

import pytest
from app.plugins.nodeseek import NodeSeek

ROOT = Path(__file__).resolve().parents[3]


@pytest.fixture()
def plugin(monkeypatch):
    obj = NodeSeek()
    data = {}
    obj.get_data = lambda key: deepcopy(data.get(key))
    obj.save_data = Mock(side_effect=lambda key, value: data.update({key: deepcopy(value)}))
    obj.update_config = Mock()
    obj.post_message = Mock()
    obj.init_plugin({"enabled": True, "cookie": "session=secret-cookie", "notify": False})
    monkeypatch.setattr(obj, "_do_sign", Mock(side_effect=AssertionError("不能触发签到")))
    monkeypatch.setattr(
        obj, "_request_attendance", Mock(side_effect=AssertionError("不能访问站点"))
    )
    return obj


def walk(nodes):
    for node in nodes:
        yield node
        yield from walk(node.get("content", []))


def test_workbench_reads_only_local_cache_and_hides_credentials(plugin):
    today = datetime.now().strftime("%Y-%m-%d")
    plugin.save_data(
        "nodeseek_data",
        {
            "records": [
                {
                    "date": today,
                    "time": "00:30:12",
                    "success": True,
                    "already": False,
                    "gain": 5,
                    "current": 120,
                    "message": "签到成功，获得 5 鸡腿",
                    "source": "cron",
                    "cookie": "private-cookie",
                    "client_key": "private-key",
                },
                {
                    "date": today,
                    "time": "00:31:00",
                    "success": False,
                    "already": True,
                    "gain": 0,
                    "current": 120,
                    "message": "今日已签到",
                },
            ]
        },
    )
    plugin.save_data.reset_mock()
    snapshot = plugin._api_workbench()

    assert snapshot["enabled"] is True
    assert snapshot["updated_at"] == f"{today} 00:31:00"
    forum = snapshot["forums"][0]
    assert forum["key"] == "nodeseek"
    assert forum["ready"] is True
    assert forum["today"] == "已签到"
    assert forum["tone"] == "success"
    assert forum["status"] == "已签到"
    assert {"label": "累计签到", "value": "1"} in forum["overview"]
    assert {"label": "累计鸡腿", "value": "5"} in forum["overview"]
    assert {"label": "当前鸡腿", "value": "120"} in forum["overview"]
    assert {"label": "本月签到", "value": "1"} in forum["overview"]
    assert forum["recent"]["rows"][0] == [today, "已签到", "—", "120"]
    assert [record["status"] for record in snapshot["records"]] == ["already", "success"]
    assert snapshot["records"][1]["reward"] == "+5"
    assert snapshot["records"][1]["points"] == "120"
    # 只读快照：不写数据，且白名单字段里不能出现 Cookie / 验证码密钥。
    plugin.save_data.assert_not_called()
    encoded = json.dumps(snapshot, ensure_ascii=False)
    assert "private-cookie" not in encoded
    assert "private-key" not in encoded
    assert "cookie" not in encoded
    assert "client_key" not in encoded


def test_workbench_handles_empty_history_and_running_state(plugin):
    snapshot = plugin._api_workbench()
    forum = snapshot["forums"][0]
    assert snapshot["records"] == []
    assert forum["today"] == "未签到"
    assert forum["status"] == "尚未执行"
    assert forum["tone"] == "grey"
    assert {"label": "累计签到", "value": "0"} in forum["overview"]
    assert {"label": "当前鸡腿", "value": "—"} in forum["overview"]
    assert forum["recent"]["rows"] == []

    plugin._running = True
    running = plugin._api_workbench()
    assert running["forums"][0]["status"] == "执行中…"
    assert running["forums"][0]["tone"] == "warning"


def test_workbench_endpoint_is_read_only_and_requires_login():
    api = {item["path"]: item for item in NodeSeek().get_api()}
    assert api["/workbench"]["methods"] == ["GET"]
    assert api["/workbench"]["auth"] == "bear"
    # 原有手动签到与记录接口保持不变。
    assert api["/sign"]["methods"] == ["POST"]
    assert api["/records"]["methods"] == ["GET"]


def test_workbench_keeps_zero_and_caps_history_at_300(plugin):
    records = [
        {
            "date": "2026-12-01",
            "time": f"{index // 60:02d}:{index % 60:02d}:00",
            "success": True,
            "gain": 0,
            "current": 0,
            "message": "",
        }
        for index in range(320)
    ]
    plugin.save_data("nodeseek_data", {"records": records})
    snapshot = plugin._api_workbench()
    assert len(snapshot["records"]) == 300
    # 0 是数据，不能变成空串或占位符。
    assert snapshot["records"][0]["points"] == "0"
    assert snapshot["records"][0]["reward"] == "+0"
    assert {"label": "累计鸡腿", "value": "0"} in snapshot["forums"][0]["overview"]


def test_workbench_tolerates_malformed_history(plugin):
    plugin.save_data(
        "nodeseek_data",
        {
            "records": [
                "not-a-dict",
                {"date": "2026-12-01", "time": "00:30:00", "success": True, "gain": "oops"},
                {"date": "2026-12-02", "time": "00:30:00", "success": False, "current": None},
            ]
        },
    )
    snapshot = plugin._api_workbench()
    assert len(snapshot["records"]) == 2
    assert {"label": "累计鸡腿", "value": "0"} in snapshot["forums"][0]["overview"]
    assert snapshot["records"][1]["reward"] == "+0"


def test_declarative_form_and_render_mode_are_preserved():
    plugin = NodeSeek()
    form, defaults = plugin.get_form()
    models = {
        item.get("props", {}).get("model")
        for item in walk(form)
        if item.get("props", {}).get("model")
    }
    assert {
        "enabled",
        "onlyonce",
        "cookie",
        "cron",
        "notify",
        "use_proxy",
        "ns_random",
        "cookie_first",
        "accounts",
        "solver_type",
        "client_key",
        "api_base_url",
        "auto_save_cookie",
    } <= models
    assert defaults["cron"] == "30 0 * * *"
    assert defaults["use_proxy"] is True
    assert defaults["solver_type"] == "yescaptcha"
    # 联邦产物存在时走 Vue，产物缺失时仍能回退声明式页面。
    assert NodeSeek.get_render_mode() == ("vue", "dist/assets")

    original = Path.is_file
    Path.is_file = lambda self: False
    try:
        assert NodeSeek.get_render_mode() == ("vuetify", "")
    finally:
        Path.is_file = original


def test_version_index_and_release_mode_stay_unchanged():
    entry = json.loads((ROOT / "package.v3.json").read_text(encoding="utf-8"))["NodeSeek"]
    assert entry["version"] == NodeSeek.plugin_version == "3.1.0"
    assert entry["name"] == NodeSeek.plugin_name == "NodeSeek签到·焕新版"
    assert entry["icon"].startswith(
        "https://raw.githubusercontent.com/JinxJie/MoviePilot-Plugins/main/icons/nodeseekv3.png?h="
    )
    # 换图标但版本不变，靠图标地址的指纹参数让浏览器与市场重新取图。
    assert NodeSeek.plugin_icon == entry["icon"]
    assert entry["system_version"] == ">=3.0.0"
    # 联邦前端要求 release=true（仓库 CSS 门禁）。
    assert entry["release"] is True
    legacy = json.loads((ROOT / "package.v2.json").read_text(encoding="utf-8"))["NodeSeek"]
    assert legacy["release"] is False
    assert legacy["v3"] is False
    assert (ROOT / "plugins.v3/nodeseek/frontend").is_dir()
    remote_entry = (ROOT / "plugins.v3/nodeseek/dist/assets/remoteEntry.js").read_text(
        encoding="utf-8"
    )
    assert "./assets/" not in remote_entry
    assert "mp-bundle:" in remote_entry
    for exposed in ("Page", "Config", "AppPage"):
        assert (
            ROOT / f"plugins.v3/nodeseek/dist/assets/__federation_expose_{exposed}.js"
        ).is_file()
