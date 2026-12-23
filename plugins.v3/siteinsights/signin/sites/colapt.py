# ruff: noqa
import re
from urllib.parse import urlparse

from app.sdk.config import settings
from app.sdk.network import RequestUtils

from ..compat import CommentedMap
from . import _ISiteSigninHandler


class ColaPT(_ISiteSigninHandler):
    """可乐PT 新版 SPA：Cookie + CSRF 领取每日登录奖励并提交每周签到。"""

    site_url = "colapt.com"
    # 签到与每日登录共用同一登录态，失败后不再用网页登录回退重复请求。
    signin_is_login = True

    _base = "https://www.colapt.com"
    _required_cookies = ("reelcore_session", "rc_did", "reelcore_session_marker")
    _me_path = "/api/v1/me"
    _status_path = "/api/v1/me/cola"
    _daily_login_path = "/api/v1/me/cola/daily-login"
    _checkin_path = "/api/v1/me/cola/checkin"
    _default_ua = (
        "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
        "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/158.0.0.0 Safari/537.36"
    )

    @classmethod
    def match(cls, url: str) -> bool:
        raw = str(url or "").strip()
        host = (urlparse(raw if "//" in raw else f"//{raw}").hostname or "").lower()
        return host == cls.site_url or host.endswith("." + cls.site_url)

    def signin(self, site_info: CommentedMap) -> tuple[bool, str]:
        cookie = str(site_info.get("cookie") or "").strip()
        if not cookie:
            return False, "签到失败，未配置站点 Cookie"
        missing = [
            name
            for name in self._required_cookies
            if not re.search(rf"(?:^|;\s*){re.escape(name)}=", cookie)
        ]
        if missing:
            return (
                False,
                "签到失败，Cookie 缺少 "
                + "、".join(missing)
                + "；请从浏览器复制完整 Cookie（需包含 reelcore_session、rc_did、reelcore_session_marker）",
            )

        client = self._client(site_info)
        status, error = self._status(client)
        if error and ("Cookie" in error or "401" in error or "403" in error):
            return False, f"签到失败，{error}"
        today = status.get("today") if isinstance(status.get("today"), dict) else {}
        week = status.get("week") if isinstance(status.get("week"), dict) else {}
        logged_in = bool(today.get("logged_in"))
        checked_in = bool(week.get("checked_in"))
        if logged_in and checked_in:
            return True, "签到成功，今日登录与本周签到均已完成"

        csrf, csrf_error = self._csrf(client)
        if csrf_error:
            return False, f"签到失败，{csrf_error}"

        messages: list[str] = []
        if not logged_in:
            ok, message, _payload, status = self._post_action(
                client,
                self._daily_login_path,
                csrf,
                duplicate_markers=("already", "已领取", "今日已登录"),
            )
            if not ok and status == 403:
                fresh, _error = self._csrf(client)
                if fresh:
                    csrf = fresh
                    ok, message, _payload, status = self._post_action(
                        client,
                        self._daily_login_path,
                        csrf,
                        duplicate_markers=("already", "已领取", "今日已登录"),
                    )
            if not ok:
                return False, f"签到失败，每日登录：{message}"
            messages.append(
                "每日登录成功" if message in ("", "成功") else f"每日登录：{message}"
            )
            # 每日登录会轮换会话 CSRF，提交周签前必须重新读取 /api/v1/me。
            fresh, _error = self._csrf(client)
            if fresh:
                csrf = fresh
        if not checked_in:
            ok, message, _payload, status = self._post_action(
                client,
                self._checkin_path,
                csrf,
                duplicate_markers=("weekly_checkin_done", "本周已经签到", "本周已签到"),
            )
            if not ok and status == 403:
                fresh, _error = self._csrf(client)
                if fresh and fresh != csrf:
                    ok, message, _payload, status = self._post_action(
                        client,
                        self._checkin_path,
                        fresh,
                        duplicate_markers=(
                            "weekly_checkin_done",
                            "本周已经签到",
                            "本周已签到",
                        ),
                    )
            if not ok:
                return False, f"签到失败，每周签到：{message}"
            messages.append(
                "本周签到成功" if message in ("", "成功") else f"本周签到：{message}"
            )

        verified, verify_error = self._status(client)
        if not verify_error:
            v_today = (
                verified.get("today") if isinstance(verified.get("today"), dict) else {}
            )
            v_week = (
                verified.get("week") if isinstance(verified.get("week"), dict) else {}
            )
            if bool(v_today.get("logged_in")) and bool(v_week.get("checked_in")):
                return True, "签到成功，今日登录与本周签到均已完成"
        return True, "签到成功，" + "；".join(messages or ["站点已记录今日状态"])

    def login(self, site_info: CommentedMap) -> tuple[bool, str]:
        """每日登录本身保持账号活跃，模拟登录复用完整流程。"""
        return self.signin(site_info)

    def _client(self, site_info: CommentedMap):
        ua = str(site_info.get("ua") or "").strip() or self._default_ua
        headers = {
            "Accept": "application/json",
            "Origin": self._base,
            "Referer": self._base + "/home",
            "User-Agent": ua,
        }
        return RequestUtils(
            cookies=str(site_info.get("cookie") or ""),
            headers=headers,
            timeout=int(site_info.get("timeout") or 20),
            proxies=settings.PROXY if site_info.get("proxy") else None,
            verify=True,
        )

    @staticmethod
    def _json(response) -> dict:
        try:
            data = response.json()
        except (ValueError, TypeError, AttributeError):
            return {}
        return data if isinstance(data, dict) else {}

    def _get(self, client, path: str):
        try:
            return client.get_res(url=self._base + path, allow_redirects=False)
        except Exception:
            return None

    def _status(self, client) -> tuple[dict, str]:
        response = self._get(client, self._status_path)
        if response is None:
            return {}, "无法访问站点接口"
        status = getattr(response, "status_code", None)
        if status in (401, 403):
            return {}, "Cookie 已失效或无权访问，请重新登录站点更新 Cookie"
        if status != 200:
            return {}, f"签到状态接口状态码：{status}"
        data = self._json(response)
        if not data:
            return {}, "签到状态接口返回数据异常"
        return data, ""

    def _me(self, client) -> tuple[dict, str]:
        response = self._get(client, self._me_path)
        if response is None:
            return {}, "无法访问站点接口"
        status = getattr(response, "status_code", None)
        if status in (401, 403):
            return {}, "Cookie 已失效，请重新登录站点更新 Cookie"
        if status != 200:
            return {}, f"用户接口状态码：{status}"
        data = self._json(response)
        if not data.get("id"):
            return {}, "登录会话无效，请重新登录站点更新 Cookie"
        state = str(data.get("status") or "").lower()
        if state and state != "active":
            return {}, f"账号状态异常：{data.get('status')}"
        return data, ""

    def _csrf(self, client) -> tuple[str, str]:
        me, me_error = self._me(client)
        if me_error:
            return "", me_error
        csrf = str(((me.get("session") or {}).get("csrf_token")) or "")
        if not csrf:
            return "", "未获取到 CSRF Token，请重新登录站点更新 Cookie"
        return csrf, ""

    def _post_action(
        self,
        client,
        path: str,
        csrf: str,
        *,
        duplicate_markers: tuple[str, ...],
    ) -> tuple[bool, str, dict, int]:
        headers = {
            "X-CSRF-Token": csrf,
            "Cache-Control": "no-cache",
            "Pragma": "no-cache",
        }
        try:
            response = client.post_res(
                url=self._base + path,
                data=b"",
                headers=headers,
                allow_redirects=False,
            )
        except Exception:
            return False, "无法访问站点接口", {}, 0
        if response is None:
            return False, "无法访问站点接口", {}, 0
        status = getattr(response, "status_code", None)
        data = self._json(response)
        message = str(
            data.get("message") or data.get("error") or data.get("code") or ""
        ).strip()
        if status in (200, 201):
            return True, "成功", data, status
        if any(marker.lower() in message.lower() for marker in duplicate_markers):
            return True, message or "已完成", data, status
        if status == 401:
            return False, "Cookie 已失效，请重新登录站点更新 Cookie", data, status
        if status == 403:
            return False, "CSRF Token 已过期，请重新登录站点更新 Cookie", data, status
        return False, message or f"HTTP {status}", data, status
