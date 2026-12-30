# ruff: noqa
"""Depth Studio（dstudio.me）签到后自动抽取每日魔力转盘。"""

from __future__ import annotations

import re
from typing import Any
from urllib.parse import urljoin, urlparse

from app.sdk.config import settings
from app.sdk.network import RequestUtils
from lxml import etree

from ...redaction import redact_sensitive_text
from ..compat import CommentedMap, secure_url, under_challenge
from ..result import has_login_evidence, has_login_form, has_signin_evidence, visible_html
from . import _ISiteSigninHandler

_DEFAULT_BROWSER_UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)
_HTML_ACCEPT = "text/html,application/xhtml+xml,application/xml;q=0.9,image/avif,image/webp,*/*;q=0.8"


class DepthStudio(_ISiteSigninHandler):
    """NexusPHP 站点：GET attendance.php 签到，成功后 POST magic-wheel.php 抽奖。"""

    site_url = "dstudio.me"

    @classmethod
    def match(cls, url: str) -> bool:
        raw = str(url or "").strip()
        host = (urlparse(raw if "//" in raw else f"//{raw}").hostname or "").lower()
        return host == cls.site_url or host.endswith("." + cls.site_url)

    def signin(self, site_info: CommentedMap) -> tuple[bool, str]:
        site_url = secure_url(str(site_info.get("url") or ""))
        cookie = str(site_info.get("cookie") or "").strip()
        if not site_url or not cookie:
            return False, "签到失败，未配置 HTTPS 站点地址或Cookie"
        ua = str(site_info.get("ua") or "").strip() or _DEFAULT_BROWSER_UA
        attendance_url = site_url if "attendance.php" in site_url else urljoin(site_url, "attendance.php")
        page, error = self._get_page(site_info, attendance_url, ua=ua, referer=site_url)
        if error:
            return False, f"签到失败，{error}"
        if has_login_form(page):
            return False, "签到失败，Cookie已失效"
        if not has_login_evidence(page):
            return False, "签到失败，未识别到登录状态"
        if not has_signin_evidence(page):
            return False, "签到失败，未确认签到结果"
        wheel = self._wheel(site_info, site_url, ua)
        return True, f"签到成功；{wheel}"

    def _wheel(self, site_info: CommentedMap, site_url: str, ua: str) -> str:
        wheel_url = urljoin(site_url, "magic-wheel.php")
        attendance_url = urljoin(site_url, "attendance.php")
        page, error = self._get_page(site_info, wheel_url, ua=ua, referer=attendance_url, for_wheel=True)
        if error:
            return f"魔力转盘失败：{error}"
        phase, document = self._phase(page)
        if phase == "won":
            return self._already_drawn(document)
        if phase != "ready":
            return self._unknown_phase(page, phase)
        return self._draw(site_info, wheel_url, ua, document, allow_refresh=True)

    def _draw(
        self,
        site_info: CommentedMap,
        wheel_url: str,
        ua: str,
        document: Any,
        *,
        allow_refresh: bool,
    ) -> str:
        action, fields = self._form_fields(document)
        if not action:
            return "魔力转盘失败：未找到抽奖表单"
        draw_url = urljoin(wheel_url, action)
        parsed = urlparse(draw_url)
        headers = {
            "Accept": "application/json",
            "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.8",
            "Content-Type": "application/x-www-form-urlencoded; charset=UTF-8",
            "Origin": f"{parsed.scheme}://{parsed.netloc}",
            "Referer": wheel_url,
            "User-Agent": ua,
        }
        try:
            response = self._client(site_info, headers=headers).post_res(
                url=draw_url, data=fields, allow_redirects=False
            )
        except Exception as error:  # noqa: BLE001
            return f"魔力转盘失败：{redact_sensitive_text(error)}"
        if response is None:
            return "魔力转盘失败：无法访问站点"
        status = int(getattr(response, "status_code", 0) or 0)
        data = self._json(response)
        error_text = str(data.get("error") or data.get("message") or "").strip()
        slot = data.get("slot")
        if 200 <= status < 300 and isinstance(slot, int) and not isinstance(slot, bool) and 0 <= slot < 8:
            label = str(data.get("label") or "").strip() or "奖励"
            return f"魔力转盘抽中 {label}"
        if error_text:
            if self._is_already(error_text):
                return "魔力转盘今日已抽"
            if self._is_locked(error_text):
                return "魔力转盘未解锁（需先签到）"
            if allow_refresh and ("过期" in error_text or "刷新" in error_text):
                return self._refresh_and_draw(site_info, wheel_url, ua, error_text)
            return f"魔力转盘失败：{error_text}"
        if status in (301, 302, 303, 307, 308):
            return "魔力转盘失败：Cookie已失效"
        if status in (401, 403):
            return "魔力转盘失败：Cookie已失效或无权访问"
        if status:
            return f"魔力转盘失败：状态码：{status}"
        return "魔力转盘失败：未返回可确认的结果"

    def _refresh_and_draw(
        self,
        site_info: CommentedMap,
        wheel_url: str,
        ua: str,
        error_text: str,
    ) -> str:
        """抽奖券可能已被其他标签页消耗：重新取页面，已抽则确认，仍可抽则用新券重试一次。"""
        page, error = self._get_page(
            site_info,
            wheel_url,
            ua=ua,
            referer=urljoin(wheel_url, "attendance.php"),
            for_wheel=True,
        )
        if error:
            return f"魔力转盘失败：{error_text}"
        phase, document = self._phase(page)
        if phase == "won":
            return self._already_drawn(document)
        if phase != "ready":
            return f"魔力转盘失败：{error_text}"
        return self._draw(site_info, wheel_url, ua, document, allow_refresh=False)

    def _get_page(
        self,
        site_info: CommentedMap,
        url: str,
        *,
        ua: str,
        referer: str,
        for_wheel: bool = False,
    ) -> tuple[str, str]:
        headers = {
            "Accept": _HTML_ACCEPT,
            "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.8",
            "User-Agent": ua,
        }
        if referer:
            headers["Referer"] = referer
        try:
            response = self._client(site_info, headers=headers).get_res(url=url)
        except Exception as error:  # noqa: BLE001
            return "", f"无法访问站点（{redact_sensitive_text(error)}）"
        if response is None:
            return "", "无法访问站点"
        page = response.text or ""
        if under_challenge(page):
            return "", "站点被Cloudflare防护"
        status = int(getattr(response, "status_code", 0) or 0)
        if status in (301, 302, 303, 307, 308):
            return "", "Cookie已失效"
        if status != 200:
            return "", f"状态码：{status}"
        if not page:
            return "", "站点返回空页面"
        if for_wheel and has_login_form(page):
            return "", "Cookie已失效"
        return page, ""

    def _client(self, site_info: CommentedMap, *, headers: dict[str, str]):
        return RequestUtils(
            cookies=str(site_info.get("cookie") or ""),
            headers=headers,
            timeout=int(site_info.get("timeout") or 20),
            proxies=settings.PROXY if site_info.get("proxy") else None,
            verify=True,
        )

    @staticmethod
    def _json(response: Any) -> dict:
        try:
            data = response.json()
        except ValueError, TypeError, AttributeError:
            return {}
        return data if isinstance(data, dict) else {}

    @staticmethod
    def _phase(page: str) -> tuple[str, Any]:
        document = etree.HTML(page or "")
        if document is None:
            return "", None
        nodes = document.xpath(
            "//section[contains(concat(' ', normalize-space(@class), ' '), ' mw ') and @data-phase]"
        ) or document.xpath("//*[@data-phase]")
        phase = str(nodes[0].get("data-phase") or "").strip().lower() if nodes else ""
        return phase, document

    @staticmethod
    def _prize(document: Any) -> str:
        if document is None:
            return ""
        for path in (
            "//*[contains(concat(' ', normalize-space(@class), ' '), ' mw-win ')]//span",
            "//*[contains(concat(' ', normalize-space(@class), ' '), ' mw-records ')]//li//b",
        ):
            for node in document.xpath(path):
                text = " ".join("".join(node.itertext()).split())
                if text:
                    return text
        return ""

    def _already_drawn(self, document: Any) -> str:
        prize = self._prize(document)
        return f"魔力转盘今日已抽（{prize}）" if prize else "魔力转盘今日已抽"

    @staticmethod
    def _form_fields(document: Any) -> tuple[str, dict[str, str]]:
        if document is None:
            return "", {}
        forms = document.xpath("//form[contains(concat(' ', normalize-space(@class), ' '), ' mw-ticket ')]")
        if not forms:
            forms = document.xpath("//form[.//input[@type='radio' and @name='panel']]")
        if not forms:
            return "", {}
        form = forms[0]
        action = str(form.get("action") or "magic-wheel.php").strip() or "magic-wheel.php"
        fields: dict[str, str] = {}
        for node in form.xpath(".//input"):
            name = str(node.get("name") or "").strip()
            kind = str(node.get("type") or "text").strip().lower()
            if not name or kind in {
                "submit",
                "button",
                "image",
                "reset",
                "file",
                "password",
            }:
                continue
            if kind in {"radio", "checkbox"} and node.get("checked") is None:
                continue
            value = node.get("value")
            fields[name] = str(value if value is not None else "on")
        for node in form.xpath(".//select"):
            name = str(node.get("name") or "").strip()
            if not name:
                continue
            options = node.xpath(".//option[@selected]") or node.xpath(".//option[1]")
            if options:
                value = options[0].get("value")
                fields[name] = str(value if value is not None else "".join(options[0].itertext()).strip())
        for node in form.xpath(".//textarea"):
            name = str(node.get("name") or "").strip()
            if name:
                fields[name] = node.text or ""
        return action, fields

    def _unknown_phase(self, page: str, phase: str) -> str:
        document = etree.HTML(visible_html(page))
        text = re.sub(r"\s+", "", "".join(document.itertext())) if document is not None else ""
        if "已抽" in text or "已到账" in text:
            return "魔力转盘今日已抽"
        if "签到后" in text or "先签到" in text or "签到再" in text:
            return "魔力转盘未解锁（需先签到）"
        suffix = f"（{phase}）" if phase else ""
        return f"魔力转盘失败：未识别的页面状态{suffix}"

    @staticmethod
    def _is_already(message: str) -> bool:
        lowered = message.lower()
        return any(marker in lowered for marker in ("已抽", "已领取", "已到账", "明天", "already"))

    @staticmethod
    def _is_locked(message: str) -> bool:
        lowered = message.lower()
        return any(marker in lowered for marker in ("未签到", "先签到", "签到后", "未解锁", "attendance"))
