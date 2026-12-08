"""pandapt.net 配置契约；与 HHLottery 工作台共享字段。"""

from typing import Any

DEFAULTS = {
    "enabled": False,
    "cron": "5 0 * * *",
    "interval": 8,
    "max_count": 0,
    "reserve_beans": 0,
    "notify": True,
    "notify_interval": 100,
    "grand_stop": True,
    "gambler_mode": False,
    "big_prize_keywords": "VIP,邀请,50000",
    "onlyonce": False,
    "stop_current": False,
    "batch_size": 1,
    "cookie_source": "site",
    "cookie": "",
    "clean_mail": False,
    "confirm_unknown_mail": False,
}


def build_form():
    rows = []
    labels = {
        "enabled": "启用定时抽奖",
        "cron": "定时表达式",
        "interval": "抽奖间隔（秒）",
        "max_count": "本轮最多抽数（0 不限）",
        "reserve_beans": "保留魔力",
        "notify": "开启通知",
        "notify_interval": "每 N 抽播报（0 关闭）",
        "grand_stop": "命中大奖后停止",
        "gambler_mode": "忽略最大抽数",
        "big_prize_keywords": "大奖关键词（逗号分隔）",
        "onlyonce": "保存后运行一次",
        "stop_current": "停止当前任务",
        "batch_size": "每次提交抽数",
        "cookie_source": "Cookie 来源",
        "cookie": "手动填写 Cookie",
        "clean_mail": "清理中奖站内信",
        "confirm_unknown_mail": "已在站点核对所有未知抽奖结果",
    }
    hints = {
        "clean_mail": (
            "默认关闭。开启后仅在轮次收尾清理主题精确为「幸运大转盘 中奖通知」的站内信，"
            "不删除其他信件；当前待确认或历史未知结果未经核对时保留。"
            "清理失败不影响抽奖与统计，配置重载或服务关闭不清信。"
        ),
        "confirm_unknown_mail": (
            "默认关闭。仅在你已人工核对站点上的所有未知抽奖结果后勾选并保存；"
            "一次性确认由后端消费后复位，不补记抽奖或收益统计。"
        ),
    }
    for key, label in labels.items():
        props: dict[str, Any] = {"model": key, "label": label}
        if key in hints:
            props["hint"] = hints[key]
            props["persistent-hint"] = True
        component = "VTextField"
        if isinstance(DEFAULTS[key], bool):
            component = "VSwitch"
        elif key == "batch_size":
            component = "VSelect"
            props["items"] = [{"title": str(n), "value": n} for n in (1, 10, 20, 50, 100)]
        elif key == "cookie_source":
            component = "VSelect"
            props["items"] = [
                {"title": "站点管理（推荐）", "value": "site"},
                {"title": "手动填写 Cookie", "value": "manual"},
            ]
        elif key == "cookie":
            props["type"] = "password"
            props["placeholder"] = "仅 cookie_source=manual 时生效"
        elif isinstance(DEFAULTS[key], int):
            props["type"] = "number"
        rows.append(
            {"component": "VCol", "props": {"cols": 12, "md": 6}, "content": [{"component": component, "props": props}]}
        )
    return [
        {
            "component": "VForm",
            "content": [
                {
                    "component": "VAlert",
                    "props": {"type": "info", "variant": "tonal"},
                    "text": (
                        "Cookie 来源二选一：站点管理读取 pandapt.net 已配置凭据，或手动填写 Cookie。"
                        "VIP 已为 VIP 及以上时折算 50,000 魔力；改名不叠加，彩虹叠加。"
                        "批量内命中大奖无法撤销余下抽数。中奖站内信清理默认关闭，"
                        "仅在轮次收尾清理精确主题「幸运大转盘 中奖通知」，不删除其他信件；"
                        "未知结果未经人工核对时保留，确认不补记统计。"
                    ),
                },
                {"component": "VRow", "content": rows},
            ],
        }
    ], dict(DEFAULTS)
