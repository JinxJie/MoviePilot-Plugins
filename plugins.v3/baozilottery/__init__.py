"""Baozi lucky draw for MoviePilot V3. Paid requests are never retried."""

import json
import os
import re
import threading
import time
from collections import Counter
from contextvars import copy_context
from datetime import UTC, datetime
from decimal import Decimal
from email.utils import parsedate_to_datetime
from html import unescape
from html.parser import HTMLParser
from urllib.parse import parse_qs, urlencode, urljoin, urlsplit

from app.schemas.types import MessageType as NotificationType
from app.sdk.config import settings
from app.sdk.logging import logger
from app.sdk.plugin import _PluginBase
from apscheduler.triggers.cron import CronTrigger

try:
    from curl_cffi import requests as curl_requests
except ImportError:
    curl_requests = None

_REQUEST_ERRORS: tuple[type[Exception], ...] = (OSError, TimeoutError)
if curl_requests is not None:
    _REQUEST_ERRORS += (curl_requests.exceptions.RequestException,)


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


def _message_checkbox_name(name):
    """
    判断复选框名称是否明确表示消息 ID 列表。
    """
    return bool(
        re.fullmatch(
            r"(?:messages?|message_ids?|msgs?|msg_ids?)(?:\[\])?", name, re.IGNORECASE
        )
    )


class _Mailbox(HTMLParser):
    def __init__(self, checkbox_name="messages[]"):
        super().__init__()
        self.checkbox_name = checkbox_name
        self.rows = []
        self.row = None
        self.link = False
        self.pages = set()
        self.checkboxes = Counter()
        self.messages = {}
        self.message = None

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if tag == "a":
            self.message = None
            target = urlsplit(attrs.get("href") or "")
            query = parse_qs(target.query)
            page = query.get("page", [""])[0]
            if (
                target.path in ("", "messages.php", "/messages.php")
                and query.get("action") == ["viewmailbox"]
                and query.get("box") == ["1"]
                and page.isascii()
                and page.isdigit()
            ):
                self.pages.add((target.netloc, int(page)))
            mid = query.get("id", [""])[0]
            if (
                target.path in ("", "messages.php", "/messages.php")
                and query.get("action") == ["viewmessage"]
                and mid.isascii()
                and mid.isdigit()
            ):
                self.message = (mid, [])
        checkbox_name = attrs.get("name", "")
        if (
            tag == "input"
            and (
                checkbox_name == self.checkbox_name
                if self.checkbox_name
                else _message_checkbox_name(checkbox_name)
            )
            and str(attrs.get("value", "")).isdigit()
        ):
            self.checkboxes[str(attrs["value"])] += 1
        if tag == "tr":
            self.row = {"ids": [], "subjects": [], "message_ids": []}
        if self.row is None:
            return
        if (
            tag == "input"
            and (
                checkbox_name == self.checkbox_name
                if self.checkbox_name
                else _message_checkbox_name(checkbox_name)
            )
            and str(attrs.get("value", "")).isdigit()
        ):
            self.row["ids"].append(str(attrs["value"]))
        if tag == "a" and "viewmessage" in (attrs.get("href") or ""):
            self.link = True
            self.row["subjects"].append("")
            self.row["message_ids"].append(query.get("id", [""])[0])

    def handle_data(self, data):
        if self.message is not None:
            self.message[1].append(data)
        if self.row is not None and self.link:
            self.row["subjects"][-1] += data

    def handle_endtag(self, tag):
        if tag == "a":
            if self.message is not None:
                mid, parts = self.message
                self.messages.setdefault(mid, []).append("".join(parts))
                self.message = None
            self.link = False
        if tag == "tr" and self.row is not None:
            self.rows.append(self.row)
            self.row = None


def lottery_mail_ids(html):
    """
    提取标准消息复选框中标题完全匹配的中奖通知 ID。

    :param html: 收件箱页面内容
    :return: 唯一关联到中奖通知的消息 ID
    """
    parser = _Mailbox()
    parser.feed(html)
    return _mail_ids(parser)


def _has_lottery_subject(html):
    """
    只判断页面是否出现精确中奖主题，用于发现未能安全识别的邮件行。
    """
    parser = _Mailbox(None)
    parser.feed(html)
    return any(
        " ".join(row["subjects"][0].split()) == MAIL_SUBJECT
        and row["message_ids"][0]
        in ("", row["ids"][0] if len(row["ids"]) == 1 else None)
        for row in parser.rows
        if len(row["subjects"]) == 1
    ) or any(
        " ".join(subject.split()) == MAIL_SUBJECT
        for subjects in parser.messages.values()
        for subject in subjects
    )


def _mail_ids(parser):
    """
    按复选框与主题链接的唯一 ID 关联筛选中奖通知。
    """
    ids = {
        row["ids"][0]
        for row in parser.rows
        if len(row["ids"]) == 1
        and len(row["subjects"]) == 1
        and row["message_ids"][0] in ("", row["ids"][0])
        and " ".join(row["subjects"][0].split()) == MAIL_SUBJECT
    }
    # 新版列表可能不使用 tr；仅通过明确相同的邮件 ID 关联复选框和主题。
    ids.update(
        mid
        for mid, subjects in parser.messages.items()
        if len(subjects) == 1 and " ".join(subjects[0].split()) == MAIL_SUBJECT
    )
    return [
        mid for mid, count in parser.checkboxes.items() if count == 1 and mid in ids
    ]


class _MailForms(HTMLParser):
    """
    收集收件箱的真实表单、隐藏字段、消息复选框及删除提交按钮。

    备用适配仅接受普通 POST 表单，不执行页面脚本或猜测接口。
    """

    def __init__(self):
        super().__init__()
        self.forms = []
        self.controls = []
        self.current = None
        self.button = None
        self.ignored = 0

    def handle_starttag(self, tag, attrs):
        """
        记录控件的显式表单归属，并排除脚本及禁用控件。
        """
        attrs = dict(attrs)
        if tag in ("script", "style", "template"):
            self.ignored += 1
        if self.ignored:
            return
        if tag == "form":
            if self.current is not None:
                self.current["ambiguous"] = True
            self.current = {"attrs": attrs, "controls": [], "ambiguous": False}
            self.forms.append(self.current)
        elif tag in ("input", "button") and "disabled" not in attrs:
            control = {"attrs": attrs, "tag": tag, "text": []}
            self.controls.append((attrs.get("form"), self.current, control))
            if tag == "button":
                self.button = control

    def handle_data(self, data):
        if self.button is not None and not self.ignored:
            self.button["text"].append(data)

    def handle_endtag(self, tag):
        if tag in ("script", "style", "template") and self.ignored:
            self.ignored -= 1
        elif not self.ignored and tag == "form":
            self.current = None
        elif not self.ignored and tag == "button":
            self.button = None

    def candidates(self, html, source_url):
        """
        返回唯一可验证的同源收件箱删除表单候选。

        :param html: 用于关联复选框和精确通知主题的完整页面
        :param source_url: 当前收件箱地址，同时限定提交的来源与路径
        :return: 含提交地址、隐藏字段、按钮、复选框名称和目标 ID 的列表
        """
        for form_id, parent, control in self.controls:
            owners = (
                [form for form in self.forms if form["attrs"].get("id") == form_id]
                if form_id is not None
                else [parent]
                if parent is not None
                else []
            )
            if len(owners) == 1:
                owners[0]["controls"].append(control)
        origin = urlsplit(source_url)
        candidates = []
        for form in self.forms:
            attrs = form["attrs"]
            target = urljoin(source_url, attrs.get("action", ""))
            parsed = urlsplit(target)
            if (
                form["ambiguous"]
                or attrs.get("method", "get").lower() != "post"
                or parsed.scheme != origin.scheme
                or parsed.netloc != origin.netloc
                or parsed.path != origin.path
                or parsed.username
                or parsed.password
                or parsed.fragment
            ):
                continue
            fields, buttons, checkboxes = [], [], {}
            for control in form["controls"]:
                attr = control["attrs"]
                name, value = attr.get("name", ""), attr.get("value", "")
                kind = attr.get(
                    "type", "submit" if control["tag"] == "button" else "text"
                ).lower()
                if kind == "hidden" and name:
                    fields.append((name, value))
                elif kind == "checkbox" and _message_checkbox_name(name):
                    if value.isascii() and value.isdigit():
                        checkboxes.setdefault(name, []).append(value)
                elif (
                    kind == "submit"
                    and name
                    and not any(
                        key in attr
                        for key in ("formaction", "formmethod", "formenctype")
                    )
                ):
                    label = " ".join(
                        (
                            value
                            if control["tag"] == "input"
                            else "".join(control["text"])
                        ).split()
                    ).lower()
                    if label in (
                        "删除",
                        "刪除",
                        "删除选中",
                        "刪除選中",
                        "delete",
                        "delete selected",
                        "remove",
                    ):
                        buttons.append((name, value))
            scopes = [
                value for name, value in fields if name in ("box", "mailbox", "folder")
            ]
            scopes.extend(
                value
                for name, values in parse_qs(parsed.query).items()
                if name in ("box", "mailbox", "folder")
                for value in values
            )
            if (
                any(value != "1" for value in scopes)
                or len(buttons) != 1
                or len(checkboxes) > 1
            ):
                continue
            name, values = next(iter(checkboxes.items()), ("messages[]", []))
            if any(key in (name, buttons[0][0]) for key, _ in fields):
                continue
            mailbox = _Mailbox(name)
            mailbox.feed(html)
            ids = [mid for mid in _mail_ids(mailbox) if mid in values]
            candidates.append(
                {
                    "url": target,
                    "fields": fields,
                    "button": buttons[0],
                    "name": name,
                    "ids": ids,
                    "values": values,
                }
            )
        return candidates


def _mail_form(html, source_url):
    """
    仅在删除表单候选唯一时返回备用提交参数，否则保持不提交。
    """
    parser = _MailForms()
    parser.feed(html)
    candidates = parser.candidates(html, source_url)
    if len(candidates) != 1:
        return None
    return candidates[0]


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


class _InvitePage(HTMLParser):
    def __init__(self):
        super().__init__()
        self.text = []
        self.rows = []
        self._rows = []
        self.forms = []
        self.controls = []
        self._form = None
        self._select = None
        self._button = None
        self._hidden = 0
        self._disabled = 0

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if tag in ("script", "style", "template"):
            self._hidden += 1
        if self._hidden:
            return
        if tag == "fieldset" and (self._disabled or "disabled" in attrs):
            self._disabled += 1
        if tag == "form":
            nested = self._form is not None
            if nested:
                self._form["ambiguous"] = True
            self._form = {"attrs": attrs, "controls": [], "ambiguous": nested}
            self.forms.append(self._form)
        elif tag in ("input", "select", "button"):
            control = {"attrs": attrs, "tag": tag, "options": [], "text": []}
            if "disabled" not in attrs and not self._disabled:
                self.controls.append((attrs.get("form"), self._form, control))
            if tag == "select":
                self._select = control
            elif tag == "button":
                self._button = control
            for row in self._rows:
                row["controls"].append(control)
        elif tag == "option" and self._select is not None and "disabled" not in attrs:
            self._select["options"].append(attrs.get("value", ""))
        if tag == "tr":
            self._rows.append({"text": [], "temporary": False, "controls": []})
        href = attrs.get("href", "")
        if tag == "a" and "do=reclaim_invite" in href and "type=temporary" in href:
            for row in self._rows:
                row["temporary"] = True

    def handle_endtag(self, tag):
        if tag in ("script", "style", "template") and self._hidden:
            self._hidden -= 1
        elif not self._hidden:
            if tag == "form":
                self._form = None
            elif tag == "select":
                self._select = None
            elif tag == "button":
                self._button = None
            elif tag == "fieldset" and self._disabled:
                self._disabled -= 1
            elif tag == "tr" and self._rows:
                self.rows.append(self._rows.pop())

    def handle_data(self, data):
        if self._hidden:
            return
        self.text.append(data)
        if self._select is not None:
            self._select["text"].append(data)
        if self._button is not None:
            self._button["text"].append(data)
        for row in self._rows:
            row["text"].append(data)


def parse_invites(html):
    page = _InvitePage()
    page.feed(html)
    text = " ".join(" ".join(page.text).split())
    number = r"(\d+(?:,\d{3})*)"
    patterns = (
        r"临时邀请(?:数量|数)?\s*(?:[:：=]|为|是)\s*" + number + r"(?![\d,.])",
        r"临时邀请(?:数量|数)\s+" + number + r"(?![\d,.])",
        r"临时邀请\s*[（(]\s*(?:可用|剩余|拥有|持有)\s*" + number + r"\s*个\s*[）)]",
        r"(?:当前|目前|现有|已有|剩余|可用|拥有|持有|你有|您有)\s*"
        r"(?:拥有|持有|有)?\s*" + number + r"\s*个\s*临时邀请",
    )
    counts = {
        int(match.replace(",", ""))
        for pattern in patterns
        for match in re.findall(pattern, text)
    }
    for row in page.rows:
        row_text = " ".join(" ".join(row["text"]).split())
        if row["temporary"]:
            pattern = (
                r"(?:当前|现有|已有|剩余|可用)(?:临时)?邀请(?:数量|数)?\s*[:：=]\s*"
                + number
                + r"(?![\d,.])"
            )
            counts.update(
                int(value.replace(",", "")) for value in re.findall(pattern, row_text)
            )
        if re.search(r"回收\s*1\s*个邀请", row_text):
            empty_selects = {
                control["attrs"].get("form")
                for control in row["controls"]
                if control["tag"] == "select"
                and "disabled" in control["attrs"]
                and control["options"] == [""]
                and " ".join("".join(control["text"]).split()) == "暂无可回收邀请"
            }
            empty_submits = {
                control["attrs"].get("form")
                for control in row["controls"]
                if control["tag"] == "input"
                and "disabled" in control["attrs"]
                and control["attrs"].get("type", "").lower() == "submit"
                and control["attrs"].get("name") == "submit"
                and control["attrs"].get("value") == "暂无可回收邀请"
            }
            if (empty_selects & empty_submits) - {None, ""}:
                counts.add(0)
    if len(counts) != 1:
        raise ValueError("无法唯一确认当前临时邀请数")
    return counts.pop()


