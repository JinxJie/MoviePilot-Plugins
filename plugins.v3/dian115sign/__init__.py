"""
癫影自动签到插件 - MoviePilot V3 原生实现

功能：
- 每日定时自动签到（普通签 / 运气签开关）
- curl_cffi Chrome 指纹过站点 WAF
- ECDSA P-256 动态密钥 + browser-session 请求签名（portal-browser-request/v1）
- 账号信息展示：积分、连续签到、最近签到
- 签到记录与结果通知
"""

import base64
import json
import os
import time
import uuid
import threading
import random
from collections import Counter
from datetime import datetime
from typing import Any, Dict, List, Optional, Tuple

from app.sdk.config import settings
from app.sdk.logging import logger
from app.schemas.types import EventType, MessageType as NotificationType
from apscheduler.triggers.cron import CronTrigger

from app.sdk.plugin import _PluginBase

try:
    from curl_cffi import requests as curl_requests
    HAS_CURL_CFFI = True
except Exception:
    curl_requests = None  # type: ignore
    HAS_CURL_CFFI = False

try:
    from cryptography.hazmat.primitives.asymmetric import ec
    from cryptography.hazmat.primitives import hashes as _crypto_hashes
    from cryptography.hazmat.primitives.asymmetric.utils import decode_dss_signature
    HAS_CRYPTO = True
except Exception:
    ec = None  # type: ignore
    _crypto_hashes = None  # type: ignore
    HAS_CRYPTO = False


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


def _notice_time():
    return datetime.now().strftime("🕒 %m-%d %H:%M")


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


