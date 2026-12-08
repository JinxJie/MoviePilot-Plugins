"""QingWa inbox cleanup, using only the site's verified messages.php form."""

import time
from collections import Counter
from html.parser import HTMLParser
from urllib.parse import parse_qs, urlencode, urljoin, urlsplit

from app.sdk.logging import logger

MAIL_SUBJECT = "幸运大转盘 中奖通知"


class MailError(RuntimeError):
    """No further deletion is safe; a submitted batch must never be resent."""


def safe_exception_info(error):
    """Preserve the failure type without leaking cookies, URLs or response bodies."""
    return RuntimeError, RuntimeError(type(error).__name__), None


def _numeric(value):
    return value.isascii() and value.isdigit()


def _message_url(url, origin, action):
    parsed = urlsplit(url)
    return (
        parsed.scheme == origin.scheme
        and parsed.netloc == origin.netloc
        and parsed.path == "/messages.php"
        and not parsed.username
        and not parsed.password
        and not parsed.fragment
        and parse_qs(parsed.query).get("action") == [action]
    )


class _Mailbox(HTMLParser):
    """Associate real form controls, message links and the literal system sender."""

    def __init__(self, html, url):
        super().__init__()
        self.url = url
        self.origin = urlsplit(url)
        self.forms, self.controls, self.rows, self.links = [], [], [], []
        self.form = self.row = self.cell = self.link = self.button = None
        self.ignored = 0
        self.feed(html)
        for control in self.controls:
            form_id = control["attrs"].get("form")
            owners = (
                [form for form in self.forms if form["attrs"].get("id") == form_id]
                if form_id is not None
                else [control["parent"]]
                if control["parent"] is not None
                else []
            )
            control["owner"] = owners[0] if len(owners) == 1 else None

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if self.cell is not None:
            self.cell["tags"].append(tag)
        if tag in ("script", "style", "template"):
            self.ignored += 1
        if self.ignored:
            return
        if tag == "form":
            if self.form is not None:
                self.form["ambiguous"] = True
            self.form = {"attrs": attrs, "ambiguous": False, "closed": False}
            self.forms.append(self.form)
        elif tag == "tr":
            if self.row is not None:
                self.row["ambiguous"] = True
            else:
                self.row = {"cells": [], "ambiguous": False}
        elif tag == "td" and self.row is not None:
            self.cell = {
                "attrs": attrs,
                "text": [],
                "tags": [],
                "links": [],
                "controls": [],
            }
            self.row["cells"].append(self.cell)
        elif tag == "a":
            self.link = {"url": urljoin(self.url, attrs.get("href", "")), "text": []}
            self.links.append(self.link)
            if self.cell is not None:
                self.cell["links"].append(self.link)
        elif tag in ("input", "button"):
            control = {"attrs": attrs, "tag": tag, "text": [], "parent": self.form}
            self.controls.append(control)
            if self.cell is not None:
                self.cell["controls"].append(control)
            if tag == "button":
                self.button = control

    def handle_data(self, data):
        if self.ignored:
            return
        for target in (self.cell, self.link, self.button):
            if target is not None:
                target["text"].append(data)

    def handle_endtag(self, tag):
        if tag in ("script", "style", "template") and self.ignored:
            self.ignored -= 1
        elif not self.ignored:
            if tag == "form":
                if self.form is not None:
                    self.form["closed"] = True
                self.form = None
            elif tag == "td":
                self.cell = None
            elif tag == "tr" and self.row is not None:
                self.rows.append(self.row)
                self.row = self.cell = None
            elif tag == "a":
                self.link = None
            elif tag == "button":
                self.button = None

    def _ids(self, form, controls):
        counts = Counter(
            control["attrs"].get("value", "")
            for control in self.controls
            if control["attrs"].get("name") == "messages[]"
        )
        ids = []
        for row in self.rows:
            cells = row["cells"]
            if row["ambiguous"] or len(cells) != 5:
                continue
            subject, sender, selection = cells[1], cells[2], cells[4]
            if (
                " ".join(sender["text"]).strip() != "系统"
                or sender["tags"]
                or sender["attrs"].get("align", "").lower() != "left"
                or "rowfollow" not in sender["attrs"].get("class", "").split()
                or len(subject["links"]) != 1
                or len(selection["controls"]) != 1
            ):
                continue
            link, control = subject["links"][0], selection["controls"][0]
            mid = control["attrs"].get("value", "")
            if (
                control["owner"] is form
                and any(control is item for item in controls)
                and counts[mid] == 1
                and " ".join("".join(link["text"]).split()) == MAIL_SUBJECT
                and _message_url(link["url"], self.origin, "viewmessage")
                and parse_qs(urlsplit(link["url"]).query).get("id") == [mid]
            ):
                ids.append(mid)
        return ids

    def deletion_form(self):
        candidates = []
        for form in self.forms:
            attrs = form["attrs"]
            target = urljoin(self.url, attrs.get("action", ""))
            parsed = urlsplit(target)
            if (
                form["ambiguous"]
                or not form["closed"]
                or attrs.get("method", "get").lower() != "post"
                or attrs.get("enctype", "application/x-www-form-urlencoded").lower()
                != "application/x-www-form-urlencoded"
                or parsed.scheme != self.origin.scheme
                or parsed.netloc != self.origin.netloc
                or parsed.path != "/messages.php"
                or parsed.username
                or parsed.password
                or parsed.fragment
                or any(key not in ("action", "box") for key in parse_qs(parsed.query))
                or parse_qs(parsed.query).get("action", ["moveordel"]) != ["moveordel"]
                or parse_qs(parsed.query).get("box", ["1"]) != ["1"]
            ):
                continue
            fields, buttons, controls = [], [], []
            for control in self.controls:
                attr = control["attrs"]
                if control["owner"] is not form or "disabled" in attr:
                    continue
                name, value = attr.get("name", ""), attr.get("value", "")
                kind = attr.get(
                    "type", "submit" if control["tag"] == "button" else "text"
                ).lower()
                if kind == "hidden" and name:
                    fields.append((name, value))
                elif kind == "checkbox" and name == "messages[]" and _numeric(value):
                    controls.append(control)
                elif (
                    kind == "submit"
                    and name == "delete"
                    and not any(
                        key in attr
                        for key in ("formaction", "formmethod", "formenctype")
                    )
                ):
                    label = (
                        value if control["tag"] == "input" else "".join(control["text"])
                    )
                    if label.strip() == "删除":
                        buttons.append((name, value))
            if (
                [value for name, value in fields if name == "action"] != ["moveordel"]
                or any(
                    name in ("messages[]", "delete", "markread", "move")
                    for name, _ in fields
                )
                or any(
                    value != "1"
                    for name, value in fields
                    if name in ("box", "mailbox", "folder")
                )
                or len(buttons) != 1
            ):
                continue
            candidates.append(
                {
                    "url": target,
                    "fields": fields,
                    "button": buttons[0],
                    "ids": self._ids(form, controls),
                }
            )
        if len(candidates) != 1:
            raise MailError("无法唯一确认收件箱真实删除表单，已停止清信")
        return candidates[0]

    def pages(self):
        pages = set()
        for link in self.links:
            url = link["url"]
            query = parse_qs(urlsplit(url).query)
            page = query.get("page", [""])
            if (
                _message_url(url, self.origin, "viewmailbox")
                and query.get("box") == ["1"]
                and len(page) == 1
                and _numeric(page[0])
            ):
                number = int(page[0])
                if number > 200:
                    raise MailError("收件箱页数超过安全上限，已停止清信")
                pages.add(number)
        return pages

    def present_ids(self):
        present = {
            control["attrs"].get("value", "")
            for control in self.controls
            if control["attrs"].get("name") == "messages[]"
        }
        for link in self.links:
            if _message_url(link["url"], self.origin, "viewmessage"):
                present.update(parse_qs(urlsplit(link["url"]).query).get("id", []))
        return present


