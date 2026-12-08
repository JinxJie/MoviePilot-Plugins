"""Inbox regressions based on the sanitized, read-only 2026-12-07 site capture."""

from types import SimpleNamespace
from urllib.parse import parse_qs, urlsplit

import pytest
from app.plugins.qingwawheel.mail import (
    MAIL_SUBJECT,
    MailboxCleaner,
    MailError,
    _Mailbox,
)

HOST = "https://www.qingwapt.com"
HOME = HOST + "/messages.php?action=viewmailbox&box=1"
# The captured DOM is injected below as a literal; no network or credential is used.
REAL_INBOX = '<html><body><form action="messages.php" method="post"><input name="action" type="hidden" value="moveordel"/><table><tr> <td align="center" class="rowfollow"></td> <td align="left" class="rowfollow"><a href="messages.php?action=viewmessage&amp;id=101">幸运大转盘 中奖通知</a></td> <td align="left" class="rowfollow">系统</td> <td class="rowfollow"><span>脱敏内容</span></td> <td class="rowfollow"><input class="checkbox" name="messages[]" type="checkbox" value="101"/></td> </tr><tr> <td align="center" class="rowfollow"></td> <td align="left" class="rowfollow"><a href="messages.php?action=viewmessage&amp;id=102">幸运大转盘 中奖通知</a></td> <td align="left" class="rowfollow">系统</td> <td class="rowfollow"><span>脱敏内容</span></td> <td class="rowfollow"><input class="checkbox" name="messages[]" type="checkbox" value="102"/></td> </tr><tr> <td align="center" class="rowfollow"></td> <td align="left" class="rowfollow"><a href="messages.php?action=viewmessage&amp;id=103">脱敏内容</a></td> <td align="left" class="rowfollow">系统</td> <td class="rowfollow"><span>脱敏内容</span></td> <td class="rowfollow"><input class="checkbox" name="messages[]" type="checkbox" value="103"/></td> </tr></table><input name="markread" type="submit" value="synthetic"/><input name="delete" type="submit" value="删除"/><input name="move" type="submit" value="synthetic"/></form></body></html>'


def row(mid, subject=MAIL_SUBJECT, sender="系统"):
    return (
        '<tr><td align="center" class="rowfollow"></td>'
        '<td align="left" class="rowfollow">'
        f'<a href="messages.php?action=viewmessage&amp;id={mid}">{subject}</a></td>'
        f'<td align="left" class="rowfollow">{sender}</td>'
        '<td class="rowfollow"><span>脱敏内容</span></td><td class="rowfollow">'
        f'<input class="checkbox" name="messages[]" type="checkbox" value="{mid}"/></td></tr>'
    )


def page(rows="", pages=(), token="safe&+token"):
    return (
        '<form action="messages.php" method="post">'
        '<input name="action" type="hidden" value="moveordel"/>'
        f'<input name="csrf" type="hidden" value="{token}"/>'
        f"<table>{rows}</table>"
        '<input name="markread" type="submit" value="标记已读"/>'
        '<input name="delete" type="submit" value="删除"/>'
        '<input name="move" type="submit" value="移动"/>'
        '<select name="box"><option value="2">发件箱</option></select></form>'
        + "".join(
            f'<a href="?action=viewmailbox&amp;box=1&amp;page={number}">下一页</a>'
            for number in pages
        )
    )


def test_captured_real_site_dom():
    mailbox = _Mailbox(REAL_INBOX, HOME)
    form = mailbox.deletion_form()
    assert form["ids"] == ["101", "102"]
    assert form["url"] == HOST + "/messages.php"
    assert form["fields"] == [("action", "moveordel")]
    assert form["button"] == ("delete", "删除")


def test_subject_checkbox_and_system_sender_are_all_required():
    html = page(
        row("1")
        + row("2", "普通消息")
        + row("3", MAIL_SUBJECT + "（补充）")
        + row("4", sender='<a href="userdetails.php?id=8">系统</a>')
        + row("5", sender="普通用户")
        + row("6").replace('value="6"', 'value="66"')
        + row("7").replace("id=7", "id=77")
        + row("8")
        + row("8")
        + row("10").replace('type="checkbox"', 'disabled type="checkbox"')
    )
    assert _Mailbox(html, HOME).deletion_form()["ids"] == ["1"]


@pytest.mark.parametrize(
    "change",
    [
        lambda html: html.replace(
            'action="messages.php"', 'action="https://evil.example/messages.php"'
        ),
        lambda html: html.replace(
            'action="messages.php"', 'action="//evil.example/messages.php"'
        ),
        lambda html: html.replace('action="messages.php"', 'action="/delete.php"'),
        lambda html: html.replace('method="post"', 'method="get"'),
        lambda html: html.replace('value="moveordel"', 'value="deleteall"'),
        lambda html: html.replace('name="delete"', 'name="markread"'),
        lambda html: html.replace(
            'name="delete"', 'formaction="/other.php" name="delete"'
        ),
        lambda html: html.replace(
            "</form>", '<input type="hidden" name="box" value="2"/></form>'
        ),
        lambda html: html.replace("</form>", ""),
        lambda html: html + html,
    ],
)
def test_rejects_unverified_or_ambiguous_form(change):
    with pytest.raises(MailError):
        _Mailbox(change(page(row("1"))), HOME).deletion_form()


