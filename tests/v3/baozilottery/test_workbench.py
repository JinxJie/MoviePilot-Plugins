"""包子 Vue 工作台的快照与动作回归。"""

from unittest.mock import MagicMock, patch

import pytest

from .test_native import module, plugin


def _seed(obj, *, pending=False, unknown_guard=False):
    history = [
        {
            "time": "2026-12-03T10:00:00+08:00",
            "prizes": [["魔力 5", 1], ["谢谢参与", 9]],
            "count": 10,
            "cost": 1000,
            "magic": 5,
            "balance": 5000,
            "sequence": 1,
        },
        {
            "time": "2026-12-04T10:00:00+08:00",
            "prizes": [["谢谢参与", 1]],
            "count": 1,
            "cost": 100,
            "magic": 0,
            "balance": 4905,
            "sequence": 2,
        },
    ]
    obj.save_data("history", history)
    obj.save_data(
        "statistics",
        {
            "total": {
                "rounds": 2,
                "count": 11,
                "cost": 1100,
                "magic": 5,
                "prizes": {"魔力 5": 1, "谢谢参与": 10},
            },
            "days": {
                "2026-12-03": {
                    "rounds": 1,
                    "count": 10,
                    "cost": 1000,
                    "magic": 5,
                    "prizes": {"魔力 5": 1, "谢谢参与": 9},
                },
                "2026-12-04": {
                    "rounds": 1,
                    "count": 1,
                    "cost": 100,
                    "magic": 0,
                    "prizes": {"谢谢参与": 1},
                },
            },
            "last_sequence": 2,
        },
    )
    if pending:
        obj.save_data(
            "pending",
            {
                "time": "2026-12-04T10:00:00+08:00",
                "count": 10,
                "cost": 100,
                "balance": 4905,
            },
        )
    if unknown_guard:
        obj.save_data("unknown_mail_guard", True)
    return obj



@pytest.mark.parametrize("rounds", [0, 1, 60, 61, 199, 200, 205])
def test_workbench_snapshot_returns_all_retained_records_newest_first(rounds):
    obj, _ = plugin([])
    obj.save_data(
        "history",
        [
            {
                "sequence": number,
                "time": "2026-12-04T10:00:00+08:00",
                "count": 1,
                "cost": 100,
                "magic": 0,
                "prizes": [["谢谢参与", 1]],
            }
            for number in range(1, rounds + 1)
        ],
    )
    obj._session = MagicMock(side_effect=AssertionError("工作台轮询不得访问站点"))

    snapshot = obj._build_workbench_snapshot()

    assert snapshot["scope"]["limit"] == 200
    assert [item["number"] for item in snapshot["records"]] == list(
        range(rounds, max(0, rounds - 200), -1),
    )
    obj._session.assert_not_called()

def test_workbench_snapshot_is_local_only_and_summarizes_history():
    obj, _session = plugin([])
    _seed(obj)
    obj._session = MagicMock(side_effect=AssertionError("工作台轮询不得访问站点"))
    snapshot = obj._build_workbench_snapshot()

    assert snapshot["state"] == "idle"
    assert snapshot["running"] is False and snapshot["pending"] is False
    assert snapshot["balance"] == {"value": 4905, "time": "2026-12-04T10:00:00+08:00"}
    assert snapshot["total"] == {
        "rounds": 2,
        "count": 11,
        "cost": 1100,
        "magic": 5,
        "pnl": -1095,
        "wins": 1,
        "thankyou": 10,
        "draw_magic": 5,
        "reclaim_count": 0,
        "reclaim_magic": 0,
        "invite_conversion_count": 0,
        "invite_conversion_magic": 0,
        "reclaim_unconfirmed": 0,
    }
    assert snapshot["daily"][-1] == {
        "date": "2026-12-04",
        "count": 1,
        "cost": 100,
        "magic": 0,
        "pnl": -100,
        "draw_magic": 0,
        "reclaim_count": 0,
        "reclaim_magic": 0,
        "invite_conversion_count": 0,
        "invite_conversion_magic": 0,
        "reclaim_unconfirmed": 0,
    }
    assert snapshot["prizes"][0] == {
        "name": "谢谢参与",
        "count": 10,
        "type": "thankyou",
    }
    assert (
        snapshot["records"][0]["number"] == 2
        and snapshot["records"][0]["balance"] == 4905
    )
    assert snapshot["scope"]["rounds"] == 2
    assert snapshot["error"] is None
    obj._session.assert_not_called()