class MailboxCleaner:
    """Bounded cleanup; rescan from home after every single, non-retried POST."""

    MAX_REQUESTS = 1000
    MAX_SECONDS = 300

    def __init__(self, client, host, should_stop):
        self.client = client
        self.home = host.rstrip("/") + "/messages.php?action=viewmailbox&box=1"
        self.origin = urlsplit(self.home)
        self.should_stop = should_stop
        self.deleted = 0
        self.requests = 0
        self.started = time.monotonic()

    def _check(self):
        if self.should_stop():
            raise MailError("清信已中止：服务停止、配置重载或存在未核对结果")
        if (
            self.requests >= self.MAX_REQUESTS
            or time.monotonic() - self.started >= self.MAX_SECONDS
        ):
            raise MailError("清信达到请求或耗时上限，已保留剩余信件")
        self.requests += 1

    def _read(self, url):
        self._check()
        try:
            response = self.client.get_res(url, allow_redirects=False, timeout=(8, 12))
        except Exception as error:
            logger.warning("收件箱只读异常", exc_info=safe_exception_info(error))
            raise MailError(f"收件箱读取失败（{type(error).__name__}）") from None
        target = str(getattr(response, "url", "") or url)
        if (
            response is None
            or response.status_code != 200
            or not _message_url(target, self.origin, "viewmailbox")
            or parse_qs(urlsplit(target).query).get("box") != ["1"]
        ):
            raise MailError("收件箱读取失败或登录失效，未确认删除结果")
        mailbox = _Mailbox(response.text, url)
        return url, mailbox, mailbox.deletion_form()

    def _scan(self):
        pages, visited, inbox = {0}, set(), []
        while pages:
            page = min(pages)
            pages.remove(page)
            url = self.home if page == 0 else self.home + f"&page={page}"
            item = self._read(url)
            inbox.append(item)
            visited.add(page)
            pages.update(item[1].pages())
            pages.difference_update(visited)
        return inbox

    def clean(self):
        inbox = self._scan()
        deleted = set()
        while True:
            target = next((item for item in inbox if item[2]["ids"]), None)
            if target is None:
                return self.deleted
            url, _, form = target
            ids = form["ids"][:50]
            if deleted.intersection(ids):
                raise MailError("已核验删除的信件再次出现，停止清信")
            self._check()
            fields = (
                form["fields"] + [("messages[]", mid) for mid in ids] + [form["button"]]
            )
            # Never retry this POST, including None, HTTP failures or network timeouts.
            try:
                self.client.post_res(
                    form["url"],
                    data=urlencode(fields),
                    allow_redirects=False,
                    headers={
                        "Referer": url,
                        "Content-Type": "application/x-www-form-urlencoded",
                    },
                    timeout=(8, 20),
                )
            except Exception as error:
                logger.warning(
                    "中奖邮件删除响应异常；仅只读核验，不重发",
                    exc_info=safe_exception_info(error),
                )
            inbox = self._scan()
            present = set().union(*(item[1].present_ids() for item in inbox))
            if present.intersection(ids):
                raise MailError("删除后核验目标仍存在，未计成功且不重发请求")
            deleted.update(ids)
            self.deleted = len(deleted)