def parse_invite_reclaim_form(html):
    page = _InvitePage()
    page.feed(html)
    for form_id, parent, control in page.controls:
        owners = (
            [form for form in page.forms if form["attrs"].get("id") == form_id]
            if form_id is not None
            else [parent]
            if parent is not None
            else []
        )
        if len(owners) == 1:
            owners[0]["controls"].append(control)
        elif len(owners) > 1:
            for form in owners:
                form["ambiguous"] = True
    candidates = []
    ids = Counter(
        form["attrs"].get("id") for form in page.forms if form["attrs"].get("id")
    )
    for form in page.forms:
        attrs = form["attrs"]
        if ids[attrs.get("id")] > 1:
            form["ambiguous"] = True
        fields, submits, selects = {}, [], []
        for control in form["controls"]:
            attr = control["attrs"]
            name = attr.get("name", "")
            kind = attr.get(
                "type", "submit" if control["tag"] == "button" else "text"
            ).lower()
            if control["tag"] == "select" and name == "invite_type":
                selects.append(control["options"])
            elif kind == "hidden" and name:
                fields.setdefault(name, []).append(attr.get("value", ""))
            elif kind == "submit" and name:
                label = " ".join(
                    (
                        "".join(control["text"])
                        if control["tag"] == "button"
                        else attr.get("value", "")
                    ).split()
                )
                if any(
                    key in attr for key in ("formaction", "formmethod", "formenctype")
                ):
                    form["ambiguous"] = True
                submits.append((name, attr.get("value", ""), label))
        options = fields.get("option", [])
        if (
            not form["ambiguous"]
            and attrs.get("method", "get").lower() == "post"
            and attrs.get("action")
            and len(selects) == 1
            and selects[0].count("temporary") == 1
            and len(options) == 1
            and options[0]
            and len(submits) == 1
            and submits[0] == ("submit", "回收", "回收")
            and "invite_type" not in fields
            and "submit" not in fields
            and all(len(values) == 1 for values in fields.values())
        ):
            data = {name: values[0] for name, values in fields.items()}
            data["invite_type"] = "temporary"
            data["submit"] = submits[0][1]
            candidates.append(
                {
                    "action": attrs["action"],
                    "method": "post",
                    "data": data,
                }
            )
    if len(candidates) != 1:
        raise ValueError("无法唯一确认临时邀请回收表单")
    return candidates[0]


def parse_invite_reward(html):
    """只从邀请回收行读取站点公布的单个返还金额，空库存行同样可读。"""
    page = _InvitePage()
    page.feed(html)
    rewards = set()
    for row in page.rows:
        text = " ".join(" ".join(row["text"]).split())
        if not re.search(r"回收\s*1\s*个邀请", text):
            continue
        owners = {control["attrs"].get("form") for control in row["controls"]
                  if control["tag"] == "input" and control["attrs"].get("name") == "option"
                  and control["attrs"].get("value")}
        selects = {control["attrs"].get("form") for control in row["controls"]
                   if control["tag"] == "select"}
        if not (owners & selects) - {None, ""}:
            continue
        values = re.findall(r"\+\s*([\d,]+(?:\.\d+)?)(?![\d.])", text)
        if len(values) == 1:
            reward = Decimal(values[0].replace(",", ""))
            if reward.is_finite() and reward > 0:
                rewards.add(float(reward))
    if len(rewards) != 1:
        raise ValueError("无法唯一确认邀请回收返还魔力")
    return rewards.pop()

def invite_conversion(prizes):
    """提取站点明确返回的邀请上限自动兑换，与库存回收分别计数。"""
    count = 0
    magic = 0
    for name, number in prizes:
        match = re.search(r"自动兑换\s*([\d,]+(?:\.\d+)?)\s*魔力", name)
        if "临时邀请" in name and match:
            count += number
            magic += float(match.group(1).replace(",", "")) * number
    return count, magic

def format_magic(value):
    return format(Decimal(str(value)).normalize(), ",f")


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
    return datetime.now().astimezone().strftime("🕒 %m-%d %H:%M")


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


def _notice_reason(reason):
    """停止原因压缩到 11 字，保留可核对的关键事实。"""
    text = " ".join(str(reason or "已完成").split())
    replacements = (
        ("命中大奖，已按设置停止", "大奖后停止"),
        ("命中大奖后停止", "大奖后停止"),
        ("达到本轮安全上限", "达到上限"),
        ("达到最大抽奖次数", "达到上限"),
        ("用户手动停止", "手动停止"),
        ("配置重载", "配置变更"),
        ("配置已变更", "配置变更"),
        ("插件服务停止", "服务停止"),
        ("保留魔力或余额不足", "余额不足"),
        ("余额不足", "余额不足"),
        ("已完成", "完成"),
    )
    for old, new in replacements:
        if old in text:
            return _notice_fit(new, NOTICE_WIDTH - 3)
    return _notice_fit(text, NOTICE_WIDTH - 3)


def _notice_reclaim(status):
    text = " ".join(str(status or "").split())
    match = re.search(r"已确认回收\s*(\d+)\s*个", text)
    if "暂停" in text:
        return _notice_fit(f"暂停·回收{match.group(1)}个" if match else "已暂停", 8)
    if "库存读取失败" in text:
        return _notice_fit(f"回收{match.group(1)}个·重试" if match else "读取失败", 8)
    if match:
        return _notice_fit(f"已回收 {match.group(1)} 个", 8)
    if "库存检查" in text:
        return "检查中"
    if "未启用" in text:
        return "未启用"
    return _notice_fit(text, 8)


def _notice_mail(status):
    text = " ".join(str(status or "").split())
    match = re.search(r"已确认清理\s*(\d+)\s*封", text)
    if match:
        return f"已清理 {match.group(1)} 封"
    if "未启用" in text:
        return "未启用"
    if "已跳过" in text:
        return "已跳过"
    if "未执行" in text:
        return "未执行"
    if "未能确认" in text or "异常" in text:
        return "异常"
    return _notice_fit(text, 8)


def _notice_hits(hits):
    """大奖奖品行：优先完整展示，过长时压缩名称并保留数量；返回(行, 是否截断)。"""
    items = [(" ".join(str(name).split()), f"×{number}") for name, number in hits]
    full = "、".join(name + suffix for name, suffix in items)
    if _notice_len("🏆 " + full) <= NOTICE_WIDTH:
        return "🏆 " + full, False
    compact = "、".join(name.replace(" ", "") + suffix for name, suffix in items)
    if _notice_len("🏆" + compact) <= NOTICE_WIDTH:
        return "🏆" + compact, False
    if len(items) == 1:
        name, suffix = items[0]
        room = max(1, NOTICE_WIDTH - _notice_len("🏆 ") - _notice_len(suffix))
        return f"🏆 {_notice_fit(name, room)}{suffix}", True
    suffix = f"等{len(items)}项"
    room = max(1, NOTICE_WIDTH - _notice_len("🏆 ") - _notice_len(suffix))
    return f"🏆 {_notice_fit(items[0][0], room)}{suffix}", True


def _notice_amount(value, unit):
    text = format_magic(value)
    return f"{text} {unit}"


def _notice_single(icon, label, value, unit=""):
    """大奖前五行用：尽量压成一行，依次去掉单位空格、千分位和标签。"""
    value = " ".join(str(value).split())
    compact = value.replace(",", "")
    suffix = f" {unit}" if unit else ""
    candidates = [
        f"{icon} {label}：{value}{suffix}",
        f"{icon} {label}：{compact}{suffix}",
        f"{icon} {label}：{compact}{unit}",
        f"{icon} {label}{compact}{unit}",
    ] if label else []
    candidates += [
        f"{icon} {compact}{unit}",
        f"{icon}{compact}{unit}",
        f"{icon} {compact}",
        f"{icon}{compact}",
    ]
    for candidate in candidates:
        if candidate and _notice_len(candidate) <= NOTICE_WIDTH:
            return candidate
    return _notice_fit(candidates[0], NOTICE_WIDTH)


def network_error_kind(error):
    name = type(error).__name__
    code = getattr(error, "code", None)
    return f"{name}/cURL {int(code)}" if isinstance(code, int) else name


def _safe_exception_info(error):
    """仅记录脱敏异常类型，不输出可能包含 Cookie 或响应正文的异常详情与源码。"""
    return RuntimeError, RuntimeError(network_error_kind(error)), None


def parse_prizes(text, bulk=False):
    if not isinstance(text, str) or not text.strip():
        raise ValueError("missing prize")
    chunks = re.split(r"<br\s*/?>", text, flags=re.IGNORECASE) if bulk else [text]
    prizes = []
    for chunk in chunks:
        clean = unescape(re.sub(r"<[^>]+>", "", chunk)).strip()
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
        else:
            magic += invite_conversion([(name, count)])[1]
    return prizes, magic


def draw_duration_ms(value):
    if isinstance(value, bool) or not isinstance(value, (int, float, str)):
        return None
    try:
        duration = Decimal(str(value))
    except (ValueError, ArithmeticError):
        return None
    return float(duration) if duration.is_finite() and 0 < duration <= 300000 else None


def prize_type(name):
    """把奖品名称归类，供工作台图标与分组使用。"""
    name = str(name or "")
    for keyword, kind in (
        ("谢谢参与", "thankyou"),
        ("临时邀请", "invite"),
        ("邀请", "invite"),
        ("彩虹", "rainbow"),
        ("VIP", "vip"),
        ("改名卡", "rename"),
        ("补签卡", "makeup"),
        ("上传量", "upload"),
        ("魔力", "magic"),
        ("勋章", "medal"),
    ):
        if keyword in name:
            return kind
    return "other"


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
            duration_text = unescape(re.sub(r"<[^>]+>", "", name))
            durations = re.findall(
                r"(?<![\d.+-])(\d+(?:\.\d+)?)\s*"
                r"(天|日|小时|小時|周|星期|days?|hours?|weeks?|[dhw])(?![a-z])",
                duration_text,
                re.IGNORECASE,
            )
            days = Decimal(0)
            for amount, unit in durations:
                unit = unit.lower()
                factor = (
                    Decimal(1) / 24
                    if unit in ("小时", "小時", "hour", "hours", "h")
                    else Decimal(7)
                    if unit in ("周", "星期", "week", "weeks", "w")
                    else Decimal(1)
                )
                days += Decimal(amount) * factor
            if days > 0 and days.is_finite() and days <= Decimal("1e308"):
                totals["彩虹ID天数"] += float(days) * count
            else:
                totals["彩虹ID未识别时长次数"] += count
        elif "VIP" in name:
            totals["VIP中奖次数"] += count
        elif "勋章" in name:
            totals["勋章中奖次数"] += count
        elif "改名卡" in name:
            totals["改名卡中奖次数"] += count
        elif "补签卡" in name:
            totals["补签卡中奖次数"] += count
        elif "上传量" in name:
            amount = re.search(
                r"(\d+(?:\.\d+)?)\s*GB", name.replace(",", ""), re.IGNORECASE
            )
            if amount:
                totals["上传GB"] += float(amount.group(1)) * count
            else:
                totals["上传量中奖次数"] += count
        elif "魔力" not in name:
            totals["其他奖品"] += count
    return totals


class _BalanceReadUnavailable(RuntimeError):
    """余额只读请求的网络或临时 HTTP 故障已耗尽一组重试。"""


class _DrawNotSubmitted(RuntimeError):
    """站点已明确拒绝，后续预检中断；没有结果未知的付费请求。"""


class _MailError(RuntimeError):
    """仅携带插件生成的清信阶段及原因，可安全显示给用户。"""


class _InviteInventoryUnavailable(RuntimeError):
    """库存初读失败，尚未发送本次回收请求，可稍后重新检查。"""


class _InviteReclaimIncomplete(RuntimeError):
    """
    保留回收中断前已逐个核验的数量，不计入结果未知的请求。
    """

    def __init__(self, message, reclaimed):
        """
        保存失败原因与已确认数量。

        :param message: 现有回收失败说明
        :param reclaimed: 本次调用中已确认回收的邀请数
        """
        super().__init__(message)
        self.reclaimed = reclaimed


