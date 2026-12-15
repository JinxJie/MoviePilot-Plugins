# 站点数仓 · SiteInsights

适用于 MoviePilot V3。管理员可在插件详情或侧栏打开工作台。插件从站点管理读取已启用站点和账户快照。打开总览或生成定时报告时，后端使用站点管理已有的 Cookie 只读核验站点的 HTTPS 首页。总览核验当前页，报告核验统计范围内的站点。仪表盘和单独的异常提醒只读宿主数据。

## 使用方法

1. 在 MoviePilot 的站点管理中启用要统计的站点，并确认已有账户数据。首次记录只建立基准。
2. 顶部可搜索统计范围内的站名、可见账号和等级，点击匹配结果进入单站详情。「总览、站点、分析」导航固定在顶部，切换页面时窗口保持等高，长内容在窗口内滚动。详情弹窗右上角的 × 用于关闭，未提供关闭按钮的宿主可使用系统返回。欢迎栏保留昵称，隐藏用户名或开启隐私模式后显示通用问候。
3. 「总览」默认展示累计上传、累计下载、综合分享率、做种数量与体积。已保存的首页指标继续生效，在「设置 → 首页指标」可调整。趋势图默认同时显示上传和下载，展开「指标切换与日均统计」可查看其他指标。点击、拖动或用方向键选择日期，排行和环图随之变化。按 Esc 或清除选择返回整段统计。
4. 在「站点」中搜索、收藏、查看单站详情。站标取自 MoviePilot 按域名缓存的图标，缺失或加载失败时显示站名首字。设置中可排除站点、分组、调整陈列顺序和分享率阈值。
5. 「分析」提供站点占比、近一年上传日历、2 至 5 站对比、做种效率与人数分布。做种人数明细取决于站点支持情况。
6. 在 MoviePilot 首页添加站点数仓组件。工作台支持自动、浅色与深色外观。隐私模式用编号代替站名，隐藏图标、账号、等级、加入时间和界面分组。站点编号可能随站点列表变更。

## 统计口径

- 默认读取最近 365 天，实际覆盖取决于宿主刷新频率和保留期限。按宿主自然日的最后一个有效快照计算差值，日增量对应两次采样间的变化，今日数据尚未结算。
- 缺日、账号切换、累计流量回退和空字段不补零。净上传只使用上传、下载均有效的同站同日记录。累计卡片取每站最新有效值，各站更新时间可能不同。
- 综合分享率为有可比记录的总上传除以总下载。总下载为零时显示 `—`。魔力值按站点返回的积分原值排行，各站兑换规则不同。上传量排行按所选日期内的增量求和，魔力值、分享率按期末快照比较，缺失值不参与排名。做种数量及体积按站累加，可能包括同一文件的多份辅种记录。
- 站点状态来自宿主最近一次访问记录，成功或失败仅代表当时的结果。缺少记录时显示未知，历史结果用灰色标记。该表始终显示最新记录，不随图表选日回溯。
- 今日签到以已登录站点首页的明确标记为准。首页无法确认时，参考同一站点 ID 的 AutoSignIn 当日签到结果。仅登录、访问失败或无可靠记录显示「未确认」。鼠标悬停可查看来源。
- 每页最多核验 6 站，结果缓存 60 秒。手动签到后点「重新核验」可跳过缓存。插件不点击签到按钮、不访问签到接口。仅有 API Key、需要跳转或依赖脚本渲染的站点可能无法从首页确认。
- 点击站标或首字图标，在新标签页打开站点管理中的站点首页。点击站名或所在行仍查看详情。隐私模式不提供站点链接。
- 预警依据快照判断，无法替代站点官方规则。阈值为 0 时关闭对应检查。

## 保号监控与提醒

**保号监控和独立提醒默认都关闭。** 在「设置 → 站点保号」开启监控后，统计范围内的全部站点自动纳入，无需逐站勾选。可为单个站点停用监控。停用监控或已从统计中排除的站点不参与监控和提醒。

### 设置登录周期和豁免等级

