from app.plugins.siteinsights import levels, tnode

LEVEL_RULES = """
自动封禁
+ 下载量大于 500 GiB 且分享率低于 0.5，用户将被系统自动封禁

<font color=#576768>走火入魔</font>：
+ 下载量大于 50 GiB 且低于 100GiB 时，分享率低于 0.6 的用户，将自动降级到本等级。

升级为<font color=#000000>筑基</font>：
+ 欢迎进入朱雀。

升级为<font color=#EEA5D1>结丹</font>：
+ 注册时间大于 5 周，下载量大于 10 GiB且分享率大于 2 的用户；如果你的分享率低于1.95，你将自动降级。

升级为<font color=#000000>真仙</font>：
+ 注册时间大于 35 周，下载量大于 400 GiB且分享率大于 8 的用户；如果你的分享率低于7.95，你将自动降级
"""


def test_tnode_site_detection_and_level_parsing():
    site = type("S", (), {"url": "https://zhuque.in/", "domain": "zhuque.in"})()
    assert tnode.is_tnode(site)
    entries = levels._parse_tnode_levels(
        [{"title": "#### 等级及分享率规则", "content": LEVEL_RULES}]
    )
    assert [entry.name for entry in entries] == ["走火入魔", "筑基", "结丹", "真仙"]
    assert entries[1].requirement == "欢迎进入朱雀。"
    assert entries[2].weeks == 5 and entries[2].download == 10 * 1024**3
    assert entries[2].ratio == 2 and entries[2].downgrade_ratio == 1.95
    assert entries[3].weeks == 35 and entries[3].downgrade_ratio == 7.95
    assert levels.match_current(entries, "真仙") == 3
