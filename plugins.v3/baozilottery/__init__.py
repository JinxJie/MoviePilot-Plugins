"""Baozi lucky draw for MoviePilot V3. Paid requests are never retried."""
import json
import os
import re
import threading
import time
from collections import Counter
from datetime import datetime
from decimal import Decimal
from html.parser import HTMLParser

from apscheduler.triggers.cron import CronTrigger
from app.plugins import _PluginBase
from app.sdk.config import settings
from app.sdk.logging import logger
from app.schemas.types import NotificationType

try:
    from curl_cffi import requests as curl_requests
except ImportError:
    curl_requests = None


class _PageText(HTMLParser):
    def __init__(self):
        super().__init__()
        self.text = []
        self.balance = []
        self._depth = 0

    def handle_starttag(self, tag, attrs):
        classes = dict(attrs).get("class", "").split()
        if self._depth:
            self._depth += 1
        elif "lucky-hero__balance" in classes:
            self._depth = 1

    def handle_endtag(self, tag):
        if self._depth:
            self._depth -= 1

    def handle_data(self, data):
        self.text.append(data)
        if self._depth:
            self.balance.append(data)


MAIL_SUBJECT = "幸运大转盘 中奖通知"

class _Mailbox(HTMLParser):
    def __init__(self):
        super().__init__()
        self.rows = []
        self.row = None
        self.link = False

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if tag == "tr":
            self.row = {"ids": [], "subjects": []}
        if self.row is None:
            return
        if tag == "input" and attrs.get("name") == "messages[]" and str(attrs.get("value", "")).isdigit():
            self.row["ids"].append(str(attrs["value"]))
        if tag == "a" and "viewmessage" in (attrs.get("href") or ""):
            self.link = True
            self.row["subjects"].append("")

    def handle_data(self, data):
        if self.row is not None and self.link:
            self.row["subjects"][-1] += data

    def handle_endtag(self, tag):
        if tag == "a":
            self.link = False
        if tag == "tr" and self.row is not None:
            self.rows.append(self.row)
            self.row = None

def lottery_mail_ids(html):
    parser = _Mailbox()
    parser.feed(html)
    return [row["ids"][0] for row in parser.rows
            if len(row["ids"]) == 1 and len(row["subjects"]) == 1
            and " ".join(row["subjects"][0].split()) == MAIL_SUBJECT]

def parse_page(html):
    page = _PageText()
    page.feed(html)
    text = " ".join(page.text)
    cost_match = re.search(r"每次抽奖需要魔力[：:]\s*([\d,]+)", text)
    balance_match = re.search(r"([\d,]+(?:\.\d+)?)", " ".join(page.balance))
    if not balance_match:
        balance_match = re.search(r"拥有魔力[：:]\s*([\d,]+(?:\.\d+)?)", text)
    cost = int(cost_match.group(1).replace(",", "")) if cost_match else None
    balance = float(balance_match.group(1).replace(",", "")) if balance_match else None
    return cost if cost and cost > 0 else None, balance


def format_magic(value):
    return format(Decimal(str(value)).normalize(), ",f")

def parse_prizes(text, bulk=False):
    if not isinstance(text, str) or not text.strip():
        raise ValueError("missing prize")
    chunks = re.split(r"<br\s*/?>", text, flags=re.I) if bulk else [text]
    prizes = []
    for chunk in chunks:
        clean = re.sub(r"<[^>]+>", "", chunk).strip()
        if not clean:
            continue
        match = re.fullmatch(r"(\d+)\s*次\s+(.+)", clean) if bulk else None
        count = int(match.group(1)) if match else 1
        name = match.group(2).strip() if match else clean
        if count < 1 or not name:
            raise ValueError("invalid prize")
        prizes.append((name, count))
    if not prizes or sum(count for _, count in prizes) != (10 if bulk else 1):
        raise ValueError("unexpected draw count")
    magic = 0
    for name, count in prizes:
        match = re.search(r"魔力\s*([\d,]+(?:\.\d+)?)", name)
        if match:
            magic += float(match.group(1).replace(",", "")) * count
    return prizes, magic


