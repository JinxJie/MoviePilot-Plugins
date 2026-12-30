from datetime import datetime
from types import SimpleNamespace

from app.plugins.siteinsights import dashboard
from app.plugins.siteinsights.statistics import Point, Site, Snapshot

TODAY = "2026-12-30"
GB = 1024**3


class FakePlugin:
    def __init__(self, snapshot=None, record=None, *, running=False, enabled=True):
        self._generation = 1
        self._snapshot_cache = {"generation": 1, "today": TODAY, "snapshot": snapshot} if snapshot is not None else None
        self._cfg = SimpleNamespace(signin_enabled=enabled)
        self._signin_state = SimpleNamespace(
            running=running,
            started=running or bool(record),
            total=len((record or {}).get("do") or []),
            done=len((record or {}).get("do") or []),
            failed=0,
            current="Depth Studio" if running else "",
            message="任务完成：2 站，失败 0 站" if record else "",
            started_at=f"{TODAY}T10:26:00+08:00",
            finished_at="" if running else f"{TODAY}T10:27:40+08:00",
        )
        self.record = record

    def get_data(self, key=None):
        return self.record if key == f"签到-{TODAY}" else None


def point(day, up, down, upload, download, seeding, size, bonus):
    return Point(
        day=day,
        up=up,
        down=down,
        upload=upload,
        download=download,
        seeding=seeding,
        size=size,
        bonus=bonus,
    )


def snapshot():
    sites = [
        Site(
            id="1",
            name="站A",
            history=[
                point(TODAY, 20 * GB, 0, 300 * GB, 40 * GB, 100, 60 * GB, 12_345_678),
            ],
            signed_today=True,
            alerts=["连续 7 天上传无增长", "数据过期"],
            updated=f"{TODAY} 10:26:00",
        ),
        Site(
            id="2",
            name="站B",
            history=[
                point(TODAY, 10 * GB, 2 * GB, 200 * GB, 20 * GB, 50, 15 * GB, 3_000_000),
            ],
            signed_today=False,
            alerts=["连续 7 天上传无增长"],
            updated=f"{TODAY} 09:10:00",
        ),
    ]
    return Snapshot(today=TODAY, sites=sites)


def stat_texts(col):
    texts = []

    def walk(node):
        if not isinstance(node, dict):
            return
        props = node.get("props") or {}
        for key in ("title", "subtitle", "text"):
            value = props.get(key)
            if isinstance(value, str) and value.strip():
                texts.append(value.strip())
        value = node.get("text")
        if isinstance(value, str) and value.strip():
            texts.append(value.strip())
        for child in node.get("content") or []:
            walk(child)

    walk(col)
    return texts


def harmony_blocks(elements):
    """按鸿蒙 pluginDashboardBlocks 的核心分支核对元素块可被识别。"""
    blocks = []
    for node in elements:
        component = node["component"]
        if component == "VCard":
            props = node.get("props") or {}
            body = []
            for child in node.get("content") or []:
                if child.get("component") == "VCardText" and child.get("text"):
                    body.append(child["text"])
            blocks.append(
                {
                    "kind": "card",
                    "title": props.get("title", ""),
                    "subtitle": props.get("subtitle", ""),
                    "body": "\n".join(body),
                }
            )
        elif component == "VRow":
            cols = node.get("content") or []
            stats = [stat_texts(col) for col in cols]
            if all(2 <= len(seg) <= 4 for seg in stats):
                blocks.append(
                    {
                        "kind": "stat_grid",
                        "stats": [(seg[0], seg[1]) for seg in stats],
                    }
                )
        elif component == "VAlert":
            props = node.get("props") or {}
            blocks.append(
                {
                    "kind": "alert",
                    "title": props.get("title", ""),
                    "body": props.get("text", ""),
                    "tone": props.get("type", "info"),
                }
            )
    return blocks


def _freeze_clock(monkeypatch):
    monkeypatch.setattr(
        dashboard, "plugin_now", lambda: datetime.fromisoformat(f"{TODAY}T12:00:00+08:00")
    )