def test_workbench_snapshot_exposes_pending_and_unknown_guard():
    obj, _ = plugin([])
    _seed(obj, pending=True, unknown_guard=True)
    snapshot = obj._build_workbench_snapshot()

    assert snapshot["pending"] is True
    assert "10 次" in snapshot["pending_detail"]
    assert snapshot["unknown_guard"] is True


def test_workbench_snapshot_falls_back_to_pending_balance():
    obj, _ = plugin([])
    obj.save_data(
        "pending",
        {"time": "2026-12-04T10:00:00+08:00", "count": 1, "cost": 100, "balance": 3200},
    )
    snapshot = obj._build_workbench_snapshot()

    assert snapshot["balance"] == {"value": 3200, "time": "2026-12-04T10:00:00+08:00"}
    assert snapshot["total"]["count"] == 0
    assert snapshot["records"] == []


def test_workbench_snapshot_tolerates_broken_statistics():
    obj, _ = plugin([])
    obj.save_data("statistics", {"total": "broken", "days": []})
    snapshot = obj._build_workbench_snapshot()

    assert snapshot["total"]["count"] == 0
    assert snapshot["daily"] == []


def test_workbench_keeps_legacy_run_api_first_and_registers_bearer_routes():
    obj, _ = plugin([])
    api = obj.get_api()

    assert api[0]["path"] == "/run" and api[0]["methods"] == ["POST"]
    assert [item["path"] for item in api] == [
        "/run",
        "/stop",
        "/workbench",
        "/workbench/start",
        "/workbench/stop",
    ]
    assert all(item["auth"] == "bear" for item in api)
    assert api[2]["methods"] == ["GET"]
    assert api[3]["methods"] == ["POST"]


def test_render_mode_and_sidebar_nav_declare_vue_workbench():
    assert module.BaoziLottery.get_render_mode() == ("vue", "dist/assets")
    obj, _ = plugin([])
    nav = obj.get_sidebar_nav()
    assert nav[0]["nav_key"] == "main" and nav[0]["permission"] == "manage"
    assert nav[0]["title"] == "包子幸运大转盘·焕新版"


def test_workbench_start_requires_cookie():
    obj, _ = plugin([])
    obj._cookie = ""
    obj._cookie_source = "manual"

    assert obj._api_workbench_start() == {
        "success": False,
        "message": "未配置 Cookie（且未选择站点管理）",
    }


def test_workbench_start_rejects_concurrent_run():
    obj, _ = plugin([])
    assert obj._lock.acquire(blocking=False)
    try:
        assert obj._api_workbench_start()["message"] == "已有任务运行中"
    finally:
        obj._lock.release()


def test_workbench_start_queues_one_background_task():
    obj, _ = plugin([])
    calls = []

    class FakeThread:
        def __init__(self, target=None, args=(), daemon=None, name=None):
            self.target, self.args = target, args

        def start(self):
            self.target(*self.args)

    obj._run = lambda: calls.append("run")
    with patch.object(module.threading, "Thread", FakeThread):
        assert obj._api_workbench_start() == {
            "success": True,
            "message": "已排队执行一次抽奖",
        }
    assert calls == ["run"]
    assert obj._workbench_starting is False


def test_workbench_start_double_click_is_blocked_while_starting():
    obj, _ = plugin([])
    obj._workbench_starting = True

    assert obj._api_workbench_start()["message"] == "已有任务运行中"


def test_workbench_stop_delegates_to_existing_stop():
    obj, _ = plugin([])
    obj._stop_run = MagicMock(
        return_value={"success": True, "message": "已请求停止当前抽奖"}
    )

    assert obj._api_workbench_stop() == {
        "success": True,
        "message": "已请求停止当前抽奖",
    }
    obj._stop_run.assert_called_once_with()


def test_confirmed_draw_records_balance_for_workbench():
    from .test_native import Response

    obj, _ = plugin(
        [Response(payload={"ret": 0, "data": {"prize_text": "谢谢参与"}})],
        count=1,
        mode="single",
    )
    assert obj._run()["success"]
    record = obj.get_data("history")[0]
    assert record["balance"] == 2200.0
    assert obj._build_workbench_snapshot()["balance"]["value"] == 2200.0