def draw_duration_ms(value):
    if isinstance(value, bool) or not isinstance(value, (int, float, str)):
        return None
    try:
        duration = Decimal(str(value))
    except (ValueError, ArithmeticError):
        return None
    return float(duration) if duration.is_finite() and 0 < duration <= 300000 else None


def prize_stats(prizes):
    totals = Counter()
    for name, count in prizes:
        if "谢谢参与" in name:
            totals["谢谢参与"] += count
            continue
        totals["中奖次数"] += count
        if "临时邀请" in name:
            totals["临时邀请中奖次数"] += count
        elif "邀请" in name:
            totals["邀请中奖次数"] += count
        elif "彩虹" in name:
            totals["彩虹ID中奖次数"] += count
            days = re.search(r"(\d+(?:\.\d+)?)\s*天", name)
            if days:
                totals["彩虹ID天数"] += float(days.group(1)) * count
        elif "VIP" in name:
            totals["VIP中奖次数"] += count
        elif "勋章" in name:
            totals["勋章中奖次数"] += count
        elif "改名卡" in name:
            totals["改名卡中奖次数"] += count
        elif "补签卡" in name:
            totals["补签卡中奖次数"] += count
        elif "上传量" in name:
            amount = re.search(r"(\d+(?:\.\d+)?)\s*GB", name.replace(",", ""), re.I)
            if amount:
                totals["上传GB"] += float(amount.group(1)) * count
            else:
                totals["上传量中奖次数"] += count
        elif "魔力" not in name:
            totals["其他奖品"] += count
    return totals


