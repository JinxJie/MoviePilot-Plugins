"""癫影娱乐 — MoviePilot V3 原生插件。仅在用户明确开启后游玩。"""
import base64
import os
import random
import threading
import time
import uuid
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List
from urllib.parse import urlsplit

from apscheduler.triggers.cron import CronTrigger
from app.sdk.plugin import _PluginBase
from app.sdk.config import settings
from app.sdk.logging import logger
from app.schemas.types import MessageType as NotificationType

try:
    from curl_cffi import requests as curl_requests
    from cryptography.hazmat.primitives.asymmetric import ec
    from cryptography.hazmat.primitives import hashes
except ImportError:
    curl_requests = ec = hashes = None


class PaidRateLimited(RuntimeError):
    """Complete business rejection, not a lost or ambiguous response."""


class SharedPaidFailure(RuntimeError):
    """身份、共同预算或基础账本不能确认，两个玩法都不得继续消费。"""


class PaidStopped(SharedPaidFailure):
    """可中断恢复等待或消费冷却收到了停止请求。"""




NOTICE_WIDTH = 14


def _notice_len(text):
    """通知行宽：BMP 字符计 1，补充平面 emoji 计 2（与浏览器字符串长度一致）。"""
    return sum(2 if ord(ch) > 0xFFFF else 1 for ch in str(text))


def _notice_fit(text, limit=NOTICE_WIDTH):
    value = " ".join(str(text or "").split())
    if _notice_len(value) <= limit:
        return value
    out = ""
    for ch in value:
        if _notice_len(out + ch) > max(0, limit - 1):
            break
        out += ch
    return out + "…"


def _notice_field(icon, label, value):
    """单行放得下就一行，否则标签一行、数值一行；保证每行不超过 14 字宽。"""
    value = " ".join(str(value).split())
    for candidate in (f"{icon} {label}：{value}", f"{icon} {label} {value}"):
        if _notice_len(candidate) <= NOTICE_WIDTH:
            return [candidate]
    compact = value.replace(",", "")
    for candidate in (f"{icon} {label}：{compact}", f"{icon} {label} {compact}"):
        if _notice_len(candidate) <= NOTICE_WIDTH:
            return [candidate]
    tail = value if _notice_len(value) <= NOTICE_WIDTH else _notice_fit(value)
    return [f"{icon} {label}", tail]


def _notice_item(name, count):
    """奖品行：长名称先单独一行，数量缩进一行，保留完整名称与数量。"""
    name = " ".join(str(name or "").split())
    suffix = f" ×{count}"
    if _notice_len("• " + name + suffix) <= NOTICE_WIDTH:
        return f"• {name}{suffix}"
    if _notice_len("• " + name) <= NOTICE_WIDTH:
        return f"• {name}\n  ×{count}"
    return f"• {_notice_fit(name, NOTICE_WIDTH - 2)}\n  ×{count}"


