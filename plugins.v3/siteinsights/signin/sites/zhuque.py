# ruff: noqa
import json

from app.sdk.config import settings
from app.sdk.logging import logger
from app.sdk.network import RequestUtils
from app.sdk.string import StringUtils
from lxml import etree

from ..compat import CommentedMap
from . import _ISiteSigninHandler


class ZhuQue(_ISiteSigninHandler):
    """
    ZHUQUE签到
    """

    # 匹配的站点Url，每一个实现类都需要设置为自己的站点Url
    site_url = "zhuque.in"

    @classmethod
    def match(cls, url: str) -> bool:
        """
        根据站点Url判断是否匹配当前站点签到类，大部分情况使用默认实现即可
        :param url: 站点Url
        :return: 是否匹配，如匹配则会调用该类的signin方法
        """
        return bool(StringUtils.url_equal(url, cls.site_url))

    def signin(self, site_info: CommentedMap) -> tuple[bool, str]:
        """
        执行签到操作
        :param site_info: 站点信息，含有站点Url、站点Cookie、UA等信息
        :return: 签到结果信息
        """
        site = site_info.get("name")
        site_cookie = site_info.get("cookie")
        ua = site_info.get("ua")
        proxy = site_info.get("proxy")
        render = site_info.get("render")
        timeout = site_info.get("timeout")

        # 获取页面html
        html_text = self.get_page_source(
            url="https://zhuque.in",
            cookie=site_cookie,
            ua=ua,
            proxy=proxy,
            render=render,
            timeout=timeout,
        )
        if not html_text:
            logger.error(f"{site} 模拟登录失败，请检查站点连通性")
            return False, "模拟登录失败，请检查站点连通性"

        if "login.php" in html_text:
            logger.error(f"{site} 模拟登录失败，Cookie已失效")
            return False, "模拟登录失败，Cookie已失效"

        html = etree.HTML(html_text)

        if html is None:
            return False, "模拟登录失败"

        # 释放技能
        tokens = html.xpath("//meta[@name='x-csrf-token']/@content")
        if not tokens:
            return False, "签到失败，未获取到 CSRF Token"
        headers = {
            "x-csrf-token": str(tokens[0]),
            "Content-Type": "application/json; charset=utf-8",
            "User-Agent": ua,
        }
        skill_res = RequestUtils(
            cookies=site_cookie,
            headers=headers,
            proxies=settings.PROXY if proxy else None,
            timeout=timeout,
        ).post_res(
            url="https://zhuque.in/api/gaming/fireGenshinCharacterMagic",
            json={"all": 1, "resetModal": True},
        )
        if not skill_res or skill_res.status_code != 200:
            logger.error(f"{site} 签到失败，技能释放失败")
            return False, "签到失败，技能释放失败"
        try:
            skill_dict = skill_res.json()
        except ValueError:
            logger.error(f"{site} 签到失败，技能释放接口返回异常")
            return False, "签到失败，技能释放接口返回异常"
        if str(skill_dict.get("status")) != "200":
            logger.error(f"{site} 签到失败，技能释放返回 {skill_dict}")
            return False, "签到失败，技能释放失败"
        bonus = int((skill_dict.get("data") or {}).get("bonus") or 0)
        if bonus <= 0:
            logger.info(f"【{site}】签到成功，技能冷却中，未获得魔力")
            return True, "签到成功，技能冷却中，未获得魔力"
        msg = f"成功，获得{bonus}魔力"
        logger.info(f"【{site}】签到成功，技能释放{msg}")
        return True, f"签到成功，技能释放{msg}"