def test_workbench_adds_confirmed_reclaim_without_double_counting_conversion():
    obj, _ = plugin([])
    prize = "临时邀请（已达上限，自动兑换 10,000 魔力）"
    obj.save_data(
        "history",
        [
            {
                "time": "2026-12-07T09:00:00+08:00",
                "prizes": [[prize, 1]],
                "count": 1,
                "cost": 100,
                "magic": 10000,
                "balance": 30000,
                "sequence": 1,
                "invite_conversion_count": 1,
                "invite_conversion_magic": 10000,
            }
        ],
    )
    facts = [
        {
            "id": 1,
            "time": "2026-12-07T09:01:00+08:00",
            "draw_sequence": 1,
            "reclaim_count": 1,
            "reclaim_magic": 25000,
            "reclaim_unconfirmed": 0,
        },
        {
            "id": 2,
            "time": "2026-12-07T09:02:00+08:00",
            "draw_sequence": 1,
            "reclaim_count": 1,
            "reclaim_magic": 25000,
            "reclaim_unconfirmed": 0,
        },
    ]
    obj.save_data(
        "reclaim_ledger",
        {
            "sequence": 2,
            "total": {
                "reclaim_count": 2,
                "reclaim_magic": 50000,
                "reclaim_unconfirmed": 0,
            },
            "days": {
                "2026-12-07": {
                    "reclaim_count": 2,
                    "reclaim_magic": 50000,
                    "reclaim_unconfirmed": 0,
                }
            },
            "facts": facts,
        },
    )

    snapshot = obj._build_workbench_snapshot()

    total = snapshot["total"]
    assert total["draw_magic"] == 10000
    assert total["invite_conversion_count"] == 1
    assert total["invite_conversion_magic"] == 10000
    assert total["reclaim_count"] == 2 and total["reclaim_magic"] == 50000
    # 自动兑换是抽奖魔力的子项，回收只加一次；总收益 = 10000 + 50000。
    assert total["magic"] == 60000 and total["pnl"] == 59900
    assert total["count"] == 1 and total["wins"] == 1
    day = next(row for row in snapshot["daily"] if row["date"] == "2026-12-07")
    assert day["magic"] == 60000 and day["reclaim_magic"] == 50000
    assert day["invite_conversion_magic"] == 10000
    record = snapshot["records"][0]
    assert record["count"] == 1 and record["earned"] == 60000
    assert record["draw_magic"] == 10000 and record["reclaim_magic"] == 50000
    assert record["reclaim_count"] == 2 and record["pnl"] == 59900


def test_workbench_shows_standalone_reclaim_as_its_own_record():
    obj, _ = plugin([])
    obj.save_data(
        "history",
        [
            {
                "time": "2026-12-07T09:00:00+08:00",
                "prizes": [["谢谢参与", 1]],
                "count": 1,
                "cost": 100,
                "magic": 0,
                "sequence": 1,
            }
        ],
    )
    obj.save_data(
        "reclaim_ledger",
        {
            "sequence": 1,
            "total": {
                "reclaim_count": 1,
                "reclaim_magic": 25000,
                "reclaim_unconfirmed": 0,
            },
            "days": {
                "2026-12-08": {
                    "reclaim_count": 1,
                    "reclaim_magic": 25000,
                    "reclaim_unconfirmed": 0,
                }
            },
            "facts": [
                {
                    "id": 1,
                    "time": "2026-12-08T00:05:00+08:00",
                    "draw_sequence": None,
                    "reclaim_count": 1,
                    "reclaim_magic": 25000,
                    "reclaim_unconfirmed": 0,
                }
            ],
        },
    )

    snapshot = obj._build_workbench_snapshot()

    reclaim = snapshot["records"][0]
    assert reclaim["id"] == 1 and reclaim["type"] == "reclaim"
    assert reclaim["count"] == 0
    assert reclaim["draw_magic"] == 0 and reclaim["earned"] == 25000
    assert reclaim["reclaim_count"] == 1 and reclaim["reclaim_magic"] == 25000
    assert snapshot["total"]["magic"] == 25000 and snapshot["total"]["count"] == 1