def test_only_same_origin_inbox_pagination_and_message_links():
    html = page(row("1"), pages=(1, 2))
    html += '<a href="https://evil.example/messages.php?action=viewmailbox&amp;box=1&amp;page=3">其他</a>'
    html += '<a href="?action=viewmailbox&amp;box=2&amp;page=4">发件箱</a>'
    mailbox = _Mailbox(html, HOME)
    assert mailbox.pages() == {1, 2}
    external = page(
        row("1").replace(
            'href="messages.php', 'href="https://evil.example/messages.php'
        )
    )
    assert _Mailbox(external, HOME).deletion_form()["ids"] == []


class Inbox:
    def __init__(self, rows, mode="ok"):
        self.rows = rows[:]
        self.mode = mode
        self.gets, self.posts = [], []
        self.stopped = False

    def get_res(self, url, **kwargs):
        self.gets.append(url)
        assert kwargs["allow_redirects"] is False
        if self.posts and self.mode == "bad_verification":
            return SimpleNamespace(status_code=200, url=url, text="请登录")
        index = int(parse_qs(urlsplit(url).query).get("page", [0])[0])
        pages = range(1, (len(self.rows) + 1) // 2)
        html = page(
            "".join(row(*item) for item in self.rows[index * 2 : index * 2 + 2]),
            pages,
            token=f"token-{len(self.posts)}&+",
        )
        return SimpleNamespace(status_code=200, url=url, text=html)

    def post_res(self, url, **kwargs):
        fields = parse_qs(kwargs["data"])
        assert url == HOST + "/messages.php"
        assert kwargs["allow_redirects"] is False
        assert fields["action"] == ["moveordel"]
        assert fields["delete"] == ["删除"]
        assert fields["csrf"] == [f"token-{len(self.posts)}&+"]
        assert set(fields) == {"action", "delete", "csrf", "messages[]"}
        self.posts.append(fields["messages[]"])
        if self.mode != "keep":
            self.rows = [
                item for item in self.rows if item[0] not in fields["messages[]"]
            ]
        if self.mode == "stop":
            self.stopped = True
        if self.mode == "timeout":
            raise TimeoutError("response was lost after deletion")
        return SimpleNamespace(status_code=200)


def test_multiple_pages_shift_to_home_and_keep_other_messages():
    inbox = Inbox(
        [
            ("1", MAIL_SUBJECT),
            ("2", "普通信"),
            ("3", MAIL_SUBJECT),
            ("4", MAIL_SUBJECT),
            ("5", "普通信"),
            ("6", MAIL_SUBJECT),
        ]
    )
    cleaner = MailboxCleaner(inbox, HOST, lambda: False)
    assert cleaner.clean() == 4
    assert inbox.rows == [("2", "普通信"), ("5", "普通信")]
    assert [mid for batch in inbox.posts for mid in batch] == ["1", "3", "4", "6"]
    assert inbox.gets.count(HOME) == len(inbox.posts) + 1


def test_timeout_is_verified_without_resending_post():
    inbox = Inbox([("1", MAIL_SUBJECT)], mode="timeout")
    assert MailboxCleaner(inbox, HOST, lambda: False).clean() == 1
    assert inbox.posts == [["1"]]
    assert len(inbox.gets) == 2


@pytest.mark.parametrize("mode", ["keep", "bad_verification", "stop"])
def test_unverified_deletion_is_never_reported_or_retried(mode):
    inbox = Inbox([("1", MAIL_SUBJECT)], mode=mode)
    cleaner = MailboxCleaner(inbox, HOST, lambda: inbox.stopped)
    with pytest.raises(MailError):
        cleaner.clean()
    assert cleaner.deleted == 0
    assert inbox.posts == [["1"]]


@pytest.mark.parametrize(
    "url",
    [
        "https://evil.example/messages.php?action=viewmailbox&box=1",
        HOST + "/login.php",
        HOST + "/messages.php?action=viewmailbox&box=2",
    ],
)
def test_wrong_response_origin_or_mailbox_cannot_prove_deletion(url):
    inbox = Inbox([("1", MAIL_SUBJECT)])
    inbox.get_res = lambda *_args, **_kwargs: SimpleNamespace(
        status_code=200, url=url, text=page(row("1"))
    )
    with pytest.raises(MailError):
        MailboxCleaner(inbox, HOST, lambda: False).clean()
    assert not inbox.posts


def test_cleanup_request_bound_is_enforced():
    inbox = Inbox([("1", MAIL_SUBJECT)])
    cleaner = MailboxCleaner(inbox, HOST, lambda: False)
    cleaner.MAX_REQUESTS = 1
    with pytest.raises(MailError):
        cleaner.clean()
    assert not inbox.posts