class Dian115Wheel(_PluginBase):
    plugin_name = "癫影娱乐"
    plugin_desc = "癫影幸运转盘与幸运大富翁：独立开关，依次运行，支持次数、余额限制、记录及通知；游玩消耗积分。"
    plugin_icon = "https://raw.githubusercontent.com/JinxJie/MoviePilot-Plugins/main/icons/dian115entertainment.png"
    plugin_version = "3.1.4"
    plugin_author = "JinxJie"
    author_url = "https://github.com/JinxJie"
    plugin_config_prefix = "dian115wheel_"
    plugin_order = 0
    auth_level = 2
    BASE = "https://m.dian115.com"
    API = "/api/portal"
    WHEEL = API + "/lottery/wheel"
    MONOPOLY = API + "/games/monopoly/play"
    STATUS = API + "/games/status"
    ME = API + "/me"
    # 只读恢复最多重来几组（每组三次），避免站点全断时无限等待锁住后续任务。
    PAID_READ_MAX_GROUPS = 5
    # 连续明确限流或连续无法确认时，本轮有界结束，避免无限循环重复提交。
    MAX_CONSECUTIVE_THROTTLES = 3
    MAX_UNCONFIRMED_RETRIES = 3

    def __init__(self):
        super().__init__()
        self._enabled = False
        self._token = ""
        self._cron = "0 10 * * *"
        self._spin_mode = "custom"
        self._wheel_enabled = True
        self._monopoly_enabled = False
        self._maximum_spins = False
        self._max_spins = 1
        self._min_balance = 5
        self._monopoly_max_spins = 1
        self._monopoly_min_balance = 5
        self._monopoly_maximum_spins = False
        self._monopoly_spin_mode = "custom"
        self._notify = True
        self._use_system_proxy = True
        self._proxy = ""
        self._session = None
        self._key = None
        self._proof = ""
        self._session_expiry = 0
        self._clock_skew = 0
        self._session_id = ""
        self._signature_version = 1
        self._visitor_id = str(uuid.uuid4())
        self._lock = threading.Lock()
        self._stop_paid = threading.Event()
        self._service_stopping = False
        self._ui_config = {}

    def init_plugin(self, config: dict = None):
        config = config or {}
        # 旧任务的 Event 保持已停止；新配置使用新 Event，不能把旧等待重新唤活。
        self._stop_paid.set()
        self._stop_paid = threading.Event()
        self._service_stopping = False
        self._ui_config = dict(config)
        self._enabled = bool(config.get("enabled", False))
        self._token = self._extract_token(config.get("token") or "")
        self._cron = config.get("cron") or "0 10 * * *"
        # 兼容旧版 spin_mode；新配置以最大次数开关为准。
        self._maximum_spins = bool(config.get("maximum_spins", config.get("spin_mode") == "maximum"))
        self._spin_mode = "maximum" if self._maximum_spins else "custom"
        # 旧 game=monopoly 配置继续仅运行大富翁；缺少新字段的原用户保持转盘开启。
        old_game = config.get("game", "wheel")
        self._wheel_enabled = bool(config.get("wheel_enabled", old_game != "monopoly"))
        self._monopoly_enabled = bool(config.get("monopoly_enabled", old_game == "monopoly"))
        self._max_spins = max(1, min(100, int(config.get("max_spins") if config.get("max_spins") is not None else 1)))
        self._min_balance = max(0, int(config.get("min_balance") if config.get("min_balance") is not None else 5))
        # 旧版共用玩法设置仅在没有大富翁专属字段时沿用，避免改变原有用户行为。
        self._monopoly_maximum_spins = bool(config.get("monopoly_maximum_spins", self._maximum_spins))
        self._monopoly_spin_mode = "maximum" if self._monopoly_maximum_spins else "custom"
        monopoly_spins = config.get("monopoly_max_spins", self._max_spins)
        monopoly_balance = config.get("monopoly_min_balance", self._min_balance)
        self._monopoly_max_spins = max(1, min(100, int(monopoly_spins if monopoly_spins is not None else 1)))
        self._monopoly_min_balance = max(0, int(monopoly_balance if monopoly_balance is not None else 5))
        self._notify = bool(config.get("notify", True))
        self._use_system_proxy = bool(config.get("use_system_proxy", True))
        self._proxy = str(config.get("proxy") or "").strip()
        if config.get("onlyonce"):
            self.update_config({"enabled": self._enabled, "token": self._token, "cron": self._cron,
                                "wheel_enabled": self._wheel_enabled, "monopoly_enabled": self._monopoly_enabled,
                                "spin_mode": self._spin_mode, "maximum_spins": self._maximum_spins,
                                "max_spins": self._max_spins, "min_balance": self._min_balance,
                                "monopoly_maximum_spins": self._monopoly_maximum_spins,
                                "monopoly_max_spins": self._monopoly_max_spins,
                                "monopoly_min_balance": self._monopoly_min_balance,
                                "notify": self._notify, "use_system_proxy": self._use_system_proxy,
                                "proxy": self._proxy, "onlyonce": False})
            # 不阻塞配置保存；手动运行也要遵守积分和次数护栏
            threading.Thread(target=self._run, daemon=True, name="dian115-wheel-once").start()

    @staticmethod
    def _extract_token(raw):
        raw = str(raw).strip()
        for item in raw.split(";"):
            item = item.strip()
            if item.startswith(("__Host-portal_token=", "portal_token=")):
                return item.split("=", 1)[1].strip()
        # 粘贴整段 Cookie 时不得将其他 Cookie 当作 Token 发出。
        return "" if ";" in raw or "=" in raw else raw

    @staticmethod
    def _b64(raw):
        return base64.urlsafe_b64encode(raw).rstrip(b"=").decode("ascii")

    @staticmethod
    def _system_proxy():
        raw = getattr(settings, "PROXY", None)
        if isinstance(raw, dict):
            proxy = raw.get("https") or raw.get("http")
        else:
            proxy = getattr(raw, "host", None)
        return str(proxy or os.environ.get("PROXY_HOST") or os.environ.get("https_proxy") or os.environ.get("HTTPS_PROXY") or "").split(",")[0].strip()

    def _http(self):
        if curl_requests is None or ec is None:
            raise RuntimeError("缺少 curl_cffi 或 cryptography 依赖")
        if self._session is None:
            self._session = curl_requests.Session(impersonate="chrome110")
            proxy = self._system_proxy() if self._use_system_proxy else self._proxy
            if proxy:
                self._session.proxies = {"http": proxy, "https": proxy}
            # 浏览器访问首页获取 WAF 会话；不在日志中输出 Cookie
            self._session.get(self.BASE + "/", timeout=15)
        return self._session

    def _headers(self, referer="/lottery"):
        result = {"Accept": "application/json, text/plain, */*", "Accept-Language": "zh-CN,zh;q=0.9",
                  "Sec-Fetch-Dest": "empty", "Sec-Fetch-Mode": "cors", "Sec-Fetch-Site": "same-origin",
                  "Content-Type": "application/json", "X-Requested-With": "XMLHttpRequest",
                  "Referer": self.BASE + referer, "Origin": self.BASE,
                  "X-Portal-Current-Path": referer, "X-Portal-Visitor-ID": self._visitor_id}
        if self._token:
            result["Cookie"] = "__Host-portal_token=" + self._token
        return result

    @staticmethod
    def _check_bootstrap_response(response, stage):
        # 仅使用响应状态码；异常字符串和响应内容可能包含凭据。
        try:
            response.raise_for_status()
        except Exception:
            status = getattr(response, "status_code", None)
            status = status if isinstance(status, int) and not isinstance(status, bool) and 100 <= status <= 599 else "未知"
            raise RuntimeError(f"{stage} 失败：HTTP {status}") from None

    def _ensure_browser_session(self, force=False):
        now = time.time()
        if not force and now < self._session_expiry:
            return
        http = self._http()
        try:
            proof_response = http.get(self.BASE + self.API + "/auth/browser-challenge",
                                      headers=self._headers(), timeout=15)
        except Exception as exc:
            raise RuntimeError(f"browser-challenge 请求失败：{type(exc).__name__}") from None
        self._check_bootstrap_response(proof_response, "browser-challenge")
        challenge = proof_response.json()
        if challenge.get("enabled") is False:
            self._key = None
            self._proof = ""
            self._session_expiry = now + 300
            return
        self._proof = challenge.get("proof") or ""
        if not self._proof:
            raise RuntimeError("browser-challenge 未返回 proof")
        proof_ttl = max(60, int(challenge.get("ttl") or 600))
        self._key = ec.generate_private_key(ec.SECP256R1())
        numbers = self._key.public_key().public_numbers()
        jwk = {"kty": "EC", "crv": "P-256", "x": self._b64(numbers.x.to_bytes(32, "big")),
               "y": self._b64(numbers.y.to_bytes(32, "big"))}
        headers = self._headers()
        headers["X-Portal-Browser-Proof"] = self._proof
        try:
            response = http.post(self.BASE + self.API + "/auth/browser-session",
                                 json={"public_jwk": jwk, "signature_version": 2}, headers=headers, timeout=15)
        except Exception as exc:
            raise RuntimeError(f"browser-session 请求失败：{type(exc).__name__}") from None
        self._check_bootstrap_response(response, "browser-session")
        data = response.json()
        if data.get("code") not in (None, "ok") or data.get("enabled") is False:
            raise RuntimeError("browser-session 注册失败")
        self._session_id = str(data.get("session_id") or "")
        self._signature_version = 2 if int(data.get("signature_version") or 1) == 2 and self._session_id else 1
        self._clock_skew = int(data.get("server_time_ms") or int(time.time() * 1000)) - int(time.time() * 1000)
        self._session_expiry = time.time() + max(30, min(proof_ttl - 30, int(data.get("ttl") or 1800) - 300))

    def _signed_headers(self, method, path):
        headers = self._headers()
        if self._proof:
            headers["X-Portal-Browser-Proof"] = self._proof
        if not self._key:
            return headers
        ts = str(int(time.time() * 1000) + self._clock_skew)
        nonce = self._b64(os.urandom(24))
        if self._signature_version == 2:
            message = f"portal-browser-request/v2\n{self._session_id}\n{method}\n{path}\n{ts}\n{nonce}"
            headers["X-Portal-Browser-Session"] = self._session_id
            headers["X-Portal-Browser-Version"] = "2"
        else:
            message = f"portal-browser-request/v1\n{method}\n{path.split('?', 1)[0]}\n{ts}\n{nonce}"
        der = self._key.sign(message.encode(), ec.ECDSA(hashes.SHA256()))
        # WebCrypto ECDSA signature is raw r||s, not DER.
        from cryptography.hazmat.primitives.asymmetric.utils import decode_dss_signature
        r, s = decode_dss_signature(der)
        headers.update({"X-Portal-Browser-TS": ts, "X-Portal-Browser-Nonce": nonce,
                        "X-Portal-Browser-Sig": self._b64(r.to_bytes(32, "big") + s.to_bytes(32, "big"))})
        return headers

    def _request(self, method, path, retry=True):
        self._ensure_browser_session()
        response = self._http().request(method, self.BASE + path,
                                        headers=self._signed_headers(method, path),
                                        timeout=60 if method == "POST" else 15)
        try:
            data = response.json()
        except (ValueError, TypeError):
            raise RuntimeError(f"站点返回非 JSON（HTTP {response.status_code}）")
        if not isinstance(data, dict):
            raise RuntimeError("站点响应格式无效")
        if retry and method != "POST" and data.get("code") in ("browser_proof_invalid", "browser_proof_required"):
            self._ensure_browser_session(force=True)
            return self._request(method, path, retry=False)
        if response.status_code >= 400 or data.get("code") not in (None, "ok"):
            code = str(data.get("code") or "")
            # 不把站点返回的任意 msg 写入通知/日志，避免反射敏感信息。
            message = f"站点接口失败：HTTP {response.status_code}" + (f"，代码 {code}" if code and code.isidentifier() else "")
            if method == "POST" and code == "rate_limited":
                raise PaidRateLimited(message)
            raise RuntimeError(message)
        return data

    def _records(self):
        data = self.get_data("wheel_records") or []
        return data if isinstance(data, list) else []

    def _current_points(self):
        """只读站点实时积分；失败时不使用上次抽奖前的余额冒充当前值。"""
        data = self._request("GET", self.ME)
        value = (data.get("user") or {}).get("points")
        if isinstance(value, bool) or value is None:
            raise ValueError("站点未返回有效积分")
        points = int(value)
        if points < 0:
            raise ValueError("站点未返回有效积分")
        return points

    @staticmethod
    def _notification_text(results, balance, error="", *, game="wheel", planned=None,
                           used_today=None, max_plays=None):
        from collections import Counter
        names = Counter(str(row["label"]) for row in results)
        kind = "转盘" if game == "wheel" else "大富翁"
        icon = "🎡" if game == "wheel" else "🎲"
        planned = len(results) if planned is None else planned
        headline = f"{icon} {kind} {len(results)}/{planned} 次"
        if _notice_len(headline) > NOTICE_WIDTH:
            headline = f"{icon} {kind} {len(results)}/{planned}"
        headline = _notice_fit(headline)
        lines = [headline, "🎁 中奖汇总"]
        lines.extend(_notice_item(name, count) for name, count in names.items())
        cost = sum(int(row["cost"]) for row in results)
        earned = sum(int(row["points"]) for row in results)
        quota = (
            f"{used_today}/{max_plays}"
            if used_today is not None and max_plays is not None
            else "获取失败"
        )
        lines += _notice_field("💸", "消耗", f"{cost} 积分")
        lines += _notice_field("🎁", "奖励", f"{earned:+d}")
        lines.append(_notice_fit(f"今日已用：{quota}"))
        lines += _notice_field("💰", "余额", balance if balance is not None else "获取失败")
        if error:
            lines += _notice_field("⚠️", "提前结束", error)
        return "\n".join(lines)

    def _run(self):
        if self._service_stopping:
            return {"code": 1, "msg": "插件服务正在停止"}
        if not self._lock.acquire(blocking=False):
            return {"code": 1, "msg": "抽奖任务正在运行"}
        self._stop_paid.clear()
        self._active_paid_stop = self._stop_paid
        try:
            return self._run_locked()
        finally:
            self._active_paid_stop = None
            self._lock.release()

    def _run_locked(self):
        if not self._token:
            return {"code": 1, "msg": "请先填写登录 Token"}
        if not self._wheel_enabled and not self._monopoly_enabled:
            return {"code": 1, "msg": "请先开启幸运转盘或幸运大富翁"}
        logger.info("癫影娱乐开始执行：" + "、".join(name for enabled, name in
                    ((self._wheel_enabled, "转盘"), (self._monopoly_enabled, "大富翁")) if enabled))
        if self._wheel_enabled:
            wheel = self._run_wheel()
            if not self._monopoly_enabled or wheel.get("unsafe_stop"):
                return wheel
        else:
            wheel = None
        monopoly = self._run_monopoly()
        if wheel is None:
            return monopoly
        return {"code": 0 if wheel["data"] or monopoly["data"] else 1,
                "msg": f"转盘：{wheel['msg']}；大富翁：{monopoly['msg']}",
                "data": wheel["data"] + monopoly["data"]}

    def _wait_paid(self, seconds):
        event = getattr(self, "_active_paid_stop", None) or self._stop_paid
        if event.wait(max(0, seconds)):
            raise PaidStopped("已停止游玩，取消恢复等待")

    def _paid_store(self, key, value):
        try:
            self.save_data(key, value)
            if self.get_data(key) != value:
                raise ValueError("readback")
        except Exception:
            raise SharedPaidFailure(f"基础消费记录 {key} 未能持久保存，停止游玩") from None

    def _paid_data(self, key):
        try:
            return self.get_data(key)
        except Exception:
            raise SharedPaidFailure(f"基础消费记录 {key} 无法读取，停止游玩") from None

    def _paid_read(self, path, fallback=None):
        """每组最多三次只读；组间重建会话，依据不足时仅等待，不发送消费。"""
        attempts = 0
        groups = 0
        while True:
            self._wait_paid(0)
            try:
                return self._request("GET", path)
            except AssertionError:
                raise  # 测试和程序断言不是网络故障。
            except Exception as exc:
                message = str(exc) if isinstance(exc, RuntimeError) else ""
                # 浏览器会话/签名引导失败不是瞬时网络抖动，重试只会拖慢并掩盖真实原因。
                if "browser-challenge" in message or "browser-session" in message:
                    raise
                if any(code in message for code in ("no_token", "invalid_token", "token_revoked", "unauthorized", "HTTP 401", "HTTP 403")):
                    raise SharedPaidFailure("登录身份失效，停止两个玩法") from None
                if isinstance(exc, RuntimeError) and "HTTP 4" in message and "429" not in message:
                    raise
                attempts += 1
                if attempts < 3:
                    self._wait_paid(2)
                    continue
                attempts = 0
                groups += 1
                previous, self._session = self._session, None
                self._session_expiry = 0
                if previous is not None:
                    try:
                        previous.close()
                    except Exception:
                        logger.warning("癫影恢复时关闭旧会话失败")
                if fallback is not None:
                    logger.warning("癫影余额暂不可读，沿用已持久化的共同预算上限")
                    return fallback
                if groups >= self.PAID_READ_MAX_GROUPS:
                    # 持续读不到依据时不能无限等待并锁住后续定时任务。
                    raise SharedPaidFailure("只读请求持续不可用，已停止本次；未发送游玩请求，请稍后重试")
                logger.warning("癫影只读请求暂不可用，冷却后继续恢复；未发送游玩请求")
                self._wait_paid(20)

    def _paid_budget(self):
        state = self._paid_data("paid_budget")
        today = datetime.now().date().isoformat()
        if state is None or isinstance(state, dict) and state.get("date") != today:
            return None
        if not isinstance(state, dict):
            raise SharedPaidFailure("共同积分预算记录异常")
        try:
            return self._nonnegative_int(state.get("points"), "共同预算")
        except RuntimeError:
            raise SharedPaidFailure("共同积分预算记录异常") from None

    def _paid_points(self):
        budget = self._paid_budget()
        fallback = {"user": {"points": budget}} if budget is not None else None
        data = self._paid_read(self.ME, fallback=fallback)
        value = (data.get("user") or {}).get("points")
        try:
            points = self._nonnegative_int(value, "账户积分")
        except (AttributeError, RuntimeError):
            raise SharedPaidFailure("站点未返回有效账户积分，停止两个玩法") from None
        self._paid_account_snapshot = points if data is not fallback else None
        return points if budget is None else min(points, budget)

    def _paid_progress(self, game):
        today = datetime.now().date().isoformat()
        progress = self._paid_data(f"{game}_progress")
        if progress is None or isinstance(progress, dict) and progress.get("date") != today:
            return None
        if not isinstance(progress, dict):
            raise SharedPaidFailure("本地额度记录异常")
        try:
            self._nonnegative_int(progress.get("baseline"), "本地基准次数")
            self._nonnegative_int(progress.get("count"), "本地消费次数")
        except RuntimeError:
            raise SharedPaidFailure("本地额度记录异常") from None
        return progress

    def _prepare_paid(self, game, used, cost, points):
        self._wait_paid(0)
        today = datetime.now().date().isoformat()
        progress = self._paid_progress(game) or {"date": today, "baseline": used, "count": 0}
        # 即使是本轮第一笔也验证进度可写，不能扣费后才发现账本不可用。
        self._paid_store(f"{game}_progress", progress)
        self._paid_store("paid_budget", {"date": today, "points": points})
        self._mark_paid_attempt()
        marker = {"id": uuid.uuid4().hex, "date": today, "expected_used": used,
                  "budget_before": points, "points_before": getattr(self, "_paid_account_snapshot", None), "cost": cost}
        self._paid_store(f"{game}_pending", marker)
        self._wait_paid(0)
        if datetime.now().date().isoformat() != today:
            raise SharedPaidFailure("日期已切换，付费请求未发送")
        return marker

    def _finish_paid(self, game, marker, row=None, live_points=None):
        """单笔确认事实先落盘；幂等推进次数、共同预算，之后才清 pending。"""
        today = datetime.now().date().isoformat()
        if marker.get("date") != today:
            raise SharedPaidFailure("日期已切换，保留消费记录等待核对")
        progress = self._paid_progress(game)
        used = self._nonnegative_int(marker.get("expected_used"), "请求前次数")
        progress = progress or {"date": today, "baseline": used, "count": 0}
        if row is not None:
            rows = self._paid_data("wheel_records")
            if rows is None:
                rows = []
            if not isinstance(rows, list):
                raise SharedPaidFailure("基础游玩流水异常")
            present = any(isinstance(item, dict) and item.get("id") == marker["id"] for item in rows)
            existing_totals = self._paid_data("wheel_totals")
            baseline = None
            if existing_totals is None:
                # 旧数据升级：在截断最近 500 条之前先迁移基线，避免丢掉被挤出的旧记录。
                baseline = self._totals_from_records(rows)
                if present:
                    baseline["last_id"] = marker["id"]
            if not present:
                self._paid_store("wheel_records", (rows + [row])[-500:])
            self._apply_paid_totals(marker["id"], row, baseline=baseline)
        progress = {**progress, "count": max(progress["baseline"] + progress["count"], used + 1) - progress["baseline"]}
        self._paid_store(f"{game}_progress", progress)
        reward = row["points"] if row is not None else 0
        points = max(0, marker["budget_before"] - (row["cost"] if row is not None else marker["cost"]) + reward)
        current = self._paid_budget()
        checkpoint = self._paid_data("paid_budget") or {}
        # 单笔 checkpoint：清标前崩溃也不能再次扣减预算或重复增加奖励。
        if checkpoint.get("last_id") == marker["id"]:
            points = current
        elif current is not None and current != marker["budget_before"]:
            points = min(points, current)
        if live_points is not None:
            points = min(points, live_points)
        self._paid_store("paid_budget", {"date": today, "points": points, "last_id": marker["id"]})
        if row is None:
            history = self._paid_data("paid_unknown_history") or []
            if not isinstance(history, list):
                raise SharedPaidFailure("未知消费归档异常")
            archived = {**marker, "game": game}
            if not any(item.get("id") == marker["id"] for item in history if isinstance(item, dict)):
                self._paid_store("paid_unknown_history", history + [archived])
        self._paid_store(f"{game}_pending", None)

    def _recover_paid(self, game):
        try:
            return self._recover_paid_checked(game)
        except SharedPaidFailure:
            raise
        except Exception as exc:
            raise SharedPaidFailure(f"共同消费核对尚未完成：{type(exc).__name__}") from None

    def _recover_paid_checked(self, game):
        marker = self._paid_data(f"{game}_pending")
        if marker is None:
            return
        today = datetime.now().date().isoformat()
        if isinstance(marker, dict) and marker.get("confirmed_row") is not None:
            self._finish_paid(game, marker, row=marker["confirmed_row"])
            return
        if isinstance(marker, dict) and marker.get("persistence_failed"):
            raise SharedPaidFailure("先前确认流水保存失败，须恢复基础账本后核对")
        old = marker if isinstance(marker, dict) else {"date": marker}
        for check in range(3):
            self._pace_after_paid()
            status = self._paid_read(self.STATUS)
            key = "daily_wheel" if game == "wheel" else "monopoly"
            item = (status.get("items") or {}).get(key)
            if not isinstance(item, dict):
                raise SharedPaidFailure("未知消费对应额度无法核对，停止两个玩法")
            used = self._nonnegative_int(item.get("used_today"), "核对已用次数")
            cost = self._nonnegative_int(old.get("cost", item.get("cost")), "核对消耗")
            account = self._paid_read(self.ME)
            live = self._nonnegative_int((account.get("user") or {}).get("points"), "核对账户积分")
            expected = old.get("expected_used")
            if old.get("rejected") == "rate_limited":
                # 明确业务拒绝才证明未消费；站点次数必须仍等于请求前，否则差异来源不明。
                if isinstance(expected, int) and not isinstance(expected, bool) and used == expected:
                    self._paid_store(f"{game}_pending", None)
                    return "not_executed"
                raise SharedPaidFailure("限流拒绝后站点次数已变化，保留标记待核对")
            if game == "monopoly" and (expected is None or old.get("date") == today and used <= expected):
                # 大富翁可能有负奖励，票价不是最大损失，不能预扣票价后盲玩另一游戏。
                before = old.get("points_before")
                if check == 2:
                    if (old.get("date") == today and isinstance(expected, int) and used == expected and
                            isinstance(before, int) and not isinstance(before, bool) and live >= before):
                        self._paid_store(f"{game}_pending", None)
                        return "not_executed"
                    raise SharedPaidFailure("大富翁三次只读核对仍无法界定扣分，已停止本次；保留标记下次核对")
                logger.warning("大富翁未知扣分尚无已执行证据，继续有界只读核对")
                self._wait_paid(20)
                continue
            progress = self._paid_progress(game)
            local_used = progress["baseline"] + progress["count"] if progress else 0
            reserve_used = max(local_used, expected if isinstance(expected, int) else used)
            budget = self._paid_budget()
            before = old.get("budget_before", live)
            if not isinstance(before, int) or isinstance(before, bool) or before < 0:
                raise SharedPaidFailure("未知消费预算快照无效")
            before = min(before, live, budget if budget is not None else live)
            recovered = {**old, "id": old.get("id") or uuid.uuid4().hex, "date": today,
                         "original_date": old.get("date"), "expected_used": reserve_used,
                         "budget_before": before, "cost": cost}
            # 大富翁以已推进额度和实时余额共同恢复，额外扣票价只收紧预算。
            self._paid_store(f"{game}_pending", recovered)
            self._finish_paid(game, recovered, live_points=live)
            return

    def _recover_all_paid(self):
        # 即使另一玩法关闭，也必须先处理它留下的共同资金风险。
        self._recover_paid("wheel")
        self._recover_paid("monopoly")

    def _pace_after_paid(self):
        """从持久化的最近消费尝试起节流；只保证单实例顺序执行。"""
        self._wait_paid(0)
        stamp = self._paid_data("last_paid_attempt_at")
        if stamp is None:
            return
        if isinstance(stamp, bool) or not isinstance(stamp, (int, float)) or stamp <= 0:
            raise SharedPaidFailure("消费冷却记录无效，已停止以保护积分")
        elapsed = time.time() - stamp
        if elapsed < 0:
            raise SharedPaidFailure("系统时间早于上次消费记录，已停止以保护积分")
        wait = random.uniform(15.0, 25.0) - elapsed
        if wait > 0:
            logger.info("癫影娱乐等待消费冷却后继续预检")
            self._wait_paid(wait)

    def _mark_paid_attempt(self):
        """POST 前保存时间戳；保存失败时绝不发送消费请求。"""
        stamp = time.time()
        self._paid_store("last_paid_attempt_at", stamp)

    def _run_wheel(self):
        results = []
        error = ""
        unsafe_stop = False
        initial_remaining = None
        progress = None
        throttles = 0
        logger.info("癫影转盘开始核对站点额度和积分")
        try:
            self._recover_all_paid()
            today = datetime.now().date().isoformat()
            progress = self._paid_progress("wheel")
            attempted = 0
            # 限流不占目标名额，只有已发送且未明确拒绝的请求才占一次。
            while attempted < (self._max_spins if self._spin_mode == "custom" else 100):
                self._pace_after_paid()
                if datetime.now().date().isoformat() != today:
                    raise SharedPaidFailure("日期已切换，停止本轮游玩")
                status = self._paid_read(self.STATUS)
                wheel = (status.get("items") or {}).get("daily_wheel") or {}
                if not isinstance(wheel, dict) or any(key not in wheel for key in ("used_today", "max_plays")):
                    raise RuntimeError("站点未返回完整转盘额度，已停止以保护积分")
                used = self._nonnegative_int(wheel["used_today"], "转盘已用次数")
                maximum = self._nonnegative_int(wheel["max_plays"], "转盘每日额度")
                if progress is not None:
                    baseline = self._nonnegative_int(progress.get("baseline"), "转盘本地基准次数")
                    count = self._nonnegative_int(progress.get("count"), "转盘本地已抽次数")
                    used = max(used, baseline + count)
                if initial_remaining is None:
                    initial_remaining = max(0, maximum - used)
                if attempted >= initial_remaining:
                    break
                raw_cost = wheel.get("cost")
                if isinstance(raw_cost, bool) or raw_cost is None or int(raw_cost) < 0:
                    raise RuntimeError("站点未提供有效的单次抽奖消耗，已停止以保护积分")
                cost = int(raw_cost)
                if maximum <= used:
                    error = "今日转盘次数已用完或站点未开放"
                    break
                points = self._paid_points()
                if points - cost < self._min_balance:
                    error = f"积分不足：余额 {points}，单次消耗 {cost}，需保留 {self._min_balance}"
                    break
                logger.info(f"癫影转盘第 {len(results) + 1} 次预检通过：今日剩余 {maximum - used} 次，单次消耗 {cost} 积分")
                marker = self._prepare_paid("wheel", used, cost, points)
                attempted += 1
                try:
                    result = self._request("POST", self.WHEEL, retry=False)
                    prize = result.get("prize")
                    if not isinstance(prize, dict) or not any(key in prize for key in ("label", "points", "vip_days")):
                        raise ValueError("unknown prize")
                    row = {"id": marker["id"], "date": datetime.now().isoformat(timespec="seconds"),
                           "cost": self._nonnegative_int(result.get("cost", cost), "转盘消耗"),
                           "label": str(prize.get("label") or "未知"), "points": int(prize.get("points") or 0),
                           "vip_days": int(prize.get("vip_days") or 0)}
                    if row["points"] < 0:
                        raise ValueError("unknown negative wheel award")
                except PaidRateLimited:
                    self._paid_store("wheel_pending", {**marker, "rejected": "rate_limited"})
                    self._recover_paid("wheel")
                    throttles += 1
                    attempted -= 1
                    if throttles >= self.MAX_CONSECUTIVE_THROTTLES:
                        error = "站点连续限流，本轮停止；不会自动补抽"
                        break
                    self._wait_paid(20)
                    continue
                except Exception:
                    self._recover_paid("wheel")
                    progress = self._paid_progress("wheel")
                    continue
                self._paid_store("wheel_pending", {**marker, "confirmed_row": row})
                self._finish_paid("wheel", marker, row=row)
                progress = self._paid_progress("wheel")
                throttles = 0
                results.append(row)
                logger.info(f"癫影转盘第 {len(results)} 次完成：奖励积分 {row['points']}，消耗 {row['cost']}")
        except Exception as exc:
            # 不记录请求头/Token/返回体，避免凭据泄露。
            unsafe_stop = isinstance(exc, SharedPaidFailure)
            error = str(exc)[:200] if isinstance(exc, RuntimeError) else type(exc).__name__
            logger.warning(f"癫影转盘执行中断：{error}")
        if results and self._notify:
            balance = None
            used_today = max_plays = None
            try:
                if "rate_limited" in error:
                    raise RuntimeError("站点限流，本轮不再查询积分或次数")
                self._pace_after_paid()
                balance = self._current_points()
            except Exception:
                logger.warning("癫影转盘通知读取当前积分失败")
            if "rate_limited" not in error:
                try:
                    wheel_final = (self._request("GET", self.STATUS).get("items") or {}).get("daily_wheel") or {}
                    used_today = self._nonnegative_int(wheel_final.get("used_today"), "转盘已用次数")
                    max_plays = self._nonnegative_int(wheel_final.get("max_plays"), "转盘每日额度")
                    if progress is not None:
                        used_today = max(used_today, progress["baseline"] + progress["count"])
                except Exception:
                    logger.warning("癫影转盘通知读取今日次数失败")
                    used_today = max_plays = None
            planned = self._max_spins if self._spin_mode == "custom" else initial_remaining
            try:
                self.post_message(mtype=NotificationType.Plugin, title="癫影娱乐 · 转盘完成",
                                  text=self._notification_text(results, balance, error, game="wheel",
                                                               planned=planned, used_today=used_today, max_plays=max_plays))
            except Exception:
                logger.warning("癫影转盘通知发送失败")
        logger.info(f"癫影转盘本轮结束：完成 {len(results)} 次" + ("，提前结束" if error else ""))
        return {"code": 0 if results else 1, "msg": f"完成 {len(results)} 次" + (f"；{error}" if error else ""), "data": results,
                "unsafe_stop": unsafe_stop}

    @staticmethod
    def _nonnegative_int(value, name):
        if isinstance(value, bool) or not isinstance(value, (int, str)):
            raise RuntimeError(f"大富翁{name}无效，已停止以保护积分")
        try:
            number = int(value)
        except ValueError:
            raise RuntimeError(f"大富翁{name}无效，已停止以保护积分") from None
        if number < 0:
            raise RuntimeError(f"大富翁{name}无效，已停止以保护积分")
        return number

    @staticmethod
    def _award_int(value):
        # 大富翁格子可能是扣分（站点账本用有符号奖励）；仅额度/成本必须非负。
        if isinstance(value, bool) or not isinstance(value, (int, str)):
            raise RuntimeError("大富翁奖励积分无效；请在站点核对，勿重试")
        try:
            return int(value)
        except ValueError:
            raise RuntimeError("大富翁奖励积分无效；请在站点核对，勿重试") from None

    def _monopoly_pending(self):
        pending = self.get_data("monopoly_pending")
        today = datetime.now().date().isoformat()
        return pending == today or (isinstance(pending, dict) and pending.get("date") == today)

    def _auto_reconcile_monopoly_pending(self):
        """仅核对服务端明确限流拒绝的标记；未知消费结果保持拦截。"""
        today = datetime.now().date().isoformat()
        pending = self.get_data("monopoly_pending")
        if pending is None:
            return True
        if pending != today and (not isinstance(pending, dict) or pending.get("date") != today):
            return False
        # 只自动处理服务端已明确拒绝的请求。超时、旧版日期标记或结果不明时，
        # 站点次数与积分可读仍不能证明未扣分，也无法恢复遗失的奖品账目。
        if not isinstance(pending, dict) or pending.get("rejected") != "rate_limited" or pending.get("persistence_failed"):
            return False
        progress = self.get_data("monopoly_progress")
        try:
            expected = None
            if isinstance(pending, dict) and pending.get("expected_used") is not None:
                expected = self._nonnegative_int(pending["expected_used"], "请求前已用次数")
            if progress is not None:
                if not isinstance(progress, dict) or progress.get("date") != today:
                    return False
                baseline = self._nonnegative_int(progress.get("baseline"), "本地基准次数")
                count = self._nonnegative_int(progress.get("count"), "本地已玩次数")
                local_used = baseline + count
                if expected is not None and expected != local_used:
                    return False
                expected = local_used
            self._pace_after_paid()
            status = self._request("GET", self.STATUS)
            items = status.get("items")
            game = items.get("monopoly") if isinstance(items, dict) else None
            if not isinstance(game, dict):
                return False
            used = self._nonnegative_int(game.get("used_today"), "已用次数")
            self._nonnegative_int(game.get("max_plays"), "每日额度")
            self._nonnegative_int(game.get("cost"), "单次消耗")
            # 明确限流拒绝后，站点次数也必须与请求前一致；若有变化，
            # 不猜测它来自哪次消费，更不在缺少结果时改写账目基准。
            if expected is None or used != expected:
                return False
            # 余额只读核对；本轮新的消费仍由下面的逐次预检决定。
            self._current_points()
            # 仅明确拒绝且站点读数未变时清理标记。
            self.save_data("monopoly_pending", None)
            return self.get_data("monopoly_pending") is None
        except Exception:
            return False

    def _run_monopoly(self):
        """独立玩法；只信任站点状态的额度和成本，不重发不确定的消费请求。"""
        if not self._token:
            return {"code": 1, "msg": "请先填写登录 Token"}
        results, error, initial_remaining, progress = [], "", None, None
        throttles = 0
        unconfirmed = 0
        logger.info("癫影大富翁开始核对站点额度和积分")
        try:
            self._recover_all_paid()
            today = datetime.now().date().isoformat()
            progress = self._paid_progress("monopoly")
            attempted = 0
            while attempted < (self._monopoly_max_spins if self._monopoly_spin_mode == "custom" else 100):
                self._pace_after_paid()
                if datetime.now().date().isoformat() != today:
                    raise SharedPaidFailure("日期已切换，停止本轮游玩")
                status = self._paid_read(self.STATUS)
                items = status.get("items")
                game = items.get("monopoly") if isinstance(items, dict) else None
                if not isinstance(game, dict):
                    raise RuntimeError("站点未返回大富翁状态，已停止以保护积分")
                used = self._nonnegative_int(game.get("used_today"), "已用次数")
                maximum = self._nonnegative_int(game.get("max_plays"), "每日额度")
                cost = self._nonnegative_int(game.get("cost"), "单次消耗")
                if progress is not None:
                    baseline = self._nonnegative_int(progress.get("baseline"), "本地基准次数")
                    count = self._nonnegative_int(progress.get("count"), "本地已玩次数")
                    used = max(used, baseline + count)
                if initial_remaining is None:
                    initial_remaining = max(0, maximum - used)
                if attempted >= initial_remaining:
                    break
                if used >= maximum:
                    error = "今日大富翁次数已用完或站点未开放"
                    break
                points = self._paid_points()
                if points - cost < self._monopoly_min_balance:
                    error = f"积分不足：余额 {points}，单次消耗 {cost}，需保留 {self._monopoly_min_balance}"
                    break
                logger.info(f"癫影大富翁第 {len(results) + 1} 次预检通过：今日剩余 {maximum - used} 次，单次消耗 {cost} 积分")
                marker = self._prepare_paid("monopoly", used, cost, points)
                attempted += 1
                try:
                    result = self._request("POST", self.MONOPOLY, retry=False)
                    award = self._award_int(result.get("award_points"))
                    steps = result.get("steps")
                    if not isinstance(steps, list) or not steps:
                        raise ValueError("unknown steps")
                    row = {"id": marker["id"], "date": datetime.now().isoformat(timespec="seconds"), "game": "monopoly",
                           "cost": cost, "label": f"大富翁奖励 {award} 积分", "points": award, "vip_days": 0}
                except PaidRateLimited:
                    self._paid_store("monopoly_pending", {**marker, "rejected": "rate_limited"})
                    self._recover_paid("monopoly")
                    throttles += 1
                    attempted -= 1
                    if throttles >= self.MAX_CONSECUTIVE_THROTTLES:
                        error = "站点连续限流，本轮停止；不会自动补玩"
                        break
                    self._wait_paid(20)
                    continue
                except Exception:
                    recovery = self._recover_paid("monopoly")
                    if recovery == "not_executed":
                        # 有证据证明本次未执行：不占目标次数，但有界重试。
                        unconfirmed += 1
                        attempted -= 1
                        if unconfirmed >= self.MAX_UNCONFIRMED_RETRIES:
                            error = "连续多次提交未获得有效结果，本轮停止；请核对站点"
                            break
                        self._wait_paid(20)
                    progress = self._paid_progress("monopoly")
                    continue
                self._paid_store("monopoly_pending", {**marker, "confirmed_row": row})
                self._finish_paid("monopoly", marker, row=row)
                progress = self._paid_progress("monopoly")
                throttles = unconfirmed = 0
                results.append(row)
                logger.info(f"癫影大富翁第 {len(results)} 次完成：奖励积分 {award}，消耗 {cost}")
        except Exception as exc:
            error = str(exc)[:200] if isinstance(exc, RuntimeError) else type(exc).__name__
            logger.warning(f"癫影大富翁执行中断：{error}")
        if results and self._notify:
            balance = None
            used_today = max_plays = None
            try:
                if "rate_limited" in error:
                    raise RuntimeError("站点限流，本轮不再查询积分或次数")
                self._pace_after_paid()
                balance = self._current_points()
            except Exception:
                logger.warning("癫影大富翁通知读取当前积分失败")
            if "rate_limited" not in error:
                try:
                    game_final = (self._request("GET", self.STATUS).get("items") or {}).get("monopoly") or {}
                    used_today = self._nonnegative_int(game_final.get("used_today"), "已用次数")
                    max_plays = self._nonnegative_int(game_final.get("max_plays"), "每日额度")
                    if progress is not None:
                        used_today = max(used_today, progress["baseline"] + progress["count"])
                except Exception:
                    logger.warning("癫影大富翁通知读取今日次数失败")
                    used_today = max_plays = None
            planned = self._monopoly_max_spins if self._monopoly_spin_mode == "custom" else initial_remaining
            try:
                self.post_message(mtype=NotificationType.Plugin, title="癫影娱乐 · 大富翁完成",
                                  text=self._notification_text(results, balance, error, game="monopoly",
                                                               planned=planned, used_today=used_today, max_plays=max_plays))
            except Exception:
                logger.warning("癫影大富翁通知发送失败")
        logger.info(f"癫影大富翁本轮结束：完成 {len(results)} 次" + ("，提前结束" if error else ""))
        return {"code": 0 if results else 1, "msg": f"完成 {len(results)} 次" + (f"；{error}" if error else ""), "data": results}

    def get_service(self) -> List[Dict[str, Any]]:
        if not self._enabled or not self._token:
            return []
        return [{"id": "Dian115Wheel", "name": "癫影娱乐", "trigger": CronTrigger.from_crontab(self._cron),
                 "func": self._run, "kwargs": {}}]

    def _api_stop(self):
        """手动停止当前游玩：中断等待并保留已确认结果。"""
        active = getattr(self, "_active_paid_stop", None)
        if active is None or not self._lock.locked():
            return {"code": 1, "msg": "当前没有运行中的游玩任务"}
        self._stop_paid.set()
        active.set()
        return {"code": 0, "msg": "已请求停止当前游玩；已确认结果仍会保留"}

    def get_api(self) -> List[Dict[str, Any]]:
        return [{"path": "/spin", "endpoint": self._run, "methods": ["POST"], "auth": "bear"},
                {"path": "/stop", "endpoint": self._api_stop, "methods": ["POST"], "auth": "bear"},
                {"path": "/workbench", "endpoint": self.workbench, "methods": ["GET"], "auth": "bear"},
                {"path": "/config", "endpoint": self._api_config, "methods": ["GET"], "auth": "bear"},
                {"path": "/config", "endpoint": self.save_config, "methods": ["PUT"], "auth": "bear"}]

    @staticmethod
    def get_render_mode() -> tuple[str, str]:
        if (Path(__file__).parent / "dist/assets/remoteEntry.js").is_file():
            return "vue", "dist/assets"
        return "vuetify", ""

    def get_sidebar_nav(self) -> list[dict[str, Any]]:
        return [{"nav_key": "main", "title": "癫影娱乐工作台", "icon": "mdi-dice-multiple",
                 "section": "organize", "permission": "manage", "order": 22}]

    def _raw_ui_config(self):
        reader = getattr(self, "get_config", None)
        stored = reader() if callable(reader) else None
        return dict(stored if isinstance(stored, dict) else self._ui_config)

    def _api_config(self):
        """仅返回界面所需设置，凭据是否存在与凭据本身分开。"""
        return {"enabled": self._enabled, "has_token": bool(self._token), "cron": self._cron,
                "wheel_enabled": self._wheel_enabled, "monopoly_enabled": self._monopoly_enabled,
                "maximum_spins": self._maximum_spins, "spin_mode": self._spin_mode,
                "max_spins": self._max_spins, "min_balance": self._min_balance,
                "monopoly_maximum_spins": self._monopoly_maximum_spins,
                "monopoly_max_spins": self._monopoly_max_spins,
                "monopoly_min_balance": self._monopoly_min_balance,
                "notify": self._notify, "use_system_proxy": self._use_system_proxy,
                "proxy": "", "has_proxy": bool(self._proxy), "onlyonce": False}

    def _refresh_ui_runtime(self):
        from app.sdk.scheduler import update_plugin_job
        update_plugin_job(self.__class__.__name__)

    def save_config(self, config: dict):
        """合并配置补丁；空凭据保留，清除必须显式选择。"""
        if not isinstance(config, dict):
            return {"code": 1, "msg": "配置格式无效"}
        if not self._lock.acquire(blocking=False):
            return {"code": 1, "msg": "任务正在运行，请结束后再保存设置"}
        try:
            stored = self._raw_ui_config()
            safe = self._api_config()
            old = {**stored, **{key: value for key, value in safe.items()
                               if key not in ("has_token", "has_proxy", "proxy")},
                   "token": self._token, "proxy": self._proxy, "onlyonce": False}
            merged = dict(old)
            switches = ("enabled", "wheel_enabled", "monopoly_enabled", "maximum_spins",
                        "monopoly_maximum_spins", "notify", "use_system_proxy")
            for key in switches:
                if key in config:
                    if not isinstance(config[key], bool):
                        return {"code": 1, "msg": "开关设置格式无效"}
                    merged[key] = config[key]
            for key, minimum, maximum in (("max_spins", 1, 100), ("monopoly_max_spins", 1, 100),
                                          ("min_balance", 0, None), ("monopoly_min_balance", 0, None)):
                if key not in config:
                    continue
                value = config[key]
                if isinstance(value, bool) or not isinstance(value, (int, str)):
                    return {"code": 1, "msg": "次数与积分必须为整数"}
                try:
                    value = int(value)
                except (TypeError, ValueError):
                    return {"code": 1, "msg": "次数与积分必须为整数"}
                if value < minimum or (maximum is not None and value > maximum):
                    return {"code": 1, "msg": "次数或积分超出允许范围"}
                merged[key] = value
            if "cron" in config:
                cron = str(config["cron"] or "").strip()
                if len(cron.split()) != 5:
                    return {"code": 1, "msg": "请输入有效的五段 Cron 表达式"}
                try:
                    CronTrigger.from_crontab(cron)
                except (ValueError, TypeError):
                    return {"code": 1, "msg": "Cron 表达式无效"}
                merged["cron"] = cron
            for key in ("token", "proxy"):
                clear = config.get("clear_" + key, False)
                if not isinstance(clear, bool):
                    return {"code": 1, "msg": "凭据清除选项格式无效"}
                raw = config.get(key)
                if raw is not None and not isinstance(raw, str):
                    return {"code": 1, "msg": "凭据格式无效"}
                raw = str(raw or "").strip()
                if clear:
                    merged[key] = ""
                elif raw:
                    value = self._extract_token(raw) if key == "token" else raw
                    if key == "token" and not value:
                        return {"code": 1, "msg": "未找到有效的登录 Token"}
                    if key == "proxy":
                        try:
                            address = urlsplit(value)
                            valid = (address.scheme in ("http", "https", "socks4", "socks5", "socks5h")
                                     and bool(address.hostname) and (address.port is None or address.port > 0))
                        except ValueError:
                            valid = False
                        if not valid:
                            return {"code": 1, "msg": "代理地址格式无效"}
                    merged[key] = value
            merged["spin_mode"] = "maximum" if merged["maximum_spins"] else "custom"
            merged["onlyonce"] = False
            for key in ("has_token", "has_proxy", "clear_token", "clear_proxy"):
                merged.pop(key, None)
            try:
                if self.update_config(merged) is False:
                    return {"code": 1, "msg": "配置保存失败，请重试"}
                self.stop_service()
                self.init_plugin(merged)
                self._refresh_ui_runtime()
            except Exception:
                logger.warning("癫影娱乐设置更新失败，尝试恢复原配置")
                try:
                    self.update_config(old)
                    self.init_plugin(old)
                    self._refresh_ui_runtime()
                except Exception:
                    logger.warning("癫影娱乐设置恢复失败，请在宿主中重新保存设置")
                return {"code": 1, "msg": "设置未完成更新，请刷新确认后重试"}
            return {"code": 0, "msg": "配置已保存", "config": self._api_config()}
        finally:
            self._lock.release()

    @staticmethod
    def _record_integer(value):
        if isinstance(value, bool) or not isinstance(value, (int, str)):
            return None
        try:
            return int(value)
        except (ValueError, TypeError):
            return None

    @classmethod
    def _totals_from_records(cls, records):
        totals = {"plays": 0, "cost": 0, "points": 0, "vip_days": 0, "unknown": 0}
        for row in records if isinstance(records, list) else []:
            if not isinstance(row, dict):
                continue
            cost = cls._record_integer(row.get("cost"))
            points = cls._record_integer(row.get("points"))
            vip = cls._record_integer(row.get("vip_days", 0))
            totals["plays"] += 1
            if cost is not None:
                totals["cost"] += cost
            if points is not None:
                totals["points"] += points
            if vip is not None:
                totals["vip_days"] += vip
            if cost is None or points is None:
                totals["unknown"] += 1
        return totals

    def _apply_paid_totals(self, marker_id, row, baseline=None):
        """独立累计统计按确认流水幂等累加；旧数据首次升级时使用迁移基线。"""
        totals = baseline if baseline is not None else self._paid_data("wheel_totals")
        if not isinstance(totals, dict):
            raise SharedPaidFailure("累计统计记录异常")
        if totals.get("last_id") == marker_id:
            return
        values = {}
        for key in ("plays", "cost", "points", "vip_days", "unknown"):
            value = self._record_integer(totals.get(key, 0))
            if value is None or value < 0:
                raise SharedPaidFailure("累计统计记录异常")
            values[key] = value
        cost = self._record_integer(row.get("cost"))
        points = self._record_integer(row.get("points"))
        vip = self._record_integer(row.get("vip_days", 0))
        values["plays"] += 1
        if cost is not None:
            values["cost"] += cost
        if points is not None:
            values["points"] += points
        if vip is not None:
            values["vip_days"] += vip
        if cost is None or points is None:
            values["unknown"] += 1
        values["last_id"] = marker_id
        self._paid_store("wheel_totals", values)

    def _cumulative_totals(self, records=None):
        raw = None
        try:
            raw = self.get_data("wheel_totals")
        except Exception:
            raw = None
        if isinstance(raw, dict):
            values = {}
            valid = True
            for key in ("plays", "cost", "points", "vip_days", "unknown"):
                value = self._record_integer(raw.get(key, 0))
                if value is None or value < 0:
                    valid = False
                    break
                values[key] = value
            if valid:
                return values
        return self._totals_from_records(self._records() if records is None else records)

    def workbench(self):
        """只读快照，不执行游玩，也不尝试自动核对未知消费。"""
        today = datetime.now().date().isoformat()
        records = []
        for row in self._records():
            if not isinstance(row, dict):
                continue
            record = {"date": str(row.get("date") or ""), "label": str(row.get("label") or "未知奖励"),
                      "game": str(row.get("game") or "wheel")}
            for key in ("cost", "points", "vip_days"):
                record[key] = self._record_integer(row.get(key, 0 if key == "vip_days" else None))
            records.append(record)
        totals = self._cumulative_totals(records)
        unknown = totals["unknown"]
        pending = 0
        for key in ("wheel_pending", "monopoly_pending"):
            value = self.get_data(key)
            if value == today or (isinstance(value, dict) and value.get("date") == today):
                pending += 1
        cost = totals["cost"]
        points = totals["points"]
        balance = None
        running = self._lock.locked()
        balance_error = "任务运行中，结束后刷新积分" if running else "尚未配置登录 Token"
        if self._token and not running:
            if self._lock.acquire(blocking=False):
                try:
                    balance = self._current_points()
                    balance_error = ""
                except Exception:
                    balance_error = "积分获取失败，请稍后刷新"
                    logger.warning("癫影娱乐工作台读取当前积分失败")
                finally:
                    self._lock.release()
            else:
                running = True
                balance_error = "任务运行中，结束后刷新积分"
        summary = {"balance": balance, "balance_error": balance_error, "total_plays": totals["plays"],
                   "total_cost": cost, "total_points": None if unknown or pending else points,
                   "net_points": None if unknown or pending else points - cost,
                   "vip_days": totals["vip_days"],
                   "today_plays": sum(row["date"][:10] == today for row in records),
                   "unknown_records": unknown, "pending_count": pending}
        return {"plugin": {"id": "Dian115Wheel", "name": self.plugin_name, "version": self.plugin_version},
                "config": self._api_config(), "summary": summary, "records": list(reversed(records)),
                "running": running, "updated_at": datetime.now().astimezone().isoformat(timespec="seconds")}

    def get_state(self):
        return self._enabled and bool(self._token)

    def stop_service(self):
        self._service_stopping = True
        self._stop_paid.set()
        active = getattr(self, "_active_paid_stop", None)
        if active is not None:
            active.set()
        if self._session is not None:
            try:
                self._session.close()
            except Exception:
                logger.warning("癫影停止时关闭会话失败")
            self._session = None

    def get_form(self):
        def field(component, model, label, **props):
            return {"component": component, "props": {"model": model, "label": label,
                                                    "class": "mb-5" if props.get("persistent_hint") else "mb-3",
                                                    **{k.replace("_", "-"): v for k, v in props.items()}}}
        form = [{"component": "VForm", "content": [
            field("VSwitch", "enabled", "启用定时抽奖"),
            field("VTextField", "token", "癫影 __Host-portal_token", type="password", hint="登录 m.dian115.com 后从浏览器 Cookie 复制；不与签到插件共享登录状态", persistent_hint=True),
            field("VTextField", "cron", "Cron（默认每天 10:00）"),
            field("VSwitch", "wheel_enabled", "运行幸运大转盘", hint="默认开启；与大富翁同时开启时先执行转盘", persistent_hint=True),
            field("VTextField", "max_spins", "转盘 · 自定义次数", type="number", min="1", max="100", hint="转盘最大次数关闭时，每轮按此次数抽奖（默认 1 次）", persistent_hint=True),
            field("VSwitch", "maximum_spins", "转盘 · 最大次数", hint="按转盘今日剩余额度抽奖，忽略转盘自定义次数；仍受转盘积分保留限制", persistent_hint=True),
            field("VTextField", "min_balance", "转盘 · 至少保留积分", type="number", min="0"),
            field("VSwitch", "monopoly_enabled", "运行幸运大富翁", hint="默认关闭；与转盘同时开启时排在转盘之后", persistent_hint=True),
            field("VTextField", "monopoly_max_spins", "大富翁 · 自定义次数", type="number", min="1", max="100", hint="大富翁最大次数关闭时，每轮按此次数游玩（默认 1 次）", persistent_hint=True),
            field("VSwitch", "monopoly_maximum_spins", "大富翁 · 最大次数", hint="按大富翁今日剩余额度游玩，忽略大富翁自定义次数；仍受大富翁积分保留限制", persistent_hint=True),
            field("VTextField", "monopoly_min_balance", "大富翁 · 至少保留积分", type="number", min="0"),
            field("VSwitch", "notify", "中奖结果通知"),
            field("VSwitch", "use_system_proxy", "使用系统代理（默认开启）"),
            field("VTextField", "proxy", "自定义代理（关闭系统代理时生效）"),
            field("VSwitch", "onlyonce", "保存后立即运行一次（消耗积分）"),
            {"component": "VAlert", "props": {"type": "warning", "variant": "tonal", "text": "两种玩法均会消耗积分；分别开启时按转盘→大富翁执行，转盘结果不明则停止，避免继续扣分；最大次数按各玩法当日剩余额度执行，逐次检查积分与限额。"}},
        ]}]
        return form, {"enabled": False, "token": "", "cron": "0 10 * * *", "wheel_enabled": True, "monopoly_enabled": False, "maximum_spins": False, "max_spins": 1,
                      "min_balance": 5, "monopoly_maximum_spins": False, "monopoly_max_spins": 1, "monopoly_min_balance": 5,
                      "notify": True, "use_system_proxy": True, "proxy": "", "onlyonce": False}

    def get_page(self):
        all_records = self._records()
        records = list(reversed(all_records[-20:]))
        try:
            current_points = self._current_points() if self._token else None
        except Exception:
            current_points = None
            logger.warning("癫影转盘首页读取当前积分失败")
        def item(label, value, balance=False):
            return {"component": "VCol", "props": {"cols": 12 if balance else 6, "md": 12 if balance else 3}, "content": [
                {"component": "VCard", "props": {"variant": "tonal", **({"color": "info"} if balance else {})}, "content": [
                    {"component": "VCardText", "props": {"class": "text-center"}, "content": [
                        {"component": "div", "props": {"style": "font-size:clamp(1rem,4vw,1.5rem);overflow-wrap:anywhere;"}, "text": str(value)},
                        {"component": "div", "props": {"class": "text-caption"}, "text": label}]}]}]}
        totals = self._cumulative_totals(all_records)
        total_cost = totals["cost"]
        total_points = totals["points"]
        cards = [item("已记录抽奖", totals["plays"]), item("消耗积分", total_cost),
                 item("奖励积分", total_points), item("净积分", total_points - total_cost)]
        balance_card = item("当前积分（实时）", current_points if current_points is not None else "获取失败", balance=True)
        def record_cell(row, key):
            value = row.get(key)
            props = {}
            if key == "points" and value is not None:
                try:
                    points = int(value)
                except (ValueError, TypeError):
                    pass
                else:
                    if points:
                        props["class"] = "text-success" if points > 0 else "text-error"
                        value = f"{points:+d}"
            return {"component": "td", "props": props, "text": str(value if value is not None else "—")}
        rows = [{"component": "tr", "content": [record_cell(r, k) for k in
                ("date", "label", "cost", "points", "vip_days")]} for r in records]
        return [{"component": "VRow", "content": [balance_card]},
                {"component": "VRow", "content": cards}, {"component": "VCard", "props": {"class": "mt-3"}, "content": [
            {"component": "VCardTitle", "text": "最近游玩记录（以本地记录为准）"},
            {"component": "VCardText", "props": {"style": "overflow-x:auto"}, "content": [
                {"component": "VTable", "props": {"style": "min-width:540px"}, "content": [
                    {"component": "thead", "content": [{"component": "tr", "content":
                        [{"component": "th", "text": t} for t in ("时间", "奖品", "消耗", "积分奖励", "VIP 天数")]}]},
                    {"component": "tbody", "content": rows}]}]}]}]