1. 全局登录周期默认 **30 天**，可自行调整。这个天数仅供设置提醒时参考，不代表站点官方期限。插件优先使用当前等级对应的周期，未匹配时使用单站周期，单站未设置时使用全局周期。
2. [社区免登录等级建议](#社区数据来源与许可)覆盖 57 站。统一启用选项默认关闭，核对站点现行规则后，勾选确认即可统一启用。也可逐站手动采用建议。单站自定义免登录等级会覆盖该站的社区建议。
3. 等级采集失败或等级快照过期时，插件暂停豁免，直到能重新核验等级。

### 确认最近一次有效登录

**站点个人中心显示的最近登录日期是首要依据。** 进入单站详情时会自动只读核验个人中心，也可点击「重新读取个人中心」手动刷新。插件读取站点管理中的 Cookie，校验页面已登录并核对账号标识，只接受个人中心明确标注的最近登录日期。个人中心读取失败或未显示明确日期时不会覆盖已有记录，可手动确认或补录实际登录日期兜底；没有日期时显示「待确认」，可在「站点」页筛选「保号待确认」。

任何签到成功记录都不算有效登录，即使能核实是当前账号当天签到也不例外。保号计算忽略旧版允许签到计入登录的选项和历史签到日期。「今日签到」仍单独统计。插件不会主动代登录，打开站点链接或「最近访问」显示成功也不会重置周期。

到期日为最近一次有效登录日期加上适用的登录周期。总览的「保号需关注」按紧急程度列出已超期、今天到期和即将到期的站点。保号提醒检查前会先刷新临期、待确认、今日到期和超期站点的个人中心日期（同一天不重复读取），避免用旧日期漏报。

### 独立提醒

如需通知，请另行开启保号提醒。提醒独立于日报，默认每天 09:00 检查，默认在到期前 7 天、3 天、1 天提醒。到期当天、超期和待确认也各自作为提醒阶段。同次检查命中的多个站点合并发送，同一站点在同一保号周期内按阶段去重。**超期只表示已超过配置的登录周期，不代表账号已被封禁。**

## 通知

「发送通知」和「日报」默认开启。打开「启用定时任务」后，默认按 MoviePilot 时区每天 00:00 和 12:00 推送，间隔 12 小时。可修改五段 Cron 表达式（分、时、日、月、星期），默认 `0 */12 * * *`，星期建议写 `mon` 至 `sun`。

每次命中表达式时，日报统计至当时，周报仅周一发送上周数据，月报仅每月首日发送上月数据。请确保表达式覆盖所需日期。一天命中多次时会多次推送。异常提醒仅在有异常时发送。

通知沿用 MoviePilot「插件」消息的渠道和接收范围。隐私模式也用于新生成的报告。

## 报告怎么看

- 日报与昨日、周报与前一自然周、月报与前一自然月比较。上传和下载优先显示涨跌百分比，基数为零时显示差额。净上传和魔力值显示差额。各项环比只纳入两期每天都有该项增量的站点，样本不全时标明参与站数。当天数据截至推送时，昨日为全天。
- 做种数量、体积及综合分享率使用各站报告期内最后一次有效快照。做种括号内为相对上一期末的变化，缺少可比期末数据时显示 `—`。魔力值净收益按有效相邻日的余额变化累计，包含兑换、消费等扣减。上传和魔力值净收益各按设置的排行数量展示。
- 今日状态按**推送日**统计。签到优先使用站点首页的明确结果，再参考 AutoSignIn。在线率为今日最近访问成功的站点数除以今日有明确访问记录的站点数。未确认签到、未知访问单列，不计入未签到或访问失败名单。同次推送的多份报告只核验一轮。

## 社区数据来源与许可

57 个主域名的免登录等级建议整理自 [pt-plugins/PT-depiler 的站点定义](https://github.com/pt-plugins/PT-depiler/tree/59e4948e928430fcd639e54fe5b720c8a2ce6243/src/packages/site/definitions)，固定提交为 [`59e4948e928430fcd639e54fe5b720c8a2ce6243`](https://github.com/pt-plugins/PT-depiler/commit/59e4948e928430fcd639e54fe5b720c8a2ce6243)。这些建议仅供参考，免登录条件和登录周期以各站现行规则为准。

以下为该提交的 [MIT 许可全文](https://github.com/pt-plugins/PT-depiler/blob/59e4948e928430fcd639e54fe5b720c8a2ce6243/LICENSE)。

```text
MIT License

Copyright (c) 2020 pt-plugins

Permission is hereby granted, free of charge, to any person obtaining a copy
of this software and associated documentation files (the "Software"), to deal
in the Software without restriction, including without limitation the rights
to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
copies of the Software, and to permit persons to whom the Software is
furnished to do so, subject to the following conditions:

The above copyright notice and this permission notice shall be included in all
copies or substantial portions of the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
SOFTWARE.
```

## 开发

在 `frontend/` 运行 `npm run dev` 使用模拟数据预览。运行 `npm run typecheck`、`npm run lint`、`npm run format`、`npm test` 和 `npm run build` 检查并构建。联邦资源位于 `dist/assets/`。后端测试在仓库根使用 MoviePilot 虚拟环境执行 `python -m pytest tests/v3/siteinsights`。