def test_formatters_match_frontend_units():
    assert dashboard.fmt_bytes(None) == "—"
    assert dashboard.fmt_bytes(0) == "0 B"
    assert dashboard.fmt_bytes(28 * GB) == "28 GiB"
    assert dashboard.fmt_bytes(300 * GB) == "300 GiB"
    assert dashboard.fmt_net(28 * GB) == "+28 GiB"
    assert dashboard.fmt_net(0) == "0 B"
    assert dashboard.fmt_ratio(7.5) == "7.50"
    assert dashboard.fmt_count(19_332) == "19,332"
    assert dashboard.fmt_count(19_332.5) == "19,332.5"
    assert dashboard.fmt_bonus(15_345_678) == "1534.6 万"
    assert dashboard.fmt_bonus(181_464_333) == "1.81 亿"


def test_build_elements_for_ios_and_harmony_blocks(monkeypatch):
    _freeze_clock(monkeypatch)
    record = {
        "do": ["1", "2"],
        "retry": [],
        "results": {
            "1": {"success": True, "logged_in": True, "message": "签到成功"},
            "2": {"success": False, "logged_in": True, "message": "仅登录"},
        },
    }
    plugin = FakePlugin(snapshot(), record)
    elements = dashboard.build_elements(plugin)
    blocks = harmony_blocks(elements)
    assert [block["kind"] for block in blocks] == ["card", "stat_grid", "card", "alert"]
    flow, stats, signin, alert = blocks
    assert flow["title"] == "今日流量"
    assert flow["subtitle"] == "今日净上传 +28 GiB"
    assert "上传 ↑ 30 GiB · 下载 ↓ 2 GiB" in flow["body"]
    assert "近 7 天净上传 +28 GiB" in flow["body"]
    assert stats["stats"] == [
        ("累计上传", "500 GiB"),
        ("累计下载", "60 GiB"),
        ("做种数", "150"),
        ("做种体积", "75 GiB"),
        ("魔力值", "1534.6 万"),
        ("综合分享率", "8.33"),
    ]
    assert signin["title"] == "今日签到"
    assert signin["subtitle"] == "1 / 2 站已签到 · 已完成"
    assert "成功 1 · 仅登录 1 · 失败 0" in signin["body"]
    assert "任务完成：2 站，失败 0 站 · 10:27" in signin["body"]
    assert alert["tone"] == "warning"
    assert alert["title"] == "需关注 2 站"
    assert "连续 7 天上传无增长 2 · 数据过期 1" in alert["body"]
    # iOS VCol 只读取节点 text/children，不读取 props.title；每格必须带 cols 才能形成网格。
    for col in elements[1]["content"]:
        assert col["component"] == "VCol"
        assert col["props"]["cols"] == 6 and col["props"]["md"] == 4
        assert col["content"][0]["component"] == "VCard"
        assert len(stat_texts(col)) == 2


def test_build_elements_running_and_snapshot_fallback(monkeypatch):
    _freeze_clock(monkeypatch)
    plugin = FakePlugin(snapshot(), None, running=True)
    elements = dashboard.build_elements(plugin)
    signin = elements[2]
    assert signin["props"]["subtitle"].endswith("运行中")
    assert "正在签到：Depth Studio" in signin["content"][1]["text"]
    fallback = FakePlugin(snapshot(), None, enabled=False)
    elements = dashboard.build_elements(fallback)
    signin = elements[2]
    assert signin["props"]["subtitle"] == "1 / 2 站已签到 · 未启用"
    assert "成功 1 · 仅登录 0 · 失败 1" in signin["content"][0]["text"]
    assert "自动签到未启用，按站点核验" in signin["content"][1]["text"]


def test_build_elements_without_cache_returns_info_alert():
    plugin = FakePlugin(None, None)
    elements = dashboard.build_elements(plugin)
    assert elements == [
        {
            "component": "VAlert",
            "props": {
                "type": "info",
                "title": "站点数仓",
                "text": "暂无站点快照，请打开插件工作台或等待后台刷新后查看。",
            },
        }
    ]
    assert harmony_blocks(elements)[0]["kind"] == "alert"


def test_build_elements_no_alerts_shows_healthy(monkeypatch):
    _freeze_clock(monkeypatch)
    snap = snapshot()
    for site in snap.sites:
        site.alerts = []
    plugin = FakePlugin(snap, None, enabled=True)
    alert = dashboard.build_elements(plugin)[3]
    assert alert["props"] == {"type": "success", "title": "状态良好", "text": "暂无告警"}