class Dian115Sign(_PluginBase):
    """
    癫影自动签到插件
    """

    # 插件元信息
    plugin_name = "癫影签到·焕新版"
    plugin_desc = "癫影每日自动签到 · 普通签/运气签 · 失败按间隔自动重试 · 签到后可选最大抽奖 · 两页工作台"
    plugin_icon = "https://raw.githubusercontent.com/JinxJie/MoviePilot-Plugins/main/icons/dian115sign.png?v=3.1.0"
    plugin_version = "3.1.2"
    plugin_author = "JinxJie"
    author_url = "https://github.com/JinxJie"
    plugin_config_prefix = "dian115sign_"
    plugin_order = 0
    auth_level = 2

    # ======================== 常量定义 ========================

    BASE_URL = "https://m.dian115.com"
    API_BASE = "/api/portal"

    SIGN_MODE_NORMAL = "normal"
    SIGN_MODE_LUCKY = "lucky"

    LUCKY_TIERS = {
        "jackpot": "大奖",
        "normal": "平手",
        "blank": "空签",
        "penalty": "倒霉",
    }

    # browser-session 有效期（秒），提前 5 分钟刷新
    SESSION_TTL_MARGIN = 300
    # JWT 剩余不足此时长则用账号密码续期（站点实测约 1 天）
    TOKEN_REFRESH_MARGIN = 12 * 3600

    # 站点前端 ya{} 对照：登录态失效
    AUTH_FAIL_CODES = {
        "no_token": "未登录",
        "invalid_token": "登录已失效",
        "token_revoked": "登录已被吊销",
        "unauthorized": "请先登录",
    }
    PROOF_RETRY_CODES = ("browser_proof_required", "browser_proof_invalid")

    # 失败重试：次数上限、间隔范围（分钟）与当日尝试计数的存储键
    RETRY_MAX = 5
    RETRY_INTERVAL_MIN = 1
    RETRY_INTERVAL_MAX = 240
    RETRY_DATA_KEY = "dian115_retry"

    # curl_cffi 浏览器指纹回退链：
    # 从各版本都原生支持的老目标开始（0.5.x 只有 chrome99~110/edge/safari；
    # 新版虽有 chrome124+ 但老 libcurl 实现的 TLS 细节可能被 WAF 识别）
    IMPERSONATE_CHAIN = ["chrome110", "chrome107", "chrome104", "chrome101", "chrome99", "edge101", "safari15_5", "chrome124"]

    def __init__(self):
        super().__init__()
        self._enabled = False
        self._token = ""
        self._email = ""
        self._password = ""
        self._lucky_mode = False
        self._cron = "30 9 * * *"
        self._notify = False
        self._retry = 2
        self._retry_interval = 10
        self._proxy = ""
        self._use_system_proxy = True
        self._onlyonce = False
        self._session = None
        self._priv_key = None
        self._proof = None
        self._proof_expires_at = 0
        self._session_expires_at = 0
        self._clock_skew_ms = 0
        self._visitor_id = str(uuid.uuid4())
        self._last_error = ""
        self._wheel_lock = threading.Lock()
        self._wheel_stop = threading.Event()
        self._manual_stop = threading.Event()
        # 失败重试：同一时刻只跑一个签到任务；延迟重试用独立定时器，不占用调度线程。
        self._sign_lock = threading.Lock()
        self._retry_timer: Optional[threading.Timer] = None
        self._retry_next_at = 0.0
        self._retry_generation = 0
        self._attempts_today: Optional[Dict[str, Any]] = None
        self._stopped = False
        self._wheel_session_id = ""
        self._wheel_signature_version = 1
        self._maximum_wheel = False
        self._wheel_session_expiry = 0
        self._wheel_key = None
        self._wheel_proof = ""
        self._wheel_skew = 0
        self._account_cache: Optional[Dict[str, Any]] = None

    # ======================== 配置项声明 ========================

    def init_plugin(self, config: dict = None):
        # 保存配置时宿主会在同一实例上重新初始化：解除停止标记，并记住此前安排的延迟重试。
        resume_at = self._cancel_retry()
        self._wheel_stop.set()
        self._manual_stop.set()
        self._wheel_stop = threading.Event()
        self._manual_stop = threading.Event()
        self._stopped = False
        self._account_cache = None
        if config:
            self._enabled = config.get("enabled") or False
            self._token = self._extract_token((config.get("token") or "").strip())
            self._email = (config.get("email") or "").strip()
            self._password = config.get("password") or ""
            self._lucky_mode = bool(config.get("lucky_mode"))
            self._maximum_wheel = bool(config.get("maximum_wheel", False))
            note = self._token_expiry_note()
            if note:
                logger.info(f"癫影 {note}")
            self._cron = config.get("cron") or "30 9 * * *"
            self._notify = config.get("notify")
            self._notify = False if self._notify is None else self._notify
            self._retry = self._clamp_int(config.get("retry"), 2, 0, self.RETRY_MAX)
            self._retry_interval = self._clamp_int(
                config.get("retry_interval"), 10, self.RETRY_INTERVAL_MIN, self.RETRY_INTERVAL_MAX)
            self._use_system_proxy = config.get("use_system_proxy")
            self._use_system_proxy = True if self._use_system_proxy is None else bool(self._use_system_proxy)
            self._proxy = (config.get("proxy") or "").strip()
            self._onlyonce = config.get("onlyonce") or False
            # 改动与重试无关的配置（如通知开关）不应让已安排的延迟重试失效。
            if resume_at and self._enabled and self._retry > 0:
                self._arm_retry(max(5.0, resume_at - time.time()), "配置已更新，恢复待执行的重试")

            # 手动立即运行一次
            if self._onlyonce:
                self._onlyonce = False
                self.__update_config()
                try:
                    self._sign_job(manual=True)
                except Exception as e:
                    logger.error(f"癫影手动签到失败：{e}")

    def __update_config(self):
        self.update_config({
            "enabled": self._enabled,
            "token": self._token,
            "email": getattr(self, "_email", ""),
            "password": getattr(self, "_password", ""),
            "lucky_mode": self._lucky_mode,
            "maximum_wheel": getattr(self, "_maximum_wheel", False),
            "cron": self._cron,
            "notify": self._notify,
            "retry": self._retry,
            "retry_interval": self._retry_interval,
            "proxy": getattr(self, "_proxy", ""),
            "use_system_proxy": getattr(self, "_use_system_proxy", True),
            "onlyonce": self._onlyonce,
        })

    @staticmethod
    def _clamp_int(value: Any, default: int, low: int, high: int) -> int:
        """把配置值收进 [low, high]；缺失或无法解析时取默认值。"""
        try:
            number = int(float(value))
        except (TypeError, ValueError, OverflowError):
            return default
        return max(low, min(high, number))

    @property
    def _mode(self) -> str:
        return self.SIGN_MODE_LUCKY if getattr(self, "_lucky_mode", False) else self.SIGN_MODE_NORMAL

    @staticmethod
    def _extract_token(raw: str) -> str:
        """兼容整段 Cookie 或纯 token 值，自动提取 __Host-portal_token"""
        if not raw:
            return ""
        if "eyJ" in raw:
            for part in raw.replace(",", ";").split(";"):
                part = part.strip()
                for prefix in ("__Host-portal_token=", "portal_token="):
                    if part.startswith(prefix):
                        return part.split("=", 1)[1].strip()
        return raw

    @staticmethod
    def _jwt_claims(token: str) -> dict:
        """解析 JWT payload（不校验签名），用于提示过期时间。"""
        try:
            parts = (token or "").split(".")
            if len(parts) < 2:
                return {}
            payload = parts[1] + "=" * (-len(parts[1]) % 4)
            data = json.loads(base64.urlsafe_b64decode(payload))
            return data if isinstance(data, dict) else {}
        except Exception:
            return {}

    def _token_expiry_note(self) -> str:
        claims = self._jwt_claims(self._token)
        exp = claims.get("exp")
        if not isinstance(exp, (int, float)):
            return ""
        remain = float(exp) - time.time()
        exp_str = datetime.fromtimestamp(int(exp)).strftime("%Y-%m-%d %H:%M:%S")
        if remain <= 0:
            return f"Token 已于 {exp_str} 过期"
        hours = remain / 3600
        if hours < 24:
            return f"Token 将于 {exp_str} 过期（剩余 {hours:.1f} 小时）"
        return f"Token 将于 {exp_str} 过期（剩余 {hours / 24:.1f} 天）"

    def _token_remaining(self) -> Optional[float]:
        exp = self._jwt_claims(self._token).get("exp")
        if not isinstance(exp, (int, float)):
            return None
        return float(exp) - time.time()

    def _has_password(self) -> bool:
        return bool(getattr(self, "_email", "") and getattr(self, "_password", ""))

    def _describe_api_error(self, resp: Optional[dict], fallback: str = "请求失败") -> str:
        if not resp:
            return self._last_error or fallback
        code = str(resp.get("code") or "")
        if code in self.AUTH_FAIL_CODES:
            note = self._token_expiry_note()
            return f"{self.AUTH_FAIL_CODES[code]}" + (f"；{note}" if note else "")
        msg = str(resp.get("msg") or "").strip()
        status = resp.get("status")
        if code and msg:
            return f"{code}：{msg}" + (f"（HTTP {status}）" if status else "")
        if code:
            return f"{code}" + (f"（HTTP {status}）" if status else "")
        if msg:
            return msg
        if status:
            return f"HTTP {status}"
        return fallback

    def get_state(self) -> bool:
        return bool(self._enabled and (self._token or self._has_password()))

    # ======================== 命令 / API / 服务 ========================

    def get_command(self) -> List[Dict[str, Any]]:
        return [
            {
                "cmd": "/dian115_sign",
                "event": EventType.PluginAction,
                "desc": "癫影立即签到",
                "category": "",
                "data": {"action": "dian115_sign"},
            }
        ]

    def get_api(self) -> List[Dict[str, Any]]:
        return [
            {
                "path": "/signin",
                "endpoint": self._api_signin,
                "methods": ["POST"],
                "auth": "bear",
            },
            {
                "path": "/account",
                "endpoint": self._api_account,
                "methods": ["GET"],
                "auth": "bear",
            },
            {
                "path": "/stop",
                "endpoint": self._api_stop,
                "methods": ["POST"],
                "auth": "bear",
            },
            {
                "path": "/workbench",
                "endpoint": self._api_workbench,
                "methods": ["GET"],
                "auth": "bear",
            },
        ]

    def get_service(self) -> List[Dict[str, Any]]:
        """注册定时服务"""
        if self.get_state():
            return [
                {
                    "id": "Dian115Sign",
                    "name": "癫影自动签到",
                    "trigger": CronTrigger.from_crontab(self._cron),
                    "func": self._sign_job,
                    "kwargs": {},
                }
            ]
        return []

    def stop_service(self):
        """停用或重载插件：取消待执行的延迟重试，并拦截之后触发的签到。"""
        self._stopped = True
        self._wheel_stop.set()
        self._manual_stop.set()
        self._cancel_retry()

    def _api_stop(self) -> Dict[str, Any]:
        """手动停止当前签到或转盘：中断等待并保留已确认结果。"""
        if not (self._wheel_lock.locked() or self._sign_lock.locked()):
            return {"code": 1, "msg": "当前没有运行中的签到或转盘"}
        self._manual_stop.set()
        self._wheel_stop.set()
        active_event = getattr(self, "_active_wheel_stop", None)
        if active_event is not None:
            active_event.set()
        self._cancel_retry()
        return {"code": 0, "msg": "已请求停止当前抽奖；已确认结果仍会保留"}

    def _api_signin(self) -> Dict[str, Any]:
        """API：立即签到（单次尝试，不安排重试）"""
        if not self._token and not self._has_password():
            return {"code": 1, "msg": "未配置 Token 或邮箱密码"}
        if not self._sign_lock.acquire(blocking=False):
            return {"code": 1, "msg": "已有签到任务在执行，请稍后刷新本地数据查看结果"}
        try:
            if not self._ensure_token():
                return {"code": 1, "msg": self._last_error or "登录失败"}
            result = self._do_sign(manual=True)
        finally:
            self._sign_lock.release()
        code = 0 if result.get("ok") else 1
        msg = result.get("msg") or ("成功" if result.get("ok") else "失败")
        return {"code": code, "msg": msg, "data": {k: v for k, v in result.items() if k not in ("ok", "msg")}}

    def _api_account(self) -> Dict[str, Any]:
        """API：账号信息"""
        info = self._fetch_me()
        if info is None:
            return {"code": 1, "msg": "获取失败，请检查 Token"}
        data = {
            "nickname": info.get("nickname"),
            "email": info.get("email"),
            "points": info.get("points"),
            "consecutive": info.get("consecutive_signin"),
            "last_signin_date": info.get("last_signin_date"),
        }
        self._account_cache = data.copy()
        return {"code": 0, "msg": "", "data": data}

    def _api_workbench(self) -> Dict[str, Any]:
        """只读本地快照；页面加载不登录、不查询站点，也不执行签到或抽奖。"""
        errors: List[bool] = []
        secrets = [value for value in (self._token, self._password, self._proxy,
                                       self._proof, self._wheel_proof)
                   if isinstance(value, str) and value]

        def read(key: str) -> Any:
            try:
                return self.get_data(key)
            except Exception:
                errors.append(True)
                return None

        def fields(row: Any, names: Tuple[str, ...]) -> Optional[Dict[str, Any]]:
            if not isinstance(row, dict):
                errors.append(True)
                return None
            result = {}
            for name in names:
                if name not in row:
                    continue
                value = row[name]
                if value is not None and not isinstance(value, (str, int, float, bool)):
                    errors.append(True)
                    value = None
                if isinstance(value, float) and not float("-inf") < value < float("inf"):
                    errors.append(True)
                    value = None
                if isinstance(value, str):
                    for secret in secrets:
                        value = value.replace(secret, "[已隐藏]")
                result[name] = value
            return result

        def rows(value: Any, names: Tuple[str, ...]) -> List[Dict[str, Any]]:
            if value is None:
                return []
            if not isinstance(value, list):
                errors.append(True)
                return []
            return [item for row in value if (item := fields(row, names)) is not None]

        records = rows(read("dian115_records"), (
            "date", "time", "success", "already", "award", "balance", "streak", "mode", "tier", "multiplier"))
        records.sort(key=lambda row: (str(row.get("date") or ""), str(row.get("time") or "")), reverse=True)
        account = fields(self._account_cache, (
            "nickname", "email", "points", "consecutive", "last_signin_date")) if self._account_cache is not None else None
        marker_fields = ("date", "status", "error", "uncertain", "blocked", "rejected", "used_before",
                         "points_before", "reserved_used", "budget_before", "cost")
        last = read("dian115_wheel_last")
        pending_history = read("dian115_wheel_pending_history")
        if isinstance(pending_history, list):
            # 已提示并自动标记的历史记录不再作为待核对提示展示。
            pending_history = [
                item for item in pending_history
                if not (isinstance(item, dict) and item.get("handled") is True)
            ]
        snapshot = {
            "records": records,
            "account": account,
            "enabled": bool(self._enabled),
            "lucky_mode": bool(self._lucky_mode),
            "maximum_wheel": bool(self._maximum_wheel),
            "cron": self._cron,
            "today": datetime.now().strftime("%Y-%m-%d"),
            "configured": bool(self._token or self._has_password()),
            "running": self._sign_lock.locked(),
            "updated_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
            "retry": self._retry_snapshot(),
            "wheel": {
                "records": rows(read("dian115_wheel_records"), ("date", "cost", "label", "points", "vip_days")),
                "last": fields(last, marker_fields) if last is not None else None,
                "pending_history": rows(pending_history, marker_fields),
            },
        }
        if errors:
            snapshot["error"] = "部分本地数据读取失败或格式无效"
        return snapshot

    def _retry_snapshot(self) -> Dict[str, Any]:
        """只读的失败重试状态：配置值、当日已尝试次数与待执行重试的时间。"""
        next_at = None
        if self._retry_next_at > time.time():
            next_at = datetime.fromtimestamp(self._retry_next_at).strftime("%Y-%m-%d %H:%M")
        return {
            "count": self._retry,
            "interval": self._retry_interval,
            "budget": self._retry + 1,
            "attempts": self._attempts(),
            "next_at": next_at,
        }

    # ======================== HTTP 客户端 ========================

    def _http(self):
        """curl_cffi 会话（Chrome 指纹，按版本能力逐级回退；支持可选代理）"""
        if not HAS_CURL_CFFI:
            raise RuntimeError("curl_cffi 未安装，无法模拟浏览器指纹")
        if self._session is None:
            last_err = None
            for target in self.IMPERSONATE_CHAIN:
                try:
                    self._session = curl_requests.Session(impersonate=target)
                    logger.info(f"癫影签到使用浏览器指纹：{target}")
                    break
                except Exception as e:
                    last_err = e
                    continue
            if self._session is None:
                raise RuntimeError(f"curl_cffi 无可用浏览器指纹，请升级 curl_cffi：{last_err}")
            proxy = (getattr(self, "_proxy", "") or "").strip()
            if getattr(self, "_use_system_proxy", False):
                sys_proxy = self._system_proxy()
                if sys_proxy:
                    self._session.proxies = {"http": sys_proxy, "https": sys_proxy}
                    logger.info("癫影签到使用系统代理")
                else:
                    logger.warning("癫影签到开启了系统代理，但 MoviePilot 未配置代理服务器，将直连")
            elif proxy:
                self._session.proxies = {"http": proxy, "https": proxy}
                logger.info("癫影签到走自定义代理")
        return self._session

    @staticmethod
    def _system_proxy() -> str:
        """读取 MoviePilot 的字典或对象型代理设置。"""
        proxy = getattr(settings, "PROXY", None)
        if isinstance(proxy, dict):
            proxy_host = proxy.get("https") or proxy.get("http")
        else:
            proxy_host = getattr(proxy, "host", None)
        if proxy_host:
            return str(proxy_host).split(",")[0].strip()
        # 兜底：容器环境变量
        import os
        return (os.environ.get("PROXY_HOST") or os.environ.get("https_proxy") or
                os.environ.get("HTTPS_PROXY") or "").split(",")[0].strip() or ""

    def _base_headers(self, referer_path: str = "/me/signin") -> dict:
        headers = {
            "Accept": "application/json, text/plain, */*",
            "Accept-Language": "zh-CN,zh;q=0.9",
            "Sec-Fetch-Dest": "empty",
            "Sec-Fetch-Mode": "cors",
            "Sec-Fetch-Site": "same-origin",
            "Referer": f"{self.BASE_URL}{referer_path}",
            "X-Requested-With": "XMLHttpRequest",
        }
        if self._token:
            headers["Cookie"] = f"__Host-portal_token={self._token}"
        return headers

    def _b64u(self, raw: bytes) -> str:
        return base64.urlsafe_b64encode(raw).rstrip(b"=").decode()

    def _gen_keypair(self):
        """生成 ECDSA P-256 密钥对，返回 (私钥, jwk)"""
        priv = ec.generate_private_key(ec.SECP256R1())
        nums = priv.public_key().public_numbers()
        jwk = {
            "kty": "EC",
            "crv": "P-256",
            "x": self._b64u(nums.x.to_bytes(32, "big")),
            "y": self._b64u(nums.y.to_bytes(32, "big")),
        }
        return priv, jwk

    def _get_proof(self, force: bool = False) -> Optional[str]:
        """获取 browser-challenge proof 令牌（有效期约 10 分钟）"""
        now = time.time()
        if not force and self._proof and now < self._proof_expires_at:
            return self._proof
        r = self._http().get(
            f"{self.BASE_URL}{self.API_BASE}/auth/browser-challenge",
            headers=self._base_headers(),
            timeout=15,
        )
        if r.status_code != 200:
            logger.warning(f"癫影 browser-challenge 失败：HTTP {r.status_code}")
            self._last_error = f"browser-challenge 失败：HTTP {r.status_code}"
            return None
        data = r.json() or {}
        if data.get("code") != "ok" or not data.get("proof"):
            logger.warning(f"癫影 browser-challenge 返回异常：{data}")
            self._last_error = self._describe_api_error(data, "browser-challenge 返回异常")
            return None
        self._proof = data["proof"]
        ttl = int(data.get("ttl") or 600)
        self._proof_expires_at = now + max(ttl - self.SESSION_TTL_MARGIN, 60)
        return self._proof

    def _ensure_session(self) -> bool:
        """注册 ECDSA 公钥建立 browser-session（有效期约 30 分钟）"""
        if not HAS_CRYPTO:
            logger.error("癫影签到需要 cryptography 库支持")
            return False
        now = time.time()
        if self._priv_key and self._session_expires_at and now < self._session_expires_at:
            return True
        proof = self._get_proof(force=True)
        if not proof:
            return False
        self._priv_key, jwk = self._gen_keypair()
        headers = self._base_headers()
        headers.update({
            "Content-Type": "application/json",
            "Origin": self.BASE_URL,
            "X-Portal-Browser-Proof": proof,
        })
        r = self._http().post(
            f"{self.BASE_URL}{self.API_BASE}/auth/browser-session",
            json={"public_jwk": jwk},
            headers=headers,
            timeout=15,
        )
        if r.status_code != 200:
            logger.warning(f"癫影 browser-session 失败：HTTP {r.status_code}")
            self._last_error = f"browser-session 失败：HTTP {r.status_code}"
            return False
        data = r.json() or {}
        if data.get("code") != "ok":
            logger.warning(f"癫影 browser-session 返回异常：{data}")
            self._last_error = self._describe_api_error(data, "browser-session 返回异常")
            return False
        server_ms = data.get("server_time_ms")
        if server_ms:
            self._clock_skew_ms = int(server_ms) - int(time.time() * 1000)
        ttl = int(data.get("ttl") or 1800)
        self._session_expires_at = time.time() + max(ttl - self.SESSION_TTL_MARGIN, 60)
        return True

    def _signed_headers(self, method: str, path: str, current_path: str = "/me/signin") -> dict:
        """生成带签名请求头"""
        if not HAS_CRYPTO:
            raise RuntimeError("缺少 cryptography 依赖")
        ts = str(int(time.time() * 1000) + self._clock_skew_ms)
        nonce = self._b64u(os.urandom(18))
        message = f"portal-browser-request/v1\n{method.upper()}\n{path}\n{ts}\n{nonce}"
        signature = self._priv_key.sign(message.encode(), ec.ECDSA(_crypto_hashes.SHA256()))
        r, s = decode_dss_signature(signature)
        signature = r.to_bytes(32, "big") + s.to_bytes(32, "big")
        headers = self._base_headers(referer_path=current_path)
        headers.update({
            "Content-Type": "application/json",
            "Origin": self.BASE_URL,
            "X-Portal-Visitor-ID": self._visitor_id,
            "X-Portal-Current-Path": current_path,
            "X-Portal-Browser-Proof": self._proof or "",
            "X-Portal-Browser-TS": ts,
            "X-Portal-Browser-Nonce": nonce,
            "X-Portal-Browser-Sig": self._b64u(signature),
        })
        return headers

    def _request(self, method: str, path: str, replay: bool = True, json_body: Optional[dict] = None) -> Optional[dict]:
        """带签名发起 API GET/POST。遇到 browser_proof_* 时重跑 challenge+session 再重试一次。"""
        if not self._ensure_session():
            return None
        headers = self._signed_headers(
            method, path,
            current_path="/login" if path.endswith("/auth/login") else "/me/signin",
        )
        url = f"{self.BASE_URL}{path}"
        try:
            if method.upper() == "POST":
                r = self._http().post(url, json=json_body if json_body is not None else {}, headers=headers, timeout=15)
            else:
                r = self._http().get(url, headers=headers, timeout=15)
        except Exception as e:
            logger.error(f"癫影请求异常 {path}：{e}")
            self._last_error = f"请求异常：{e}"
            return None
        if r.status_code == 403 and "blocked" in r.text.lower():
            logger.warning(f"癫影请求被 WAF 拦截：{path}")
            self._last_error = "被 WAF 拦截（出口 IP 或指纹被拦）"
            return None
        token = self._token_from_response(r)
        if token:
            self._apply_token(token, persist=True)
        try:
            data = {"status": r.status_code, **(r.json() or {})}
        except Exception:
            logger.warning(f"癫影响应非 JSON：{path} HTTP {r.status_code}")
            self._last_error = f"响应非 JSON：HTTP {r.status_code}"
            return None
        code = str(data.get("code") or "")
        if method.upper() == "GET" and replay and code in self.PROOF_RETRY_CODES:
            logger.info(f"癫影 {code}，刷新 browser-session 后重试 {path}")
            self._proof = None
            self._priv_key = None
            self._session_expires_at = 0
            return self._request(method, path, replay=False, json_body=json_body)
        if code and code != "ok":
            self._last_error = self._describe_api_error(data)
            logger.warning(f"癫影 {path} 失败：{self._last_error}")
        return data

    def _token_from_response(self, r) -> str:
        """从 Set-Cookie / 会话 Cookie / JSON 体里抠 __Host-portal_token。"""
        def from_jar(jar) -> str:
            if not jar:
                return ""
            for key in ("__Host-portal_token", "portal_token"):
                try:
                    val = jar.get(key) if hasattr(jar, "get") else None
                    if val:
                        return str(val)
                except Exception:
                    pass
            try:
                for c in jar:
                    name = getattr(c, "name", "") or ""
                    value = getattr(c, "value", "") or ""
                    if "portal_token" in name and value:
                        return value
            except Exception:
                pass
            try:
                items = jar.items() if hasattr(jar, "items") else []
                for name, value in items:
                    if "portal_token" in str(name) and value:
                        return str(value)
            except Exception:
                pass
            return ""

        found = from_jar(getattr(r, "cookies", None)) or from_jar(getattr(self._http(), "cookies", None))
        if found:
            return found
        chunks = []
        try:
            sc = r.headers.get("set-cookie") or r.headers.get("Set-Cookie") or ""
            if sc:
                chunks.append(sc)
        except Exception:
            pass
        blob = "; ".join(chunks)
        extracted = self._extract_token(blob)
        if extracted and extracted != blob:
            return extracted
        try:
            data = r.json() or {}
        except Exception:
            data = {}
        return self._token_from_obj(data)

    def _token_from_obj(self, obj) -> str:
        if isinstance(obj, dict):
            for key in ("token", "portal_token", "__Host-portal_token", "access_token", "jwt"):
                val = obj.get(key)
                if isinstance(val, str) and val.count(".") >= 2 and "eyJ" in val:
                    return val
            for val in obj.values():
                found = self._token_from_obj(val)
                if found:
                    return found
        elif isinstance(obj, list):
            for val in obj:
                found = self._token_from_obj(val)
                if found:
                    return found
        elif isinstance(obj, str) and obj.count(".") >= 2 and "eyJ" in obj:
            return self._extract_token(obj) or obj
        return ""

    def _apply_token(self, token: str, persist: bool = True):
        token = self._extract_token(token) or token
        if not token or token == self._token:
            return
        self._token = token
        note = self._token_expiry_note()
        logger.info("癫影已刷新登录 Token" + (f"：{note}" if note else ""))
        if persist:
            try:
                self.__update_config()
            except Exception as e:
                logger.warning(f"癫影 Token 写回配置失败：{e}")

    def _login_with_password(self) -> bool:
        """POST /auth/login，用账号密码换新 JWT。"""
        if not self._has_password():
            return False
        if not self._ensure_session():
            return False
        policy = self._request("GET", f"{self.API_BASE}/auth/policy")
        if policy and policy.get("turnstile_enabled"):
            self._last_error = "站点已开启人机验证（Turnstile），暂无法自动登录，请改用浏览器 Token"
            logger.error(f"癫影 {self._last_error}")
            return False
        path = f"{self.API_BASE}/auth/login"
        body = {
            "email": self._email.strip(),
            "password": self._password,
        }
        # 当前站点 policy.turnstile_enabled=false；若日后打开，登录会返回 turnstile_failed
        resp = self._request("POST", path, json_body=body)
        if not resp:
            return False
        code = str(resp.get("code") or "")
        if code != "ok":
            self._last_error = self._describe_api_error(resp, "登录失败")
            logger.error(f"癫影账号登录失败：{self._last_error}")
            return False
        if not self._token:
            self._last_error = "登录成功但未拿到 Token"
            logger.error("癫影登录成功但响应中没有 __Host-portal_token")
            return False
        return True

    def _ensure_token(self, force: bool = False) -> bool:
        """Token 缺失/过期/即将过期时，用账号密码续期。"""
        remain = self._token_remaining()
        alive = bool(self._token) and (remain is None or remain > 0)
        soon = remain is not None and remain <= self.TOKEN_REFRESH_MARGIN
        if not force and alive and not soon:
            return True
        if not self._has_password():
            if not alive:
                self._last_error = self._last_error or "登录已失效，且未配置邮箱密码，无法自动续期"
            return alive
        if force or not alive:
            logger.info("癫影登录态失效，使用邮箱密码重新登录")
        else:
            logger.info("癫影 Token 即将过期，使用邮箱密码续期")
        return self._login_with_password()

    # ======================== 业务接口 ========================

    def _fetch_me(self) -> Optional[dict]:
        """获取账号信息"""
        resp = self._request("GET", f"{self.API_BASE}/me")
        if not resp or resp.get("code") != "ok":
            return None
        user = resp.get("user") or {}
        return {
            "nickname": user.get("nickname"),
            "email": user.get("email"),
            "points": user.get("points"),
            "consecutive_signin": user.get("consecutive_signin"),
            "last_signin_date": user.get("last_signin_date"),
        }

    def _fetch_calendar(self) -> list:
        """获取签到日历记录（接口按当前月返回，无需传参；带 query 会破坏签名路径）"""
        resp = self._request("GET", f"{self.API_BASE}/signin/calendar")
        if not resp or resp.get("code") != "ok":
            return []
        items = resp.get("items") or []
        month = datetime.now().strftime("%Y-%m")
        # 只保留当月记录
        return [it for it in items if str(it.get("signin_date") or "").startswith(month)]

    def _do_sign(self, manual: bool = False) -> dict:
        """执行一次签到"""
        today = datetime.now().strftime("%Y-%m-%d")

        me_before = self._fetch_me()
        if me_before is None:
            return {"ok": False, "msg": self._last_error or "Token 无效或网络被拦截", "date": today}

        if str(me_before.get("last_signin_date") or "") >= today:
            record = {
                "date": today,
                "time": datetime.now().strftime("%H:%M:%S"),
                "success": True,
                "already": True,
                "award": 0,
                "balance": me_before.get("points"),
                "streak": me_before.get("consecutive_signin"),
                "mode": self._mode,
                "tier": "",
            }
            self._append_record(record)
            return {"ok": True, "already": True, "msg": "今日已签到", **record}

        mode = self.SIGN_MODE_LUCKY if self._mode == self.SIGN_MODE_LUCKY else self.SIGN_MODE_NORMAL
        path = f"{self.API_BASE}/signin"
        headers = self._signed_headers("POST", path)
        body = {"mode": mode}
        try:
            r = self._http().post(
                f"{self.BASE_URL}{path}",
                json=body,
                headers=headers,
                timeout=15,
            )
        except Exception as e:
            logger.error(f"癫影签到请求异常：{e}")
            return {"ok": False, "msg": f"请求异常：{e}", "date": today}

        if r.status_code == 403 and "blocked" in r.text.lower():
            return {"ok": False, "msg": "被 WAF 拦截（出口 IP 或指纹被拦）", "date": today}

        try:
            data = r.json() or {}
        except Exception:
            return {"ok": False, "msg": f"响应解析失败 HTTP {r.status_code}", "date": today}

        code = str(data.get("code") or "")
        if code in self.PROOF_RETRY_CODES:
            logger.info(f"癫影签到 {code}，刷新 browser-session 后重试")
            self._proof = None
            self._priv_key = None
            self._session_expires_at = 0
            if not self._ensure_session():
                return {"ok": False, "msg": self._last_error or "browser-session 刷新失败", "date": today}
            headers = self._signed_headers("POST", path)
            try:
                r = self._http().post(
                    f"{self.BASE_URL}{path}",
                    json=body,
                    headers=headers,
                    timeout=15,
                )
                data = r.json() or {}
                code = str(data.get("code") or "")
            except Exception as e:
                return {"ok": False, "msg": f"重试请求异常：{e}", "date": today}

        if r.status_code == 409 or code == "already_signed":
            record = {
                "date": today,
                "time": datetime.now().strftime("%H:%M:%S"),
                "success": True,
                "already": True,
                "award": 0,
                "balance": me_before.get("points"),
                "streak": me_before.get("consecutive_signin"),
                "mode": mode,
                "tier": "",
            }
            self._append_record(record)
            return {"ok": True, "already": True, "msg": "今日已签到", **record}

        if r.status_code != 200 or data.get("code") == "error" or (code and code != "ok"):
            msg = self._describe_api_error({"status": r.status_code, **data}, f"HTTP {r.status_code}")
            return {"ok": False, "msg": msg, "date": today}

        award = int(data.get("award") or 0)
        tier = str(data.get("lucky_tier") or "")
        record = {
            "date": today,
            "time": datetime.now().strftime("%H:%M:%S"),
            "success": True,
            "already": False,
            "award": award,
            "balance": data.get("new_balance"),
            "streak": (me_before.get("consecutive_signin") or 0) + 1,
            "mode": data.get("mode") or mode,
            "tier": tier,
            "multiplier": data.get("multiplier"),
        }
        self._append_record(record)

        result = {"ok": True, "already": False, "msg": "签到成功", **record}
        # 补充最新余额
        me_after = self._fetch_me()
        if me_after:
            result["balance"] = me_after.get("points")
            result["streak"] = me_after.get("consecutive_signin")
            record["balance"] = me_after.get("points")
            record["streak"] = me_after.get("consecutive_signin")
            self._save_records(self._records)
        return result

    def _wheel_headers(self, method: str, path: str) -> dict:
        """转盘单独使用站点签名 v2，避免改变现有签到协议。"""
        headers = self._base_headers("/lottery")
        headers.update({"Content-Type": "application/json", "Origin": self.BASE_URL,
                        "X-Portal-Current-Path": "/lottery", "X-Portal-Visitor-ID": self._visitor_id,
                        "X-Portal-Browser-Proof": self._wheel_proof})
        if not self._wheel_key:
            return headers
        ts = str(int(time.time() * 1000) + self._wheel_skew)
        nonce = self._b64u(os.urandom(24))
        if self._wheel_signature_version == 2:
            message = f"portal-browser-request/v2\n{self._wheel_session_id}\n{method}\n{path}\n{ts}\n{nonce}"
            headers.update({"X-Portal-Browser-Session": self._wheel_session_id,
                            "X-Portal-Browser-Version": "2"})
        else:
            message = f"portal-browser-request/v1\n{method}\n{path.split('?', 1)[0]}\n{ts}\n{nonce}"
        der = self._wheel_key.sign(message.encode(), ec.ECDSA(_crypto_hashes.SHA256()))
        r, s = decode_dss_signature(der)
        headers.update({"X-Portal-Browser-TS": ts, "X-Portal-Browser-Nonce": nonce,
                        "X-Portal-Browser-Sig": self._b64u(r.to_bytes(32, 'big') + s.to_bytes(32, 'big'))})
        return headers

    def _wheel_bootstrap(self, force: bool = False):
        if not force and time.time() < self._wheel_session_expiry:
            return
        self._wheel_key = None
        self._wheel_session_expiry = 0
        try:
            challenge = self._http().get(f"{self.BASE_URL}{self.API_BASE}/auth/browser-challenge",
                                         headers=self._base_headers("/lottery"), timeout=15)
            if challenge.status_code != 200:
                raise RuntimeError(f"browser-challenge HTTP {challenge.status_code}")
            data = challenge.json()
            if data.get("code") != "ok" or not data.get("proof"):
                raise RuntimeError("browser-challenge 响应无效")
            self._wheel_proof = data["proof"]
            proof_ttl = int(data.get("ttl") or 600)
            key = ec.generate_private_key(ec.SECP256R1())
            numbers = key.public_key().public_numbers()
            jwk = {"kty": "EC", "crv": "P-256", "x": self._b64u(numbers.x.to_bytes(32, 'big')),
                   "y": self._b64u(numbers.y.to_bytes(32, 'big'))}
            headers = self._wheel_headers("POST", self.API_BASE + "/auth/browser-session")
            response = self._http().post(f"{self.BASE_URL}{self.API_BASE}/auth/browser-session",
                                         json={"public_jwk": jwk, "signature_version": 2},
                                         headers=headers, timeout=15)
            if response.status_code != 200:
                raise RuntimeError(f"browser-session HTTP {response.status_code}")
            session = response.json()
            if session.get("code") != "ok" or session.get("enabled") is False:
                raise RuntimeError("browser-session 响应无效")
            self._wheel_key = key
            self._wheel_session_id = str(session.get("session_id") or "")
            self._wheel_signature_version = (2 if self._wheel_session_id and
                                             int(session.get("signature_version") or 1) == 2 else 1)
            self._wheel_skew = int(session.get("server_time_ms") or int(time.time() * 1000)) - int(time.time() * 1000)
            self._wheel_session_expiry = time.time() + max(30, min(proof_ttl - 30, int(session.get("ttl") or 1800) - 300))
        except RuntimeError:
            raise
        except Exception as exc:
            raise RuntimeError(f"浏览器验证请求失败：{type(exc).__name__}") from None

    def _wheel_request(self, method: str, path: str, retry: bool = True,
                       expected_date: Optional[str] = None) -> dict:
        request_date = expected_date or datetime.now().strftime("%Y-%m-%d")
        self._wheel_bootstrap()
        try:
            client = self._http()
            headers = self._wheel_headers(method, path)
        except Exception as exc:
            raise RuntimeError(f"请求准备失败：{type(exc).__name__}") from None
        if method == "POST" and datetime.now().strftime("%Y-%m-%d") != request_date:
            raise RuntimeError("日期已切换，付费请求未发送；待核对标记保留")
        try:
            response = client.request(method, self.BASE_URL + path, headers=headers,
                                      timeout=60 if method == "POST" else 15)
        except Exception as exc:
            raise RuntimeError(f"{method} 请求结果不明：{type(exc).__name__}" if method == "POST"
                               else f"GET 请求失败：{type(exc).__name__}") from None
        try:
            data = response.json()
        except Exception:
            prefix = "抽奖 POST 结果不明，请核对站点积分和次数，勿重试；" if method == "POST" else ""
            raise RuntimeError(prefix + f"站点返回非 JSON（HTTP {response.status_code}）") from None
        if not isinstance(data, dict):
            raise RuntimeError("抽奖 POST 结果不明，请核对站点积分和次数，勿重试" if method == "POST" else "站点响应格式无效")
        if method == "GET" and retry and data.get("code") in self.PROOF_RETRY_CODES:
            self._wheel_bootstrap(force=True)
            return self._wheel_request(method, path, retry=False)
        if response.status_code >= 400 or data.get("code") not in (None, "ok"):
            code = str(data.get("code") or "")
            prefix = ("站点明确拒绝本次抽奖；" if method == "POST" and code == "rate_limited"
                      else "抽奖 POST 结果不明，请核对站点积分和次数，勿重试；" if method == "POST" else "")
            safe_codes = {"browser_proof_required", "browser_proof_invalid", "no_token", "invalid_token", "token_revoked", "unauthorized", "rate_limited"}
            raise RuntimeError(prefix + f"站点接口失败：HTTP {response.status_code}" +
                               (f"，代码 {code}" if code in safe_codes else ""))
        return data

    def _wheel_records(self) -> list:
        rows = self.get_data("dian115_wheel_records") or []
        return rows if isinstance(rows, list) else []

    def _wheel_wait(self, seconds):
        event = getattr(self, "_active_wheel_stop", None) or self._wheel_stop
        manual_stop = getattr(self, "_manual_stop", None)
        if self._stopped or (manual_stop is not None and manual_stop.is_set()) or event.wait(max(0, seconds)):
            raise RuntimeError("已停止抽奖，取消恢复等待")

    def _wheel_read(self, path, fallback=None):
        """有界只读重试、重建会话；无可靠预算时可中断地等待读取恢复。"""
        attempts = 0
        while True:
            self._wheel_wait(0)
            try:
                return self._wheel_request("GET", path)
            except AssertionError:
                raise
            except Exception as exc:
                message = str(exc) if isinstance(exc, RuntimeError) else ""
                if any(code in message for code in ("no_token", "invalid_token", "token_revoked", "unauthorized", "HTTP 401", "HTTP 403")):
                    raise RuntimeError("登录身份失效，停止抽奖") from None
                if isinstance(exc, RuntimeError) and "HTTP 4" in message and "429" not in message:
                    raise
                attempts += 1
                if attempts < 3:
                    self._wheel_wait(2)
                    continue
                attempts = 0
                previous, self._session = self._session, None
                self._wheel_session_expiry = 0
                self._session_expires_at = 0
                self._proof_expires_at = 0
                if previous is not None:
                    try:
                        previous.close()
                    except Exception:
                        logger.warning("癫影余额恢复时关闭旧会话失败")
                if fallback is not None:
                    logger.warning("癫影签到转盘余额暂不可读，沿用已确认预算上限")
                    return fallback
                logger.warning("癫影签到转盘只读暂不可用，等待恢复；未发送抽奖请求")
                self._wheel_wait(20)

    def _wheel_pace(self):
        """在消费尝试之间节流；等待不能保证站点不再限流。"""
        stamp = self.get_data("dian115_wheel_paid_at")
        if stamp is None:
            return
        if isinstance(stamp, bool) or not isinstance(stamp, (int, float)) or stamp <= 0:
            raise RuntimeError("消费冷却记录异常，已停止抽奖")
        elapsed = time.time() - stamp
        if elapsed < 0:
            raise RuntimeError("系统时间早于上次消费记录，已停止抽奖")
        wait = random.uniform(15.0, 25.0) - elapsed
        if wait > 0:
            self._wheel_wait(wait)

    def _wheel_reconcile_rejection(self, marker):
        """仅完整解析的限流拒绝可按请求前快照只读核对。"""
        if marker.get("date") != datetime.now().strftime("%Y-%m-%d") or marker.get("rejected") != "rate_limited":
            raise RuntimeError("先前抽奖结果待核对，停止自动抽奖")
        expected, before = marker.get("used_before"), marker.get("points_before")
        if not (isinstance(expected, int) and not isinstance(expected, bool) and expected >= 0 and
                isinstance(before, int) and not isinstance(before, bool) and before >= 0):
            raise RuntimeError("限流核对快照缺失，停止自动抽奖")
        self._wheel_pace()
        status = self._wheel_read(f"{self.API_BASE}/games/status")
        account = self._wheel_read(f"{self.API_BASE}/me")
        wheel = (status.get("items") or {}).get("daily_wheel") or {}
        used, points = wheel.get("used_today"), (account.get("user") or {}).get("points")
        try:
            if (isinstance(used, bool) or isinstance(points, bool) or
                    not isinstance(used, (int, str)) or not isinstance(points, (int, str)) or
                    int(used) != expected or int(points) != before):
                raise ValueError
        except (ValueError, TypeError):
            raise RuntimeError("限流后站点次数或积分与请求前不一致，停止自动抽奖") from None
        self.save_data("dian115_wheel_last", {"date": marker["date"], "status": "限流已核对", "uncertain": False})
        check = self.get_data("dian115_wheel_last")
        if (not isinstance(check, dict) or check.get("date") != marker["date"] or
                check.get("status") != "限流已核对" or check.get("uncertain") is not False):
            raise RuntimeError("限流核对记录保存失败，停止自动抽奖")

    @staticmethod
    def _pending_entry_identity(entry: dict) -> dict:
        """忽略已处理标记后的记录身份，用于重启幂等比较。"""
        return {key: value for key, value in entry.items() if key not in ("handled", "handled_at")}

    def _mark_wheel_pending_handled(self, entries: list) -> None:
        """历史待核对已在通知中提示一次，自动标记已处理，后续不再重复提示。"""
        if not entries:
            return
        try:
            history = self.get_data("dian115_wheel_pending_history")
            if not isinstance(history, list):
                return
            targets = [self._pending_entry_identity(item) for item in entries if isinstance(item, dict)]
            stamp = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
            changed = False
            updated = []
            for item in history:
                if (isinstance(item, dict) and not item.get("handled")
                        and self._pending_entry_identity(item) in targets):
                    updated.append({**item, "handled": True, "handled_at": stamp})
                    changed = True
                else:
                    updated.append(item)
            if not changed:
                return
            self.save_data("dian115_wheel_pending_history", updated)
            if self.get_data("dian115_wheel_pending_history") != updated:
                logger.warning("癫影历史待核对标记已处理回读不一致")
        except Exception as exc:
            logger.warning(f"癫影历史待核对标记已处理失败：{type(exc).__name__}")

    def _wheel_defer_pending(self, marker: dict):
        """保留未知结果，并为它预留一次额度；不将未知请求当成成功或重新发送。"""
        today = datetime.now().strftime("%Y-%m-%d")
        marker_date = marker.get("date")
        try:
            if datetime.strptime(marker_date, "%Y-%m-%d").strftime("%Y-%m-%d") != marker_date or marker_date > today:
                raise ValueError
        except (ValueError, TypeError):
            raise RuntimeError("待核对记录日期无效，停止抽奖") from None
        if marker_date == today:
            used, points, cost = marker.get("reserved_used", marker.get("used_before")), marker.get("points_before"), marker.get("cost")
            if not all(isinstance(v, int) and not isinstance(v, bool) and v >= 0 for v in (used, points)):
                raise RuntimeError("待核对记录快照缺失，停止抽奖")
            # 旧版本未记录成本时只读补取，不发送任何消费请求。
            if cost is None:
                status = self._wheel_read(f"{self.API_BASE}/games/status")
                cost = ((status.get("items") or {}).get("daily_wheel") or {}).get("cost")
                if isinstance(cost, str) and cost.isdigit():
                    cost = int(cost)
            if not isinstance(cost, int) or isinstance(cost, bool) or cost < 0:
                raise RuntimeError("待核对记录成本无效，停止抽奖")
            progress = self.get_data("dian115_wheel_progress")
            if not isinstance(progress, dict) or progress.get("date") != today:
                progress = {"date": today, "baseline": used, "count": 0}
            base, count = progress.get("baseline"), progress.get("count")
            if not all(isinstance(v, int) and not isinstance(v, bool) and v >= 0 for v in (base, count)):
                raise RuntimeError("本地额度记录异常，已停止")
            budget = marker.get("budget_before", points)
            if not isinstance(budget, int) or isinstance(budget, bool) or budget < 0:
                raise RuntimeError("待核对记录预算无效，停止抽奖")
            ceiling = progress.get("points_limit", points)
            if not isinstance(ceiling, int) or isinstance(ceiling, bool) or ceiling < 0:
                raise RuntimeError("本地积分记录异常，已停止")
            progress = {**progress, "count": max(base + count, used + 1) - base,
                        "points_limit": min(ceiling, max(0, min(points, budget) - cost))}
            self.save_data("dian115_wheel_progress", progress)
            if self.get_data("dian115_wheel_progress") != progress:
                raise RuntimeError("本地额度记录保存失败，停止抽奖")
        history = self.get_data("dian115_wheel_pending_history")
        if history is None:
            history = []
        if not isinstance(history, list):
            raise RuntimeError("旧转盘待核对记录异常，停止抽奖")
        # 重启恢复幂等，不能反复增加未知请求或丢弃未解决记录；已处理的标记不重复归档。
        identity = self._pending_entry_identity
        updated = history if marker in [identity(item) for item in history if isinstance(item, dict)] else history + [marker]
        self.save_data("dian115_wheel_pending_history", updated)
        if self.get_data("dian115_wheel_pending_history") != updated:
            raise RuntimeError("旧转盘待核对记录保存失败，停止抽奖")
        self.save_data("dian115_wheel_last", {"date": today, "status": "待签到后执行", "uncertain": False})
        check = self.get_data("dian115_wheel_last")
        if not isinstance(check, dict) or check.get("date") != today or check.get("uncertain") is not False:
            raise RuntimeError("旧转盘待核对状态切换失败，停止抽奖")

    def _wheel_run(self) -> dict:
        """每次消费前预检；未知请求占一个计划名额，保留核对后继续剩余名额。"""
        if not self._wheel_lock.acquire(blocking=False):
            return {"status": "执行中", "results": [], "error": "转盘任务正在运行"}
        today = datetime.now().strftime("%Y-%m-%d")
        if getattr(self, "_manual_stop", None) is not None and self._manual_stop.is_set():
            self._wheel_lock.release()
            return {"status": "已停止", "results": [], "error": "用户手动停止抽奖", "planned": None,
                    "attempted": 0, "pending_count": None, "used_today": None, "max_plays": None,
                    "date": today, "confirmed_used": None}
        self._active_wheel_stop = self._wheel_stop
        results, error, initial_remaining, uncertain = [], "", None, False
        attempted, paid_result_received = 0, False
        throttles = 0
        last_used, last_maximum, baseline_used = None, None, None
        progress = None
        try:
            last = self.get_data("dian115_wheel_last") or {}
            if isinstance(last, dict) and last.get("uncertain"):
                if last.get("date") == today and last.get("blocked"):
                    raise RuntimeError("转盘记录保存异常，需先恢复存储后核对")
                if last.get("date") == today and last.get("rejected") == "rate_limited":
                    self._wheel_reconcile_rejection(last)
                else:
                    self._wheel_defer_pending(last)
            progress = self.get_data("dian115_wheel_progress")
            if not isinstance(progress, dict) or progress.get("date") != today:
                progress = None
            while attempted < 100:
                self._wheel_wait(0)
                if datetime.now().strftime("%Y-%m-%d") != today:
                    raise RuntimeError("日期已切换，停止本轮抽奖")
                self._wheel_pace()
                status = self._wheel_read(f"{self.API_BASE}/games/status")
                wheel = (status.get("items") or {}).get("daily_wheel") or {}
                raw_used, raw_maximum = wheel.get("used_today"), wheel.get("max_plays")
                if not isinstance(raw_used, (int, str)) or isinstance(raw_used, bool) or not isinstance(raw_maximum, (int, str)) or isinstance(raw_maximum, bool):
                    raise RuntimeError("站点未返回有效转盘额度，已停止")
                used, maximum = int(raw_used), int(raw_maximum)
                if maximum < 0 or used < 0 or maximum > 100:
                    raise RuntimeError("站点每日额度异常，已停止")
                if progress is not None:
                    base, count = progress.get("baseline"), progress.get("count")
                    if not (isinstance(base, int) and not isinstance(base, bool) and base >= 0 and
                            isinstance(count, int) and not isinstance(count, bool) and count >= 0):
                        raise RuntimeError("本地额度记录异常，已停止")
                    used = max(used, base + count)
                last_used, last_maximum = int(raw_used), maximum
                if initial_remaining is None:
                    baseline_used = used
                    initial_remaining = max(0, maximum - used)
                    if initial_remaining == 0:
                        error = "今日次数已用完"
                        break
                if attempted >= initial_remaining:
                    break
                if used >= maximum:
                    error = "今日次数已用完"
                    break
                raw_cost = wheel.get("cost")
                if isinstance(raw_cost, bool) or not isinstance(raw_cost, (int, str)) or int(raw_cost) < 0:
                    raise RuntimeError("站点未返回有效抽奖成本，已停止")
                cost = int(raw_cost)
                fallback = None
                if progress is not None and isinstance(progress.get("points_limit"), int) and not isinstance(progress["points_limit"], bool) and progress["points_limit"] >= 0:
                    fallback = {"user": {"points": progress["points_limit"]}}
                me = self._wheel_read(f"{self.API_BASE}/me", fallback=fallback)
                raw_points = (me.get("user") or {}).get("points")
                if isinstance(raw_points, bool) or not isinstance(raw_points, (int, str)) or int(raw_points) < 0:
                    raise RuntimeError("站点未返回有效积分，已停止")
                points = int(raw_points)
                if progress is not None and "points_limit" in progress:
                    ceiling = progress["points_limit"]
                    if not isinstance(ceiling, int) or isinstance(ceiling, bool) or ceiling < 0:
                        raise RuntimeError("本地积分记录异常，已停止")
                    points = min(points, ceiling)
                if points - cost < 5:
                    error = "积分不足（至少保留 5 积分）"
                    break
                if datetime.now().strftime("%Y-%m-%d") != today:
                    raise RuntimeError("日期已切换，停止本轮抽奖")
                # 先验证冷却记录；写入失败时付费请求尚未准备，不占用待核对名额。
                stamp = time.time()
                self.save_data("dian115_wheel_paid_at", stamp)
                if self.get_data("dian115_wheel_paid_at") != stamp:
                    raise RuntimeError("消费冷却记录未成功保存，停止抽奖")
                if datetime.now().strftime("%Y-%m-%d") != today:
                    raise RuntimeError("日期已切换，付费请求未发送")
                progress = progress or {"date": today, "baseline": used, "count": 0}
                self.save_data("dian115_wheel_progress", progress)
                if self.get_data("dian115_wheel_progress") != progress:
                    raise RuntimeError("本地额度记录保存失败，未发送抽奖请求")
                self._wheel_wait(0)
                # 每个未知请求仅占用一个计划名额，后续仅执行剩余名额。
                # 发送付费 POST 前持久化未确认状态；即使进程在响应前退出，也不会在下次签到时盲目重抽。
                self.save_data("dian115_wheel_last", {"date": today, "status": "结果待核对",
                                                      "error": "抽奖结果不明，请核对站点积分和次数",
                                                      "used_before": int(raw_used), "points_before": int(raw_points),
                                                      "reserved_used": used, "budget_before": points,
                                                      "cost": cost, "uncertain": True})
                marker = self.get_data("dian115_wheel_last")
                if (not isinstance(marker, dict) or marker.get("date") != today or marker.get("uncertain") is not True
                        or marker.get("used_before") != int(raw_used) or marker.get("points_before") != int(raw_points)
                        or marker.get("reserved_used") != used or marker.get("budget_before") != points):
                    raise RuntimeError("付费请求待核对标记未成功保存，停止抽奖")
                uncertain = True
                if datetime.now().strftime("%Y-%m-%d") != today:
                    raise RuntimeError("日期已切换，付费请求未发送；待核对标记保留")
                sent_at = datetime.now().isoformat(timespec="seconds")
                attempted += 1
                paid_result_received = False
                try:
                    result = self._wheel_request("POST", f"{self.API_BASE}/lottery/wheel", retry=False,
                                                 expected_date=today)
                    prize = result.get("prize")
                    if not isinstance(prize, dict) or not any(k in prize for k in ("label", "points", "vip_days")):
                        raise RuntimeError("抽奖结果不明，请核对站点积分和次数，勿重试")
                    row = {"date": sent_at, "cost": cost,
                           "label": str(prize.get("label") or "未知")[:80],
                           "points": int(prize.get("points") or 0), "vip_days": int(prize.get("vip_days") or 0)}
                except Exception as exc:
                    message = str(exc) if isinstance(exc, RuntimeError) else ""
                    if (isinstance(exc, (ValueError, TypeError, AttributeError)) or
                            isinstance(exc, RuntimeError) and (message.startswith("POST 请求结果不明") or
                            message.startswith("抽奖 POST 结果不明") or message.startswith("抽奖结果不明"))):
                        # 跨日或落盘失败由外层停止处理，不继续使用昨天的额度。
                        if datetime.now().strftime("%Y-%m-%d") != today:
                            raise RuntimeError("日期已切换，停止本轮抽奖") from None
                        self._wheel_defer_pending(marker)
                        progress = self.get_data("dian115_wheel_progress")
                        uncertain = False
                        continue
                    if message.startswith("站点明确拒绝本次抽奖；"):
                        rejected = {**marker, "rejected": "rate_limited"}
                        self.save_data("dian115_wheel_last", rejected)
                        if self.get_data("dian115_wheel_last") != rejected:
                            raise RuntimeError("限流拒绝记录保存失败，停止抽奖") from None
                        self._wheel_reconcile_rejection(rejected)
                        uncertain = False
                        attempted -= 1
                        throttles += 1
                        if throttles >= 3:
                            error = "站点连续限流，本轮停止；不会自动补抽"
                            break
                        self._wheel_wait(20)
                        continue
                    raise
                paid_result_received = True
                throttles = 0
                records = (self._wheel_records() + [row])[-500:]
                self.save_data("dian115_wheel_records", records)
                if self._wheel_records() != records:
                    raise RuntimeError("抽奖记录保存失败，停止自动抽奖")
                if progress is None:
                    progress = {"date": today, "baseline": used, "count": 0}
                progress = {**progress, "count": max(progress["baseline"] + progress["count"], used) - progress["baseline"] + 1}
                progress["points_limit"] = max(0, points - cost + row["points"])
                self.save_data("dian115_wheel_progress", progress)
                if self.get_data("dian115_wheel_progress") != progress:
                    raise RuntimeError("本地额度记录保存失败，停止自动抽奖")
                results.append(row)
                self.save_data("dian115_wheel_last", {"date": today, "status": "进行中", "error": "", "uncertain": False})
                marker = self.get_data("dian115_wheel_last")
                if (not isinstance(marker, dict) or marker.get("date") != today or
                        marker.get("status") != "进行中" or marker.get("uncertain") is not False):
                    raise RuntimeError("待核对标记未能清除，停止自动抽奖")
                uncertain = False
        except Exception as exc:
            error = str(exc)[:160] if isinstance(exc, RuntimeError) else type(exc).__name__
            logger.warning(f"癫影签到集成转盘停止：{error}")
            if uncertain and paid_result_received:
                try:
                    marker = self.get_data("dian115_wheel_last")
                    if isinstance(marker, dict) and marker.get("uncertain"):
                        self.save_data("dian115_wheel_last", {**marker, "blocked": True})
                except Exception:
                    pass
            # 明确收到限流拒绝，不声称已扣费；保留待核对标记，不自动续抽。
            # 只有本轮付费 POST 收到可解析的明确限流响应时才标记可只读核对。
            if uncertain and error == "站点明确拒绝本次抽奖；站点接口失败：HTTP 429，代码 rate_limited":
                error = "站点限流（rate_limited），本轮停止；不自动重试"
                try:
                    marker = self.get_data("dian115_wheel_last")
                    if isinstance(marker, dict) and marker.get("uncertain"):
                        rejected = {**marker, "rejected": "rate_limited"}
                        self.save_data("dian115_wheel_last", rejected)
                        if self.get_data("dian115_wheel_last") != rejected:
                            logger.warning("限流拒绝标记读回不一致，保留待核对状态")
                except Exception:
                    logger.warning("限流拒绝标记保存失败，继续保留待核对状态")
        finally:
            self._active_wheel_stop = None
            self._wheel_lock.release()
        try:
            history = self.get_data("dian115_wheel_pending_history")
            history = [] if history is None else history
            if not isinstance(history, list):
                raise ValueError
            pending_count = sum(isinstance(item, dict) and item.get("date") == today for item in history)
        except Exception:
            pending_count = None
        outcome = {"status": "完成" if attempted and not error else ("提前结束" if attempted else "未抽奖"),
                   "results": results, "error": error, "planned": initial_remaining, "attempted": attempted,
                   "pending_count": pending_count,
                   "used_today": last_used if last_used is not None and "rate_limited" not in error and
                   datetime.now().strftime("%Y-%m-%d") == today else None,
                   "max_plays": last_maximum if "rate_limited" not in error else None,
                   "date": today,
                   "confirmed_used": baseline_used + len(results) if baseline_used is not None else None}
        if not uncertain:
            try:
                marker = self.get_data("dian115_wheel_last")
                if not (isinstance(marker, dict) and marker.get("uncertain")):
                    self.save_data("dian115_wheel_last", {"date": today,
                                                          "status": outcome["status"], "error": error, "uncertain": False})
            except Exception:
                logger.warning("癫影转盘运行状态保存失败")
        return outcome

    @staticmethod
    def _wheel_summary(wheel: dict) -> list:
        if wheel is None:
            return []
        rows = wheel.get("results") or []
        names = Counter(str(row["label"]) for row in rows)
        planned = wheel.get("planned")
        used, maximum = wheel.get("used_today"), wheel.get("max_plays")
        quota = f"{used}/{maximum}" if used is not None and maximum is not None else "获取失败"
        attempted = wheel.get("attempted", len(rows))
        if planned is not None:
            headline = f"🎡 转盘 {attempted}/{planned} 次"
            if _notice_len(headline) > NOTICE_WIDTH:
                headline = f"🎡 转盘 {attempted}/{planned}"
        else:
            headline = f"🎡 转盘 {attempted} 次"
        headline = _notice_fit(headline)
        lines = [headline]
        if attempted > len(rows):
            lines.append(_notice_fit(f"确认{len(rows)}次 待核{attempted - len(rows)}次"))
        if rows:
            lines.append("🎁 中奖汇总")
            lines.extend(_notice_item(name, count) for name, count in names.items())
            cost = sum(int(row["cost"]) for row in rows)
            points = sum(int(row.get("points") or 0) for row in rows)
            lines += _notice_field("💸", "消耗", f"{cost} 积分")
            lines += _notice_field("🎁", "奖励", f"{points:+d}")
        lines.append(_notice_fit(f"今日已用：{quota}"))
        if wheel.get("checked") and wheel.get("pending_count"):
            lines.append("ℹ️ 次数余额已核对")
        if wheel.get("error"):
            lines += _notice_field("⚠️", "提前结束", wheel["error"])
        return lines

    # ======================== 定时任务 ========================

    def _attempts(self) -> int:
        """当日已尝试次数（首次 + 重试）；按日期缓存，跨日自动归零。"""
        today = datetime.now().strftime("%Y-%m-%d")
        state = self._attempts_today
        if not isinstance(state, dict) or state.get("date") != today:
            stored = None
            try:
                stored = self.get_data(self.RETRY_DATA_KEY)
            except Exception as e:
                logger.warning(f"癫影读取当日重试次数失败：{type(e).__name__}")
            count = 0
            if isinstance(stored, dict) and stored.get("date") == today:
                count = self._clamp_int(stored.get("count"), 0, 0, 99)
            state = {"date": today, "count": count}
            self._attempts_today = state
        return int(state["count"])

    def _save_attempts(self, state: Optional[Dict[str, Any]]) -> None:
        try:
            self.save_data(self.RETRY_DATA_KEY, state)
        except Exception as e:
            # 存储失败只影响重启后的次数延续，进程内仍按内存计数限制重试。
            logger.warning(f"癫影保存当日重试次数失败：{type(e).__name__}")

    def _bump_attempts(self) -> int:
        state = self._attempts_today
        state["count"] = int(state["count"]) + 1
        self._save_attempts(dict(state))
        return int(state["count"])

    def _reset_attempts(self) -> None:
        self._attempts_today = {"date": datetime.now().strftime("%Y-%m-%d"), "count": 0}
        self._save_attempts(None)

    def _cancel_retry(self) -> float:
        """取消待执行的延迟重试，返回原定触发时间（没有则返回 0）。"""
        self._retry_generation += 1
        pending_at, self._retry_next_at = self._retry_next_at, 0.0
        timer, self._retry_timer = self._retry_timer, None
        if timer is not None:
            timer.cancel()
        return pending_at

    def _arm_retry(self, delay_seconds: float, log: str) -> None:
        generation = self._retry_generation
        self._retry_next_at = time.time() + delay_seconds

        def _fire():
            # 已被新一轮签到、配置保存或停用取代的旧定时器不再执行。
            if generation != self._retry_generation or self._stopped:
                return
            self._retry_next_at = 0.0
            self._retry_timer = None
            self._sign_job(retrying=True)

        timer = threading.Timer(delay_seconds, _fire)
        timer.daemon = True
        self._retry_timer = timer
        timer.start()
        logger.info(log)

    def _schedule_retry(self, attempt: int, msg: str) -> bool:
        """失败后按间隔安排一次延迟重试；当日尝试（首次 + 重试）用尽即停。"""
        budget = self._retry + 1
        if self._stopped or self._retry <= 0 or attempt >= budget:
            return False
        delay_seconds = max(60, self._retry_interval * 60)
        self._cancel_retry()
        self._arm_retry(
            delay_seconds,
            f"癫影第 {attempt} 次签到失败：{msg}，{delay_seconds // 60} 分钟后重试"
            f"（当日尝试 {attempt}/{budget}）",
        )
        return True

    def _failure_is_final(self, msg: str) -> bool:
        """凭据错误、或没有邮箱密码可续期时的登录态失效：重试也无法解决。"""
        auth_dead = any(k in msg for k in ("登录已失效", "登录已被吊销", "请先登录", "未登录"))
        cred_dead = any(k in msg for k in ("邮箱或密码错误", "password_mismatch", "turnstile", "人机验证"))
        return cred_dead or (auth_dead and not self._has_password())

    def _sign_job(self, manual: bool = False, retrying: bool = False):
        """签到任务入口：定时、手动、延迟重试各执行一次尝试，同一时刻只跑一个。"""
        if self._stopped:
            logger.info("癫影签到：插件已停止，取消本次签到")
            return
        if not self._token and not self._has_password():
            logger.warning("癫影签到：未配置 Token 或邮箱密码，无法执行签到")
            return
        # 手动测试不要求「启用插件」开关
        if not manual and not self._enabled:
            return
        if not self._sign_lock.acquire(blocking=False):
            logger.info("癫影签到：已有签到任务在执行，跳过本次触发")
            return
        try:
            if not self._stopped:
                self._manual_stop.clear()
                self._wheel_stop.clear()
            self._sign_attempt(manual=manual, retrying=retrying)
        finally:
            self._sign_lock.release()

    def _sign_attempt(self, manual: bool, retrying: bool) -> None:
        budget = self._retry + 1
        if not retrying:
            # 新一轮签到取代此前安排的重试；手动触发视为重新开始，重新计数。
            self._cancel_retry()
            if manual:
                self._reset_attempts()
        attempts = self._attempts()
        if attempts >= budget:
            logger.info(f"癫影当日尝试已达 {attempts} 次上限，今日不再重试")
            return
        attempt = self._bump_attempts()
        trigger = "手动" if manual else ("重试" if retrying else "定时")
        logger.info(f"癫影自动签到开始（{trigger}，当日第 {attempt}/{budget} 次），"
                    f"模式：{'运气签' if self._mode == self.SIGN_MODE_LUCKY else '普通签'}")

        if not self._ensure_token():
            result = {
                "ok": False,
                "msg": self._last_error or "登录失败",
                "date": datetime.now().strftime("%Y-%m-%d"),
            }
        else:
            result = self._do_sign(manual=manual)
            msg = str(result.get("msg") or "")
            # 登录态失效且配了邮箱密码：立即重新登录再试一次，不必等到下一个间隔。
            auth_dead = any(k in msg for k in ("登录已失效", "登录已被吊销", "请先登录", "未登录"))
            if not result.get("ok") and auth_dead and self._has_password():
                if self._ensure_token(force=True):
                    logger.info("癫影已重新登录，重试签到")
                    result = self._do_sign(manual=manual)
                else:
                    result = {
                        "ok": False,
                        "msg": self._last_error or "重新登录失败",
                        "date": datetime.now().strftime("%Y-%m-%d"),
                    }

        if not result.get("ok"):
            msg = str(result.get("msg") or "")
            if self._failure_is_final(msg):
                result["stop_reason"] = "登录态或凭据问题，重试也无法解决"
                logger.error(f"癫影签到最终失败（{result['stop_reason']}）：{msg}")
            elif self._schedule_retry(attempt, msg):
                # 等延迟重试出最终结果再通知，避免同一次签到连发多条。
                return
            else:
                result["stop_reason"] = ("插件已停止" if self._stopped else
                                         "已设为不重试" if self._retry <= 0 else "今日重试次数已用尽")
                logger.error(f"癫影签到最终失败（{result['stop_reason']}）：{msg}")
            result["attempts"] = attempt
            if self._notify:
                self._send_notify(result)
            return

        logger.info(f"癫影签到完成：{result.get('msg')}")
        # 成功或已签到即清空当日重试预算。
        self._reset_attempts()

        if getattr(self, "_maximum_wheel", False):
            result["wheel"] = self._wheel_run()
            result["wheel_points"] = None
            wheel_date = result["wheel"].get("date") or datetime.now().strftime("%Y-%m-%d")
            if ("rate_limited" not in result["wheel"].get("error", "") and
                    "用户手动停止" not in result["wheel"].get("error", "") and
                    wheel_date == datetime.now().strftime("%Y-%m-%d")):
                try:
                    self._wheel_pace()
                    fresh = self._fetch_me()
                    raw_points = fresh.get("points") if fresh else None
                    result["wheel_points"] = (int(raw_points) if raw_points is not None and
                                              not isinstance(raw_points, bool) and int(raw_points) >= 0 else None)
                except Exception:
                    pass
                result["wheel"]["used_today"] = None
                result["wheel"]["max_plays"] = None
                try:
                    status = self._wheel_request("GET", f"{self.API_BASE}/games/status")
                    wheel = (status.get("items") or {}).get("daily_wheel") or {}
                    used, maximum = wheel.get("used_today"), wheel.get("max_plays")
                    if (isinstance(used, bool) or isinstance(maximum, bool) or
                            not isinstance(used, (int, str)) or not isinstance(maximum, (int, str)) or
                            int(used) < 0 or int(maximum) < 0):
                        raise ValueError("额度无效")
                    result["wheel"]["used_today"] = int(used)
                    result["wheel"]["max_plays"] = int(maximum)
                except Exception:
                    pass
            if wheel_date != datetime.now().strftime("%Y-%m-%d"):
                result["wheel_points"] = None
                result["wheel"]["used_today"] = None
                result["wheel"]["max_plays"] = None
            if (wheel_date == datetime.now().strftime("%Y-%m-%d") and
                    result["wheel_points"] is not None and result["wheel"].get("used_today") is not None and
                    result["wheel"].get("max_plays") is not None):
                snapshot = {"date": wheel_date, "used_today": result["wheel"]["used_today"],
                            "max_plays": result["wheel"]["max_plays"], "points": result["wheel_points"]}
                result["wheel"]["checked"] = True
                try:
                    self.save_data("dian115_wheel_last_check", snapshot)
                except Exception:
                    logger.warning("转盘结束核对快照保存失败")
        if self._notify:
            self._send_notify(result)

    def _send_notify(self, result: dict):
        # 汇总/奖品分类是派生展示；确认流水已保存，计算失败不传播至调度。
        try:
            self._send_notify_content(result)
        except Exception:
            logger.warning("癫影通知汇总暂不可用，已确认流水保留，可稍后重新查看")

    def _send_notify_content(self, result: dict):
        """发送签到结果通知"""
        if not result:
            return
        award = int(result.get("award") or 0)
        if result.get("ok") and not result.get("already"):
            mode_label = "运气签" if result.get("mode") == self.SIGN_MODE_LUCKY else "普通签"
            tier_label = self.LUCKY_TIERS.get(result.get("tier") or "", "")
            mode_line = f"🎲 {mode_label}" + (
                f"·{tier_label}"
                if tier_label and result.get("mode") == self.SIGN_MODE_LUCKY
                else ""
            )
            title = "✅ 癫影签到成功"
            text = "\n".join([
                _notice_time(),
                mode_line,
                *_notice_field("🧧", "获得", f"{'+' if award >= 0 else ''}{award}"),
                *_notice_field("💰", "余额", result.get("balance", "—")),
                *_notice_field("🔥", "连续", f"{result.get('streak', '—')} 天"),
            ])
        elif result.get("ok") and result.get("already"):
            title = "✅ 癫影今日已签到"
            text = "\n".join([
                _notice_time(),
                "✅ 今日已签到",
                *_notice_field("💰", "余额", result.get("balance", "—")),
                *_notice_field("🔥", "连续", f"{result.get('streak', '—')} 天"),
            ])
        else:
            attempts = max(int(result.get("attempts") or 1), 1)
            retry_lines = (
                _notice_field("🔁", "已重试", f"{attempts - 1} 次")
                if attempts > 1
                else _notice_field("🔁", "未自动重试", result.get("stop_reason") or "未安排")
            )
            title = "❌ 癫影签到失败"
            text = "\n".join([
                _notice_time(),
                "❌ 签到失败",
                f"原因：{_notice_fit(result.get('msg') or '未知', 11)}",
                *retry_lines,
                "⚠️ 检查Token或网络",
            ])

        pending_entries: list = []
        if result.get("wheel") is not None:
            wheel = result["wheel"]
            sign_line = (
                "✅ 今日已签到"
                if result.get("already")
                else _notice_fit(f"✅ 签到：{'+' if award >= 0 else ''}{award}")
            )
            wheel_lines = self._wheel_summary({**wheel, "error": ""})
            pending_warning: list = []
            try:
                archived = self.get_data("dian115_wheel_pending_history") or []
                if isinstance(archived, list):
                    pending_entries = [
                        item for item in archived
                        if isinstance(item, dict) and not item.get("handled") and item.get("date")
                    ]
                    dates = [str(item.get("date")) for item in pending_entries]
                    if dates:
                        latest = dates[-1]
                        pending_warning.append(
                            f"⚠️ 待核对 {latest[5:] if len(latest) >= 10 else latest}"
                        )
            except Exception:
                pending_warning.append("⚠️ 历史记录读取失败")
            points = result.get("wheel_points")
            balance_value = str(points) if points is not None else "获取失败"
            error_lines = (
                _notice_field("⚠️", "提前结束", wheel["error"])
                if wheel.get("error") else []
            )
            text = "\n".join([
                _notice_time(),
                sign_line,
                *wheel_lines,
                *pending_warning,
                *_notice_field("💰", "余额", balance_value),
                *error_lines,
            ])
        sent = False
        try:
            self.post_message(mtype=NotificationType.Plugin, title=title, text=text)
            sent = True
        except Exception as e:
            logger.error(f"癫影通知发送失败：{e}")
        if sent and pending_entries:
            self._mark_wheel_pending_handled(pending_entries)

    # ======================== 数据存储 ========================

    def _load_records(self) -> list:
        try:
            data = self.get_data("dian115_records") or []
            return data if isinstance(data, list) else []
        except Exception:
            return []

    @property
    def _records(self) -> list:
        if not hasattr(self, "__cached_records"):
            self.__cached_records = self._load_records()
        return self.__cached_records

    def _save_records(self, records: list):
        records = records[-500:]
        try:
            self.save_data("dian115_records", records)
            self.__cached_records = records
        except Exception as e:
            logger.error(f"癫影保存签到记录失败：{e}")

    def _append_record(self, record: dict):
        records = [r for r in self._records if str(r.get("date")) != str(record.get("date"))]
        records.append(record)
        self._save_records(records)

    # ======================== 页面渲染 ========================

    @staticmethod
    def get_render_mode() -> Tuple[str, Optional[str]]:
        """存在 Vue 联邦入口时启用新版页面，否则使用传统表单和页面。"""
        entry = os.path.join(os.path.dirname(__file__), "dist", "assets", "remoteEntry.js")
        return ("vue", "dist/assets") if os.path.isfile(entry) else ("vuetify", None)

    def get_page(self) -> List[dict]:
        """统计页面：账号信息 KPI + 本月签到记录"""
        if self.get_render_mode()[0] == "vue":
            return []
        records = sorted(self._records, key=lambda r: str(r.get("date")), reverse=True)
        me = None
        if self._token:
            try:
                me = self._fetch_me()
            except Exception:
                me = None

        points = (me or {}).get("points")
        streak = (me or {}).get("consecutive_signin")
        nickname = (me or {}).get("nickname")
        last_date = (me or {}).get("last_signin_date")

        total_award = sum(int(r.get("award") or 0) for r in records)
        success_days = len({r.get("date") for r in records if r.get("success")})

        def kpi(icon: str, label: str, value: str, color: str = "", note: str = "") -> dict:
            value_cls = f"text-h6 font-weight-bold text-{color}" if color else "text-h6 font-weight-bold"
            children = [
                {"component": "div", "props": {"class": "text-h5 mb-1"}, "text": icon},
                {"component": "span", "props": {
                    "class": value_cls,
                    "style": "display:block; font-size: clamp(0.8rem, 3.8vw, 1.25rem); white-space: normal; overflow-wrap: anywhere; word-break: break-all; line-height: 1.2;",
                }, "text": value},
                {"component": "span", "props": {"class": "text-caption text-medium-emphasis d-block mt-1"}, "text": label},
            ]
            if note:
                children.append({"component": "div", "props": {"class": "text-caption text-medium-emphasis"}, "text": note})
            return {
                "component": "VCard",
                "props": {"variant": "tonal", "class": "h-100"},
                "content": [
                    {"component": "VCardText", "props": {"class": "text-center pa-3"}, "content": children},
                ],
            }

        kpis = [
            ("🧑‍🚀", "账号昵称", str(nickname or "未获取"), "primary", f"邮箱：{(me or {}).get('email') or '—'}"),
            ("💰", "当前积分", f"{int(points):,}" if isinstance(points, (int, float)) and not isinstance(points, bool) else "获取失败", "info", "站点实时数据"),
            ("🔥", "连续签到", f"{int(streak):,} 天" if isinstance(streak, (int, float)) else "—", "success", f"最近签到：{last_date or '—'}"),
            ("🧧", "累计获得", f"{total_award:,}", "warning", f"本地共记录 {success_days} 天"),
        ]

        page: List[dict] = [
            {
                "component": "VRow",
                "props": {"dense": True},
                "content": [
                    {"component": "VCol", "props": {"cols": 6, "md": 6}, "content": [kpi(*kpis[0])]},
                    {"component": "VCol", "props": {"cols": 6, "md": 6}, "content": [kpi(*kpis[1])]},
                    {"component": "VCol", "props": {"cols": 6, "md": 6}, "content": [kpi(*kpis[2])]},
                    {"component": "VCol", "props": {"cols": 6, "md": 6}, "content": [kpi(*kpis[3])]},
                ],
            },
        ]

        today = datetime.now().strftime("%Y-%m-%d")
        local_ok = True
        try:
            wheel_rows = self.get_data("dian115_wheel_records")
            wheel_rows = [] if wheel_rows is None else wheel_rows
            if not isinstance(wheel_rows, list):
                raise ValueError("转盘记录格式无效")
            today_rows = [r for r in wheel_rows if isinstance(r, dict) and
                          str(r.get("date") or "")[:10] == today]
        except Exception:
            local_ok, today_rows = False, []
        state_ok = True
        try:
            latest = self.get_data("dian115_wheel_last")
            latest = {} if latest is None else latest
            if not isinstance(latest, dict):
                raise ValueError("转盘状态格式无效")
        except Exception:
            state_ok, latest = False, {}
        if not state_ok:
            wheel_note = "状态：获取失败"
        elif latest.get("uncertain"):
            wheel_note = "状态：结果待核对"
            if latest.get("date") and latest.get("date") != today:
                wheel_note += f"（{latest['date']}）"
        elif not getattr(self, "_maximum_wheel", False):
            wheel_note = "状态：未开启"
        elif latest.get("date") == today:
            wheel_note = "状态：" + str(latest.get("status") or "未抽奖")
        else:
            wheel_note = "状态：待签到后执行"

        quota = "未配置 Token" if not self._token else "获取失败"
        if self._token:
            try:
                status = self._wheel_request("GET", f"{self.API_BASE}/games/status")
                wheel = (status.get("items") or {}).get("daily_wheel") or {}
                used, maximum = wheel.get("used_today"), wheel.get("max_plays")
                if (isinstance(used, bool) or isinstance(maximum, bool) or
                        not isinstance(used, (int, str)) or not isinstance(maximum, (int, str)) or
                        int(used) < 0 or int(maximum) < 0 or
                        datetime.now().strftime("%Y-%m-%d") != today):
                    raise ValueError("站点今日额度无效")
                quota = f"{int(used)}/{int(maximum)}"
            except Exception:
                pass
        def local_total(key: str) -> Optional[int]:
            if not local_ok:
                return None
            total = 0
            for row in today_rows:
                value = row.get(key)
                if isinstance(value, bool) or not isinstance(value, (int, str)):
                    return None
                try:
                    value = int(value)
                except (ValueError, TypeError):
                    return None
                if key == "cost" and value < 0:
                    return None
                total += value
            return total

        cost, earned = local_total("cost"), local_total("points")
        prizes = Counter(str(row.get("label") or "未知") for row in today_rows)
        confirmed = f"{len(today_rows)} 次" if local_ok else "获取失败"
        wheel_lines = [wheel_note, f"站点今日已用：{quota}", f"本地已确认：{confirmed}",
                       f"今日消耗：{str(cost) + ' 积分' if cost is not None else '获取失败'}",
                       f"积分奖励：{f'{earned:+d}' if earned is not None else '获取失败'}"]
        if prizes:
            wheel_lines.extend(["🎁 中奖汇总：", *(f"• {name} ×{count}" for name, count in prizes.items())])
        else:
            wheel_lines.append("暂无本地中奖记录" if local_ok else "本地中奖记录：获取失败")
        if latest.get("uncertain"):
            latest_date = latest.get("date")
            if isinstance(latest_date, str) and latest_date < today:
                wheel_lines.append("历史结果待核对，不影响今日额度")
            elif latest.get("blocked") or latest.get("rejected"):
                wheel_lines.append("先前抽奖结果待核对，需先只读核对后恢复")
            else:
                wheel_lines.append("未知请求预留一次额度，不补抽该次，其余名额继续执行")
        try:
            archived = self.get_data("dian115_wheel_pending_history") or []
            if not isinstance(archived, list):
                raise ValueError("历史待核对记录无效")
            archived_dates = [
                str(item.get("date")) for item in archived
                if isinstance(item, dict) and not item.get("handled") and item.get("date")
            ]
            if archived_dates:
                wheel_lines.append("历史待核对（" + "、".join(archived_dates[-3:]) + "），不影响今日额度")
        except Exception:
            wheel_lines.append("历史待核对记录：获取失败")
        wheel_title = "🎡 今日转盘"
        if datetime.now().strftime("%Y-%m-%d") != today:
            wheel_title = f"🎡 转盘记录（{today}）"
            wheel_lines[1] = "站点今日已用：获取失败"
            wheel_lines.append("查询期间日期已切换，请刷新查看今日数据")
        page.append({"component": "VRow", "content": [{"component": "VCol", "props": {"cols": 12}, "content": [
            {"component": "VCard", "props": {"variant": "tonal"}, "content": [
                {"component": "VCardTitle", "text": wheel_title},
                {"component": "VCardText", "props": {"style": "overflow-wrap:anywhere"}, "content": [
                    {"component": "div", "text": line} for line in wheel_lines
                ]},
            ]},
        ]}]})

        # ---- 签到记录 ----
        rows = []
        for idx, r in enumerate(records[:30], start=1):
            ok = bool(r.get("success"))
            already = bool(r.get("already"))
            status = "已签到" if already else ("成功" if ok else "失败")
            status_color = "success" if (ok and not already) else ("info" if already else "error")
            mode = "运气签" if r.get("mode") == self.SIGN_MODE_LUCKY else "普通签"
            tier = self.LUCKY_TIERS.get(r.get("tier") or "", "")
            award = int(r.get("award") or 0)
            award_text = f"{'+' if award > 0 else ''}{award}"
            rows.append([
                (str(idx), "text-body-2 text-medium-emphasis"),
                (str(r.get("date") or "—"), "text-body-2"),
                (str(r.get("time") or ""), "text-body-2 text-center"),
                (mode + (f" · {tier}" if tier else ""), "text-body-2 text-center"),
                (award_text, f"text-body-2 font-weight-bold text-center text-{'success' if award > 0 else ('error' if award < 0 else 'medium-emphasis')}"),
                (str(r.get("balance") if r.get("balance") is not None else "—"), "text-body-2 text-center"),
                (status, f"text-body-2 text-center text-{status_color}"),
            ])

        header_cells = [
            ("#", "text-caption text-medium-emphasis"),
            ("日期", "text-caption text-medium-emphasis"),
            ("时间", "text-caption text-center text-medium-emphasis"),
            ("模式", "text-caption text-center text-medium-emphasis"),
            ("积分", "text-caption text-center text-medium-emphasis"),
            ("余额", "text-caption text-center text-medium-emphasis"),
            ("状态", "text-caption text-center text-medium-emphasis"),
        ]

        table_content = [
            {
                "component": "VTable",
                "props": {"density": "comfortable"},
                "content": [
                    {"component": "thead", "content": [
                        {"component": "tr", "content": [
                            {"component": "th", "props": {"class": c}, "text": t} for t, c in header_cells
                        ]},
                    ]},
                    {"component": "tbody", "content": [
                        {"component": "tr", "content": [
                            {"component": "td", "props": {"class": c}, "text": t} for t, c in row
                        ]} for row in rows
                    ]},
                ],
            },
        ] if rows else [
            {"component": "VAlert", "props": {"type": "info", "variant": "tonal", "text": "暂无签到记录，等待首次签到后生成"}},
        ]

        page.append({
            "component": "VRow",
            "content": [
                {"component": "VCol", "props": {"cols": 12}, "content": [
                    {"component": "VCard", "props": {"variant": "tonal"}, "content": [
                        {"component": "VCardTitle", "text": "📋 签到记录（最近 30 条）"},
                        {"component": "VCardText", "props": {"class": "pa-2"}, "content": table_content},
                    ]},
                ]},
            ],
        })

        return page

    # ======================== 表单 ========================

    def get_form(self) -> Tuple[List[dict], Dict[str, Any]]:
        from .config_form import build_form
        return build_form()