class BaoziLottery(_PluginBase):
    plugin_name = "包子 幸运大转盘"
    plugin_desc = "包子 幸运大转盘单抽/十连抽、魔力护栏、统计与结果通知；抽奖消耗魔力"
    plugin_icon = "https://raw.githubusercontent.com/JinxJie/MoviePilot-Plugins/main/icons/baozilottery.png"
    plugin_version = "3.0.2"
    plugin_author = "JinxJie"
    author_url = "https://github.com/JinxJie"
    plugin_config_prefix = "baozilottery_"
    plugin_order = 0
    auth_level = 2
    BASE = "https://p.t-baozi.cc"

    def __init__(self):
        super().__init__()
        self._lock = threading.Lock()
        self._enabled = False
        self._cookie = ""
        self._cookie_source = "manual"
        self._cron = "0 10 * * *"
        self._mode = "auto"
        self._count = 1
        self._maximum = False
        self._continuous = False
        self._stop_requested = threading.Event()
        self._run_generation = 0
        self._notify_interval = 100
        self._big_prize_keywords = "1000000,勋章"
        self._grand_stop = False
        self._reserve = 0
        self._interval = 8
        self._notify = True
        self._clean_mail = False
        self._use_system_proxy = True
        self._proxy = ""

    def init_plugin(self, config=None):
        config = config or {}
        self._run_generation += 1
        if self._lock.locked():
            self._stop_requested.set()
        else:
            self._stop_requested.clear()
        self._enabled = bool(config.get("enabled", False))
        self._cookie = str(config.get("cookie") or "").strip()
        self._cookie_source = config.get("cookie_source") if config.get("cookie_source") in ("manual", "site") else "manual"
        self._cron = str(config.get("cron") or "0 10 * * *")
        self._mode = config.get("mode") if config.get("mode") in ("auto", "single", "bulk") else "auto"
        self._count = max(1, min(5000, int(config.get("count") or 1)))
        self._maximum = bool(config.get("maximum", False))
        self._continuous = bool(config.get("continuous", False))
        self._notify_interval = max(0, int(config.get("notify_interval") or 0))
        self._big_prize_keywords = str(config.get("big_prize_keywords", "1000000,勋章") or "").strip()
        self._grand_stop = bool(config.get("grand_stop", False))
        if config.get("stop_current") and self._lock.locked():
            self._stop_requested.set()
        self._reserve = max(0, int(config.get("reserve") or 0))
        self._interval = max(3, min(300, int(config.get("interval") or 8)))
        self._notify = bool(config.get("notify", True))
        self._clean_mail = bool(config.get("clean_mail", False))
        self._use_system_proxy = bool(config.get("use_system_proxy", True))
        self._proxy = str(config.get("proxy") or "").strip()
        if config.get("onlyonce") or config.get("stop_current"):
            self.update_config({"enabled": self._enabled, "cookie": self._cookie,
                                "cookie_source": self._cookie_source,
                                "cron": self._cron, "mode": self._mode,
                                "count": self._count, "maximum": self._maximum, "continuous": self._continuous,
                                "notify_interval": self._notify_interval,
                                "big_prize_keywords": self._big_prize_keywords, "grand_stop": self._grand_stop,
                                "stop_current": False,
                                "reserve": self._reserve, "interval": self._interval,
                                "notify": self._notify, "clean_mail": self._clean_mail,
                                "use_system_proxy": self._use_system_proxy,
                                "proxy": self._proxy, "onlyonce": False})
            if config.get("onlyonce") and not config.get("stop_current"):
                threading.Thread(target=self._run, daemon=True, name="baozi-lottery-once").start()

    def _proxy_value(self):
        if not self._use_system_proxy:
            return self._proxy
        raw = getattr(settings, "PROXY", None)
        value = (raw.get("https") or raw.get("http")) if isinstance(raw, dict) else getattr(raw, "host", None)
        return str(value or os.environ.get("PROXY_HOST") or os.environ.get("https_proxy") or "").strip()

    def _resolve_cookie(self):
        if self._cookie_source == "manual":
            if not self._cookie:
                raise RuntimeError("未配置包子站 Cookie")
            return self._cookie
        try:
            from app.db.site_oper import SiteOper
            site = SiteOper().get_by_domain("t-baozi.cc")
        except ImportError:
            raise RuntimeError("当前宿主无法读取站点管理 Cookie，请改用手动填写") from None
        except Exception:
            raise RuntimeError("读取站点管理 Cookie 失败，请检查站点配置") from None
        cookie = getattr(site, "cookie", None)
        if not cookie:
            raise RuntimeError("站点管理中没有 t-baozi.cc 的 Cookie")
        return cookie

    def _session(self):
        cookie = self._resolve_cookie()
        if curl_requests is None:
            raise RuntimeError("缺少 curl_cffi 依赖")
        session = curl_requests.Session(impersonate="chrome110")
        proxy = self._proxy_value()
        if proxy:
            session.proxies = {"http": proxy, "https": proxy}
        # The site uses the browser's complete cookie header, not a token-only API.
        session.headers.update({"Cookie": cookie, "User-Agent": "Mozilla/5.0",
                                "Accept": "application/json, text/javascript, */*; q=0.01",
                                "X-Requested-With": "XMLHttpRequest",
                                "Origin": self.BASE, "Referer": self.BASE + "/plugin/lucky-draw"})
        return session

    def _read_page(self, session):
        response = session.get(self.BASE + "/plugin/lucky-draw", timeout=20)
        if response.status_code != 200:
            raise RuntimeError("页面读取失败或登录失效")
        cost, balance = parse_page(response.text)
        if cost is None or balance is None:
            raise RuntimeError("无法确认站点魔力余额与单次消耗")
        return cost, balance

    def _stored(self, key, default):
        value = self.get_data(key)
        return value if isinstance(value, type(default)) else default

    def _write(self, key, value):
        if value is None:
            self.del_data(key)
        else:
            self.save_data(key, value)
        expected = json.loads(json.dumps(value)) if value is not None else None
        if self.get_data(key) != expected:
            raise RuntimeError("抽奖状态保存失败")

    def _paid(self, session, bulk):
        path = "/plugin/lucky-draw-bulk" if bulk else "/plugin/lucky-draw"
        try:
            response = session.post(self.BASE + path, data={"option": "0"} if bulk else {},
                                    headers={"Content-Type": "application/x-www-form-urlencoded; charset=UTF-8"},
                                    timeout=30)
        except Exception as exc:
            logger.warning("包子抽奖 POST 网络失败：%s；结果未知，不重试", type(exc).__name__)
            raise RuntimeError("抽奖响应不明，已暂停后续消费，请在站点核对") from None
        try:
            payload = response.json()
        except Exception as exc:
            logger.warning("包子抽奖 POST 解析失败：HTTP %s，%s；结果未知，不重试",
                           response.status_code, type(exc).__name__)
            raise RuntimeError("抽奖响应不明，已暂停后续消费，请在站点核对") from None
        if not isinstance(payload, dict):
            logger.warning("包子抽奖 POST 返回格式异常：HTTP %s；结果未知，不重试", response.status_code)
            raise RuntimeError("抽奖响应不明，已暂停后续消费，请在站点核对")
        if response.status_code == 200 and payload.get("ret") == 0:
            data = payload.get("data")
            try:
                prizes, magic = parse_prizes(data.get("prize_text") if isinstance(data, dict) else None, bulk)
                return prizes, magic, draw_duration_ms(data.get("duration")) if isinstance(data, dict) else None
            except ValueError:
                logger.warning("包子抽奖 POST 奖品格式异常：HTTP 200，ret=0；结果未知，不重试")
                raise RuntimeError("抽奖响应不明，已暂停后续消费，请在站点核对") from None
        message = str(payload.get("msg") or "")
        if response.status_code in (200, 400, 429) and payload.get("ret") not in (None, 0) and any(x in message for x in
            ("不足", "不够", "上限", "用完", "已达", "请登录", "未登录", "权限", "重复", "请稍后", "频繁", "太快", "冷却")):
            category = next(x for x in
                            ("不足", "不够", "上限", "用完", "已达", "请登录", "未登录", "权限", "重复", "请稍后", "频繁", "太快", "冷却") if x in message)
            logger.warning("包子抽奖 POST 明确拒绝：HTTP %s，类别=%s，未计入消费",
                           response.status_code, category)
            return None, "魔力不足" if category in ("不足", "不够") else f"站点拒绝：{category}"
        logger.warning("包子抽奖 POST 响应未能确认：HTTP %s；结果未知，不重试", response.status_code)
        raise RuntimeError("抽奖响应不明，已暂停后续消费，请在站点核对")

    def _paid_with_duplicate_retry(self, session, bulk, cost, balance, sent_at, generation):
        for attempt in range(4):
            if attempt:
                delay = max(self._interval, 10 * (2 ** (attempt - 1)))
                logger.warning("包子站点拒绝重复请求：等待 %s 秒后重试（%s/3）", delay, attempt)
                self._stop_requested.wait(delay)
                if self._stop_requested.is_set() or generation != self._run_generation:
                    return (None, "配置已变更或收到停止请求"), sent_at
                current_cost, current_balance = self._read_page(session)
                if current_cost != cost or current_balance != balance:
                    raise RuntimeError("拒绝后余额或成本变化，抽奖结果待核对")
                sent_at = time.monotonic()
                logger.info("包子抽奖重复拒绝后补试：%s/3，类型=%s，余额=%s",
                            attempt, "十连" if bulk else "单抽", format_magic(current_balance))
            result = self._paid(session, bulk)
            if result[0] is not None or result[1] != "站点拒绝：重复":
                return result, sent_at
            current_cost, current_balance = self._read_page(session)
            if current_cost != cost or current_balance != balance:
                raise RuntimeError("拒绝后余额或成本变化，抽奖结果待核对")
        return (None, "站点重复拒绝，已重试3次"), sent_at

    def _notify_result(self, title, lines):
        if self._notify:
            try:
                self.post_message(mtype=NotificationType.Plugin, title=title,
                                  text="\n".join([f"🕒 {datetime.now():%Y-%m-%d %H:%M:%S}", *lines]))
            except Exception:
                logger.warning("包子抽奖通知发送失败")

    def _mail_page(self, session):
        url = self.BASE + "/messages.php?action=viewmailbox&box=1&page=0"
        response = session.get(url, timeout=20)
        if (response.status_code != 200 or "login.php" in str(getattr(response, "url", ""))
                or "moveordel" not in response.text):
            raise RuntimeError("无法确认包子站收件箱格式或登录状态，已跳过清理")
        return url, response.text

    def _clean_messages(self, session):
        deleted = 0
        for _ in range(20):
            url, html = self._mail_page(session)
            ids = lottery_mail_ids(html)
            if not ids:
                return deleted
            response = session.post(self.BASE + "/messages.php",
                                    data={"action": "moveordel", "messages[]": ids, "delete": "删除"},
                                    headers={"Referer": url, "Content-Type": "application/x-www-form-urlencoded"},
                                    timeout=20, allow_redirects=False)
            if response.status_code not in (200, 302, 303):
                raise RuntimeError("站内信删除请求未成功，已停止清理")
            _, after = self._mail_page(session)
            remaining = set(lottery_mail_ids(after))
            if remaining.intersection(ids):
                raise RuntimeError("无法确认站内信已删除，已停止清理")
            deleted += len(ids)
        logger.warning("包子站内信清理达到 20 页上限")
        return deleted

    def _run(self):
        if not self._lock.acquire(blocking=False):
            return {"success": False, "message": "已有任务运行中"}
        session = None
        summary = Counter()
        segment = Counter()
        spent = won = completed = 0
        reason = ""
        generation = self._run_generation
        last_sent = None
        try:
            if self._stop_requested.is_set():
                raise RuntimeError("用户手动停止抽奖")
            session = self._session()
            cost, balance = self._read_page(session)
            logger.info("包子抽奖预检：余额=%s 魔力，单抽成本=%s，保留=%s，模式=%s，兜底间隔=%s秒",
                        format_magic(balance), cost, self._reserve, self._mode, self._interval)
            pending = self.get_data("pending")
            if pending:
                if self._stop_requested.is_set() or generation != self._run_generation:
                    raise RuntimeError("配置已变更或收到停止请求")
                unknown = self._stored("unknown_history", [])
                if pending not in unknown:
                    self._write("unknown_history", [*unknown, pending][-200:])
                self._write("pending", None)
                logger.warning("包子上一笔抽奖结果未知，已归档并解除暂停；未补记奖品或重发旧请求")
            target = (5000 if self._continuous else
                      min(5000, int(max(0, balance - self._reserve) // cost)) if self._maximum else self._count)
            if target == 0:
                raise RuntimeError("魔力不足或低于保留值")
            logger.info("包子抽奖开始：%s，单次消耗 %s",
                        "持续抽（本轮安全上限 5000 次）" if self._continuous else f"目标 {target} 次", cost)
            logger.info("包子抽奖首次排队：兜底间隔=%s秒", self._interval)
            self._stop_requested.wait(self._interval)
            while completed < target:
                if self._stop_requested.is_set() or generation != self._run_generation:
                    reason = "用户手动停止抽奖" if self._stop_requested.is_set() else "配置已变更，停止当前抽奖"
                    break
                fresh_cost, fresh_balance = self._read_page(session)
                if fresh_cost != cost:
                    reason = "单次消耗变化，已停止"
                    break
                remaining = target - completed
                bulk = (self._mode != "single" and remaining >= 10 and
                        fresh_balance - self._reserve >= cost * 10)
                if not bulk and self._mode == "bulk" and remaining >= 10:
                    reason = "十连抽魔力不足，已停止"
                    break
                count = 10 if bulk else 1
                if fresh_balance - self._reserve < cost * count:
                    reason = "魔力不足，已停止"
                    break
                if self._stop_requested.is_set() or generation != self._run_generation:
                    reason = "配置已变更或收到停止请求"
                    break
                marker = {"time": datetime.now().isoformat(timespec="seconds"), "count": count,
                          "balance": fresh_balance, "cost": cost}
                self._write("pending", marker)
                sent_at = time.monotonic()
                gap = "首次" if last_sent is None else f"{sent_at - last_sent:.2f}秒"
                last_sent = sent_at
                logger.info("包子抽奖请求：进度=%s/%s，类型=%s，间隔=%s，余额=%s，预计消耗=%s",
                            completed, target, "十连" if bulk else "单抽", gap,
                            format_magic(fresh_balance), count * cost)
                try:
                    result, last_sent = self._paid_with_duplicate_retry(
                        session, bulk, cost, fresh_balance, sent_at, generation)
                except Exception:
                    raise RuntimeError("抽奖结果待核对，已停止；请在站点检查记录") from None
                if result[0] is None:
                    self._write("pending", None)
                    reason = result[1]
                    break
                sent_at = last_sent
                prizes, magic, duration_ms = result
                history = self._stored("history", [])
                history.append({"time": marker["time"], "prizes": prizes, "count": count,
                                "cost": count * cost, "magic": magic})
                self._write("history", history[-200:])
                self._write("pending", None)
                spent += count * cost
                won += magic
                completed += count
                for name, number in prizes:
                    summary[name] += number
                    segment[name] += number
                if self._notify_interval and completed // self._notify_interval > (completed - count) // self._notify_interval:
                    self._notify_result("包子 幸运大转盘 · 运行状态",
                                        [f"📡 已抽：{completed} 次", "🎁 本区间奖品：",
                                         *(f"• {name} ×{n}" for name, n in segment.items())])
                    segment.clear()
                logger.info("包子抽奖确认：%s/%s 次，本笔奖品=%s，本笔消耗=%s，本笔获魔力=%s，累计消耗=%s，累计获魔力=%s",
                            completed, target, "、".join(f"{name}×{n}" for name, n in prizes),
                            count * cost, format_magic(magic), format_magic(spent), format_magic(won))
                hits = [name for name, _ in prizes if any(kw in name for kw in
                        (part.strip() for part in self._big_prize_keywords.split(",")) if kw)]
                if hits:
                    self._notify_result("包子 幸运大转盘 · 命中大奖",
                                        [f"🏆 {name}" for name in hits] + [f"🎲 本轮已抽：{completed} 次"])
                    if self._grand_stop:
                        reason = "命中大奖，已止损"
                        break
                if completed < target:
                    gap_seconds = duration_ms / 1000 if duration_ms is not None else self._interval
                    wait_seconds = max(0.05, sent_at + gap_seconds - time.monotonic())
                    logger.info("包子抽奖排队：%s，目标发送间隔=%.3f秒，剩余等待=%.3f秒",
                                "响应时长" if duration_ms is not None else "配置兜底",
                                gap_seconds, wait_seconds)
                    self._stop_requested.wait(wait_seconds)
            reason = reason or ("用户手动停止抽奖" if self._stop_requested.is_set() else
                                "达到本轮安全上限 5000 次" if self._continuous else "已完成")
        except Exception as exc:
            reason = str(exc) if isinstance(exc, RuntimeError) else "任务异常，请检查插件日志"
            logger.warning("包子抽奖停止：%s", reason)
        finally:
            try:
                if self._clean_mail and completed and session is not None and not self.get_data("pending"):
                    try:
                        deleted = self._clean_messages(session)
                        logger.info("包子中奖站内信确认清理 %s 封", deleted)
                    except Exception as exc:
                        logger.warning("包子站内信清理未完成：%s", exc)
                final_balance = "获取失败"
                if session is not None:
                    try:
                        _, balance = self._read_page(session)
                        final_balance = format_magic(balance)
                    except Exception as exc:
                        logger.warning("包子抽奖结束余额读取失败：%s", type(exc).__name__)
                logger.info("包子抽奖结束：原因=%s，确认次数=%s，确认消耗=%s，确认获魔力=%s，余额=%s，待核对=%s",
                            reason, completed, format_magic(spent), format_magic(won), final_balance,
                            bool(self.get_data("pending")))
                lines = [f"🎲 完成次数：{completed}", f"💸 本轮消耗：{format_magic(spent)} 魔力",
                         f"💰 当前余额：{final_balance} 魔力",
                         f"{'🟢' if won >= spent else '🔴'} 本轮盈亏：{'+' if won >= spent else ''}{format_magic(won-spent)} 魔力",
                         f"⏹️ {reason}", "", "🎁 奖品统计："]
                lines += [f"• {name} ×{n}" for name, n in summary.items()] or ["无已确认奖品"]
                self._notify_result("包子 幸运大转盘 · 抽奖结束", lines)
            finally:
                if session:
                    try:
                        session.close()
                    except Exception:
                        pass
                self._lock.release()
                self._stop_requested.clear()
        return {"success": reason == "已完成", "message": reason, "count": completed}

    def _stop_run(self):
        if not self._lock.locked():
            return {"success": False, "message": "当前没有运行中的抽奖"}
        self._stop_requested.set()
        return {"success": True, "message": "已请求停止当前抽奖"}

    def get_state(self):
        return self._enabled

    def get_service(self):
        if self._enabled and (self._cookie_source == "site" or self._cookie):
            return [{"id": "BaoziLottery", "name": "包子 幸运大转盘",
                     "trigger": CronTrigger.from_crontab(self._cron), "func": self._run, "kwargs": {}}]
        return []

    def get_command(self):
        return []

    def get_api(self):
        return [{"path": "/run", "endpoint": self._run, "methods": ["POST"], "auth": "bear"},
                {"path": "/stop", "endpoint": self._stop_run, "methods": ["POST"], "auth": "bear"}]

    def get_form(self):
        def field(component, model, label, hint=None, **kwargs):
            props = {"model": model, "label": label, **kwargs}
            if hint:
                props.update({"hint": hint, "persistent-hint": True})
            return {"component": component, "props": props}

        def section(title, icon, color, rows):
            return {"component": "VCard", "props": {"class": "mt-3"}, "content": [
                {"component": "VCardTitle", "props": {"class": "d-flex align-center"}, "content": [
                    {"component": "VIcon", "props": {"color": color, "class": "mr-2"}, "text": icon},
                    {"component": "span", "text": title}]},
                {"component": "VDivider"},
                {"component": "VCardText", "content": [
                    {"component": "VRow", "props": {"class": "mb-1"}, "content": [
                        {"component": "VCol", "props": {"cols": 12, "md": width}, "content": [item]}
                        for width, item in row]} for row in rows]}]}

        fields = [
            section("基础设置", "mdi-cog", "primary", [
                [(3, field("VSwitch", "enabled", "启用定时抽奖", "仅控制定时任务，默认关闭")),
                 (3, field("VSwitch", "notify", "开启通知", "控制过程、大奖及结束通知")),
                 (3, field("VSwitch", "onlyonce", "立即运行一次", "保存后执行，会消耗魔力")),
                 (3, field("VSwitch", "stop_current", "停止当前抽奖", "保存后中止进行中的任务"))],
                [(6, field("VCronField", "cron", "定时表达式", "仅在启用定时抽奖后生效"))]]),
            section("站点设置", "mdi-web", "warning", [
                [(6, field("VSelect", "cookie_source", "Cookie 来源", "站点管理模式读取 t-baozi.cc 的 Cookie", items=[
                    {"title": "手动填写", "value": "manual"},
                    {"title": "MoviePilot 站点管理", "value": "site"}])),
                 (6, field("VSwitch", "use_system_proxy", "使用系统代理", "优先使用 MoviePilot 的代理配置"))],
                [(12, field("VTextField", "cookie", "包子站 Cookie", "仅手动来源时需要；站点管理失败不会回退", type="password"))],
                [(6, field("VTextField", "proxy", "自定义代理", "关闭系统代理时生效；留空则直连"))]]),
            section("抽奖参数", "mdi-slot-machine", "success", [
                [(4, field("VSelect", "mode", "抽奖模式", "智能模式优先十连，不足十次则单抽", items=[
                    {"title": "智能十连+单抽", "value": "auto"},
                    {"title": "仅单抽", "value": "single"},
                    {"title": "优先十连", "value": "bulk"}])),
                 (4, field("VTextField", "count", "自定义次数", "关闭最大次数和持续抽时生效", type="number", min="1", max="5000")),
                 (4, field("VTextField", "reserve", "至少保留魔力", "每次消费前核对，余额不足即停", type="number", min="0"))],
                [(6, field("VSwitch", "maximum", "最大次数", "按余额及单抽成本估算，并非站点每日额度")),
                 (6, field("VSwitch", "continuous", "持续抽", "忽略次数，本轮最多 5000 次；仍受余额保护"))],
                [(6, field("VTextField", "interval", "⏱ 自适应模式兜底间隔（秒）", "正常抽奖按上一抽转盘时长自动排队；首次抽奖、未返回有效时长或接口异常时使用此值，默认 8 秒", type="number", min="3", max="300")),
                 (6, field("VTextField", "notify_interval", "状态播报间隔（次）", "跨过每 N 抽发送一次；0 关闭播报", type="number", min="0"))],
                [(6, field("VSwitch", "grand_stop", "命中大奖后停止", "关闭仍可收到大奖通知（须开启通知）")),
                 (6, field("VSwitch", "clean_mail", "自动清理中奖站内信",
                           "默认关闭；仅本轮有已确认抽奖且无待核对结果时，删除标题完全等于「幸运大转盘 中奖通知」的收件箱邮件"))],
                [(6, field("VTextField", "big_prize_keywords", "大奖关键词", "逗号分隔，按奖品名称匹配", placeholder="1000000,勋章"))]]),
            section("说明", "mdi-information", "info", [
                [(12, {"component": "VAlert", "props": {"type": "warning", "variant": "tonal", "text":
                 "单抽、十连、定时与立即运行都会消耗魔力。请求结果不明时停止本轮；下次运行默认归档未知结果并继续新抽奖，不重发旧请求，也不补记未知奖品。"}})],
                [(12, {"component": "VAlert", "props": {"type": "info", "variant": "tonal", "text":
                 "支持手动 Cookie 或站点管理；抽中关键词可即时通知，并可选择止损。站内信清理沿用 NexusPHP 请求格式，须在包子站实际验证。"}})]])]
        return [{"component": "VForm", "content": fields}], {
            "enabled": False, "cookie_source": "manual", "cookie": "", "cron": "0 10 * * *", "mode": "auto",
            "count": 1, "maximum": False, "continuous": False, "stop_current": False,
            "grand_stop": False, "big_prize_keywords": "1000000,勋章", "notify_interval": 100,
            "reserve": 0, "interval": 8,
            "notify": True, "clean_mail": False, "use_system_proxy": True, "proxy": "", "onlyonce": False,
        }

    def get_page(self):
        balance = "获取失败"
        if self._cookie_source == "site" or self._cookie:
            session = None
            try:
                session = self._session()
                _, balance = self._read_page(session)
                balance = format_magic(balance)
            except Exception:
                logger.warning("包子首页读取实时魔力失败")
            finally:
                if session is not None:
                    session.close()
        history = self._stored("history", [])
        total = sum(item.get("count", 0) for item in history)
        spent = sum(item.get("cost", 0) for item in history)
        won = sum(item.get("magic", 0) for item in history)
        details = Counter()
        for item in history:
            details.update(prize_stats(item.get("prizes", [])))
        pending = self.get_data("pending")
        status = "结果待核对" if pending else "就绪"
        pending_detail = (f'{pending.get("time", "时间未知")} · {pending.get("count", "未知")} 次 · '
                          f'单抽 {pending.get("cost", "未知")} 魔力') if isinstance(pending, dict) else ""
        rows = [("当前魔力（实时）", balance), ("状态", status), ("已记录抽奖", total), ("消耗魔力", spent),
                ("获得魔力", format_magic(won)), ("魔力盈亏", format_magic(won-spent)),
                ("中奖次数", details["中奖次数"])]
        rows.extend((key, format_magic(value)) for key, value in details.items() if key != "中奖次数")
        return [*([{"component": "VAlert", "props": {"type": "warning", "variant": "tonal",
                                                 "text": "待核对请求：" + pending_detail + "。下次运行默认归档未知结果并继续新抽奖；旧请求不重发，未知奖品不计入统计。"}}]
                  if pending_detail else []), {"component": "VRow", "content": [
            {"component": "VCol", "props": {"cols": 6, "md": 3}, "content": [
                {"component": "div", "props": {"class": "text-center pa-3"}, "content": [
                    {"component": "div", "props": {"class": "text-h6", "style": "overflow-wrap:anywhere"}, "text": str(value)},
                    {"component": "div", "props": {"class": "text-caption"}, "text": label}]}]}
            for label, value in rows]},
            {"component": "div", "props": {"class": "mt-3"}, "content": [
                {"component": "div", "props": {"class": "text-subtitle-1"}, "text": "最近记录"},
                *[{"component": "div", "props": {"class": "py-1", "style": "overflow-wrap:anywhere"},
                   "text": f'{item.get("time", "")} · {item.get("count", 0)} 次 · ' +
                   "、".join(f"{name} ×{n}" for name, n in item.get("prizes", []))}
                  for item in reversed(history[-20:])]]}]

    def stop_service(self):
        self._stop_requested.set()
        self._run_generation += 1