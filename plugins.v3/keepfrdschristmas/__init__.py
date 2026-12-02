"""PT@KEEPFRDS 圣诞礼盒自动领取插件。"""

from __future__ import annotations

import logging
import re
import threading
from datetime import datetime, time as datetime_time, timezone
from email.utils import parsedate_to_datetime
from html.parser import HTMLParser
from http.cookies import SimpleCookie
from typing import Any
from zoneinfo import ZoneInfo

from apscheduler.triggers.cron import CronTrigger

from app.db.oper.site import SiteOper
from app.schemas.types import MessageType
from app.sdk.network import RequestUtils
from app.sdk.plugin import _PluginBase

logger = logging.getLogger(__name__)

SITE_DOMAIN = "pt.keepfrds.com"
BASE_URL = "https://pt.keepfrds.com"
CALENDAR_URL = f"{BASE_URL}/christmas.php"
SITE_TIMEZONE = ZoneInfo("Asia/Shanghai")
DEFAULT_RUN_TIME = "00:05"
REQUEST_TIMEOUT = 15


class _CalendarParser(HTMLParser):
    """提取日历当天表单及礼盒结果，不解析或执行页面脚本。"""

    def __init__(self) -> None:
        """初始化日历字段收集器。"""
        super().__init__(convert_charrefs=True)
        self.calendar_found = False
        self.server_timestamp: int | None = None
        self.today_day: int | None = None
        self.today_text: list[str] = []
        self.note_day: int | None = None
        self.reward_text: list[str] = []
        self.prompt_text: list[str] = []
        self._in_today_form = False
        self._text_target: str | None = None

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        """读取日历、当天表单和已打开礼盒的语义标记。"""
        values = dict(attrs)
        classes = set((values.get("class") or "").split())
        if tag == "main" and values.get("id") == "christmas":
            self.calendar_found = True
            try:
                self.server_timestamp = int(values.get("data-now") or "")
            except (TypeError, ValueError):
                self.server_timestamp = None
        elif tag == "form" and "christmas-door-today" in classes:
            self._in_today_form = True
        elif tag == "input" and self._in_today_form and values.get("name") == "day":
            try:
                self.today_day = int(values.get("value") or "")
            except (TypeError, ValueError):
                self.today_day = None
        elif tag == "dialog" and values.get("id") == "christmas-note":
            try:
                self.note_day = int(values.get("data-day") or "")
            except (TypeError, ValueError):
                self.note_day = None
        elif tag == "p" and "christmas-reward" in classes:
            self._text_target = "reward"
        elif tag == "p" and "christmas-prompt" in classes:
            self._text_target = "prompt"

    def handle_endtag(self, tag: str) -> None:
        """结束当前字段收集范围。"""
        if tag == "form":
            self._in_today_form = False
        elif tag == "p":
            self._text_target = None

    def handle_data(self, data: str) -> None:
        """收集当天门、魔力奖励和提示词的可见文本。"""
        if self._in_today_form:
            self.today_text.append(data)
        if self._text_target == "reward":
            self.reward_text.append(data)
        elif self._text_target == "prompt":
            self.prompt_text.append(data)

    def result(self) -> dict[str, Any]:
        """返回规范化后的页面字段。"""
        reward_text = " ".join(" ".join(self.reward_text).split())
        amount_match = re.search(r"([\d,]+)\s*魔力", reward_text)
        try:
            reward = int(amount_match.group(1).replace(",", "")) if amount_match else None
        except (TypeError, ValueError):
            reward = None
        return {
            "calendar_found": self.calendar_found,
            "server_timestamp": self.server_timestamp,
            "today_day": self.today_day,
            "today_text": " ".join(" ".join(self.today_text).split()),
            "note_day": self.note_day,
            "reward": reward,
            "prompt": " ".join(" ".join(self.prompt_text).split()),
            "reward_confirmed": "已领取" in reward_text,
        }


