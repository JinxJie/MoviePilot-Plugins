# ruff: noqa
"""Compatibility helpers for the ported AutoSignIn site handlers."""

from __future__ import annotations

import re
from typing import Any
from urllib.parse import urlsplit, urlunsplit


class CommentedMap(dict):
    """Compatibility type for handlers ported from AutoSignIn v2."""


def secure_url(url: str) -> str:
    """Return an HTTPS URL for cookie-bearing requests, or an empty string."""
    raw = str(url or "").strip()
    if not raw:
        return ""
    if "://" not in raw:
        raw = "https://" + raw
    parts = urlsplit(raw)
    if "@" in parts.netloc:
        return ""
    if parts.scheme.lower() == "http":
        parts = parts._replace(scheme="https")
        return urlunsplit(parts)
    if parts.scheme.lower() != "https" or not parts.netloc:
        return ""
    return raw


class OcrHelper:
    """Use the host OCR adapter when available; captcha sites degrade cleanly."""

    def get_captcha_text(self, **kwargs: Any) -> str:
        try:
            from app.adapters.external.ocr import OcrHelper as HostOcr
        except Exception:
            return ""
        try:
            return str(HostOcr().get_captcha_text(**kwargs) or "")
        except Exception:
            return ""


class PlaywrightHelper:
    """Use the host browser adapter for legacy render=True handlers."""

    def get_page_source(
        self,
        url: str,
        cookies: str | None = None,
        ua: str | None = None,
        proxies: Any = None,
        timeout: int | None = 60,
        **_: Any,
    ) -> str:
        try:
            from app.adapters.network.browser import PlaywrightHelper as HostBrowser
        except Exception:
            return ""
        try:
            return str(
                HostBrowser().get_page_source(
                    url=url,
                    cookies=cookies,
                    ua=ua,
                    proxies=proxies,
                    timeout=timeout or 60,
                )
                or ""
            )
        except Exception:
            return ""


_CHALLENGE_TITLES = {
    "just a moment...",
    "attention required! | cloudflare",
    "access denied",
    "checking your browser",
}


def under_challenge(html_text: str) -> bool:
    """Detect Cloudflare challenge pages without importing legacy internals."""
    if not html_text:
        return False
    try:
        from app.adapters.network.cloudflare import under_challenge as host_check
    except Exception:
        host_check = None
    if host_check is not None:
        try:
            return bool(host_check(html_text))
        except Exception:
            pass
    title = re.search(
        r"<title[^>]*>(.*?)</title>", html_text, re.IGNORECASE | re.DOTALL
    )
    if title and " ".join(title.group(1).split()).lower() in _CHALLENGE_TITLES:
        return True
    return "cf-browser-verification" in html_text or "cf-chl-" in html_text
