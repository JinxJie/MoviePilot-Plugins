"""
NodeSeek 论坛签到插件 - MoviePilot V3

功能：
- 每日定时自动签到（curl_cffi 模拟 Chrome 指纹过 Cloudflare）
- 鸡腿收益统计与签到历史记录
- 签到成功 / 失败 / Cookie 失效消息通知
- 手动签到命令与 API

说明：
NodeSeek 使用 Cloudflare 防护，纯 requests 的 TLS 指纹会被拦截（403），
本插件优先使用 curl_cffi 的浏览器指纹模拟，未安装时回退 requests 并提示。
"""

import random
import re
import time
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from app.sdk.config import settings
from app.sdk.logging import logger
from app.schemas.types import EventType, MessageType as NotificationType
from apscheduler.schedulers.background import BackgroundScheduler
from apscheduler.triggers.cron import CronTrigger

from app.sdk.plugin import _PluginBase
from app.sdk.browser import launch_browser_context

try:
    from .yescaptcha import YesCaptchaSolver, YesCaptchaSolverError
except Exception:
    YesCaptchaSolver = None
    YesCaptchaSolverError = Exception

try:
    from curl_cffi import requests as curl_requests
    HAS_CURL_CFFI = True
except Exception:
    curl_requests = None  # type: ignore
    HAS_CURL_CFFI = False


