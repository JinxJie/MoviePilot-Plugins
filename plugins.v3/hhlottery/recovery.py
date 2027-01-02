"""本插件的付费流水边界；展示统计可重试，确认流水不可静默丢失。"""

import time
from copy import deepcopy
from datetime import datetime
from uuid import uuid4

from app.sdk.logging import logger


class _JournalWriteError(RuntimeError):
    """基础流水未可靠持久化，禁止继续付费。"""


class _LotteryRecovery:
    """仅供本插件使用的持久化、补算及辅助异常隔离。"""

    def _auxiliary(self, label, callback, *args):
        try:
            return callback(*args)
        except _JournalWriteError:
            raise
        except Exception:
            # 辅助功能（包括其组装过程）不能成为下一抽的前置条件。
            logger.exception("HHCLUB %s失败，抽奖主流程继续", label)
            return None

    def _notify_safely(self, title, body):
        def send():
            self._send_notification(self._format_notification(title, body), title)

        return self._auxiliary("通知", send)

    def _wait_for_stop(self, seconds, token=None):
        remaining = max(0.0, float(seconds))
        while remaining > 0:
            if self._is_cancelled(token):
                return True
            step = min(0.2, remaining)
            time.sleep(step)
            remaining = max(0.0, remaining - step)
        return self._is_cancelled(token)

    def _stats_pending(self):
        self._journal_stats_pending = True
        self._set_state_error("统计待更新：已确认流水已保留，将自动增量补算")

    def _write_journal(self, journal):
        try:
            self.save_data("hhlottery_journal", deepcopy(journal))
            if self.get_data("hhlottery_journal") != journal:
                raise OSError("流水读回校验失败")
        except Exception as err:
            self._journal_blocked = True
            raise _JournalWriteError("基础流水保存失败，已禁止后续付费") from err
        self._draw_journal = deepcopy(journal)

    def _read_aggregate(self):
        data = self.get_data("hhlottery_data")
        if data is None:
            return {}
        if not isinstance(data, dict):
            raise TypeError("统计数据格式无效")
        return deepcopy(data)

    def _write_aggregate(self, data):
        # 应用序号与聚合在同一次写入中提交；写入后进程退出也不会重复累加。
        self.save_data("hhlottery_data", deepcopy(data))
        if self.get_data("hhlottery_data") != data:
            raise OSError("统计读回校验失败")

    def _begin_journal(self, balance):
        self._journal_blocked = False
        self._journal_stats_pending = False
        self._journal_applied = 0
        journal = self.get_data("hhlottery_journal")
        if journal is None:
            journal = {
                "sequence": 0,
                "confirmed": [],
                "pending": None,
                "unknown_history": [],
            }
        if not isinstance(journal, dict):
            raise _JournalWriteError("基础流水格式无效，已禁止付费")
        journal = deepcopy(journal)
        if not isinstance(journal.get("confirmed"), list):
            raise _JournalWriteError("确认流水格式无效，已禁止付费")
        sequence = int(journal.get("sequence", 0))
        previous = 0
        for event in journal["confirmed"]:
            seq = int(event["sequence"])
            if seq <= previous or seq > sequence or not event.get("id"):
                raise _JournalWriteError("确认流水序号无效，已禁止付费")
            previous = seq
        try:
            applied = int(self._read_aggregate().get("journal_applied_sequence", 0))
            journal["sequence"] = max(sequence, applied)
        except Exception:
            logger.exception("累计统计读取失败，确认流水继续保留")
            # 已存在的流水序号仍是付费顺序的权威；聚合读取失败留待补算。
            self._stats_pending()
        if journal.get("pending"):
            archived = deepcopy(journal["pending"])
            archived["reason"] = "上轮付费结果未知，归档后开启新轮；不重发原批次"
            journal["unknown_history"] = (
                journal.get("unknown_history", []) + [archived]
            )[-200:]
            journal["pending"] = None
        self._write_journal(journal)
        self._sync_journal()
        self._journal_round_id = uuid4().hex
        self._journal_round_time = (
            datetime.now().astimezone().strftime("%Y-%m-%d %H:%M:%S")
        )
        self._journal_start_balance = balance
        self._journal_receipt_id = None

    def _prepare_paid_draw(self, balance, cost):
        if self._journal_blocked:
            raise _JournalWriteError("基础流水未通过校验，禁止付费")
        journal = deepcopy(self._draw_journal)
        if journal.get("pending"):
            raise _JournalWriteError("本轮尚有未知付费，禁止再次提交")
        applied = self._journal_applied
        # 只压缩已经确认聚合落盘的事件，未应用的 backlog 一笔也不能丢。
        done = [e for e in journal["confirmed"] if e["sequence"] <= applied][-20:]
        backlog = [e for e in journal["confirmed"] if e["sequence"] > applied]
        journal["confirmed"] = done + backlog
        journal["sequence"] += 1
        journal["pending"] = {
            "id": uuid4().hex,
            "sequence": journal["sequence"],
            "round_id": self._journal_round_id,
            "round_time": self._journal_round_time,
            "start_balance": self._journal_start_balance,
            "time": datetime.now().astimezone().strftime("%Y-%m-%d %H:%M:%S"),
            "count": 1,
            "cost": cost,
            "balance_before": balance,
        }
        self._write_journal(journal)

    def _reject_paid_draw(self):
        journal = deepcopy(self._draw_journal)
        journal["pending"] = None
        self._write_journal(journal)

    def _confirm_paid_draw(self, result):
        journal = deepcopy(self._draw_journal)
        event = deepcopy(journal["pending"])
        # 仅存站点业务响应，不存本地请求、Cookie 或 headers。
        event["raw_result"] = {
            "ret": result.get("ret"),
            "data": deepcopy(result.get("data")),
        }
        journal["confirmed"].append(event)
        journal["pending"] = None
        self._write_journal(journal)
        self._journal_receipt_id = event["id"]

    def _review_unknown_draw(self):
        # 本站没有已核实的批次明细接口；余额只能作为观察证据，不能单独
        # 证明本笔未执行（也可能有奖励或站外消费），因此绝不据此自动重发。
        observation = self._auxiliary("未知结果只读复核", self._fetch_balance)
        journal = deepcopy(self._draw_journal)
        pending = journal["pending"]
        if isinstance(observation, tuple) and len(observation) == 2:
            pending["balance_after"], pending["observed_cost"] = observation
        pending["reason"] = "付费结果未知，只读余额不足以确认本笔结果，本轮停止且不重发"
        self._write_journal(journal)
        return pending["reason"]

    def _safe_parse_prize(self, text):
        self._journal_prize_parsed = True
        try:
            return self._parse_prize(text)
        except Exception:
            logger.exception("奖品解析失败，保守记成本并标记待核对")
            self._journal_prize_parsed = False
            self._stats_pending()
            return "unknown", "奖品待解析", 0

    def _journal_outcome(
        self, prize_type, name, value, stats, before, balance, history
    ):
        journal = deepcopy(self._draw_journal)
        event = next(
            e for e in journal["confirmed"] if e["id"] == self._journal_receipt_id
        )
        event["effect"] = {
            "type": prize_type,
            "name": name,
            "value": value,
            "balance": balance,
            "history": deepcopy(history),
            "detail_pending": not self._journal_prize_parsed,
            **{key: stats[key] - before[key] for key in before},
        }
        self._write_journal(journal)
        self._sync_journal()

    def _receipt_effect(self, event):
        if isinstance(event.get("effect"), dict):
            return event["effect"]
        data = event["raw_result"].get("data")
        text = data.get("prize_text", "") if isinstance(data, dict) else ""
        detail_pending = False
        try:
            if not isinstance(data, dict):
                raise TypeError("成功响应的奖品结构待解析")
            kind, name, value = self._parse_prize(text)
        except Exception:
            logger.exception("确认流水奖品无法解析，成本先入账")
            # 已知成功的成本和抽数必须推进，单个坏奖品不能卡住后续序号。
            kind, name, value = "unknown", "奖品待解析", 0
            detail_pending = True
        earned = value if kind == "beans" else 0
        return {
            "type": kind,
            "name": name,
            "value": value,
            "earned": earned,
            "detail_pending": detail_pending,
            "vip_hits": int(kind == "vip"),
            "invite_hits": int(kind == "invite"),
            "vip_converted_earned": 0,
            "big_beans_earned": value
            if kind == "beans" and value >= self.BIG_BEANS_THRESHOLD
            else 0,
            "balance": event["balance_before"] - event["cost"] + earned,
            "history": {
                "time": event["time"],
                "prize": text,
                "type": kind,
                "balance": event["balance_before"] - event["cost"] + earned,
            },
        }

    def _apply_receipt(self, data, event, effect):
        stats = data.setdefault("stats", {})
        records = data.setdefault("round_records", [])
        totals = data.get("totals")
        if not isinstance(totals, dict):
            totals = {
                "rounds": int(data.get("round_count", 0)),
                **{
                    key: int(stats.get("total_" + key, 0))
                    for key in ("count", "cost", "wins", "earned")
                },
                "prizes": self._safe_prizes(stats.get("prize_detail", {})),
            }
            data["totals"] = totals
        record = next(
            (r for r in records if r.get("journal_round_id") == event["round_id"]), None
        )
        if record is None:
            data["round_count"] = int(data.get("round_count", 0)) + 1
            totals["rounds"] += 1
            record = {
                "number": data["round_count"],
                "journal_round_id": event["round_id"],
                "time": event["round_time"],
                "count": 0,
                "cost": 0,
                "wins": 0,
                "earned": 0,
                "prizes": {},
                "stop_reason": "运行中或收尾待更新",
                "vip_hits": 0,
                "invite_hits": 0,
                "vip_converted_earned": 0,
                "big_beans_earned": 0,
            }
            records.append(record)
        for key, delta in (
            ("count", 1),
            ("cost", event["cost"]),
            ("wins", 1),
            ("earned", effect["earned"]),
        ):
            record[key] += delta
            totals[key] += delta
        for key in (
            "vip_hits",
            "invite_hits",
            "vip_converted_earned",
            "big_beans_earned",
        ):
            record[key] += effect[key]
        for target in (record["prizes"], totals["prizes"]):
            prize = target.setdefault(
                effect["name"],
                {
                    "type": effect["type"],
                    "count": 0,
                    "total": 0,
                    "value": effect["value"],
                },
            )
            prize["count"] += 1
            prize["total"] += effect["value"]
        record["pnl"] = record["earned"] - record["cost"]
        record["balance"] = effect["balance"]
        for key in ("count", "cost", "wins", "earned"):
            stats["total_" + key] = totals[key]
        stats["total_pnl"] = totals["earned"] - totals["cost"]
        stats["prize_detail"] = deepcopy(totals["prizes"])
        stats["last_balance"] = effect["balance"]
        stats["last_balance_time"] = event["time"]
        stats["round"] = {
            key: record[key]
            for key in ("count", "cost", "earned", "pnl", "wins", "time")
        }
        data["round_records"] = records[-self._log_lines :]
        data["history"] = (data.get("history", []) + [deepcopy(effect["history"])])[
            -self._log_lines :
        ]
        if effect.get("detail_pending"):
            data["journal_unknown_prizes"] = (
                int(data.get("journal_unknown_prizes", 0)) + 1
            )
            data["journal_prize_review"] = (
                data.get("journal_prize_review", [])
                + [
                    {
                        "id": event["id"],
                        "sequence": event["sequence"],
                        "time": event["time"],
                        "cost": event["cost"],
                        "raw_result": deepcopy(event["raw_result"]),
                    }
                ]
            )[-200:]

    def _sync_journal(self):
        try:
            data = self._read_aggregate()
            applied = int(data.get("journal_applied_sequence", 0))
            changed = False
            for event in self._draw_journal["confirmed"]:
                if event["sequence"] <= applied:
                    continue
                self._apply_receipt(data, event, self._receipt_effect(event))
                applied = event["sequence"]
                changed = True
            if changed:
                data["journal_applied_sequence"] = applied
                self._write_aggregate(data)
            self._journal_applied = applied
            was_pending = self._journal_stats_pending
            self._journal_stats_pending = False
            if was_pending and "统计待更新" in str(getattr(self, "_state_error", "")):
                self._set_state_error(None)
            if data.get("journal_unknown_prizes"):
                self._set_state_error(
                    f"奖品待核对 {data['journal_unknown_prizes']} 笔，抽数和成本已入账"
                )
            return True
        except Exception:
            logger.exception("统计增量补算失败，确认流水已保留")
            # 不通过旧的 _load_data 吞错为空，避免以空统计覆盖真实累计。
            self._stats_pending()
            return False

    def _cache_journal_balance(self, balance):
        try:
            data = self._read_aggregate()
            data.setdefault("stats", {})["last_balance"] = balance
            data["stats"]["last_balance_time"] = self._journal_round_time
            self._write_aggregate(data)
        except Exception:
            logger.exception("统计缓存更新失败，等待流水补算")
            self._stats_pending()

    def _finish_journal_round(self, balance, reason):
        if getattr(self, "_journal_blocked", False) or not self._sync_journal():
            return
        try:
            data = self._read_aggregate()
            for record in data.get("round_records", []):
                if record.get("journal_round_id") == self._journal_round_id:
                    record["balance"] = balance
                    record["stop_reason"] = reason
            data.setdefault("stats", {})["last_balance"] = balance
            data["stats"]["last_balance_time"] = (
                datetime.now().astimezone().strftime("%Y-%m-%d %H:%M:%S")
            )
            self._write_aggregate(data)
        except Exception:
            logger.exception("统计缓存更新失败，等待流水补算")
            self._stats_pending()