class BaoziLottery(_PluginBase):
    plugin_name = "包子幸运大转盘·焕新版"
    plugin_desc = "包子幸运大转盘焕新版：Vue 四页工作台，奶油暖橙配色与毛玻璃质感；单抽/官方十连、稳定发送间隔、余额超时只读恢复、魔力护栏、奖品统计、通知与中奖站内信清理；可选自动回收临时邀请（测试功能，默认关闭）。抽奖消耗站点魔力。"
    plugin_icon = "https://raw.githubusercontent.com/JinxJie/MoviePilot-Plugins/main/icons/baozilottery.png"
    plugin_version = "3.1.5"
    plugin_author = "JinxJie"
    author_url = "https://github.com/JinxJie"
    plugin_config_prefix = "baozilottery_"
    plugin_order = 0
    auth_level = 2
    BASE = "https://p.t-baozi.cc"
    MAX_RECLAIM = 100
    RECLAIM_RETRY_SECONDS = 60
    # 两次回收之间的最小间隔，避免连续提交被站点静默丢弃；10 秒与原行为一致。
    RECLAIM_MIN_INTERVAL = 10
    # 明确拒绝后的补试次数与等待上限；本轮抽奖优先，长等待封顶后继续补试。
    REFUSAL_MAX_ATTEMPTS = 6
    REFUSAL_MAX_DELAY = 120
    # 余额只读连续失败后的冷却与会话重建轮数；本轮抽奖等待恢复而不是结束。
    BALANCE_RECOVER_COOLDOWN = 30
    # 读不到余额时只重建一次会话再试，随后沿用上次已知值，不为只读预检拖住本轮。
    BALANCE_RECOVER_ROUNDS = 1
    # 站点限流补试耗尽后的冷却，随后继续本轮同一目标。
    THROTTLE_COOLDOWN = 60
    # 付费结果连续未知的上限；达到后暂停本轮（不记为失败，保留待核对记录）。
    UNKNOWN_RESULT_MAX_STREAK = 3
    # 连续多次提交后页面库存仍不下降，视为站点本轮不执行，只暂停回收。
    RECLAIM_MAX_NO_EFFECT = 3
    STOP_TIMEOUT = 35

    def __init__(self):
        super().__init__()
        self._lock = threading.Lock()
        self._submit_lock = threading.RLock()
        self._run_finished = threading.Event()
        self._run_finished.set()
        self._run_thread = None
        self._service_stopping = False
        self._stop_cause = None
        self._last_stop_reason = None
        self._last_error = None
        self._phase = "idle"
        self._workbench_starting = False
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
        self._draw_interval = 8
        self._draw_successes = 0
        self._notify = True
        self._clean_mail = False
        self._auto_reclaim = False
        self._use_system_proxy = False
        self._proxy = ""

    def init_plugin(self, config=None):
        with self._submit_lock:
            config = config or {}
            self._run_generation += 1
            if self._lock.locked():
                self._stop_cause = "manual" if config.get("stop_current") else "config"
                self._stop_requested.set()
            else:
                self._stop_cause = None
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
            self._auto_reclaim = bool(config.get("auto_reclaim", False))
            self._use_system_proxy = bool(config.get("use_system_proxy", False))
            self._proxy = str(config.get("proxy") or "").strip()
            logger.info("包子自动回收配置：%s，Cookie 来源=%s，触发方式=%s",
                        "开启" if self._auto_reclaim else "关闭", self._cookie_source,
                        "抽奖运行期间" if self._auto_reclaim else "不触发")
            if config.get("onlyonce") or config.get("stop_current") or config.get("confirm_unknown"):
                self.update_config({"enabled": self._enabled, "cookie": self._cookie,
                                    "cookie_source": self._cookie_source,
                                    "cron": self._cron, "mode": self._mode,
                                    "count": self._count, "maximum": self._maximum, "continuous": self._continuous,
                                    "notify_interval": self._notify_interval,
                                    "big_prize_keywords": self._big_prize_keywords, "grand_stop": self._grand_stop,
                                    "stop_current": False, "confirm_unknown": False,
                                    "reserve": self._reserve, "interval": self._interval,
                                    "notify": self._notify, "clean_mail": self._clean_mail,
                                    "auto_reclaim": self._auto_reclaim,
                                    "use_system_proxy": self._use_system_proxy,
                                    "proxy": self._proxy, "onlyonce": False})
                if config.get("confirm_unknown"):
                    if self._lock.locked() or self._service_stopping:
                        logger.warning("包子未知结果确认未执行：请等待当前任务完全结束后重新确认")
                    else:
                        self._archive_pending()
                        reclaim_pending = self._reclaim_ledger().get("pending")
                        if reclaim_pending:
                            self._settle_reclaim({**reclaim_pending, "reclaim_count": 0,
                                                  "reclaim_magic": 0, "reclaim_unconfirmed": 1,
                                                  "outcome": "用户已核对，历史收入不补算"})
                        history = self._stored("unknown_history", [])
                        stamp = datetime.now().astimezone().isoformat(timespec="seconds")
                        updated = [
                            {**item, "handled": True, "handled_at": item.get("handled_at") or stamp}
                            if isinstance(item, dict) and not item.get("handled")
                            else item
                            for item in history
                        ]
                        if updated != history:
                            self._write("unknown_history", updated)
                        self._write("unknown_mail_guard", False)
                        logger.info("包子未知结果已由用户确认核对；后续中奖邮件清理仍按自动清理设置执行，历史记录仍保留")
                if config.get("onlyonce") and not config.get("stop_current"):
                    threading.Thread(target=copy_context().run, args=(self._run,),
                                     daemon=True, name="baozi-lottery-once").start()

    def _proxy_value(self):
        if not self._use_system_proxy:
            return self._proxy
        raw = getattr(settings, "PROXY", None)
        value = (
            (raw.get("https") or raw.get("http"))
            if isinstance(raw, dict)
            else getattr(raw, "host", None)
        )
        return str(
            value or os.environ.get("PROXY_HOST") or os.environ.get("https_proxy") or ""
        ).strip()

    def _resolve_cookie(self):
        if self._cookie_source == "manual":
            if not self._cookie:
                raise RuntimeError("未配置包子站 Cookie")
            return self._cookie
        try:
            from app.db.oper.site import SiteOper

            site = SiteOper().get_by_domain("t-baozi.cc")
        except ImportError:
            raise RuntimeError(
                "当前宿主无法读取站点管理 Cookie，请改用手动填写"
            ) from None
        except Exception as exc:
            logger.warning(
                "包子站点 Cookie 读取失败：%s",
                type(exc).__name__,
                exc_info=_safe_exception_info(exc),
            )
            raise RuntimeError("读取站点管理 Cookie 失败，请检查站点配置") from None
        cookie = getattr(site, "cookie", None)
        if not cookie:
            raise RuntimeError("站点管理中没有 t-baozi.cc 的 Cookie")
        return cookie

    def _session(self):
        cookie = self._resolve_cookie()
        if curl_requests is None:
            raise RuntimeError("缺少 curl_cffi 依赖")
        session = curl_requests.Session(impersonate="chrome110", trust_env=False)
        proxy = self._proxy_value()
        if proxy:
            session.proxies = {"http": proxy, "https": proxy}
        # The site uses the browser's complete cookie header, not a token-only API.
        session.headers.update(
            {
                "Cookie": cookie,
                "User-Agent": "Mozilla/5.0",
                "Accept": "application/json, text/javascript, */*; q=0.01",
                "X-Requested-With": "XMLHttpRequest",
                "Origin": self.BASE,
                "Referer": self.BASE + "/plugin/lucky-draw",
            }
        )
        return session

    def _read_page(self, session):
        """仅对余额只读请求的网络故障和临时 HTTP 错误进行有界重试。"""
        generation = self._run_generation
        failure = "未知错误"
        delays = (0, 2, 5, 10, 20)
        retry_after = 0
        for attempt, delay in enumerate(delays, start=1):
            if delay:
                if self._stop_requested.is_set() or generation != self._run_generation:
                    raise RuntimeError("配置已变更或收到停止请求，取消余额读取重试")
                delay = max(delay, retry_after)
                logger.info(
                    "包子余额只读重试：等待 %s 秒，下一次=%s/%s",
                    delay,
                    attempt,
                    len(delays),
                )
                self._stop_requested.wait(delay)
                if self._stop_requested.is_set() or generation != self._run_generation:
                    raise RuntimeError("配置已变更或收到停止请求，取消余额读取重试")
            retry_after = 0
            started = time.monotonic()
            try:
                response = session.get(
                    self.BASE + "/plugin/lucky-draw", timeout=(8, 12)
                )
            except _REQUEST_ERRORS as exc:
                failure = network_error_kind(exc)
                logger.warning(
                    "包子余额 GET 网络失败：%s；耗时=%.1f秒，尝试=%s/%s",
                    failure,
                    time.monotonic() - started,
                    attempt,
                    len(delays),
                )
                continue
            if response.status_code in (408, 429, 500, 502, 503, 504):
                failure = f"HTTP {response.status_code}"
                retry_after = 30 if response.status_code == 429 else 0
                header = str(
                    (getattr(response, "headers", None) or {}).get("Retry-After", "")
                ).strip()
                if header.isascii() and header.isdigit():
                    if len(header) > 3 or int(header) > 300:
                        raise RuntimeError(
                            "站点要求等待超过 300 秒，已停止本轮，请稍后运行"
                        )
                    retry_after = max(retry_after, int(header))
                logger.warning(
                    "包子余额 GET 临时失败：%s，尝试=%s/%s",
                    failure,
                    attempt,
                    len(delays),
                )
                continue
            if response.status_code != 200 or "login.php" in str(
                getattr(response, "url", "")
            ):
                raise RuntimeError(
                    f"页面读取失败或登录失效（HTTP {response.status_code}）"
                )
            cost, balance = parse_page(response.text)
            if (
                cost is None
                or balance is None
                or balance < 0
                or not Decimal(str(balance)).is_finite()
            ):
                raise RuntimeError("无法确认站点魔力余额与单次消耗")
            return cost, balance
        raise _BalanceReadUnavailable(
            f"余额页面读取连续{len(delays)}次失败（{failure}）；请检查站点或代理网络"
        )

    def _invite_page(self, session):
        try:
            response = session.get(
                self.BASE + "/mybonus.php", timeout=(8, 12), allow_redirects=False
            )
        except Exception as exc:
            raise RuntimeError(
                f"临时邀请读取网络异常（{network_error_kind(exc)}）"
            ) from exc
        if response.status_code != 200 or "login.php" in str(
            getattr(response, "url", "")
        ):
            raise RuntimeError(
                f"临时邀请页面读取失败或登录失效（HTTP {response.status_code}）"
            )
        return response.text

    def _read_invites(self, session):
        try:
            return parse_invites(self._invite_page(session))
        except ValueError:
            raise RuntimeError("无法确认当前临时邀请数，已跳过回收") from None

    def _read_invite_snapshot(self, session):
        html = self._invite_page(session)
        try:
            count = parse_invites(html)
        except ValueError:
            raise RuntimeError("无法确认当前临时邀请数") from None
        try:
            form = parse_invite_reclaim_form(html)
        except ValueError:
            form = None
        if count and form is None:
            raise RuntimeError("无法确认临时邀请回收表单")
        if form is not None:
            try:
                form["reward"] = parse_invite_reward(html)
            except ValueError:
                form["reward"] = None
        return count, form

    def _reclaim_ledger(self):
        """读取独立回收账本；不从历史邀请奖品或余额差推算旧收入。"""
        return self._stored("reclaim_ledger", {"sequence": 0, "total": {}, "days": {}, "facts": []})

    def _settle_reclaim(self, fact):
        """在同一持久化对象中提交事实与增量累计，重复操作号不再计入。"""
        ledger = self._reclaim_ledger()
        if any(item["id"] == fact["id"] for item in ledger["facts"]):
            return
        if not ledger.get("pending") or ledger["pending"]["id"] != fact["id"]:
            raise RuntimeError("邀请回收提交事实缺失，暂停回收")
        day = fact["time"][:10]
        for totals in (ledger["total"], ledger["days"].setdefault(day, {})):
            for key in ("reclaim_count", "reclaim_magic", "reclaim_unconfirmed"):
                totals[key] = totals.get(key, 0) + fact.get(key, 0)
        ledger["facts"] = [*ledger["facts"], fact][-200:]
        ledger.pop("pending", None)
        self._write("reclaim_ledger", ledger)

    def _reclaim_invites(self, session, generation):
        """
        页面出现临时邀请就回收，不做专门的提交后复核。

        每轮先读取页面实际库存：只要还有临时邀请就提交一次；
        下一轮的读取顺带确认上一笔是否生效，库存下降才计入已回收。
        任何失败都只暂停本轮回收，不会中断抽奖、统计、清信与通知。
        """
        def stopped():
            return (not self._auto_reclaim or self._stop_requested.is_set()
                    or generation != self._run_generation)

        if stopped():
            logger.info("包子邀请检查跳过：回收已关闭、收到停止请求或配置已变更")
            return 0

        reclaimed = 0
        no_effect = 0
        pending = None  # 只核对本次调用自己提交的一笔，不补算历史未知收入。
        ledger = self._reclaim_ledger()
        if ledger.get("pending"):
            logger.warning("包子邀请回收跳过：上次提交库存变化未确认；抽奖继续，不补记历史收入")
            return 0
        while reclaimed < self.MAX_RECLAIM:
            if pending is not None:
                self._stop_requested.wait(max(self.RECLAIM_MIN_INTERVAL, self._interval))
                if stopped():
                    logger.info("包子邀请回收中止：收到停止请求或配置已变更，已回收 %s 个", reclaimed)
                    return reclaimed
            try:
                count, form = self._read_invite_snapshot(session)
            except RuntimeError as exc:
                if pending is None and not reclaimed:
                    raise _InviteInventoryUnavailable(str(exc)) from exc
                logger.warning("包子临时邀请库存读取失败，暂停本轮回收：已回收 %s 个；%s", reclaimed, exc)
                return reclaimed
            if pending is not None:
                if count < pending["before"]:
                    # 一次 POST 只回收一个；外部操作造成更多下降也不能归给本插件。
                    self._settle_reclaim({**pending, "reclaim_count": 1,
                                          "reclaim_magic": pending["reward"] or 0,
                                          "reclaim_unconfirmed": int(pending["reward"] is None),
                                          "after": count})
                    reclaimed += 1
                    no_effect = 0
                    logger.info("包子临时邀请已确认回收：本轮 %s 个，当前剩余 %s 个", reclaimed, count)
                    if reclaimed >= self.MAX_RECLAIM:
                        logger.warning("包子临时邀请回收达到本轮 %s 个上限，暂停本轮回收", self.MAX_RECLAIM)
                        return reclaimed
                else:
                    no_effect += 1
                    logger.warning(
                        "包子临时邀请回收提交后库存未下降：提交前=%s，当前=%s（第 %s/%s 次）",
                        pending["before"], count, no_effect, self.RECLAIM_MAX_NO_EFFECT,
                    )
                    ledger = self._reclaim_ledger()
                    ledger.pop("pending", None)
                    self._write("reclaim_ledger", ledger)
                    if no_effect >= self.RECLAIM_MAX_NO_EFFECT:
                        logger.warning(
                            "包子自动回收暂停：连续 %s 次提交后库存未下降；"
                            "本轮不再回收，抽奖、统计与清信不受影响",
                            no_effect,
                        )
                        return reclaimed
                pending = None
            if count <= 0:
                logger.info("包子临时邀请库存已清空：本轮回收 %s 个%s",
                            reclaimed, "，无需回收" if reclaimed == 0 else "")
                return reclaimed
            logger.info("包子当前临时邀请：%s 个，准备回收", count)
            if form is None:
                logger.warning("包子发现 %s 个临时邀请但无法确认回收表单，暂停本轮回收", count)
                return reclaimed
            with self._submit_lock:
                if stopped():
                    logger.info("包子邀请回收中止：收到停止请求或配置已变更，已回收 %s 个", reclaimed)
                    return reclaimed
                target = urljoin(self.BASE + "/mybonus.php", form["action"])
                origin = urlsplit(self.BASE)
                parsed_target = urlsplit(target)
                if (parsed_target.scheme != origin.scheme or parsed_target.netloc != origin.netloc
                        or parsed_target.path != "/mybonus.php"):
                    raise _InviteReclaimIncomplete("临时邀请回收表单提交地址不安全，已停止本轮回收", reclaimed)
                ledger = self._reclaim_ledger()
                ledger["sequence"] += 1
                pending = {"id": ledger["sequence"], "before": count,
                           "reward": form.get("reward"),
                           "time": datetime.now().astimezone().isoformat(timespec="seconds"),
                           "draw_sequence": getattr(self, "_reclaim_draw_sequence", None)}
                ledger["pending"] = pending
                self._write("reclaim_ledger", ledger)
                logger.info("包子临时邀请回收提交：页面显示 %s 个，本次回收 1 个，返还魔力=%s", count,
                            pending["reward"] if pending["reward"] is not None else "未能读取，不估算")
                try:
                    response = session.post(target, data=form["data"],
                                            headers={"Referer": self.BASE + "/mybonus.php"},
                                            timeout=(8, 20), allow_redirects=False)
                except Exception as exc:  # noqa: BLE001 - curl_cffi 异常类型不稳定，须全部收敛
                    logger.warning("包子临时邀请回收提交失败，暂停本轮回收：已回收 %s 个；%s",
                                   reclaimed, network_error_kind(exc))
                    return reclaimed
            status = response.status_code
            location = str((getattr(response, "headers", None) or {}).get("Location", ""))
            if ("login.php" in location or "login.php" in str(getattr(response, "url", ""))
                    or status in (401, 403)):
                raise _InviteReclaimIncomplete("临时邀请回收登录失效，已停止本轮回收", reclaimed)
            if status not in (200, 302, 303):
                logger.warning("包子临时邀请回收未确认（HTTP %s），暂停本轮回收：已回收 %s 个",
                               status, reclaimed)
                return reclaimed
        logger.warning("包子临时邀请回收达到本轮 %s 个上限，暂停本轮回收", self.MAX_RECLAIM)
        return reclaimed

    def _run_reclaim_scheduled(self):
        # 兼容宿主尚未移除的旧分钟任务；回收由当前抽奖流程触发。
        return False, "独立邀请回收任务已停用，仅在抽奖运行期间检查"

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

    def _draw_statistics(self, history):
        statistics = self.get_data("statistics")
        initialize = statistics is None
        if initialize:
            statistics = {"total": {}, "days": {}, "last_sequence": 0}
        for item in history:
            sequence = item.get("sequence", 0)
            if not initialize:
                if sequence <= statistics["last_sequence"]:
                    continue
                if sequence != statistics["last_sequence"] + 1:
                    raise RuntimeError("抽奖累计记录不连续，已停止，请核对本地记录")
            day = str(item.get("time", ""))[:10]
            for totals in (statistics["total"], statistics["days"].setdefault(day, {})):
                totals["rounds"] = totals.get("rounds", 0) + 1
                for key in ("count", "cost", "magic"):
                    totals[key] = totals.get(key, 0) + item.get(key, 0)
                for key in ("invite_conversion_count", "invite_conversion_magic"):
                    if item.get(key):
                        totals[key] = totals.get(key, 0) + item[key]
                prizes = totals.setdefault("prizes", {})
                for name, count in item.get("prizes", []):
                    prizes[name] = prizes.get(name, 0) + count
            statistics["last_sequence"] = max(statistics["last_sequence"], sequence)
        return statistics

    @staticmethod
    def _unknown_identity(entry):
        if not isinstance(entry, dict):
            return entry
        return {key: value for key, value in entry.items() if key not in ("handled", "handled_at")}

    def _archive_pending(self):
        pending = self.get_data("pending")
        if pending:
            self._write("unknown_mail_guard", True)
            unknown = self._stored("unknown_history", [])
            if self._unknown_identity(pending) not in [self._unknown_identity(item) for item in unknown]:
                self._write("unknown_history", [*unknown, pending][-200:])
            self._write("pending", None)
        return pending

    def _mark_unknown_handled(self):
        """历史未知结果已在通知中提示一次，自动标记已处理，后续不再重复提示。"""
        try:
            history = self._stored("unknown_history", [])
            stamp = datetime.now().astimezone().isoformat(timespec="seconds")
            changed = False
            updated = []
            for item in history:
                if isinstance(item, dict) and not item.get("handled"):
                    updated.append({**item, "handled": True, "handled_at": stamp})
                    changed = True
                else:
                    updated.append(item)
            if changed:
                self._write("unknown_history", updated)
            if self.get_data("unknown_mail_guard") is not False:
                self._write("unknown_mail_guard", False)
        except Exception as exc:
            logger.warning("包子历史未知结果标记已处理失败：%s", type(exc).__name__)

    def _archive_unknown_continue(self):
        """
        归档一笔结果未知的请求并清空待核对标记，但不阻断中奖邮件清理。

        本轮继续抽奖，靠下一笔的余额变化重新校准；未知奖品始终不补记。
        """
        pending = self.get_data("pending")
        if pending:
            # 每笔未确认请求都独立入档，不用内容去重（同一秒内两笔参数可能相同）。
            unknown = self._stored("unknown_history", [])
            self._write("unknown_history", [*unknown, pending][-200:])
            self._write("pending", None)
        return pending

    def _unknown_mail_guard(self):
        guard = self.get_data("unknown_mail_guard")
        if guard is True:
            return True
        history = self._stored("unknown_history", [])
        return any(not (isinstance(item, dict) and item.get("handled")) for item in history)

    @staticmethod
    def _retry_after_seconds(response):
        header = str(
            (getattr(response, "headers", None) or {}).get("Retry-After", "")
        ).strip()
        if header.isascii() and header.isdigit():
            seconds = header.lstrip("0") or "0"
            return int(seconds) if len(seconds) <= 3 else 301
        try:
            retry_at = parsedate_to_datetime(header)
            if retry_at.tzinfo is None:
                retry_at = retry_at.replace(tzinfo=UTC)
            return max(0, (retry_at - datetime.now(UTC)).total_seconds())
        except (ValueError, TypeError, OverflowError):
            return 0

    def _paid(self, session, bulk):
        path = "/plugin/lucky-draw-bulk" if bulk else "/plugin/lucky-draw"
        started = time.monotonic()
        try:
            response = session.post(
                self.BASE + path,
                data={"option": "0"} if bulk else {},
                headers={
                    "Content-Type": "application/x-www-form-urlencoded; charset=UTF-8"
                },
                timeout=(10, 50),
                allow_redirects=False,
            )
        except Exception as exc:
            kind = network_error_kind(exc)
            logger.warning(
                "包子抽奖 POST 网络失败：%s；耗时=%.1f秒；结果未知，不重试",
                kind,
                time.monotonic() - started,
                exc_info=_safe_exception_info(exc),
            )
            raise RuntimeError(
                f"抽奖请求网络异常（{kind}），结果未知；不重发付费请求，请在站点核对"
            ) from None
        try:
            payload = response.json()
        except Exception as exc:
            logger.warning(
                "包子抽奖 POST 解析失败：HTTP %s，%s；结果未知，不重试",
                response.status_code,
                type(exc).__name__,
                exc_info=_safe_exception_info(exc),
            )
            raise RuntimeError("抽奖响应不明，已暂停后续消费，请在站点核对") from None
        if not isinstance(payload, dict):
            logger.warning(
                "包子抽奖 POST 返回格式异常：HTTP %s；结果未知，不重试",
                response.status_code,
            )
            raise TypeError("抽奖响应不明，已暂停后续消费，请在站点核对")
        if response.status_code == 200 and payload.get("ret") == 0:
            data = payload.get("data")
            try:
                prizes, magic = parse_prizes(
                    data.get("prize_text") if isinstance(data, dict) else None, bulk
                )
                return (
                    prizes,
                    magic,
                    draw_duration_ms(data.get("duration"))
                    if isinstance(data, dict)
                    else None,
                )
            except ValueError:
                logger.warning(
                    "包子抽奖 POST 奖品格式异常：HTTP 200，ret=0；结果未知，不重试"
                )
                raise RuntimeError(
                    "抽奖响应不明，已暂停后续消费，请在站点核对"
                ) from None
        message = str(payload.get("msg") or "")
        if (
            response.status_code in (200, 400, 429)
            and payload.get("ret") not in (None, 0)
            and any(
                x in message
                for x in (
                    "不足",
                    "不够",
                    "上限",
                    "用完",
                    "已达",
                    "请登录",
                    "未登录",
                    "权限",
                    "重复",
                    "请稍后",
                    "频繁",
                    "太快",
                    "冷却",
                )
            )
        ):
            category = next(
                x
                for x in (
                    "不足",
                    "不够",
                    "上限",
                    "用完",
                    "已达",
                    "请登录",
                    "未登录",
                    "权限",
                    "重复",
                    "请稍后",
                    "频繁",
                    "太快",
                    "冷却",
                )
                if x in message
            )
            logger.warning(
                "包子抽奖 POST 明确拒绝：HTTP %s，类别=%s，未计入消费",
                response.status_code,
                category,
            )
            reason = (
                "魔力不足" if category in ("不足", "不够") else f"站点拒绝：{category}"
            )
            return None, reason, self._retry_after_seconds(response)
        logger.warning(
            "包子抽奖 POST 响应未能确认：HTTP %s；结果未知，不重试",
            response.status_code,
        )
        raise RuntimeError("抽奖响应不明，已暂停后续消费，请在站点核对")

    def _paid_with_refusal_retry(
        self, session, bulk, cost, balance, sent_at, generation
    ):
        """
        站点明确拒绝时按退避补试，本轮抽奖优先。

        只有一种情况必须停手：拒绝后余额减少了本次消耗，说明站点其实已扣费，
        再提交会造成重复消费。余额增加、其他变动或复核读取失败都视为与本笔无关，
        继续补试，不结束本轮。
        """
        transient = (
            "站点拒绝：重复",
            "站点拒绝：请稍后",
            "站点拒绝：频繁",
            "站点拒绝：太快",
            "站点拒绝：冷却",
        )
        marker = self.get_data("pending")
        reason = ""
        retry_after = 0
        ceiling = self.REFUSAL_MAX_DELAY

        def charged():
            """
            只读复核余额：返回 True 表示本次消耗已被扣除，必须停手。

            读取失败返回 False 并记录日志，交由后续提交自行判断。
            """
            try:
                current_cost, current_balance = self._read_page(session)
            except (RuntimeError, *_REQUEST_ERRORS) as exc:
                logger.warning(
                    "包子拒绝后余额复核失败（不中断本轮）：%s", network_error_kind(exc)
                )
                return False
            if current_cost == cost and current_balance <= balance - cost:
                return True
            if current_balance != balance:
                logger.info(
                    "包子拒绝后余额变动与本笔消耗不符，继续补试：拒绝前=%s，当前=%s，单抽=%s",
                    format_magic(balance),
                    format_magic(current_balance),
                    format_magic(cost),
                )
            return False

        for attempt in range(self.REFUSAL_MAX_ATTEMPTS + 1):
            if attempt:
                # 本轮优先：配置间隔、退避与 Retry-After 统一受 ceiling 约束。
                delay = min(
                    max(
                        self._interval,
                        self._draw_interval,
                        10 * (2 ** (attempt - 1)),
                        retry_after,
                    ),
                    ceiling,
                )
                self._draw_interval = delay
                logger.warning(
                    "包子站点临时拒绝：%s，等待 %s 秒后补试（%s/%s）",
                    reason,
                    delay,
                    attempt,
                    self.REFUSAL_MAX_ATTEMPTS,
                )
                self._stop_requested.wait(delay)
                if self._stop_requested.is_set() or generation != self._run_generation:
                    return (None, "配置已变更或收到停止请求"), sent_at
                if charged():
                    raise _DrawNotSubmitted(
                        "站点已拒绝并扣除了本次消耗；已停止且未重复提交，请核对站点"
                    )
                sent_at = time.monotonic()
                logger.info(
                    "包子抽奖临时拒绝后补试：%s/%s，类型=%s，余额=%s",
                    attempt,
                    self.REFUSAL_MAX_ATTEMPTS,
                    "十连" if bulk else "单抽",
                    format_magic(balance),
                )
            # 停止和配置重载与付费提交互斥；只读预检后仍须再次检查。
            with self._submit_lock:
                if self._stop_requested.is_set() or generation != self._run_generation:
                    return (None, "配置已变更或收到停止请求"), sent_at
                if attempt:
                    try:
                        self._write("pending", marker)
                    except Exception:  # noqa: BLE001 - 保存失败即视为未提交，不能误报未知消费
                        raise _DrawNotSubmitted(
                            "站点已明确拒绝；无法保存重试标记，未再次提交抽奖"
                        ) from None
                    if (
                        self._stop_requested.is_set()
                        or generation != self._run_generation
                    ):
                        self._write("pending", None)
                        return (None, "配置已变更或收到停止请求"), sent_at
                result = self._paid(session, bulk)
            if result[0] is not None:
                return result, sent_at
            self._write("pending", None)
            if result[1] not in transient:
                return result, sent_at
            self._draw_successes = 0
            reason, retry_after = result[1:]
            retry_after = min(retry_after, ceiling)
            if attempt < self.REFUSAL_MAX_ATTEMPTS and charged():
                raise _DrawNotSubmitted(
                    "站点已拒绝并扣除了本次消耗；已停止且未重复提交，请核对站点"
                )
        return (
            None,
            f"{reason}；补试 {self.REFUSAL_MAX_ATTEMPTS} 次仍被限流，稍后继续本轮",
        ), sent_at

    def _notify_result(self, title, lines, *, enabled=None):
        if enabled is None:
            enabled = self._notify
        if enabled and not self._skip_optional_network():
            try:
                self.post_message(mtype=NotificationType.Plugin, title=title,
                                  text="\n".join([_notice_time(), *lines]))
                return True
            except Exception as exc:
                logger.warning("包子抽奖通知发送失败", exc_info=_safe_exception_info(exc))
        return False

    def _skip_optional_network(self):
        """服务停止或普通配置替换时停止辅助联网；手动停止仍保留清信。"""
        return self._service_stopping or self._stop_cause == "config"

    def _stop_reason(self, generation=None):
        """按实际来源解释停止，避免把宿主重载误报成用户手动停止。"""
        if self._service_stopping:
            return "插件服务停止或重载，停止当前抽奖"
        if self._stop_cause == "config" or (generation is not None and generation != self._run_generation):
            return "配置已变更，停止当前抽奖"
        return "用户手动停止抽奖"

    def _mail_page(self, session, page=0):
        """有界重试收件箱只读故障；只接受可唯一识别的同源删除表单。"""
        url = self.BASE + f"/messages.php?action=viewmailbox&box=1&page={page}"
        origin = urlsplit(url)
        generation = self._run_generation
        failure = "未知错误"
        retry_after = 0
        for attempt, delay in enumerate((0, 2, 5, 10, 20), start=1):
            if self._skip_optional_network():
                raise _MailError("收件箱只读已中止：插件服务停止或配置重载")
            if delay:
                if self._stop_requested.is_set() or generation != self._run_generation:
                    raise _MailError("收件箱只读重试已中止：配置已变更或收到停止请求")
                delay = max(delay, retry_after)
                logger.info("包子收件箱 GET 只读重试：页码=%s，等待=%s秒，尝试=%s/5", page, delay, attempt)
                self._stop_requested.wait(delay)
                if self._stop_requested.is_set() or generation != self._run_generation:
                    raise _MailError("收件箱只读重试已中止：配置已变更或收到停止请求")
            retry_after = 0
            try:
                started = time.monotonic()
                if hasattr(self, "_mail_requests"):
                    self._mail_requests["GET"] += 1
                response = session.get(url, timeout=(8, 12), allow_redirects=False)
                logger.info("包子清信 GET：页码=%s，HTTP=%s，耗时=%.3f秒", page,
                            response.status_code, time.monotonic() - started)
            except _REQUEST_ERRORS as exc:
                failure = network_error_kind(exc)
                logger.warning("包子收件箱 GET 网络失败：页码=%s，尝试=%s/5，原因=%s", page, attempt, failure)
                continue
            if response.status_code in (408, 429, 500, 502, 503, 504):
                failure = f"HTTP {response.status_code}"
                retry_after = max(30 if response.status_code == 429 else 0, self._retry_after_seconds(response))
                if retry_after > 300:
                    raise _MailError("收件箱读取暂停：站点要求等待超过 300 秒，未继续提交删除")
                logger.warning("包子收件箱 GET 临时失败：页码=%s，尝试=%s/5，原因=%s", page, attempt, failure)
                continue
            target = urlsplit(str(getattr(response, "url", "") or url))
            query = parse_qs(target.query)
            if (response.status_code != 200 or target.scheme != origin.scheme
                    or target.netloc != origin.netloc or target.path != origin.path
                    or query.get("action") != ["viewmailbox"] or query.get("box") != ["1"]):
                raise _MailError(f"收件箱读取失败或登录失效（HTTP {response.status_code}），已停止清理")
            if _mail_form(response.text, url) is None:
                raise _MailError("收件箱无法唯一确认删除表单，已停止清理；未将未识别页面视为删除成功")
            return url, response.text
        raise _MailError(f"收件箱读取连续5次失败（{failure}），请检查站点或代理网络")

    def _post_mail_batch(self, session, page, url, ids, form):
        """
        使用已校验的真实表单提交，并只读核验；未知结果不得触发再次提交。

        :param form: 当前收件箱唯一可确认的删除表单，包含隐藏字段
        :return: 仍存在的目标 ID 和最新收件箱内容
        :raises _MailError: 登录失效、核验失败，或提交结果未知且仍有目标
        """
        if self._skip_optional_network():
            raise _MailError("站内信删除已中止：插件服务停止或配置重载")
        fields = form["fields"] + [(form["name"], mid) for mid in ids] + [form["button"]]
        # curl_cffi 的字典列表字段不会自动展开，统一编码为重复键。
        status = None
        try:
            started = time.monotonic()
            if hasattr(self, "_mail_requests"):
                self._mail_requests["POST"] += 1
            response = session.post(form["url"], data=urlencode(fields),
                                    headers={"Referer": url, "Content-Type": "application/x-www-form-urlencoded"},
                                    timeout=(8, 20), allow_redirects=False)
            status = response.status_code
            logger.info("包子清信 POST：页码=%s，目标=%s，HTTP=%s，耗时=%.3f秒", page,
                        len(ids), status, time.monotonic() - started)
            location = str((getattr(response, "headers", None) or {}).get("Location", ""))
            if status in (401, 403, 429) or "login.php" in location:
                raise _MailError(f"站内信删除提交被拒绝或登录失效（HTTP {status}），已停止清理")
        except _MailError:
            raise
        except _REQUEST_ERRORS as exc:
            logger.warning("包子清信提交网络异常：%s；先只读核验，不重发未知请求", network_error_kind(exc))
        try:
            _, after = self._mail_page(session, page)
        except _MailError as exc:
            raise _MailError(f"站内信删除结果未知；删除后只读核验失败：{exc}") from None
        except (RuntimeError, *_REQUEST_ERRORS) as exc:
            raise _MailError(f"站内信删除结果未知；删除后只读核验异常（{network_error_kind(exc)}）") from None
        mailbox = _Mailbox()
        mailbox.feed(after)
        controls = _MailForms()
        controls.feed(after)
        present = set(mailbox.messages)
        present.update(control["attrs"].get("value", "") for _, _, control in controls.controls
                       if control["attrs"].get("type", "").lower() == "checkbox"
                       or control["attrs"].get("name") == "messages[]")
        remaining = [mid for mid in ids if mid in present]
        if remaining and status not in (200, 302, 303, 400, 404, 405, 413, 422):
            raise _MailError("站内信删除结果未知：核验目标仍存在，已停止清理，不重发请求")
        return remaining, after

    def _clean_mail_form(self, session, page, url, html, ids):
        """
        使用最新真实表单处理剩余目标；仅明确未删除时缩小批量。

        每次提交后重新读取隐藏字段，并且只重试已确认仍存在的精确目标。
        """
        pending = list(ids)
        for size in (50, 20, 5, 1):
            retry = []
            for offset in range(0, len(pending), size):
                chunk = pending[offset:offset + size]
                form = _mail_form(html, url)
                if form is None or not set(chunk).issubset(form["ids"]):
                    raise _MailError("无法唯一确认中奖通知删除表单，已停止重试清理")
                remaining, html = self._post_mail_batch(session, page, url, chunk, form)
                retry.extend(remaining)
            pending = retry
            if not pending:
                return html
        raise _MailError("表单清理多次核验后仍有中奖通知，已停止清理")

    def _clean_messages(self, session):
        """
        首次即使用唯一确认的真实删除表单，核验仍存在时缩小批次。

        仅清理精确主题的中奖通知；删除引起分页前移时重新扫描首页。
        """
        deleted = set()
        pages = {0}
        visited = set()
        verified_home = None
        started = time.monotonic()
        self._mail_requests = {"GET": 0, "POST": 0}
        while pages:
            if self._skip_optional_network():
                raise _MailError("站内信清理已中止：插件服务停止或配置重载")
            page = min(pages)
            pages.remove(page)
            if page == 0 and verified_home is not None:
                url, html = verified_home
                verified_home = None
            else:
                url, html = self._mail_page(session, page)
            mailbox = _Mailbox()
            mailbox.feed(html)
            form = _mail_form(html, url)
            if form is None:
                raise _MailError("无法唯一确认中奖通知删除表单，已停止清理")
            ids = form["ids"]
            if not ids and _has_lottery_subject(html):
                raise _MailError("发现中奖通知但无法唯一识别删除目标，已停止清理")
            if deleted.intersection(ids):
                raise _MailError("已清理的站内信再次出现，已停止清理，请在站点核对")
            if not ids:
                visited.add(page)
                pages.update(number for host, number in mailbox.pages
                             if not host or host == urlsplit(url).netloc)
                pages.difference_update(visited)
                continue
            remaining, html = self._post_mail_batch(session, page, url, ids, form)
            if remaining:
                logger.info("包子清信按真实表单重试：页码=%s，剩余 %s 封", page, len(remaining))
                html = self._clean_mail_form(session, page, url, html, remaining)
            deleted.update(ids)
            logger.info("包子中奖站内信清理：页码=%s，本批确认 %s 封，累计 %s 封", page, len(ids), len(deleted))
            # 首页核验已经返回最新 HTML，直接扫描；其他页删除后仍回首页。
            if page == 0:
                verified_home = (url, html)
            pages = {0}
            visited.clear()
        logger.info("包子清信结束：确认=%s，GET=%s，POST=%s，耗时=%.3f秒", len(deleted),
                    self._mail_requests["GET"], self._mail_requests["POST"], time.monotonic() - started)
        return len(deleted)

    def _run(self):
        with self._submit_lock:
            if self._service_stopping:
                return {"success": False, "message": "插件服务正在停止", "count": 0}
            if not self._lock.acquire(blocking=False):
                return {"success": False, "message": "已有任务运行中"}
            self._run_finished.clear()
            self._run_thread = threading.current_thread()
            generation = self._run_generation
            self._draw_interval = self._interval
            self._draw_successes = 0
            self._reclaim_draw_sequence = None
            self._last_error = None
            self._phase = "running"
            clean_mail = self._clean_mail
            notify = self._notify
        session = None
        summary = Counter()
        spent = won = completed = 0
        success = False
        reason = ""
        last_sent = None
        last_balance = None
        reclaim_active = self._auto_reclaim
        reclaim_retry_at = 0.0
        reclaimed_invites = 0
        reclaim_magic_before = 0
        unknown_streak = 0
        reclaim_status = "尚未完成库存检查" if reclaim_active else "未启用"

        # 本轮记住最近一次成功读取的余额；页面读不到时沿用，下一笔确认后自然刷新。
        known = {"cost": None, "balance": None, "stale": False}

        def read_balance():
            """
            读取余额；失败时沿用上次已知值并重建一次会话，绝不阻塞本轮。

            页面读取是只读预检，不是抽奖前提：读不到就按上次余额继续提交，
            等下一笔成功返回后再校准，避免网络抖动把整轮卡死在等待里。
            """
            nonlocal session
            for attempt in range(self.BALANCE_RECOVER_ROUNDS + 1):
                try:
                    cost_now, balance_now = self._read_page(session)
                except _BalanceReadUnavailable as exc:
                    if attempt == self.BALANCE_RECOVER_ROUNDS:
                        if known["balance"] is None:
                            raise
                        known["stale"] = True
                        logger.warning(
                            "包子余额读取暂不可用，沿用上次已知余额 %s 继续本轮，下一笔确认后重新同步：%s",
                            format_magic(known["balance"]), exc,
                        )
                        return known["cost"], known["balance"]
                    logger.warning("包子余额读取暂不可用，重建会话后重试：%s", exc)
                    if self._stop_requested.is_set() or generation != self._run_generation:
                        raise RuntimeError("配置已变更或收到停止请求，取消余额读取") from None
                    replacement = self._session()
                    previous, session = session, replacement
                    if previous is not replacement:
                        try:
                            previous.close()
                        except (RuntimeError, *_REQUEST_ERRORS) as close_error:
                            logger.warning("包子余额恢复关闭旧会话失败：%s",
                                           network_error_kind(close_error))
                    continue
                known.update(cost=cost_now, balance=balance_now, stale=False)
                return cost_now, balance_now

        def reclaim_if_enabled(trigger, force=False):
            nonlocal reclaim_active, reclaim_retry_at, reclaimed_invites, reclaim_status
            if not self._auto_reclaim or self._stop_requested.is_set() or generation != self._run_generation:
                return
            if reclaim_active and (force or time.monotonic() >= reclaim_retry_at):
                logger.info("包子邀请回收检查开始：触发=%s，已确认抽奖=%s 次，累计回收=%s 个",
                            trigger, completed, reclaimed_invites)
                try:
                    reclaimed_invites += self._reclaim_invites(session, generation)
                    reclaim_status = f"已确认回收 {reclaimed_invites} 个临时邀请"
                    if self._reclaim_ledger().get("pending"):
                        reclaim_active = False
                        reclaim_status += "；回收已暂停，有 1 笔库存变化待确认，核对后使用确认未知结果恢复"
                    if reclaim_retry_at:
                        logger.info("包子自动回收库存检查已恢复")
                    reclaim_retry_at = 0
                except _InviteInventoryUnavailable as exc:
                    reclaim_retry_at = time.monotonic() + self.RECLAIM_RETRY_SECONDS
                    reclaim_status = f"已确认回收 {reclaimed_invites} 个临时邀请；本次库存读取失败，未发送回收请求，等待重试"
                    logger.warning(
                        "包子临时邀请库存读取失败：%s；未发送回收请求，%s 秒后重新检查",
                        exc,
                        self.RECLAIM_RETRY_SECONDS,
                    )
                except RuntimeError as exc:
                    if isinstance(exc, _InviteReclaimIncomplete):
                        reclaimed_invites += exc.reclaimed
                    reclaim_active = False
                    reclaim_retry_at = 0
                    reclaim_status = f"回收已暂停，已确认回收 {reclaimed_invites} 个；{exc}"
                    logger.warning("包子本轮自动回收已暂停：%s；本轮不再发送回收请求，请核对站点", exc)
                except Exception as exc:  # noqa: BLE001 - 实验功能必须与主流程隔离
                    # 实验功能故障不得影响抽奖、统计、清信和通知，只暂停本轮回收。
                    reclaim_active = False
                    reclaim_retry_at = 0
                    reclaim_status = (f"回收已暂停（测试功能异常），已确认回收 {reclaimed_invites} 个；"
                                      f"{network_error_kind(exc)}")
                    logger.warning("包子本轮自动回收因未预期异常暂停：%s；抽奖继续", type(exc).__name__,
                                   exc_info=_safe_exception_info(exc))

        try:
            logger.info("包子抽奖自动回收：%s，插件版本=%s，检查时机=开始前及每次抽奖确认后",
                        "开启" if reclaim_active else "关闭", self.plugin_version)
            if self._stop_requested.is_set():
                raise RuntimeError("用户手动停止抽奖")
            try:
                reclaim_magic_before = self._reclaim_ledger()["total"].get("reclaim_magic", 0)
            except Exception as exc:
                reclaim_active = False
                logger.warning("包子回收账本读取失败，辅助回收暂停：%s", network_error_kind(exc))
            history = self._stored("history", [])
            statistics = self._draw_statistics(history)
            if self.get_data("statistics") != statistics:
                self._write("statistics", statistics)
            session = self._session()
            reclaim_if_enabled("抽奖开始")
            cost, balance = read_balance()
            last_balance = balance
            logger.info("包子抽奖预检：余额=%s 魔力，单抽成本=%s，保留=%s，模式=%s，兜底间隔=%s秒",
                        format_magic(balance), cost, self._reserve, self._mode, self._interval)
            pending = self.get_data("pending")
            if pending:
                if self._stop_requested.is_set() or generation != self._run_generation:
                    raise RuntimeError("配置已变更或收到停止请求")
                self._archive_pending()
                logger.warning("包子上一笔抽奖结果未知，已归档并继续新抽奖；未补记奖品或重发旧请求")
            limit = 5000 if self._maximum else self._count
            target = None if self._continuous else (
                min(limit, int(max(0, balance - self._reserve) // cost))
                if self._maximum else limit)
            if target == 0:
                raise RuntimeError("魔力不足或低于保留值")
            start_message = ("梭哈（无限次数，受保留魔力保护）" if self._continuous else
                             f"预计 {target} 次（随余额动态更新，本轮最多 5000 次）" if self._maximum else
                             f"目标 {target} 次")
            logger.info("包子抽奖开始：%s，单次消耗 %s", start_message, cost)
            logger.info("包子抽奖首次排队：兜底间隔=%s秒", self._interval)
            self._stop_requested.wait(self._interval)
            while self._continuous or completed < limit:
                if self._stop_requested.is_set() or generation != self._run_generation:
                    reason = self._stop_reason(generation)
                    break
                if reclaim_retry_at:
                    reclaim_if_enabled("库存读取重试")
                fresh_cost, fresh_balance = read_balance()
                last_balance = fresh_balance
                if fresh_cost != cost:
                    # 站点调整了单次消耗：按新值继续本轮，不因此中止。
                    logger.warning("包子单次消耗变化：%s -> %s，本轮按新值继续",
                                   format_magic(cost), format_magic(fresh_cost))
                    cost = fresh_cost
                if self._maximum and not self._continuous:
                    # 余额含中奖和回收所得；初始估算不能作为本轮固定上限。
                    target = min(limit, completed + int(max(0, fresh_balance - self._reserve) // cost))
                if self._continuous:
                    remaining = float("inf")
                else:
                    remaining = target - completed
                bulk = (self._mode != "single" and remaining >= 10 and
                        fresh_balance - self._reserve >= cost * 10)
                if not bulk and self._mode == "bulk" and remaining >= 10 and not self._continuous:
                    if fresh_balance - self._reserve >= cost:
                        logger.info("包子十连魔力不足，本轮降级为单抽继续")
                    else:
                        reason = "十连抽魔力不足，已停止"
                        break
                count = 10 if bulk else 1
                if fresh_balance - self._reserve < cost * count:
                    reason = "魔力不足，已停止"
                    break
                if self._stop_requested.is_set() or generation != self._run_generation:
                    reason = "配置已变更或收到停止请求"
                    break
                marker = {"time": datetime.now().astimezone().isoformat(timespec="seconds"), "count": count,
                          "balance": fresh_balance, "cost": cost}
                self._write("pending", marker)
                sent_at = time.monotonic()
                gap = "首次" if last_sent is None else f"{sent_at - last_sent:.2f}秒"
                last_sent = sent_at
                progress_target = target if target is not None else "不限"
                logger.info("包子抽奖请求：进度=%s/%s，类型=%s，间隔=%s，余额=%s，预计消耗=%s",
                            completed, progress_target, "十连" if bulk else "单抽", gap,
                            format_magic(fresh_balance), count * cost)
                try:
                    result, last_sent = self._paid_with_refusal_retry(
                        session, bulk, cost, fresh_balance, sent_at, generation)
                except _DrawNotSubmitted:
                    raise
                except RuntimeError as exc:
                    # 结果未知不结束本轮：归档该笔、清掉待核对标记，靠下一笔余额变化校准。
                    self._archive_unknown_continue()
                    unknown_streak += 1
                    logger.warning(
                        "包子抽奖结果未知（第 %s/%s 次），本轮继续，下一笔余额变化后重新校准：%s",
                        unknown_streak,
                        self.UNKNOWN_RESULT_MAX_STREAK,
                        exc,
                    )
                    if (
                        self._stop_requested.is_set()
                        or generation != self._run_generation
                    ):
                        reason = "配置已变更或收到停止请求"
                        break
                    if unknown_streak >= self.UNKNOWN_RESULT_MAX_STREAK:
                        reason = (
                            f"连续 {unknown_streak} 次抽奖结果未知，已暂停本轮；"
                            "未知请求已记录，未补记奖品，下一轮继续"
                        )
                        break
                    # 按正常节奏排队，避免结果未知时瞬间连打。
                    self._stop_requested.wait(max(self._interval, self._draw_interval))
                    continue
                except Exception as exc:
                    logger.warning(
                        "包子抽奖付费请求处理失败：%s",
                        type(exc).__name__,
                        exc_info=_safe_exception_info(exc),
                    )
                    self._archive_unknown_continue()
                    unknown_streak += 1
                    if (
                        self._stop_requested.is_set()
                        or generation != self._run_generation
                    ):
                        reason = "配置已变更或收到停止请求"
                        break
                    if unknown_streak >= self.UNKNOWN_RESULT_MAX_STREAK:
                        reason = (
                            f"连续 {unknown_streak} 次抽奖异常，已暂停本轮；"
                            "未确认结果已记录，下一轮继续"
                        )
                        break
                    self._stop_requested.wait(max(self._interval, self._draw_interval))
                    continue
                if result[0] is None:
                    self._write("pending", None)
                    if any(keyword in str(result[1]) for keyword in ("补试", "限流")):
                        # 站点限流只影响节奏，不结束本轮：冷却后继续同一目标。
                        logger.warning("包子本轮遇到限流，冷却 %s 秒后继续：%s",
                                       self.THROTTLE_COOLDOWN, result[1])
                        self._stop_requested.wait(self.THROTTLE_COOLDOWN)
                        if self._stop_requested.is_set() or generation != self._run_generation:
                            reason = "配置已变更或收到停止请求"
                            break
                        continue
                    reason = result[1]
                    break
                sent_at = last_sent
                prizes, magic, duration_ms = result
                unknown_streak = 0
                spent += count * cost
                won += magic
                completed += count
                for name, number in prizes:
                    summary[name] += number
                try:
                    history = self._stored("history", [])
                    converted_count, converted_magic = invite_conversion(prizes)
                    history.append({"time": marker["time"], "prizes": prizes, "count": count,
                                    "cost": count * cost, "magic": magic,
                                    "invite_conversion_count": converted_count,
                                    "invite_conversion_magic": converted_magic,
                                    "balance": fresh_balance,
                                    "sequence": statistics["last_sequence"] + 1})
                    self._write("history", history[-200:])
                    # 先落已确认记录；累计写入中断时，下次按序号补记且不重发请求。
                    statistics = self._draw_statistics(history[-200:])
                    self._write("statistics", statistics)
                    self._write("pending", None)
                except Exception as exc:
                    raise RuntimeError("站点已确认抽奖，但本地状态保存失败；已停止，请核对站点记录") from exc
                self._reclaim_draw_sequence = statistics["last_sequence"]
                invite_hit = any(number > 0 and "临时邀请" in name for name, number in prizes)
                reclaim_if_enabled("抽中临时邀请" if invite_hit else "抽奖确认", force=invite_hit)
                report_due = (self._notify_interval and
                              completed // self._notify_interval > (completed - count) // self._notify_interval)
                hits = [(name, number) for name, number in prizes if any(kw in name for kw in
                        (part.strip() for part in self._big_prize_keywords.split(",")) if kw)]
                notification_balance = "获取失败"
                if self._notify and not self._skip_optional_network() and (report_due or hits):
                    try:
                        _, balance = self._read_page(session)
                        notification_balance = format_magic(balance)
                        last_balance = balance
                    except (RuntimeError, *_REQUEST_ERRORS) as exc:
                        logger.warning("包子抽奖通知余额读取失败：%s", type(exc).__name__)
                if report_due:
                    trophy = [_notice_item(name, n) for name, n in summary.items()]
                    balance_value = (f"{notification_balance} 魔力"
                                     if notification_balance != "获取失败" else "获取失败")
                    self._notify_result(
                        "🥟 包子抽奖·运行播报",
                        [*_notice_field("🔥", "已抽", f"{completed} 次"),
                         *_notice_field("💰", "余额", balance_value),
                         *_notice_field("♻️", "回收", _notice_reclaim(reclaim_status)),
                         "🎁 战利品",
                         *(trophy or ["• 暂无奖品"])],
                    )
                logger.info("包子抽奖确认：%s/%s 次，本笔奖品=%s，本笔消耗=%s，本笔获魔力=%s，累计消耗=%s，累计获魔力=%s，邀请回收=%s",
                            completed, progress_target,
                            "、".join(f"{name}×{n}" for name, n in prizes),
                            count * cost, format_magic(magic), format_magic(spent), format_magic(won), reclaim_status)
                if hits:
                    hits_line, clipped = _notice_hits(hits)
                    jackpot_lines = [
                        hits_line,
                        _notice_single("🎲", "已抽", f"{completed} 次"),
                        _notice_single("💰", "余额", notification_balance, "魔力"),
                        "",
                        "🛑 已按设置停止" if self._grand_stop else "🎲 继续抽奖",
                    ]
                    if clipped:
                        jackpot_lines += ["", "🎁 完整奖品",
                                          *[_notice_item(name, number) for name, number in hits]]
                    self._notify_result("🎉 欧气爆棚·命中大奖！", jackpot_lines)
                    if self._grand_stop:
                        success = True
                        reason = "命中大奖，已按设置停止"
                        break
                self._draw_successes += 1
                if self._draw_successes >= 3:
                    self._draw_interval = max(self._interval, self._draw_interval * 0.8)
                    self._draw_successes = 0
                if self._continuous or completed < limit:
                    gap_seconds = max(self._interval, self._draw_interval, (duration_ms or 0) / 1000)
                    wait_seconds = max(0.05, sent_at + gap_seconds - time.monotonic())
                    logger.info("包子抽奖排队：%s，目标发送间隔=%.3f秒，剩余等待=%.3f秒",
                                "配置下限及响应时长" if duration_ms is not None else "配置兜底及限流退避",
                                gap_seconds, wait_seconds)
                    self._stop_requested.wait(wait_seconds)
            if not reason:
                if self._stop_requested.is_set() or generation != self._run_generation:
                    reason = self._stop_reason(generation)
                elif self._maximum and not self._continuous:
                    reason = "达到本轮安全上限 5000 次"
                else:
                    success = True
                    reason = "已完成"
        except Exception as exc:
            success = False
            reason = (str(exc) if isinstance(exc, RuntimeError)
                      else f"任务异常（{network_error_kind(exc)}），请检查插件日志")
            logger.warning("包子抽奖停止：%s；异常类型=%s", reason, type(exc).__name__, exc_info=_safe_exception_info(exc))
        finally:
            self._last_stop_reason = reason
            self._last_error = reason if not success else None
            self._phase = "settlement"
            tail_started = time.monotonic()
            try:
                try:
                    reclaim_magic = self._reclaim_ledger()["total"].get("reclaim_magic", 0) - reclaim_magic_before
                except Exception as exc:
                    reclaim_magic = 0
                    logger.warning("包子结束回收汇总读取失败：%s", network_error_kind(exc))
                round_earned = won + reclaim_magic
                final_balance = "获取失败"
                checked_balance = None
                if session is not None and last_balance is not None and not self._skip_optional_network():
                    self._phase = "final_balance"
                    try:
                        _, balance = self._read_page(session)
                        checked_balance = balance
                        final_balance = format_magic(balance)
                    except Exception as exc:
                        logger.warning("包子抽奖结束余额读取失败：%s", type(exc).__name__, exc_info=_safe_exception_info(exc))
                pending = self.get_data("pending")
                unknown_mail_guard = self._unknown_mail_guard()
                mail_status = "未启用"
                if clean_mail and self._skip_optional_network():
                    mail_status = "已跳过：插件服务停止或配置重载"
                elif clean_mail and session is None:
                    mail_status = "未执行：站点会话不可用"
                elif clean_mail:
                    self._phase = "mail"
                    try:
                        logger.info("包子中奖站内信清理开始：遍历收件箱，仅删除标题完全匹配的中奖通知")
                        deleted = self._clean_messages(session)
                        mail_status = f"已确认清理 {deleted} 封中奖通知"
                        logger.info("包子中奖站内信确认清理 %s 封", deleted)
                    except Exception as exc:
                        detail = str(exc) if isinstance(exc, _MailError) else f"清理处理异常（{network_error_kind(exc)}）"
                        mail_status = f"未能确认完成：{detail}"
                        logger.warning("包子站内信清理未完成：%s", detail, exc_info=_safe_exception_info(exc))
                else:
                    logger.info("包子中奖站内信清理跳过：本轮未开启自动清理")
                logger.info(
                    "包子抽奖结束：原因=%s，确认次数=%s，确认消耗=%s，确认获魔力=%s，余额=%s，待核对=%s",
                    reason,
                    completed,
                    format_magic(spent),
                    format_magic(won),
                    final_balance,
                    bool(pending),
                )
                round_pnl = round_earned - spent
                balance_value = (f"{final_balance} 魔力"
                                 if final_balance != "获取失败" else "获取失败")
                lines = [
                    *_notice_field("🎲", "完成", f"{completed} 次"),
                    *_notice_field("💸", "消耗", f"{format_magic(spent)} 魔力"),
                    *_notice_field("💰", "余额", balance_value),
                    *_notice_field("🎁", "获得", f"{format_magic(won)} 魔力"),
                ]
                if reclaim_status == "未启用":
                    lines += _notice_field("♻️", "回收", "未启用")
                else:
                    if reclaim_magic:
                        lines += _notice_field("♻️", "回收额", f"{format_magic(reclaim_magic)} 魔力")
                    lines += _notice_field("♻️", "回收", _notice_reclaim(reclaim_status))
                lines += _notice_field(
                    "🟢" if round_pnl >= 0 else "🔴",
                    "盈亏",
                    f"{'+' if round_pnl >= 0 else ''}{format_magic(round_pnl)} 魔力",
                )
                lines.append(f"⏹️ {_notice_reason(reason)}")
                lines += _notice_field("✉️", "清信", _notice_mail(mail_status))
                if checked_balance is None and last_balance is not None:
                    lines.append("ℹ️ 余额非实时")
                    lines.append(_notice_fit(f"{format_magic(last_balance)} 魔力"))
                if unknown_mail_guard:
                    lines.append("⚠️ 历史未知结果待核对")
                if pending:
                    lines.append("⚠️ 有1笔待核对")
                    lines.append("以下仅计已确认")
                    if isinstance(pending, dict):
                        pending_count, pending_cost = pending.get("count"), pending.get("cost")
                        if (type(pending_count) is int and type(pending_cost) is int and
                                pending_count > 0 and pending_cost > 0):
                            lines.append(_notice_fit(f"• 待核对 {pending_count} 次"))
                            lines.append(_notice_fit(
                                f"• 标称 {format_magic(pending_count * pending_cost)} 魔力"
                            ))
                        before_balance = pending.get("balance")
                        if (isinstance(before_balance, (int, float)) and
                                Decimal(str(before_balance)).is_finite()):
                            lines.append(_notice_fit(
                                f"• 请求前 {format_magic(before_balance)} 魔力"
                            ))
                            if checked_balance is not None:
                                change = "无变化" if checked_balance == before_balance else "有变化"
                                lines.append(f"• 余额{change}")
                                lines.append("余额仅作线索")
                lines.append("🎁 战利品")
                lines += [_notice_item(name, n) for name, n in summary.items()] or ["• 暂无奖品"]
                self._phase = "notification"
                notified = False
                if not self._skip_optional_network():
                    notified = self._notify_result("🥟 包子抽奖·本轮结束", lines, enabled=notify)
                if unknown_mail_guard and notified:
                    self._mark_unknown_handled()
            finally:
                self._phase = "close"
                if session:
                    try:
                        session.close()
                    except Exception as exc:
                        logger.warning("包子站点会话关闭失败：%s", type(exc).__name__, exc_info=_safe_exception_info(exc))
                with self._submit_lock:
                    self._stop_requested.clear()
                    self._stop_cause = None
                    self._phase = "idle"
                    self._run_thread = None
                    self._lock.release()
                    self._run_finished.set()
                logger.info("包子抽奖收尾完成：耗时=%.3f秒，服务停止=%s", time.monotonic() - tail_started,
                            self._service_stopping)
        return {"success": success, "message": reason, "count": completed}

    def _run_scheduled(self):
        """按宿主调度约定返回结果，保留手动 API 的字典响应。"""
        result = self._run()
        return result["success"], result["message"]

    def _stop_run(self):
        with self._submit_lock:
            if not self._lock.locked():
                return {"success": False, "message": "当前没有运行中的抽奖"}
            self._stop_cause = "manual"
            self._stop_requested.set()
        return {"success": True, "message": "已请求停止当前抽奖"}

    def get_state(self):
        return self._enabled

    def get_service(self):
        services = []
        if (self._cookie_source == "site" or self._cookie) and self._enabled:
            services.append(
                {
                    "id": "BaoziLottery",
                    "name": "包子幸运大转盘·焕新版",
                    "trigger": CronTrigger.from_crontab(self._cron),
                    "func": self._run_scheduled,
                    "kwargs": {},
                }
            )
        return services

    def get_command(self):
        return []

    @staticmethod
    def get_render_mode():
        """声明工作台使用的 Vue 联邦资源目录。"""
        return "vue", "dist/assets"

    def get_sidebar_nav(self):
        """注册启用插件后的包子工作台入口。"""
        return [
            {
                "nav_key": "main",
                "title": "包子幸运大转盘·焕新版",
                "icon": "mdi-slot-machine",
                "section": "organize",
                "permission": "manage",
                "order": 21,
            }
        ]

    def get_api(self):
        return [
            {
                "path": "/run",
                "endpoint": self._run,
                "methods": ["POST"],
                "auth": "bear",
            },
            {
                "path": "/stop",
                "endpoint": self._stop_run,
                "methods": ["POST"],
                "auth": "bear",
            },
            {
                "path": "/workbench",
                "endpoint": self._api_workbench,
                "methods": ["GET"],
                "summary": "包子工作台快照",
                "auth": "bear",
            },
            {
                "path": "/workbench/start",
                "endpoint": self._api_workbench_start,
                "methods": ["POST"],
                "summary": "立即执行一次抽奖",
                "auth": "bear",
            },
            {
                "path": "/workbench/stop",
                "endpoint": self._api_workbench_stop,
                "methods": ["POST"],
                "summary": "请求停止当前抽奖",
                "auth": "bear",
            },
        ]

    def _summary_for_totals(self, totals, reclaim=None):
        """把抽奖与独立确认的回收收益合并，抽数和中奖次数只取抽奖。"""
        totals = totals if isinstance(totals, dict) else {}
        reclaim = reclaim or {}
        cost = totals.get("cost") or 0
        draw_magic = totals.get("magic") or 0
        reclaim_magic = reclaim.get("reclaim_magic") or 0
        magic = draw_magic + reclaim_magic
        prizes = totals.get("prizes") if isinstance(totals.get("prizes"), dict) else {}
        stats = prize_stats(list(prizes.items())) if prizes else {}
        return {"rounds": int(totals.get("rounds") or 0), "count": int(totals.get("count") or 0),
                "cost": cost, "magic": magic, "pnl": magic - cost,
                "draw_magic": draw_magic, "reclaim_magic": reclaim_magic,
                "reclaim_count": reclaim.get("reclaim_count", 0),
                "reclaim_unconfirmed": reclaim.get("reclaim_unconfirmed", 0),
                "invite_conversion_count": totals.get("invite_conversion_count", 0),
                "invite_conversion_magic": totals.get("invite_conversion_magic", 0),
                "wins": int(stats.get("中奖次数") or 0),
                "thankyou": int(stats.get("谢谢参与") or 0)}

    def _next_cron_time(self):
        """计算当前定时表达式的下次触发时间，仅用于展示。"""
        try:
            fire = CronTrigger.from_crontab(self._cron).get_next_fire_time(
                None, datetime.now().astimezone()
            )
            return fire.isoformat(timespec="seconds") if fire else None
        except (ValueError, TypeError, OverflowError):
            return None

    def _build_workbench_snapshot(self):
        """构建只读工作台快照；只读本地数据，不访问站点。"""
        history = [item for item in self._stored("history", []) if isinstance(item, dict)]
        statistics = self.get_data("statistics")
        if not isinstance(statistics, dict):
            try:
                statistics = self._draw_statistics(history)
            except RuntimeError:
                statistics = {"total": {}, "days": {}, "last_sequence": 0}
        days = statistics.get("days") if isinstance(statistics.get("days"), dict) else {}
        total = statistics.get("total") if isinstance(statistics.get("total"), dict) else {}

        ledger = self._reclaim_ledger()
        reclaim_days = ledger["days"]
        reclaim_total = dict(ledger["total"])
        reclaim_pending = ledger.get("pending")
        if reclaim_pending:
            reclaim_total["reclaim_unconfirmed"] = reclaim_total.get("reclaim_unconfirmed", 0) + 1
            day = reclaim_pending["time"][:10]
            reclaim_days = {**reclaim_days, day: dict(reclaim_days.get(day, {}))}
            reclaim_days[day]["reclaim_unconfirmed"] = reclaim_days[day].get("reclaim_unconfirmed", 0) + 1
        daily = []
        for date in sorted(set(days) | set(reclaim_days))[-14:]:
            row = self._summary_for_totals(days.get(date), reclaim_days.get(date))
            daily.append({"date": date, "count": row["count"], "cost": row["cost"],
                          "magic": row["magic"], "pnl": row["pnl"],
                          "draw_magic": row["draw_magic"],
                          "reclaim_count": row["reclaim_count"],
                          "reclaim_magic": row["reclaim_magic"],
                          "invite_conversion_count": row["invite_conversion_count"],
                          "invite_conversion_magic": row["invite_conversion_magic"],
                          "reclaim_unconfirmed": row["reclaim_unconfirmed"]})

        prizes = total.get("prizes") if isinstance(total.get("prizes"), dict) else {}
        prize_rows = [{"name": name, "count": int(count or 0), "type": prize_type(name)}
                      for name, count in prizes.items() if isinstance(count, (int, float)) and count > 0]
        prize_rows.sort(key=lambda item: (-item["count"], item["name"]))

        record_reclaims = {}
        sequences = {item.get("sequence") for item in history}
        for fact in ledger["facts"]:
            sequence = fact.get("draw_sequence")
            if sequence is not None and sequence in sequences:
                row = record_reclaims.setdefault(sequence, {"reclaim_count": 0, "reclaim_magic": 0})
                for key in row:
                    row[key] += fact.get(key, 0)
        records = []
        for item in reversed(history[-200:]):
            cost, draw_magic = item.get("cost") or 0, item.get("magic") or 0
            reclaim = record_reclaims.get(item.get("sequence"), {"reclaim_count": 0, "reclaim_magic": 0})
            magic = draw_magic + reclaim["reclaim_magic"]
            balance = item.get("balance")
            records.append({"number": item.get("sequence"), "time": item.get("time"),
                            "count": item.get("count") or 0, "cost": cost, "earned": magic,
                            "draw_magic": draw_magic, **reclaim,
                            "pnl": magic - cost,
                            "balance": balance if isinstance(balance, (int, float)) else None,
                            "prizes": item.get("prizes") if isinstance(item.get("prizes"), list) else []})

        for fact in ledger["facts"]:
            if fact.get("draw_sequence") is None or fact.get("draw_sequence") not in sequences:
                magic = fact.get("reclaim_magic", 0)
                records.append({"number": None, "id": fact.get("id"), "type": "reclaim", "time": fact["time"],
                                "count": 0, "cost": 0, "earned": magic, "draw_magic": 0,
                                "reclaim_count": fact.get("reclaim_count", 0), "reclaim_magic": magic,
                                "pnl": magic, "balance": None, "prizes": []})
        records.sort(key=lambda item: item.get("time") or "", reverse=True)
        records = records[:200]

        pending = self.get_data("pending")
        pending = pending if isinstance(pending, dict) else None
        balance_value, balance_time = None, None
        for item in reversed(history):
            value = item.get("balance")
            if isinstance(value, (int, float)):
                balance_value, balance_time = value, item.get("time")
                break
        if balance_value is None and pending:
            value = pending.get("balance")
            if isinstance(value, (int, float)):
                balance_value, balance_time = value, pending.get("time")

        with self._submit_lock:
            running = self._lock.locked()
            state = "stopping" if running and self._stop_requested.is_set() else (
                "running" if running else "idle")
            starting = self._workbench_starting and not running
        return {
            "state": state,
            "running": running,
            "starting": starting,
            "pending": bool(pending),
            "pending_detail": (f'{pending.get("time", "时间未知")} · {pending.get("count", "未知")} 次'
                               if pending else None),
            "unknown_guard": self._unknown_mail_guard(),
            "enabled": self._enabled,
            "error": self._last_error,
            "last_stop_reason": self._last_stop_reason,
            "balance": {"value": balance_value, "time": balance_time},
            "today": self._summary_for_totals(days.get(datetime.now().astimezone().strftime("%Y-%m-%d")),
                                               reclaim_days.get(datetime.now().astimezone().strftime("%Y-%m-%d"))),
            "total": self._summary_for_totals(total, reclaim_total),
            "daily": daily,
            "prizes": prize_rows[:40],
            "records": records,
            "scope": {"limit": 200, "rounds": len(history),
                      "from": history[0].get("time") if history else None,
                      "to": history[-1].get("time") if history else None},
            "next_run": self._next_cron_time() if self._enabled else None,
            "interval": self._interval,
            "mode": self._mode,
        }

    def _api_workbench(self):
        """Bearer GET /workbench：返回本地只读快照。"""
        return self._build_workbench_snapshot()

    def _api_workbench_start(self):
        """Bearer POST /workbench/start：排队执行一次抽奖。"""
        if not (self._cookie_source == "site" or self._cookie):
            return {"success": False, "message": "未配置 Cookie（且未选择站点管理）"}
        with self._submit_lock:
            if self._service_stopping:
                return {"success": False, "message": "插件服务正在停止"}
            if self._lock.locked() or self._workbench_starting:
                return {"success": False, "message": "已有任务运行中"}
            self._workbench_starting = True
        thread = threading.Thread(
            target=copy_context().run,
            args=(self._run_workbench,),
            daemon=True,
            name="baozi-lottery-workbench",
        )
        thread.start()
        return {"success": True, "message": "已排队执行一次抽奖"}

    def _run_workbench(self):
        """工作台后台任务：结束后释放起始标记。"""
        try:
            return self._run()
        finally:
            with self._submit_lock:
                self._workbench_starting = False

    def _api_workbench_stop(self):
        """Bearer POST /workbench/stop：请求停止当前抽奖。"""
        return self._stop_run()

    def get_form(self):
        def field(component, model, label, hint=None, **kwargs):
            props = {"model": model, "label": label, **kwargs}
            if hint:
                props.update({"hint": hint, "persistent-hint": True})
            return {"component": component, "props": props}

        def section(title, icon, color, rows):
            return {
                "component": "VCard",
                "props": {"class": "mt-3"},
                "content": [
                    {
                        "component": "VCardTitle",
                        "props": {"class": "d-flex align-center"},
                        "content": [
                            {
                                "component": "VIcon",
                                "props": {"color": color, "class": "mr-2"},
                                "text": icon,
                            },
                            {"component": "span", "text": title},
                        ],
                    },
                    {"component": "VDivider"},
                    {
                        "component": "VCardText",
                        "content": [
                            {
                                "component": "VRow",
                                "props": {"class": "mb-1"},
                                "content": [
                                    {
                                        "component": "VCol",
                                        "props": {"cols": 12, "md": width},
                                        "content": [item],
                                    }
                                    for width, item in row
                                ],
                            }
                            for row in rows
                        ],
                    },
                ],
            }

        fields = [
            section(
                "基础设置",
                "mdi-cog",
                "primary",
                [
                    [
                        (
                            3,
                            field(
                                "VSwitch",
                                "enabled",
                                "启用定时抽奖",
                                "仅控制定时任务，默认关闭",
                            ),
                        ),
                        (
                            3,
                            field(
                                "VSwitch",
                                "notify",
                                "开启通知",
                                "控制过程、大奖及结束通知",
                            ),
                        ),
                        (
                            3,
                            field(
                                "VSwitch",
                                "onlyonce",
                                "立即运行一次",
                                "保存后执行，会消耗魔力",
                            ),
                        ),
                        (
                            3,
                            field(
                                "VSwitch",
                                "stop_current",
                                "停止当前抽奖",
                                "保存后中止进行中的任务",
                            ),
                        ),
                    ],
                    [
                        (
                            6,
                            field(
                                "VCronField",
                                "cron",
                                "定时表达式",
                                "仅在启用定时抽奖后生效",
                            ),
                        )
                    ],
                ],
            ),
            section(
                "站点设置",
                "mdi-web",
                "warning",
                [
                    [
                        (
                            6,
                            field(
                                "VSelect",
                                "cookie_source",
                                "Cookie 来源",
                                "站点管理模式读取 t-baozi.cc 的 Cookie",
                                items=[
                                    {"title": "手动填写", "value": "manual"},
                                    {"title": "MoviePilot 站点管理", "value": "site"},
                                ],
                            ),
                        ),
                        (
                            6,
                            field(
                                "VSwitch",
                                "use_system_proxy",
                                "使用系统代理",
                                "默认关闭；开启后优先使用 MoviePilot 的代理配置",
                            ),
                        ),
                    ],
                    [
                        (
                            12,
                            field(
                                "VTextField",
                                "cookie",
                                "包子站 Cookie",
                                "仅手动来源时需要；站点管理失败不会回退",
                                type="password",
                            ),
                        )
                    ],
                    [
                        (
                            6,
                            field(
                                "VTextField",
                                "proxy",
                                "自定义代理",
                                "关闭系统代理时生效；留空则直连",
                            ),
                        )
                    ],
                ],
            ),
            section(
                "抽奖参数",
                "mdi-slot-machine",
                "success",
                [
                    [
                        (
                            4,
                            field(
                                "VSelect",
                                "mode",
                                "抽奖模式",
                                "智能模式优先十连，不足十次则单抽",
                                items=[
                                    {"title": "智能十连+单抽", "value": "auto"},
                                    {"title": "仅单抽", "value": "single"},
                                    {"title": "优先十连", "value": "bulk"},
                                ],
                            ),
                        ),
                        (
                            4,
                            field(
                                "VTextField",
                                "count",
                                "自定义次数",
                                "关闭最大次数和梭哈时生效",
                                type="number",
                                min="1",
                                max="5000",
                            ),
                        ),
                        (
                            4,
                            field(
                                "VTextField",
                                "reserve",
                                "至少保留魔力",
                                "每次消费前核对，余额不足即停",
                                type="number",
                                min="0",
                            ),
                        ),
                    ],
                    [
                        (
                            6,
                            field(
                                "VSwitch",
                                "maximum",
                                "最大次数",
                                "按实时余额扣除保留魔力后动态估算，本轮最多 5000 次，并非站点每日额度",
                            ),
                        ),
                        (
                            6,
                            field(
                                "VSwitch",
                                "continuous",
                                "⚠️ 梭哈",
                                "无限次数持续抽取，每次抽取前检查保留魔力；"
                                "余额不足以再次抽取时停止。可能消耗大量魔力",
                            ),
                        ),
                    ],
                    [
                        (
                            6,
                            field(
                                "VTextField",
                                "interval",
                                "⏱ 抽奖最小间隔（秒）",
                                "两笔请求至少间隔此值，默认 8 秒；转盘时长更长或站点限流时延长等待，连续成功后逐步恢复",
                                type="number",
                                min="3",
                                max="300",
                            ),
                        ),
                        (
                            6,
                            field(
                                "VTextField",
                                "notify_interval",
                                "状态播报间隔（次）",
                                "跨过每 N 抽发送一次；0 关闭播报",
                                type="number",
                                min="0",
                            ),
                        ),
                    ],
                    [
                        (
                            6,
                            field(
                                "VSwitch",
                                "grand_stop",
                                "命中大奖后停止",
                                "关闭仍可收到大奖通知（须开启通知）",
                            ),
                        ),
                        (
                            6,
                            field(
                                "VSwitch",
                                "clean_mail",
                                "自动清理中奖站内信",
                                "默认关闭；任务结束或停止后清理收件箱各页标题完全等于「幸运大转盘 中奖通知」的邮件；待核对结果不影响清理",
                            ),
                        ),
                    ],
                    [
                        (
                            12,
                            field(
                                "VSwitch",
                                "confirm_unknown",
                                "已在站点核对所有未知抽奖结果",
                                "仅用于标记当前及历史未知请求已完成站点核对；不会补记奖品或删除历史，保存后自动关闭",
                            ),
                        )
                    ],
                    [
                        (
                            6,
                            field(
                                "VSwitch",
                                "auto_reclaim",
                                "自动回收临时邀请（测试功能）",
                                "默认关闭；【测试功能，不保证稳定性】抽奖开始前及每次抽奖确认后检查实时库存，"
                                "大于 0 时逐个回收为魔力，不依赖奖品名称；不处理永久邀请。"
                                "回收异常只会暂停本轮回收，不会中断抽奖、统计、站内信清理和通知",
                            ),
                        ),
                        (
                            6,
                            field(
                                "VTextField",
                                "big_prize_keywords",
                                "大奖关键词",
                                "逗号分隔，按奖品名称匹配",
                                placeholder="1000000,勋章",
                            ),
                        ),
                    ],
                ],
            ),
            section(
                "说明",
                "mdi-information",
                "info",
                [
                    [
                        (
                            12,
                            {
                                "component": "VAlert",
                                "props": {
                                    "type": "warning",
                                    "variant": "tonal",
                                    "text": "单抽、十连、定时与立即运行都会消耗魔力。请求结果不明时停止本轮；下次运行默认归档未知结果并继续新抽奖，不重发旧请求，也不补记未知奖品。",
                                },
                            },
                        )
                    ],
                    [
                        (
                            12,
                            {
                                "component": "VAlert",
                                "props": {
                                    "type": "info",
                                    "variant": "tonal",
                                    "text": "支持手动 Cookie 或站点管理；抽中关键词可即时通知，并可选择止损。站内信清理沿用 NexusPHP 请求格式，须在包子站实际验证。",
                                },
                            },
                        )
                    ],
                    [
                        (
                            12,
                            {
                                "component": "VAlert",
                                "props": {
                                    "type": "warning",
                                    "variant": "tonal",
                                    "text": "自动回收临时邀请为测试功能，不保证稳定性。回收环节异常只会暂停本轮回收，"
                                    "不会中断自动抽奖、数据统计、站内信清理和通知；请按需开启。",
                                },
                            },
                        )
                    ],
                ],
            ),
        ]
        return [{"component": "VForm", "content": fields}], {
            "enabled": False,
            "cookie_source": "manual",
            "cookie": "",
            "cron": "0 10 * * *",
            "mode": "auto",
            "count": 1,
            "maximum": False,
            "continuous": False,
            "stop_current": False,
            "confirm_unknown": False,
            "grand_stop": False,
            "big_prize_keywords": "1000000,勋章",
            "notify_interval": 100,
            "reserve": 0,
            "interval": 8,
            "notify": True,
            "clean_mail": False,
            "auto_reclaim": False,
            "use_system_proxy": False,
            "proxy": "",
            "onlyonce": False,
        }

    def get_page(self):
        balance = "获取失败"
        if self._cookie_source == "site" or self._cookie:
            session = None
            try:
                session = self._session()
                try:
                    _, balance = self._read_page(session)
                    balance = format_magic(balance)
                except RuntimeError:
                    logger.warning("包子首页读取实时魔力失败")
            except Exception as exc:
                logger.warning("包子首页创建站点会话失败", exc_info=_safe_exception_info(exc))
            finally:
                if session is not None:
                    session.close()
        history = self._stored("history", [])
        today = datetime.now().astimezone().strftime("%Y-%m-%d")
        statistics = self._draw_statistics(history)

        ledger = self._reclaim_ledger()

        def summarize(totals, reclaim=None):
            prizes = list(totals.get("prizes", {}).items())
            stats = prize_stats(prizes)
            hits = {name: count for name, count in prizes if "谢谢参与" not in name and count > 0}
            result = self._summary_for_totals(totals, reclaim)
            return {**result, "stats": stats, "hits": hits}

        summary = summarize(statistics["total"], ledger["total"])
        today_summary = summarize(statistics["days"].get(today, {}), ledger["days"].get(today))
        pending = self.get_data("pending")
        unknown_mail_guard = self._unknown_mail_guard()
        status = "结果待核对" if pending or unknown_mail_guard else "运行中" if self._lock.locked() else "就绪"
        pending_detail = (f'{pending.get("time", "时间未知")} · {pending.get("count", "未知")} 次 · '
                          f'单抽 {pending.get("cost", "未知")} 魔力') if isinstance(pending, dict) else ""
        last_time = str(history[-1].get("time") or "—") if history else "—"

        def pnl_color(value):
            return "success" if value >= 0 else "error"

        def signed_magic(value):
            return ("+" if value >= 0 else "") + format_magic(value)

        def pnl_rate(pnl, cost):
            return f"{pnl / cost * 100 if cost > 0 else 0:+.1f}%"

        def kpi_card(icon, label, value, color="", note=""):
            children = [
                {"component": "div", "props": {"class": "text-h5 mb-1"}, "text": icon},
                {"component": "span", "props": {
                    "class": "text-h6 font-weight-bold" + (f" text-{color}" if color else ""),
                    "style": "display:block;font-size:clamp(0.8rem,3.8vw,1.25rem);overflow-wrap:anywhere;line-height:1.3",
                }, "text": str(value)},
                {"component": "span", "props": {"class": "text-caption text-medium-emphasis d-block mt-1"},
                 "text": label},
            ]
            if note:
                children.append({"component": "div", "props": {"class": "text-caption text-medium-emphasis"},
                                 "text": note})
            return {"component": "VCard", "props": {"variant": "tonal", "class": "h-100"}, "content": [
                {"component": "VCardText", "props": {"class": "text-center pa-3"}, "content": children}]}

        def section(title, color, content):
            return {"component": "VCard", "props": {"variant": "tonal", "color": color, "class": "h-100"},
                    "content": [
                        {"component": "VCardTitle", "props": {"class": "text-wrap"}, "text": title},
                        {"component": "VCardText", "props": {"class": "pa-2"}, "content": content}]}

        def table(headers, rows):
            return {"component": "VTable", "props": {"hover": True, "density": "compact"}, "content": [
                {"component": "thead", "content": [{"component": "tr", "content": [
                    {"component": "th", "props": {"class": "text-no-wrap"}, "text": label}
                    for label in headers]}]},
                {"component": "tbody", "content": rows or [{"component": "tr", "content": [
                    {"component": "td", "props": {"colspan": len(headers), "class": "text-center text-medium-emphasis"},
                     "text": "暂无记录"}]}]}]}

        def cells(values):
            return {"component": "tr", "content": [
                {"component": "td", "props": {"class": "text-body-2 " + cls}, "text": str(value)}
                for value, cls in values]}

        stats = summary["stats"]
        rainbow_note = f'{stats["彩虹ID中奖次数"]:,} 次中奖'
        if stats["彩虹ID未识别时长次数"]:
            rainbow_note += f'，其中 {stats["彩虹ID未识别时长次数"]:,} 次天数未知'
        overview_items = [
            ("📨", "临时邀请", stats["临时邀请中奖次数"], "次", "中奖次数，非实时库存"),
            ("📧", "其他邀请", stats["邀请中奖次数"], "次", "中奖次数"),
            ("🌈", "彩虹 ID", stats["彩虹ID天数"], "天", rainbow_note),
            ("👑", "VIP", stats["VIP中奖次数"], "次", "中奖次数"),
            ("🏅", "勋章", stats["勋章中奖次数"], "次", "中奖次数"),
            ("📛", "改名卡", stats["改名卡中奖次数"], "次", "中奖次数"),
            ("✅", "补签卡", stats["补签卡中奖次数"], "次", "中奖次数"),
            ("📤", "上传量", stats["上传GB"], "GB", f'另有 {stats["上传量中奖次数"]:,} 次未识别容量'),
            ("🎁", "其他奖品", stats["其他奖品"], "次", "中奖次数"),
        ]
        overview = {"component": "VRow", "props": {"dense": True}, "content": [
            {"component": "VCol", "props": {"cols": 4, "md": 4, "lg": 4}, "content": [
                kpi_card(icon, label,
                         "天数未知" if label == "彩虹 ID" and not value and stats["彩虹ID未识别时长次数"]
                         else f"{format_magic(value)} {unit}", note=note)]}
            for icon, label, value, unit, note in overview_items]}

        def detail_card(title, data):
            metrics = [("轮次", format_magic(data["rounds"])), ("抽奖", format_magic(data["count"])),
                       ("消耗魔力", format_magic(data["cost"])), ("获得魔力", format_magic(data["magic"])),
                       ("魔力盈亏", signed_magic(data["pnl"])), ("中奖次数", format_magic(data["stats"]["中奖次数"]))]
            content = [{"component": "VRow", "props": {"dense": True}, "content": [
                {"component": "VCol", "props": {"cols": 4, "md": 4, "class": "text-center"}, "content": [
                    {"component": "div", "props": {"class": "text-caption text-medium-emphasis"}, "text": label},
                    {"component": "div", "props": {
                        "class": "text-body-2 font-weight-bold" + (f' text-{pnl_color(data["pnl"])}' if label == "魔力盈亏" else ""),
                        "style": "overflow-wrap:anywhere",
                    }, "text": value}]}
                for label, value in metrics]},
                {"component": "div", "props": {"class": "text-caption text-medium-emphasis mt-2"},
                 "text": f'盈亏率 {pnl_rate(data["pnl"], data["cost"])} · 谢谢参与 {data["stats"]["谢谢参与"]:,} 次'},
                {"component": "VDivider", "props": {"class": "my-2"}}]
            hits = data["hits"]
            wins = data["stats"]["中奖次数"]
            if hits:
                content.append({"component": "VApexChart", "props": {
                    "height": 260, "type": "donut", "series": list(hits.values()),
                    "options": {
                        "chart": {"type": "donut", "toolbar": {"show": False}},
                        "labels": list(hits),
                        "colors": ["#3B82F6", "#10B981", "#F59E0B", "#8B5CF6", "#EC4899", "#14B8A6"],
                        "legend": {"show": False}, "dataLabels": {"enabled": False},
                        "plotOptions": {"pie": {"expandOnClick": False}},
                        "noData": {"text": "暂无中奖记录"},
                    }}})
            else:
                content.append({"component": "div", "props": {"class": "text-center text-medium-emphasis py-6"},
                                "text": "暂无中奖记录"})
            content.append(table(["奖品", "次数", "命中占比"], [
                cells([(name, "text-wrap"), (format_magic(count), "text-right"),
                       (f"{count / wins * 100:.1f}%" if wins else "0.0%", "text-right")])
                for name, count in hits.items()]))
            content.append({"component": "div", "props": {"class": "text-caption text-medium-emphasis mt-2"},
                            "text": "命中占比按中奖次数计算，不含谢谢参与及未知结果。"})
            return section(title, "success", content)

        kpis = [
            ("💰", "当前魔力（实时）", balance, "info", "打开首页时读取"),
            ("🎲", "累计抽奖", format_magic(summary["count"]), "", "已确认结果累计"),
            ("📈", "今日盈亏", signed_magic(today_summary["pnl"]), pnl_color(today_summary["pnl"]),
             "盈亏率 " + pnl_rate(today_summary["pnl"], today_summary["cost"])),
            ("📊", "累计总盈亏", signed_magic(summary["pnl"]), pnl_color(summary["pnl"]),
             "盈亏率 " + pnl_rate(summary["pnl"], summary["cost"])),
        ]
        run_rows = []
        for item in reversed(history[-20:]):
            cost, magic = item.get("cost", 0), item.get("magic", 0)
            pnl = magic - cost
            run_rows.append(cells([
                (item.get("time", "—"), "text-no-wrap"),
                (format_magic(item.get("count", 0)), "text-right text-no-wrap"),
                (format_magic(cost), "text-right text-no-wrap"),
                (format_magic(magic), "text-right text-no-wrap"),
                (f"{signed_magic(pnl)} / {pnl_rate(pnl, cost)}", f"text-right text-no-wrap text-{pnl_color(pnl)}"),
                ("、".join(f"{name} ×{count}" for name, count in item.get("prizes", [])) or "—",
                 "text-wrap"),
            ]))
        page = []
        if pending_detail:
            page.append({"component": "VAlert", "props": {"type": "warning", "variant": "tonal", "class": "mb-3",
                         "text": "待核对请求：" + pending_detail + "。下次运行默认归档未知结果并继续新抽奖；旧请求不重发，未知奖品不计入统计。"}})
        if unknown_mail_guard:
            page.append({"component": "VAlert", "props": {"type": "warning", "variant": "tonal", "class": "mb-3",
                         "text": "存在尚未核对的历史未知抽奖；中奖邮件清理仍按自动清理设置执行。请在站点核对后，通过设置确认所有未知结果。"}})
        page.extend([
            {"component": "VRow", "content": [{"component": "VCol", "props": {"cols": 12}, "content": [
                section("🎰 我的抽奖信息", "primary", [
                    {"component": "VRow", "props": {"dense": True}, "content": [
                        {"component": "VCol", "props": {"cols": 6, "md": 3, "lg": 3},
                         "content": [kpi_card(*item)]} for item in kpis]},
                    {"component": "div", "props": {"class": "text-caption text-medium-emphasis mt-2", "style": "overflow-wrap:anywhere"},
                     "text": f"🕐 最近记录：{last_time} · 状态：{status}"},
                    {"component": "div", "props": {"class": "text-caption text-medium-emphasis mt-1"},
                     "text": "今日及历史统计独立累计，不受最近 200 轮运行记录限制；今日按本机日期统计。首次累计以升级时仍保留的记录为起点，已清理的旧记录无法恢复。魔力盈亏包含抽奖获得及已确认的邀请回收收入，再减去抽奖消耗；历史未核实的回收收入不补算。"}])]}]},
            {"component": "VRow", "content": [{"component": "VCol", "props": {"cols": 12},
                "content": [section("🏆 奖品总览", "info", [overview])]}]},
            {"component": "VRow", "content": [
                {"component": "VCol", "props": {"cols": 12, "md": 6},
                 "content": [detail_card("🎯 今日抽奖命中明细", today_summary)]},
                {"component": "VCol", "props": {"cols": 12, "md": 6},
                 "content": [detail_card("🎯 历史抽奖命中明细", summary)]}]},
            {"component": "VRow", "content": [{"component": "VCol", "props": {"cols": 12}, "content": [
                section("📋 运行记录（最近 20 条）", "warning", [
                    {"component": "div", "props": {"style": "overflow-x:auto"}, "content": [
                        table(["时间", "抽奖次数", "消耗魔力", "获得魔力", "盈亏 / 盈亏率", "奖品"], run_rows)]}])]}]},
        ])
        return page

    def stop_service(self):
        deadline = time.monotonic() + self.STOP_TIMEOUT
        self._service_stopping = True
        self._stop_cause = "service"
        self._stop_requested.set()
        if not self._submit_lock.acquire(timeout=self.STOP_TIMEOUT):
            logger.warning("包子插件停止未收敛：付费提交尚未退出，阻止重载；阶段=%s，预算=%s秒", self._phase, self.STOP_TIMEOUT)
            return False
        try:
            self._run_generation += 1
            if self._run_thread is threading.current_thread():
                logger.warning("包子插件停止未收敛：当前任务尚在收尾，阻止重载")
                return False
        finally:
            self._submit_lock.release()
        # 任务写账和收尾仍需提交锁，不得持锁等待。
        if not self._run_finished.wait(max(0, deadline - time.monotonic())):
            logger.warning("包子插件停止未收敛：等待写账及收尾超时，阻止重载；阶段=%s，预算=%s秒", self._phase, self.STOP_TIMEOUT)
            return False
        return True