class NodeSeek(_PluginBase):
    """
    NodeSeek 论坛签到插件
    """

    # 插件元信息
    plugin_name = "NodeSeek签到·焕新版"
    plugin_desc = "NodeSeek 论坛每日自动签到 · Vue 两页工作台 · 鸡腿收益统计、签到记录与消息通知"
    plugin_icon = "https://raw.githubusercontent.com/JinxJie/MoviePilot-Plugins/main/icons/nodeseekv3.png?h=7758cca1"
    plugin_version = "3.1.0"
    plugin_author = "JinxJie"
    author_url = "https://github.com/JinxJie"
    plugin_config_prefix = "nodeseek_"
    plugin_order = 0
    auth_level = 2

    # ======================== 常量定义 ========================

    # NodeSeek 签到 API（POST）
    SIGN_API = "https://www.nodeseek.com/api/attendance"

    # curl_cffi 指纹回退链：老目标优先（容器里中年版本会接受 chrome124 名但 TLS 仍旧，WAF 照拦）
    IMPERSONATE_CHAIN = [
        "chrome110", "chrome107", "chrome104", "chrome101",
        "chrome99", "edge101", "safari15_5", "chrome124",
    ]

    # 与 chrome110 指纹对齐，不要写 136 头去配泛化 impersonate="chrome"
    DEFAULT_UA = (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/110.0.0.0 Safari/537.36"
    )

    # 完整浏览器请求头（缺 Origin/Referer/Sec-Fetch 会被 WAF 拦截）
    # 不手写 Content-Length / Accept-Encoding，交给 curl_cffi
    SIGN_HEADERS = {
        "Accept": "application/json, text/plain, */*",
        "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.8",
        "Content-Type": "application/json",
        "Origin": "https://www.nodeseek.com",
        "Referer": "https://www.nodeseek.com/board",
        "Sec-CH-UA": '"Chromium";v="110", "Not A(Brand";v="24", "Google Chrome";v="110"',
        "Sec-CH-UA-Mobile": "?0",
        "Sec-CH-UA-Platform": '"Windows"',
        "Sec-Fetch-Dest": "empty",
        "Sec-Fetch-Mode": "cors",
        "Sec-Fetch-Site": "same-origin",
        "User-Agent": DEFAULT_UA,
    }

    # ======================== 初始化 ========================

    def __init__(self):
        super().__init__()
        self._enabled = False
        self._onlyonce = False
        self._cookie = ""
        self._cron = "30 0 * * *"          # 默认每天 00:30（刷新后可抢前排排名）
        self._notify = True
        self._use_proxy = True
        self._ns_random = False
        self._cookie_first = True
        self._accounts = ""
        self._solver_type = "yescaptcha"
        self._client_key = ""
        self._api_base_url = ""
        self._auto_save_cookie = True
        self._running = False
        self._last_login_error = ""

    def init_plugin(self, config: dict = None):
        """
        初始化插件配置
        """
        if config:
            self._enabled = config.get("enabled", False)
            self._onlyonce = config.get("onlyonce", False)
            self._cookie = self._normalise_cookie(config.get("cookie"))
            self._cron = config.get("cron") or "30 0 * * *"
            self._notify = config.get("notify", True)
            self._use_proxy = True if config.get("use_proxy") is None else bool(config.get("use_proxy"))
            self._ns_random = config.get("ns_random", False)
            self._cookie_first = config.get("cookie_first", True)
            self._accounts = (config.get("accounts") or "").strip()
            self._solver_type = (config.get("solver_type") or "yescaptcha").strip().lower()
            self._client_key = (config.get("client_key") or "").strip()
            self._api_base_url = (config.get("api_base_url") or "").strip()
            self._auto_save_cookie = config.get("auto_save_cookie", True)

        # 立即运行一次（一次性开关，运行后自动复位）
        if self._onlyonce:
            scheduler = BackgroundScheduler(timezone=settings.TZ)
            logger.info("NodeSeek 自动签到：立即运行一次")
            scheduler.add_job(
                func=self._do_sign,
                trigger="date",
                run_date=datetime.now() + timedelta(seconds=3),
                name="NodeSeek 立即签到",
                kwargs={"source": "once"},
            )
            scheduler.start()
            # 关闭一次性开关
            self._onlyonce = False
            self.__update_config()

        if not HAS_CURL_CFFI:
            logger.warning(
                "NodeSeek 自动签到：未检测到 curl_cffi，将回退 requests 发送请求，"
                "可能被 Cloudflare 拦截（403），建议安装 curl_cffi"
            )

    def __update_config(self):
        """保存配置（用于一次性开关自动复位）"""
        try:
            self.update_config(
                {
                    "enabled": self._enabled,
                    "onlyonce": self._onlyonce,
                    "cookie": self._cookie,
                    "cron": self._cron,
                    "notify": self._notify,
                    "use_proxy": self._use_proxy,
                    "ns_random": self._ns_random,
                    "cookie_first": self._cookie_first,
                    "accounts": self._accounts,
                    "solver_type": self._solver_type,
                    "client_key": self._client_key,
                    "api_base_url": self._api_base_url,
                    "auto_save_cookie": self._auto_save_cookie,
                }
            )
        except Exception as e:
            logger.error(f"保存配置失败：{e}")

    def get_state(self) -> bool:
        """获取插件启用状态"""
        return self._enabled

    # ======================== 命令 / API ========================

    def get_command(self) -> List[Dict[str, Any]]:
        """注册命令（供消息平台调用）"""
        return [
            {
                "cmd": "/nodeseek",
                "event": EventType.PluginAction,
                "desc": "NodeSeek 立即签到",
                "category": "站点",
                "data": {
                    "action": "nodeseek_sign"
                },
            }
        ]

    def get_api(self) -> List[Dict[str, Any]]:
        """注册 API 路由"""
        return [
            {
                "path": "/sign",
                "summary": "立即执行签到",
                "description": "手动触发一次 NodeSeek 签到",
                "endpoint": self._api_sign,
                "methods": ["POST"],
            },
            {
                "path": "/records",
                "summary": "获取签到记录",
                "description": "获取最近签到历史记录",
                "endpoint": self._api_records,
                "methods": ["GET"],
            },
            {
                "path": "/workbench",
                "summary": "读取签到工作台缓存",
                "description": "只读返回 NodeSeek 本地签到状态与历史记录，不访问站点",
                "endpoint": self._api_workbench,
                "methods": ["GET"],
                "auth": "bear",
            },
        ]

    def get_form(self) -> Tuple[List[dict], Dict[str, Any]]:
        """返回插件配置表单"""
        from .config_form import build_form
        return build_form()

    @staticmethod
    def get_render_mode() -> Tuple[str, str]:
        """有联邦构建产物时使用 Vue 工作台，否则回退原生 Vuetify 页面。"""
        if (Path(__file__).parent / "dist" / "assets" / "remoteEntry.js").is_file():
            return "vue", "dist/assets"
        return "vuetify", ""

    def get_page(self) -> List[dict]:
        """统计页面：签到概况 KPI + 最近签到记录"""
        records = self._load_records()

        # ---- 汇总统计 ----
        today = datetime.now().strftime("%Y-%m-%d")
        this_month = today[:7]
        success_records = [r for r in records if r.get("success")]
        total_days = len({str(r.get("date") or "")[:10] for r in success_records})
        total_beans = sum(int(r.get("gain", 0) or 0) for r in success_records)
        month_days = len({str(r.get("date") or "")[:10] for r in success_records if str(r.get("date") or "").startswith(this_month)})

        # 最近一次签到状态
        last_status = "—"
        last_status_color = "secondary"
        last_note = "暂无记录"
        if records:
            last = records[-1]
            last_status = "成功" if last.get("success") else ("已签到" if last.get("already") else "失败")
            last_status_color = "success" if last.get("success") else ("info" if last.get("already") else "error")
            last_note = f"{(last.get('date') or '—')} {(last.get('time') or '')}".strip()
        else:
            last_status = "—"
            last_note = "暂无记录"

        # 今日已签到标记
        today_signed = any(
            (r.get("success") or r.get("already"))
            and str(r.get("date") or "")[:10] == today
            for r in records
        )

        # ---- KPI 卡 ----
        def kpi_card(icon: str, label: str, value: str, value_color: str = "", note: str = "") -> dict:
            value_cls = f"text-h6 font-weight-bold text-{value_color}" if value_color else "text-h6 font-weight-bold"
            children = [
                {"component": "div", "props": {"class": "text-h5 mb-1"}, "text": icon},
                {"component": "span", "props": {
                    "class": value_cls,
                    "style": "display:block; font-size: clamp(0.8rem, 3.8vw, 1.25rem); white-space: normal; overflow-wrap: anywhere; word-break: break-all; line-height: 1.2;",
                }, "text": value},
                {"component": "span", "props": {"class": "text-caption text-medium-emphasis d-block mt-1"}, "text": label},
            ]
            if note:
                children.append({"component": "div", "props": {"class": "text-caption text-medium-emphasis", "style": "white-space: normal; overflow-wrap: anywhere;"}, "text": note})
            return {
                "component": "VCard",
                "props": {"variant": "flat", "elevation": 2, "class": "h-100 rounded-lg"},
                "content": [
                    {"component": "VCardText", "props": {"class": "text-center pa-3"}, "content": children},
                ],
            }

        # ---- 签到记录表 ----
        def run_tr(cells: List[tuple], head: bool = False) -> dict:
            return {
                "component": "tr",
                "content": [
                    {"component": "th" if head else "td", "props": {"class": cls}, "text": text}
                    for text, cls in cells
                ],
            }

        run_columns = [
            ("日期", "text-body-2 text-start ps-3 text-no-wrap"),
            ("时间", "text-body-2 text-center text-no-wrap"),
            ("结果", "text-body-2 text-center text-no-wrap"),
            ("鸡腿", "text-body-2 text-center text-no-wrap"),
            ("余额", "text-body-2 text-center text-no-wrap"),
            ("说明", "text-body-2 text-start text-truncate"),
        ]
        run_table = {
            "component": "VTable",
            "props": {"hover": True, "density": "compact", "class": "run-records-table", "style": "min-width: 680px;"},
            "content": [
                {"component": "thead", "content": [run_tr(run_columns, head=True)]},
                {"component": "tbody", "content": []},
            ],
        }
        for r in reversed(records[-12:]):
            ok = r.get("success")
            result_txt = "✅ 成功" if ok else ("ℹ️ 已签" if r.get("already") else "❌ 失败")
            result_cls = "text-success" if ok else ("text-info" if r.get("already") else "text-error")
            gain = int(r.get("gain", 0) or 0)
            run_table["content"][1]["content"].append(run_tr([
                (str(r.get("date", "—")), "text-body-2 text-start ps-3 text-no-wrap"),
                (str(r.get("time", "—")), "text-body-2 text-center text-no-wrap"),
                (result_txt, f"text-body-2 font-weight-bold text-center text-no-wrap {result_cls}"),
                (f"+{gain:,}" if gain > 0 else "—", "text-body-2 text-center text-no-wrap text-success"),
                (f"{int(r.get('current', 0) or 0):,}" if r.get("current") else "—", "text-body-2 text-center text-no-wrap"),
                (str(r.get("message", "—"))[:40], "text-body-2 text-start text-truncate text-medium-emphasis"),
            ]))

        page = [
            {
                "component": "VRow",
                "content": [
                    {
                        "component": "VCol", "props": {"cols": 12}, "content": [
                            {
                                "component": "VCard", "props": {"variant": "flat", "elevation": 2, "class": "h-100 rounded-lg"}, "content": [
                                    {"component": "VCardTitle", "text": "🗓️ 签到概况"},
                                    {"component": "VCardSubtitle", "text": "持续记录每一次签到结果与收益"},
                                    {"component": "VCardText", "props": {"class": "pa-2"}, "content": [
                                        {"component": "VRow", "props": {"dense": True}, "content": [
                                            {"component": "VCol", "props": {"cols": 6}, "content": [
                                                kpi_card("🗓️", "累计签到", f"{total_days:,}", "info", "历史成功签到天数"),
                                            ]},
                                            {"component": "VCol", "props": {"cols": 6}, "content": [
                                                kpi_card("🍗", "累计鸡腿", f"{total_beans:,}", "success", "签到累计收益"),
                                            ]},
                                            {"component": "VCol", "props": {"cols": 6}, "content": [
                                                kpi_card("📅", "本月签到", f"{month_days:,}", "", "当月成功签到天数"),
                                            ]},
                                            {"component": "VCol", "props": {"cols": 6}, "content": [
                                                kpi_card("📌", "最近签到", last_status, last_status_color, last_note),
                                            ]},
                                        ]},
                                        {"component": "div", "props": {"class": "text-caption text-medium-emphasis mt-2"},
                                         "text": f"⏰ 今日状态：{'✅ 已签到' if today_signed else '⏳ 尚未签到'}　·　⏲ 定时任务：每日 {self._cron}"},
                                    ]},
                                ]
                            }
                        ]
                    },
                ],
            },
            {
                "component": "VRow",
                "content": [
                    {
                        "component": "VCol", "props": {"cols": 12}, "content": [
                            {
                                "component": "VCard", "props": {"variant": "flat", "elevation": 2, "class": "rounded-lg"}, "content": [
                                    {"component": "VCardTitle", "text": "📋 签到记录"},
                                    {"component": "VCardSubtitle", "text": "最近 12 次运行明细"},
                                    {"component": "VCardText", "props": {"class": "pa-0 overflow-x-auto"}, "content": [run_table]},
                                ]
                            }
                        ]
                    },
                ],
            },
        ]
        return page

    def get_service(self) -> List[Dict[str, Any]]:
        """注册定时服务（兼容旧版调度）"""
        if self._enabled and self._cookie:
            return [
                {
                    "id": "nodeseek_sign",
                    "name": "NodeSeek 每日签到",
                    "trigger": CronTrigger.from_crontab(self._cron),
                    "func": self._sign_job,
                    "kwargs": {},
                }
            ]
        return []

    def stop_service(self):
        """停止服务"""
        pass

    # ======================== 核心逻辑 ========================

    def _sign_job(self):
        """定时签到任务入口，固定等待约 1 分钟，降低固定时刻请求特征。"""
        if self._running:
            logger.warning("NodeSeek 签到任务正在运行，跳过本次")
            return
        delay = random.randint(50, 70)
        logger.info("NodeSeek 签到：定时任务已触发，约 %d 秒后开始", delay)
        time.sleep(delay)
        self._running = True
        try:
            self._do_sign(source="cron")
        finally:
            self._running = False

    def _do_sign(self, source: str = "cron") -> dict:
        """
        执行签到
        """
        ts = datetime.now()
        date = ts.strftime("%Y-%m-%d")
        clock = ts.strftime("%H:%M:%S")

        result: Dict[str, Any] = {
            "success": False,
            "already": False,
            "cookie_invalid": False,
            "message": "",
            "gain": 0,
            "current": 0,
        }

        if not self._cookie:
            if self._cookie_first and self._refresh_cookie_if_needed():
                logger.info("NodeSeek：当前无 Cookie，已通过干净浏览器取得新 Cookie")
            else:
                result["message"] = "未配置 Cookie，且未能通过账号密码刷新"
                logger.error(f"NodeSeek 签到失败：{result['message']}")
                self._notify_result(result, date, clock)
                return result

        proxies = self._get_proxies()
        sign_url = self.SIGN_API + ("?random=true" if self._ns_random else "")
        logger.info("NodeSeek 签到模式：%s", "随机 1~11 鸡腿" if self._ns_random else "固定 5 鸡腿")
        names = [k for k, _ in self._parse_cookie_pairs(self._cookie)]
        if names:
            logger.info("NodeSeek 签到：Cookie 字段：%s", ",".join(names))
        try:
            response = self._request_attendance(sign_url, self._cookie, proxies)
        except Exception as e:
            result["message"] = f"请求失败：{str(e)}"
            logger.error(f"NodeSeek 签到请求出错：{e}")
            self._notify_result(result, date, clock)
            return result

        # curl_cffi 会丢弃 session 以避免 CF JS 挑战；若 API 因此找不到用户，
        # 先由真实浏览器携带完整 Cookie（含 session）重试，浏览器可处理 JS 挑战。
        result.update(self._parse_response(response))
        if result["cookie_invalid"]:
            try:
                logger.info("NodeSeek：接口未识别无 session 请求，改用浏览器携带完整 Cookie 重试")
                browser_response = self._browser_sign(sign_url, self._cookie)
                browser_result = self._parse_response(browser_response)
                if browser_result["success"] or browser_result["already"] or not browser_result["cookie_invalid"]:
                    result = browser_result
            except Exception as e:
                logger.warning("NodeSeek：浏览器 Cookie 重试失败：%s", e)

        # 浏览器仍确认登录态无效时，才使用备用账号密码刷新 Cookie 并重试一次。
        if result["cookie_invalid"] and self._cookie_first:
            if self._refresh_cookie_if_needed():
                logger.info("NodeSeek：新 Cookie 已取得，重试签到一次")
                response = self._request_attendance(sign_url, self._cookie, proxies)
                result = {"success": False, "already": False, "cookie_invalid": False, "message": "", "gain": 0, "current": 0}
                result.update(self._parse_response(response))
            elif self._last_login_error:
                result["cookie_invalid"] = False
                result["message"] = f"Cookie 无效；备用登录失败：{self._last_login_error}"
        logger.info(
            f"NodeSeek 签到结果：success={result['success']} already={result['already']} "
            f"cookie_invalid={result['cookie_invalid']} message={result['message']}"
        )

        # 记录历史
        self._save_record({
            "date": date,
            "time": clock,
            "success": result["success"],
            "already": result["already"],
            "gain": result["gain"],
            "current": result["current"],
            "message": result["message"],
            "source": source,
        })

        # 通知
        self._notify_result(result, date, clock)
        return result

    def _parse_response(self, response) -> dict:
        """
        解析签到响应
        """
        result = {"success": False, "already": False, "cookie_invalid": False, "message": "", "gain": 0, "current": 0}
        status = getattr(response, "status_code", None)
        ct = (response.headers.get("Content-Type") or "").lower()

        # 非 JSON（Cloudflare 挑战页 / WAF 拦截）——这不是 Cookie 失效，不要触发账密登录
        if "application/json" not in ct:
            text = (response.text or "")[:500]
            if "Just a moment" in text or "cf-challenge" in text or "challenge-platform" in text:
                result["message"] = "Cloudflare JS 挑战未通过（Cookie 含 session 字段时常见）"
            elif "high risk action" in text:
                result["message"] = "风控拦截（high risk action）"
            elif status == 403:
                result["message"] = "被服务器拦截（HTTP 403 HTML），多半是出口 IP / 指纹，不是 Cookie"
            else:
                result["message"] = f"非 JSON 响应（HTTP {status}）"
            return result

        try:
            data = response.json()
        except Exception:
            result["message"] = f"JSON 解析失败（HTTP {status}）"
            return result

        if not isinstance(data, dict):
            result["message"] = f"未知响应格式（HTTP {status}）"
            return result

        msg = str(data.get("message") or "")
        result["message"] = msg

        # 签到成功
        if data.get("success") is True:
            result["success"] = True
            result["gain"] = int(data.get("gain") or 0)
            result["current"] = int(data.get("current") or 0)
            if not result["gain"]:
                result["gain"] = self._extract_number(msg)
            return result

        # Cookie 失效优先于“鸡腿”文案判断
        if "USER NOT FOUND" in msg or data.get("status") == 404:
            result["cookie_invalid"] = True
            result["message"] = "USER NOT FOUND — Cookie 已失效，请更新"
            return result

        # 今日已签到
        if "已完成签到" in msg or "已签到" in msg or "鸡腿" in msg:
            result["already"] = True
            return result

        return result

    def _parse_accounts(self) -> list[dict]:
        """解析账号密码，每行支持 用户名----密码 / 用户名:密码。"""
        accounts = []
        for line in (self._accounts or "").splitlines():
            line = line.strip()
            if not line:
                continue
            for sep in ("----", "：", ":", "|", "\t"):
                if sep in line:
                    user, password = (x.strip() for x in line.split(sep, 1))
                    if user and password:
                        accounts.append((user, password))
                    break
        return accounts

    def _solve_turnstile(self, sitekey: str = "") -> str:
        """使用配置的验证码服务获取当前登录页 Turnstile token。"""
        if not self._client_key:
            raise RuntimeError("未配置验证码服务 API 密钥；备用登录不可用")
        if YesCaptchaSolver is None:
            raise RuntimeError("solver 依赖不可用；请重新安装插件依赖")
        base = self._api_base_url
        if not base:
            base = "https://api.2captcha.com" if self._solver_type in ("2captcha", "twocaptcha") else "https://api.yescaptcha.com"
        solver = YesCaptchaSolver(api_base_url=base, client_key=self._client_key, proxies=self._get_proxies(), soft_id=None if self._solver_type in ("2captcha", "twocaptcha") else "62709")
        token = solver.solve(url="https://www.nodeseek.com/signIn.html", sitekey=sitekey or "0x4AAAAAAAaNy7leGjewpVyR", user_agent=self.DEFAULT_UA)
        if not token:
            raise RuntimeError("验证码服务未返回 token")
        return token

    def _browser_sign(self, url: str, cookie: str):
        """在浏览器上下文中执行签到，用于过 Cloudflare JS 挑战。"""

        class _Resp:
            def __init__(self, status_code: int, content_type: str, text: str):
                self.status_code = status_code
                self.headers = {"Content-Type": content_type or "text/html"}
                self.text = text or ""

            def json(self):
                import json
                return json.loads(self.text)

        context = page = None
        try:
            logger.info("NodeSeek：使用 MoviePilot V3 浏览器上下文执行签到（过 JS 挑战）")
            context = launch_browser_context(headless=True, **self._browser_launch_kwargs())
            page = context.new_page()
            page.goto("https://www.nodeseek.com/", timeout=60000)
            try:
                page.wait_for_load_state("networkidle", timeout=30000)
            except Exception:
                pass
            cookies = []
            skipped = []
            for name, value in self._parse_cookie_pairs(cookie):
                # 浏览器能够执行 Cloudflare JavaScript；这里必须保留 session，
                # 因为它可能是 NodeSeek 识别当前登录用户所需的会话字段。
                cookies.append({
                    "name": name,
                    "value": value,
                    "domain": ".nodeseek.com",
                    "path": "/",
                })
            if skipped:
                logger.info("NodeSeek：浏览器签到忽略 Cookie 字段：%s", ",".join(skipped))
            if cookies:
                context.add_cookies(cookies)
            result = page.evaluate(
                """
                async (url) => {
                  const r = await fetch(url, {
                    method: 'POST',
                    credentials: 'include',
                    headers: {
                      'Accept': 'application/json, text/plain, */*',
                      'Content-Type': 'application/json',
                      'Origin': 'https://www.nodeseek.com',
                      'Referer': 'https://www.nodeseek.com/board'
                    },
                    body: ''
                  });
                  let text = '';
                  try { text = await r.text(); } catch (e) { text = ''; }
                  return {
                    status: r.status,
                    ct: r.headers.get('content-type') || '',
                    text
                  };
                }
                """,
                url,
            ) or {}
            names = []
            browser_pairs = []
            for item in (context.cookies() or []):
                name, value, domain = item.get("name"), item.get("value"), item.get("domain", "")
                if name and value and "nodeseek.com" in domain:
                    names.append(name)
                    browser_pairs.append((name, value))
            if names:
                logger.info("NodeSeek：浏览器签到后 Cookie 字段：%s", ",".join(names))
            # 浏览器可能刷新 session / pjwt / smac；持久化业务会话，
            # 但绝不让只有 cf_clearance 的结果覆盖原登录 Cookie。
            auth_names = {"session", "pjwt", "smac", "nodeseek.com"}
            if self._auto_save_cookie and any(name.lower() in auth_names for name, _ in browser_pairs):
                refreshed = self._normalise_cookie("; ".join(f"{name}={value}" for name, value in browser_pairs))
                if refreshed and refreshed != self._cookie:
                    self._cookie = refreshed
                    self.__update_config()
                    logger.info("NodeSeek：浏览器会话 Cookie 已自动写回插件配置")
            return _Resp(int(result.get("status") or 0), result.get("ct") or "", result.get("text") or "")
        finally:
            try:
                if page:
                    page.close()
            finally:
                if context:
                    context.close()

    def _browser_login(self, user: str, password: str) -> str:
        """在 V3 托管浏览器上下文中登录，返回新业务 Cookie。"""
        context = page = None
        try:
            logger.info("NodeSeek：Cookie 失效，使用 MoviePilot V3 托管浏览器上下文登录")
            context = launch_browser_context(headless=True, **self._browser_launch_kwargs())
            page = context.new_page()
            page.goto("https://www.nodeseek.com/signIn.html", wait_until="domcontentloaded", timeout=60000)
            try:
                page.wait_for_load_state("networkidle", timeout=60000)
            except Exception:
                pass
            sitekey = page.evaluate("""
                () => {
                  const el = document.querySelector('[data-sitekey], .cf-turnstile');
                  return el ? (el.getAttribute('data-sitekey') || '') : '';
                }
            """) or ""
            token = self._solve_turnstile(str(sitekey))
            result = page.evaluate("""
            async ({token, username, password}) => {
              const out = {};
              let pre = null;
              try {
                const u = performance.getEntriesByType('resource').map(x => x.name).find(x => /\\/assets\\/preLogin-[^/]*\\.js/.test(x));
                if (u) pre = await import(u);
              } catch (e) { out.error = 'preLogin unavailable'; }
              let headers = {};
              try { if (pre && pre.g) headers = await pre.g(); } catch (e) { out.error = 'integrity header failed'; }
              const r = await fetch('/api/account/signIn', {method:'POST', credentials:'include', headers:Object.assign({'Content-Type':'application/json','x-captcha-token':token,'x-captcha-source':'turnstile'}, headers), body:JSON.stringify({username,password})});
              out.status = r.status; try { out.body = await r.json(); } catch (e) { out.body = {}; }
              return out;
            }
            """, {"token": token, "username": user, "password": password}) or {}
            body = result.get("body") or {}
            if not body.get("success"):
                raise RuntimeError(f"账密登录失败（HTTP {result.get('status', 0)}）")
            pairs = {}
            for item in (context.cookies() or []):
                name, value, domain = item.get("name"), item.get("value"), item.get("domain", "")
                if name and "nodeseek.com" in domain:
                    pairs[name] = value
            if not pairs:
                raise RuntimeError("登录成功但未取得 NodeSeek Cookie")
            cookie = "; ".join(f"{k}={v}" for k, v in pairs.items())
            logger.info("NodeSeek：干净浏览器登录成功，已取得新 Cookie 字段：%s", ",".join(pairs.keys()))
            return cookie
        finally:
            try:
                if page:
                    page.close()
            finally:
                if context:
                    context.close()

    def _refresh_cookie_if_needed(self) -> bool:
        """Cookie 失效后逐个尝试账号刷新并写回配置。"""
        self._last_login_error = ""
        accounts = self._parse_accounts()
        if not accounts:
            self._last_login_error = "未配置账号密码"
            logger.warning("NodeSeek：Cookie 已失效，但未配置账号密码")
            return False
        for user, password in accounts:
            try:
                new_cookie = self._browser_login(user, password)
                self._cookie = self._normalise_cookie(new_cookie)
                if not self._parse_cookie_pairs(self._cookie):
                    raise RuntimeError("登录成功但 Cookie 格式为空")
                if self._auto_save_cookie:
                    self.__update_config()
                    logger.info("NodeSeek：新 Cookie 已写回插件配置")
                return True
            except Exception as e:
                self._last_login_error = str(e)
                logger.error("NodeSeek：账号 %s 自动登录刷新 Cookie 失败：%s", user, e)
        logger.error("NodeSeek：所有备用账号均登录失败（%d 个）", len(accounts))
        return False

    def _browser_launch_kwargs(self) -> dict:
        """将 MoviePilot 系统代理传给浏览器上下文。"""
        proxy = self._system_proxy()
        if not proxy:
            return {}
        return {"proxy": {"server": proxy}}

    @staticmethod
    def _normalise_cookie(raw: Any) -> str:
        """规范化配置 Cookie，兼容整段 Cookie、Cookie: 前缀和单值粘贴。"""
        value = str(raw or "").strip().strip('"').strip("'")
        if value.lower().startswith("cookie:"):
            value = value.split(":", 1)[1].strip()
        pairs = NodeSeek._parse_cookie_pairs(value)
        if not pairs:
            return value
        return "; ".join(f"{name}={item}" for name, item in pairs)

    @staticmethod
    def _parse_cookie_pairs(raw: str) -> list:
        """解析 Cookie；同时兼容只粘贴 nodeseek.com 的 Cookie 值。"""
        raw = (raw or "").strip()
        if raw.lower().startswith("cookie:"):
            raw = raw.split(":", 1)[1].strip()
        # 只有形如 name=value 的首段才按整段 Cookie 解析；Cookie 值本身也可能含 '='。
        first = raw.split(";", 1)[0].strip()
        if not re.match(r"^[A-Za-z_][A-Za-z0-9_.-]*\s*=", first):
            return [("nodeseek.com", raw)]
        pairs = []
        for part in raw.split(";"):
            part = part.strip()
            if not part or "=" not in part:
                continue
            name, value = part.split("=", 1)
            name, value = name.strip(), value.strip()
            if name and value:
                pairs.append((name, value))
        return pairs

    def _is_cf_challenge(self, response) -> bool:
        ct = (getattr(response, "headers", {}) or {}).get("Content-Type") or ""
        if "application/json" in ct.lower():
            return False
        text = (getattr(response, "text", None) or "")[:800]
        return "Just a moment" in text or "cf-challenge" in text or "challenge-platform" in text

    def _request_attendance(self, url: str, cookie: str, proxies=None, timeout: int = 30):
        """
        签到请求：
        1) curl_cffi Session 先 GET 首页再 POST
        2) 过滤会触发 Cloudflare JS 挑战的 session Cookie
        3) 仍遇到挑战页时改走浏览器上下文
        """
        resp = self._smart_post(url, cookie, proxies=proxies, timeout=timeout)
        if self._is_cf_challenge(resp):
            logger.warning("NodeSeek 签到：curl_cffi 遇到 Cloudflare JS 挑战，改用浏览器上下文")
            return self._browser_sign(url, cookie)
        return resp

    def _pick_impersonate(self) -> str:
        """选一个当前 curl_cffi 支持的指纹，老目标优先。"""
        if not HAS_CURL_CFFI or not curl_requests:
            raise RuntimeError("curl_cffi 未安装")
        last_err = None
        for target in self.IMPERSONATE_CHAIN:
            try:
                sess = curl_requests.Session(impersonate=target)
                sess.close()
                return target
            except Exception as e:
                last_err = e
                continue
        raise RuntimeError(f"curl_cffi 无可用浏览器指纹：{last_err}")

    def _smart_post(self, url: str, cookie: str, proxies=None, timeout: int = 30):
        """
        curl_cffi Session：先 GET 首页预热，再 POST 签到。
        业务 Cookie 走 cookie jar，不手写 Cookie 头。
        """
        if HAS_CURL_CFFI and curl_requests:
            target = self._pick_impersonate()
            logger.info(f"NodeSeek 签到：使用 curl_cffi 发送请求（浏览器指纹：{target}）")
            sess = curl_requests.Session(impersonate=target, timeout=timeout)
            if proxies:
                sess.proxies = proxies
            sess.get(
                "https://www.nodeseek.com/",
                headers={
                    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
                    "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.8",
                    "User-Agent": self.DEFAULT_UA,
                },
            )
            headers = dict(self.SIGN_HEADERS)
            skipped = []
            kept = []
            for name, value in self._parse_cookie_pairs(cookie):
                if name.lower() == "session":
                    skipped.append(name)
                    continue
                kept.append(name)
                try:
                    sess.cookies.set(name, value, domain=".nodeseek.com", path="/")
                except Exception:
                    sess.cookies.set(name, value)
            if skipped:
                logger.info("NodeSeek 签到：已忽略会触发 Cloudflare 挑战的 Cookie 字段：%s", ",".join(skipped))
            if kept:
                logger.info("NodeSeek 签到：实际发送 Cookie 字段：%s", ",".join(kept))
            resp = sess.post(url, headers=headers, data=b"")
            ct = (resp.headers.get("Content-Type") or "").lower()
            if resp.status_code in (400, 403) and "application/json" not in ct:
                logger.warning(f"curl_cffi {target} 响应异常：HTTP {resp.status_code} {ct}")
            return resp

        import requests
        logger.warning("NodeSeek 签到：未安装 curl_cffi，使用 requests 兜底（可能被 Cloudflare 拦截）")
        headers = dict(self.SIGN_HEADERS)
        kept_pairs = [(n, v) for n, v in self._parse_cookie_pairs(cookie) if n.lower() != "session"]
        if kept_pairs:
            headers["Cookie"] = "; ".join(f"{n}={v}" for n, v in kept_pairs)
        resp = requests.post(url, headers=headers, data=b"", proxies=proxies, timeout=timeout)
        ct = (resp.headers.get("Content-Type") or "").lower()
        if resp.status_code in (400, 403) and "application/json" not in ct:
            raise Exception(f"requests 被拦截：HTTP {resp.status_code}（建议安装 curl_cffi）")
        return resp

    @staticmethod
    def _system_proxy() -> str:
        """读取 MoviePilot 系统代理：PROXY.host / 字符串 / 字典 / 环境变量。"""
        try:
            configured = getattr(settings, "PROXY", None)
            host = getattr(configured, "host", None)
            if host:
                return str(host).strip()
            if isinstance(configured, str) and configured.strip():
                return configured.strip()
            if isinstance(configured, dict):
                for key in ("https", "http", "proxy", "all", "host"):
                    value = configured.get(key)
                    if isinstance(value, str) and value.strip():
                        return value.strip()
        except Exception as e:
            logger.debug(f"NodeSeek 读取系统代理失败：{e}")
        import os
        return (os.environ.get("PROXY_HOST") or os.environ.get("https_proxy") or
                os.environ.get("HTTPS_PROXY") or "").split(",")[0].strip() or ""

    def _get_proxies(self):
        """获取并规范化系统代理。"""
        if not self._use_proxy:
            logger.info("NodeSeek 签到：未使用系统代理（直连）")
            return None
        proxy = self._system_proxy()
        if not proxy:
            logger.warning("已启用系统代理，但 MoviePilot 未配置代理服务器，将直连")
            return None
        logger.info(f"NodeSeek 签到：使用系统代理：{proxy}")
        return {"http": proxy, "https": proxy}

    # ======================== 数据存储 ========================

    def _load_records(self) -> List[dict]:
        """加载签到历史"""
        try:
            data = self.get_data("nodeseek_data") or {}
            return data.get("records", []) or []
        except Exception:
            return []

    def _save_record(self, record: dict):
        """保存一条签到记录（最多保留 365 条）"""
        try:
            data = self.get_data("nodeseek_data") or {}
            records = data.get("records", []) or []
            records.append(record)
            records = records[-365:]
            data["records"] = records
            self.save_data("nodeseek_data", data)
        except Exception as e:
            logger.error(f"保存签到记录失败：{e}")

    # ======================== 通知 ========================

    def _notify_result(self, result: dict, date: str, clock: str):
        """按结果类型发送通知"""
        if not self._notify:
            return
        if result["success"]:
            gain = int(result.get("gain", 0) or 0)
            current = int(result.get("current", 0) or 0)
            lines = [
                f"✅ NodeSeek 签到成功",
                "",
                f"🍗 获得 +{gain:,} 鸡腿" if gain > 0 else "🍗 签到成功",
            ]
            if current:
                lines.append(f"💰 当前 {current:,} 鸡腿")
            self._send_notification(self._format_notification("NodeSeek 自动签到", "\n".join(lines)))
        elif result["already"]:
            self._send_notification(self._format_notification(
                "NodeSeek 自动签到", "ℹ️ 今日已签到过，明天再来\n\n💬 " + (result.get("message") or "已完成签到")
            ))
        else:
            if result["cookie_invalid"]:
                body = "⚠️ Cookie 已失效（USER NOT FOUND）\n\n请重新获取 Cookie 后更新插件配置"
            else:
                body = f"❌ 签到失败\n\n{result.get('message') or '未知错误'}"
            self._send_notification(self._format_notification("NodeSeek 自动签到", body))

    def _format_notification(self, title: str, body: str) -> str:
        """统一通知格式：时间戳 + 标题 + 正文"""
        ts = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        body = (body or "").strip()
        if body:
            return f"🕒 {ts}\n{title}\n\n{body}"
        return f"🕒 {ts}\n{title}"

    def _send_notification(self, message: str):
        """通过 MoviePilot 通知系统发送消息"""
        try:
            self.post_message(
                mtype=NotificationType.Plugin,
                title="NodeSeek 自动签到",
                text=message,
            )
        except Exception as e:
            logger.error(f"发送通知失败：{e}")

    # ======================== 工具函数 ========================

    @staticmethod
    def _extract_number(text: str) -> int:
        """从文本中提取第一个数字"""
        if not text:
            return 0
        m = re.search(r"-?\d+(?:,\d+)*", text.replace(",", ""))
        return int(m.group()) if m else 0

    # ======================== API 端点 ========================

    def _api_sign(self) -> dict:
        """API：手动触发签到"""
        if self._running:
            return {"code": 0, "message": "签到任务正在运行中", "data": {}}
        result = self._do_sign(source="api")
        return {
            "code": 1 if result["success"] or result["already"] else 0,
            "message": result.get("message") or "",
            "data": {
                "success": result["success"],
                "already": result["already"],
                "gain": result.get("gain", 0),
                "current": result.get("current", 0),
                "cookie_invalid": result.get("cookie_invalid", False),
            },
        }

    def _api_records(self) -> dict:
        """API：获取最近签到记录"""
        records = self._load_records()
        return {
            "code": 1,
            "message": "success",
            "data": list(reversed(records[-30:])),
        }

    def _api_workbench(self) -> dict:
        """API：只读返回本地缓存的签到状态，不访问 NodeSeek 或返回凭证。"""
        records = [item for item in self._load_records() if isinstance(item, dict)]
        now = datetime.now()
        today = now.strftime("%Y-%m-%d")
        month = now.strftime("%Y-%m")
        successful = [record for record in records if record.get("success")]

        def number(value: Any) -> int:
            """历史记录可能缺字段或存了非数字；统一成整数，0 仍是有效数据。"""
            try:
                return int(value or 0)
            except (TypeError, ValueError):
                return 0

        success_days = {
            str(record.get("date") or "")[:10]
            for record in successful
            if record.get("date")
        }
        month_days = {
            str(record.get("date") or "")[:10]
            for record in successful
            if str(record.get("date") or "").startswith(month)
        }
        today_signed = any(
            (record.get("success") or record.get("already"))
            and str(record.get("date") or "")[:10] == today
            for record in records
        )
        last = records[-1] if records else {}
        last_status = (
            "签到成功" if last.get("success")
            else "已签到" if last.get("already")
            else "签到失败" if last
            else "尚未执行"
        )
        last_tone = (
            "success" if last.get("success") or last.get("already")
            else "error" if last
            else "grey"
        )
        total_gain = sum(number(record.get("gain")) for record in successful)
        total_current = number(last.get("current")) if last else 0
        ready = bool(self._cookie or (self._accounts and self._client_key))
        updated_at = (
            f"{last.get('date', '')} {last.get('time', '')}".strip()
            if last else ""
        )
        overview = [
            {"label": "累计签到", "value": str(len(success_days))},
            {"label": "累计鸡腿", "value": f"{total_gain:,}"},
            {"label": "当前鸡腿", "value": f"{total_current:,}" if last else "—"},
            {"label": "本月签到", "value": str(len(month_days))},
            {"label": "今日状态", "value": "已签到" if today_signed else "未签到"},
            {"label": "最近结果", "value": str(last.get("message") or last_status) if last else "—"},
        ]
        recent_records = list(reversed(records[-10:]))
        recent = {
            "headers": ["日期", "结果", "鸡腿收益", "当前鸡腿"],
            "rows": [
                [
                    str(record.get("date") or "—"),
                    "签到成功" if record.get("success") else "已签到" if record.get("already") else "签到失败",
                    f"+{number(record.get('gain')):,}" if record.get("success") else "—",
                    f"{number(record.get('current')):,}",
                ]
                for record in recent_records
            ],
        }
        forum = {
            "key": "nodeseek",
            "title": "NodeSeek",
            "icon": "🍗",
            "enabled": self._enabled,
            "ready": ready,
            "running": self._running,
            "cron": self._cron,
            "today": "已签到" if today_signed else "未签到",
            "status": "执行中…" if self._running else last_status,
            "tone": "warning" if self._running else last_tone,
            "updated_at": updated_at,
            "overview": overview,
            "recent": recent,
        }
        safe_records = [
            {
                "forum": "NodeSeek",
                "time": f"{record.get('date') or ''} {record.get('time') or ''}".strip(),
                "status": "success" if record.get("success") else "already" if record.get("already") else "failed",
                "message": str(record.get("message") or ""),
                "reward": f"+{number(record.get('gain')):,}" if record.get("success") else "",
                "points": f"{number(record.get('current')):,}",
                "streak": "",
            }
            for record in reversed(records[-300:])
        ]
        return {
            "enabled": self._enabled,
            "updated_at": updated_at,
            "forums": [forum],
            "records": safe_records,
        }