class KeepfrdsChristmas(_PluginBase):
    """按北京时间自动打开 PT@KEEPFRDS 当日圣诞礼盒并通知结果。"""

    plugin_name = "KEEPFRDS 圣诞礼盒"
    plugin_desc = "每日按北京时间检查 PT@KEEPFRDS 站点日历；仅当站点显示当天礼盒时领取并通知魔力奖励与提示词。"
    plugin_icon = "https://raw.githubusercontent.com/JinxJie/MoviePilot-Plugins/main/icons/keepfrdschristmas.svg"
    plugin_version = "3.0.0"
    plugin_author = "JinxJie"
    author_url = "https://github.com/JinxJie"
    plugin_config_prefix = "keepfrdschristmas_"
    plugin_order = 50
    auth_level = 2

    def __init__(self) -> None:
        """创建调度状态与并发保护。"""
        super().__init__()
        self._enabled = False
        self._run_time = DEFAULT_RUN_TIME
        self._stopped = threading.Event()
        self._run_lock = threading.Lock()

    def init_plugin(self, config: dict | None = None) -> None:
        """读取启用开关和北京时间运行时刻。"""
        config = config or {}
        self._enabled = bool(config.get("enabled", False))
        self._run_time = self._normalize_run_time(config.get("run_time"))
        self._stopped = threading.Event()

    @staticmethod
    def _normalize_run_time(value: Any) -> str:
        """校验设置页提供的 HH:MM 时间，非法值回退到默认时刻。"""
        try:
            parsed = datetime_time.fromisoformat(str(value or ""))
            if parsed.tzinfo is not None or parsed.second or parsed.microsecond:
                raise ValueError
            return parsed.strftime("%H:%M")
        except (TypeError, ValueError):
            logger.warning("KEEPFRDS 圣诞礼盒运行时刻无效，回退至 %s", DEFAULT_RUN_TIME)
            return DEFAULT_RUN_TIME

    def get_state(self) -> bool:
        """返回插件是否启用。"""
        return self._enabled

    def get_service(self) -> list[dict[str, Any]]:
        """注册每日检查站点日历的北京时间任务。"""
        if not self._enabled:
            return []
        parsed = datetime_time.fromisoformat(self._run_time)
        trigger = CronTrigger(
            minute=parsed.minute,
            hour=parsed.hour,
            timezone=SITE_TIMEZONE,
        )
        return [{
            "id": "KeepfrdsChristmas",
            "name": "KEEPFRDS 圣诞礼盒",
            "trigger": trigger,
            "func": self._run_daily,
            "kwargs": {"coalesce": True, "max_instances": 1, "misfire_grace_time": 3600},
        }]

    def _resolve_cookie(self) -> str:
        """从 MoviePilot 站点管理精确读取目标站点 Cookie。"""
        site = SiteOper().get_by_domain(SITE_DOMAIN)
        cookie = str(getattr(site, "cookie", "") or "").strip()
        if "\r" in cookie or "\n" in cookie:
            return ""
        return cookie

    @staticmethod
    def _parse_calendar(content: str) -> dict[str, Any]:
        """解析站点服务端渲染的日历状态与礼盒内容。"""
        parser = _CalendarParser()
        parser.feed(content)
        parser.close()
        return parser.result()

    @staticmethod
    def _merge_response_cookies(cookie: str, response: Any) -> str:
        """合并日历读取响应中轮换的同站 Cookie，不记录凭据。"""
        jar = SimpleCookie()
        try:
            jar.load(cookie.removeprefix("Cookie:").strip())
        except Exception:
            return cookie
        values = {name: item.value for name, item in jar.items()}
        try:
            values.update(response.cookies.get_dict())
        except Exception:
            pass
        if not values:
            return cookie
        return "; ".join(f"{name}={value}" for name, value in values.items())

    @staticmethod
    def _request(cookie: str, params: dict[str, Any] | None = None) -> Any:
        """以单次无重定向请求读取页面，避免对领取 GET 自动重发。"""
        client = RequestUtils(
            headers={
                "User-Agent": (
                    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                    "AppleWebKit/537.36 (KHTML, like Gecko) "
                    "Chrome/131.0.0.0 Safari/537.36"
                ),
                "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
                "Accept-Language": "zh-CN,zh;q=0.9",
                "Referer": CALENDAR_URL,
            },
            cookies=cookie,
            timeout=REQUEST_TIMEOUT,
            verify=True,
        )
        try:
            return client.get_res(
                CALENDAR_URL,
                params=params,
                allow_redirects=False,
                raise_exception=True,
            )
        finally:
            client.close()

    @staticmethod
    def _response_error(response: Any) -> str | None:
        """检查 HTTP 状态，禁止跟随登录跳转或将错误页当成领取结果。"""
        status = getattr(response, "status_code", 0)
        if 300 <= status < 400:
            location = str(getattr(response, "headers", {}).get("Location", ""))
            if "login" in location.lower():
                return "站点登录 Cookie 已失效，请更新 MoviePilot 站点管理中的 Cookie。"
            return "站点返回了未跟随的跳转，领取状态无法确认。"
        if status in (401, 403):
            return "站点拒绝了请求，请检查 MoviePilot 站点管理中的 Cookie。"
        if status != 200:
            return f"站点返回 HTTP {status}，未确认礼盒状态。"
        return None

    @staticmethod
    def _close_response(response: Any) -> None:
        """尽力关闭响应连接。"""
        close = getattr(response, "close", None)
        if callable(close):
            close()

    def _notify(self, title: str, text: str) -> None:
        """发送 MoviePilot 插件通知；通知异常不改变领取结果。"""
        try:
            self.post_message(
                mtype=MessageType.Plugin,
                title=title,
                text=text,
                link=CALENDAR_URL,
            )
        except Exception as error:
            logger.warning("KEEPFRDS 圣诞礼盒通知发送失败（%s）", type(error).__name__)

    def _save_result(self, result: dict[str, Any]) -> None:
        """持久化当日状态，便于重启后避免重复领取。"""
        try:
            self.save_data("last_result", result)
        except Exception as error:
            logger.warning("KEEPFRDS 圣诞礼盒结果保存失败（%s）", type(error).__name__)

    def _notify_result(self, result: dict[str, Any], *, persist: bool = True) -> None:
        """持久化并通知已确认、已领取或结果不确定的状态。"""
        if persist:
            self._save_result(result)
        day = result.get("day")
        date_text = f"12 月 {day} 日" if day else "今日"
        state = result.get("state")
        if state == "claimed":
            title = f"KEEPFRDS 圣诞礼盒：{date_text}已领取"
            lines = [f"礼盒奖励：+{result['reward']:,} 魔力"]
            if result.get("prompt"):
                lines.extend(["", "提示词：", result["prompt"]])
            body = "\n".join(lines)
        elif state == "already_opened":
            title = f"KEEPFRDS 圣诞礼盒：{date_text}已打开"
            lines = ["该礼盒此前已打开，本次没有重复领取。"]
            if result.get("reward") is not None:
                lines.append(f"礼盒奖励：+{result['reward']:,} 魔力")
            if result.get("prompt"):
                lines.extend(["", "提示词：", result["prompt"]])
            body = "\n".join(lines)
        elif state == "uncertain":
            title = f"KEEPFRDS 圣诞礼盒：{date_text}结果待核对"
            body = str(result.get("message") or "领取响应无法确认。为避免重复领取，请人工查看站点页面。")
        else:
            title = "KEEPFRDS 圣诞礼盒运行失败"
            body = str(result.get("message") or "本次未能确认礼盒状态。")
        self._notify(title, body)

    @staticmethod
    def _page_date(page: dict[str, Any]) -> datetime.date | None:
        """根据站点日历提供的时间戳计算北京时间日期。"""
        timestamp = page.get("server_timestamp")
        if not isinstance(timestamp, int):
            return None
        try:
            return datetime.fromtimestamp(timestamp, tz=timezone.utc).astimezone(SITE_TIMEZONE).date()
        except (OverflowError, OSError, ValueError):
            return None

    @staticmethod
    def _gift_details(page: dict[str, Any], day: int) -> dict[str, Any] | None:
        """仅接受与当天匹配且带领取确认、奖励和提示词的礼盒详情。"""
        if page.get("note_day") != day or not page.get("reward_confirmed"):
            return None
        reward = page.get("reward")
        prompt = str(page.get("prompt") or "").strip()
        if not isinstance(reward, int) or not prompt:
            return None
        return {"reward": reward, "prompt": prompt}

    def _failure(self, message: str, site_date: str | None = None, day: int | None = None) -> bool:
        """通知无需提交或未确认的运行失败。"""
        previous = self.get_data("last_result")
        preserve_previous = (
            isinstance(previous, dict)
            and previous.get("state") in ("pending", "claimed", "already_opened", "uncertain")
            and (site_date is None or previous.get("date") == site_date)
        )
        self._notify_result({
            "date": site_date,
            "day": day,
            "state": "error",
            "message": message,
        }, persist=not preserve_previous)
        return False

    def _run_daily(self) -> bool:
        """读取当天礼盒状态；仅对明确未打开的礼盒发送一次 GET。"""
        if not self._enabled or self._stopped.is_set():
            return False
        if not self._run_lock.acquire(blocking=False):
            logger.info("KEEPFRDS 圣诞礼盒任务已有实例运行，本次跳过")
            return False
        try:
            return self._run_locked()
        finally:
            self._run_lock.release()

    def _run_locked(self) -> bool:
        """在单实例锁内执行日历读取、领取和结果核验。"""
        try:
            cookie = self._resolve_cookie()
        except Exception as error:
            logger.warning("KEEPFRDS 圣诞礼盒读取站点 Cookie 失败（%s）", type(error).__name__)
            return self._failure("读取 MoviePilot 站点管理配置失败，请检查站点设置。")
        if not cookie:
            return self._failure(
                f"未找到 {SITE_DOMAIN} 的站点登录 Cookie；请先在 MoviePilot 站点管理中配置该站点。"
            )

        try:
            response = self._request(cookie)
        except Exception as error:
            logger.warning("KEEPFRDS 圣诞礼盒读取日历失败（%s）", type(error).__name__)
            return self._failure("读取活动日历失败；本次没有发送领取请求。")
        if response is None:
            return self._failure("读取活动日历失败；本次没有发送领取请求。")
        try:
            error_text = self._response_error(response)
            if error_text:
                return self._failure(error_text)
            page = self._parse_calendar(str(getattr(response, "text", "") or ""))
            cookie = self._merge_response_cookies(cookie, response)
        finally:
            self._close_response(response)

        if not page.get("calendar_found"):
            return self._failure("未识别到圣诞礼盒日历；页面结构可能已变更，本次没有提交领取。")
        site_date_value = self._page_date(page)
        if site_date_value is None:
            return self._failure("无法读取站点活动时间，本次没有提交领取。")
        site_date = site_date_value.isoformat()
        day = page.get("today_day")
        if day != site_date_value.day:
            return self._failure("站点日历未显示与站点日期匹配的当天礼盒；本次没有提交领取。", site_date)

        previous = self.get_data("last_result")
        if isinstance(previous, dict) and previous.get("date") == site_date:
            if previous.get("state") in ("claimed", "already_opened", "uncertain"):
                return previous.get("state") != "uncertain"

        opened = "已打开" in str(page.get("today_text") or "")
        if opened:
            details = self._gift_details(page, day) or {}
            self._notify_result({
                "date": site_date,
                "day": day,
                "state": "already_opened",
                **details,
            })
            return True

        if isinstance(previous, dict) and previous.get("date") == site_date and previous.get("state") == "pending":
            self._notify_result({
                "date": site_date,
                "day": day,
                "state": "uncertain",
                "message": "上次领取请求结果不确定，日历仍未显示已打开。为避免重复提交，请人工核对站点页面。",
            })
            return False

        pending = {"date": site_date, "day": day, "state": "pending"}
        try:
            self.save_data("last_result", pending)
            if self.get_data("last_result") != pending:
                return self._failure("无法保存防重复状态，因此本次没有提交领取。", site_date, day)
        except Exception as error:
            logger.warning("KEEPFRDS 圣诞礼盒无法保存防重复状态（%s）", type(error).__name__)
            return self._failure("无法保存防重复状态，因此本次没有提交领取。", site_date, day)
        if self._stopped.is_set():
            self.save_data("last_result", {"date": site_date, "day": day, "state": "cancelled"})
            return False

        try:
            claim_response = self._request(cookie, params={"day": day})
        except Exception as error:
            logger.warning("KEEPFRDS 圣诞礼盒领取请求结果不确定（%s）", type(error).__name__)
            return self._notify_uncertain(site_date, day, "领取请求未能确认响应；为避免重复提交，请人工查看活动页。")
        if claim_response is None:
            return self._notify_uncertain(site_date, day, "领取请求没有可核对的响应；为避免重复提交，请人工查看活动页。")
        try:
            error_text = self._response_error(claim_response)
            if error_text:
                return self._notify_uncertain(site_date, day, error_text)
            result_page = self._parse_calendar(str(getattr(claim_response, "text", "") or ""))
        finally:
            self._close_response(claim_response)

        details = self._gift_details(result_page, day)
        if details is None:
            return self._notify_uncertain(
                site_date,
                day,
                "领取响应未包含可确认的奖励内容；为避免重复提交，请人工查看活动页。",
            )
        self._notify_result({
            "date": site_date,
            "day": day,
            "state": "claimed",
            **details,
        })
        return True

    def _notify_uncertain(self, site_date: str, day: int, message: str) -> bool:
        """持久化结果不明状态，阻止当日再次提交领取请求。"""
        self._notify_result({
            "date": site_date,
            "day": day,
            "state": "uncertain",
            "message": message,
        })
        return False

    def get_command(self) -> list[dict[str, Any]]:
        """当前插件不注册远程命令。"""
        return []

    def get_api(self) -> list[dict[str, Any]]:
        """当前插件不注册后端 API。"""
        return []

    def get_form(self) -> tuple[list[dict[str, Any]], dict[str, Any]]:
        """返回插件启用开关与北京时间运行时刻配置。"""
        def field(component: str, model: str, label: str, **props: Any) -> dict[str, Any]:
            return {"component": component, "props": {"model": model, "label": label, **props}}

        return ([{
            "component": "VForm",
            "content": [
                field("VSwitch", "enabled", "启用圣诞礼盒自动领取"),
                field(
                    "VTextField",
                    "run_time",
                    "运行时间（北京时间）",
                    type="time",
                    hint="默认每天 00:05 检查站点日历；仅在站点显示当天礼盒时领取。",
                    **{"persistent-hint": True},
                ),
                {
                    "component": "VAlert",
                    "props": {
                        "type": "info",
                        "variant": "tonal",
                        "text": (
                            f"请先在 MoviePilot 站点管理中配置 {SITE_DOMAIN} 的 Cookie。"
                            "插件只对当天未打开的礼盒发送一次请求；结果不确定时不会自动重发。"
                        ),
                    },
                },
            ],
        }], {"enabled": False, "run_time": DEFAULT_RUN_TIME})

    def get_page(self) -> list[dict[str, Any]]:
        """展示十二月礼盒日历和最近一次任务状态。"""
        result = self.get_data("last_result")
        result = result if isinstance(result, dict) else {}
        try:
            result_date = datetime.fromisoformat(str(result.get("date") or "")).date()
        except ValueError:
            result_date = datetime.now(SITE_TIMEZONE).date()
        if result_date.month != 12:
            result_date = datetime.now(SITE_TIMEZONE).date()

        result_day = result.get("day")
        if not isinstance(result_day, int) or not 1 <= result_day <= 24:
            result_day = result_date.day if result_date.month == 12 and 1 <= result_date.day <= 24 else None
        result_state = str(result.get("state") or "")
        state_details = {
            "claimed": ("🎁", "已打开", "success"),
            "already_opened": ("🎁", "已打开", "success"),
            "pending": ("⏳", "待确认", "warning"),
            "uncertain": ("⚠️", "待核对", "warning"),
            "error": ("!", "运行失败", "error"),
            "cancelled": ("—", "已取消", "secondary"),
        }
        status = state_details.get(result_state)
        if result_day is None or status is None:
            result_day = None

        cells = []
        for day in range(1, 25):
            is_result = day == result_day
            cell_content = [
                {"component": "div", "props": {"class": "text-h6 font-weight-bold"}, "text": f"{day:02d}"},
            ]
            if is_result and status:
                icon, label, _ = status
                cell_content.extend([
                    {"component": "div", "props": {"class": "text-body-2"}, "text": f"{icon} {label}"},
                ])
                if result_state in ("claimed", "already_opened") and result.get("reward") is not None:
                    cell_content.append({
                        "component": "div",
                        "props": {"class": "text-caption text-no-wrap"},
                        "text": f"+{result['reward']:,} 魔力",
                    })
            cells.append({
                "component": "VCol",
                "props": {"cols": 4, "sm": 3, "md": 2, "class": "pa-1"},
                "content": [{
                    "component": "VCard",
                    "props": {
                        "variant": "outlined",
                        "class": "text-center fill-height",
                        "style": "min-height:88px;display:flex;align-items:center;justify-content:center",
                        **({"color": status[2]} if is_result and status else {}),
                    },
                    "content": [{"component": "VCardText", "props": {"class": "pa-2"}, "content": cell_content}],
                }],
            })

        latest = "尚无可对应到日历的运行记录。"
        if result_day is not None and status:
            latest = f"最近结果：12 月 {result_day} 日 · {status[1]}"
            if result.get("message"):
                latest += f" · {result['message']}"

        return [
            {"component": "VCard", "props": {"variant": "tonal", "class": "mb-3"}, "content": [
                {"component": "VCardTitle", "text": "🎄 十二月礼盒"},
                {"component": "VCardText", "text": "12 月 1–24 日每天一个礼盒。仅标记插件已记录的日期；空白日期表示状态未知。"},
                {"component": "VAlert", "props": {"type": "info", "variant": "tonal", "density": "compact", "text": latest}},
                {"component": "VCardText", "props": {"class": "pa-2"}, "content": [
                    {"component": "VRow", "props": {"class": "ma-0"}, "content": cells},
                ]},
            ]},
        ]

    def stop_service(self) -> bool:
        """停止调度后等待在途同步请求结束。"""
        self._stopped.set()
        acquired = self._run_lock.acquire(timeout=20)
        if not acquired:
            logger.warning("KEEPFRDS 圣诞礼盒停止服务等待任务超时")
            return False
        self._run_lock.release()
        return True
