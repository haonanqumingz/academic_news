# 计算材料课题组企微晨报与个人周报选型

核查日期为 2026-12-17。使用场景为同一企业微信内部群，成员愿意通过 @机器人 提交内容。以下区分公开源码已实现的行为与建议新增的功能。本次没有部署服务、调用模型或连接真实群。

## 建议从哪个仓库开始

优先评估 [OvOhao/auto-paper-collecter](https://github.com/OvOhao/auto-paper-collecter/tree/54209b920ac4f2a551a7a5cf798e8cd681d374eb)（MIT）。它把论文抓取、中文解读、网页收藏、周报和定时企微推送放在同一个 Python 项目里。下表定位到核查时的提交。原版面向个人、偏计算机科学，直接改关键词会漏文。

| 环节 | 已核实的实现 | 面向课题组的改动建议 |
| --- | --- | --- |
| 检索方向 | [smart.py](https://github.com/OvOhao/auto-paper-collecter/blob/54209b920ac4f2a551a7a5cf798e8cd681d374eb/app/pipeline/smart.py#L21-L35) 的查询扩展与相关性判断都要求属于计算机科学。[semanticscholar.py](https://github.com/OvOhao/auto-paper-collecter/blob/54209b920ac4f2a551a7a5cf798e8cd681d374eb/app/sources/semanticscholar.py#L12-L16) 也固定了学科 | 同时修改提示词和 API 过滤条件。用已知相关的 MD、MLFF、DFT 论文做回归测试，确认纯材料模拟文章也能入选 |
| 期刊来源 | [crossref.py](https://github.com/OvOhao/auto-paper-collecter/blob/54209b920ac4f2a551a7a5cf798e8cd681d374eb/app/sources/crossref.py#L17-L25) 按关键词检索。[rss_news.py](https://github.com/OvOhao/auto-paper-collecter/blob/54209b920ac4f2a551a7a5cf798e8cd681d374eb/app/sources/rss_news.py#L9-L26) 对标题和摘要做关键词匹配 | 参考 [Journal-alert 抓取实现](https://github.com/pkui1mpression-design/Journal-alert/blob/main/jalert/fetch.py)（MIT），增加期刊 RSS、ISSN 定向检索与 DOI 合并。期刊文章和预印本分别标明状态 |
| 每篇约 200 字 | [summarize.py](https://github.com/OvOhao/auto-paper-collecter/blob/54209b920ac4f2a551a7a5cf798e8cd681d374eb/app/pipeline/summarize.py#L16-L26) 的输入主要是摘要或 TLDR，缺失时可能退回标题 | 使用可核对的摘要或正文，标注依据。覆盖材料体系、研究问题、计算方法、关键结果和适用范围。若只有标题则只发题录或暂缓推送。保留原文链接 |
| 早报投递 | [scheduler.py](https://github.com/OvOhao/auto-paper-collecter/blob/54209b920ac4f2a551a7a5cf798e8cd681d374eb/app/scheduler.py#L51-L69) 在刷新后推送。[push.py](https://github.com/OvOhao/auto-paper-collecter/blob/54209b920ac4f2a551a7a5cf798e8cd681d374eb/app/services/push.py#L48-L63) 只有一个企微 Webhook，发送前截取前 2000 个字符 | 将采集与发送分开。提前生成，按 Asia/Shanghai 每天 08:00 触发发送。按栏目选择 Webhook，按完整条目拆分，校验投递结果并防重发。多标签论文可共享一个条目编号 |
| 个人收藏 | [models.py](https://github.com/OvOhao/auto-paper-collecter/blob/54209b920ac4f2a551a7a5cf798e8cd681d374eb/app/models.py#L26-L48) 的收藏没有成员字段 | 用企微成员身份区分收藏，记录群、条目、动作和时间。网页接口也要校验身份和群访问范围。原有个人页面在完成权限隔离前仅自己使用 |
| 个人周报 | [report.py](https://github.com/OvOhao/auto-paper-collecter/blob/54209b920ac4f2a551a7a5cf798e8cd681d374eb/app/pipeline/report.py#L23-L33) 读取固定用户设置，按论文发表时间筛选 | 依据成员本周的分享和收藏时间生成。保留本周收藏的老论文。同一人分享又收藏时合并显示，保留两种标记。个人周报私发，团队周报仅纳入主动公开的分享 |

## 企微群交互建议

1. **材料计算早报和 AI 动态**可各用一个群 Webhook，分别推送。两者共用内容库与条目编号。若首版只想维护一个机器人，也可以先验证智能机器人的主动推送权限，再决定是否合并。普通 Webhook 的限制见[腾讯 HiFlow 说明](https://hiflow.tencent.com/docs/faq/QA/)。
2. **课题组助手**使用[企业微信官方 Python SDK](https://github.com/WecomTeam/wecom-aibot-python-sdk)（MIT），选择 WebSocket 长连接。需要能保持联网的进程，免公网回调地址。按[腾讯云群聊文档](https://cloud.tencent.com/document/product/1759/121473)设计群内 @ 和单聊交互。只处理主动提交的内容，不依赖读取全部群消息。
3. **建议指令**包括 `@课题组助手 收录 <DOI 或网址>`、`@课题组助手 收藏 P042`、私聊 `收藏 P042` 和 `我的周报`。这些指令需要开发。编号由系统分配并长期有效，权限按群校验。私聊收藏可避免在群中公开兴趣。
4. **个人周报订阅**建议先让成员私聊助手发送 `订阅周报`，建立可用会话。参见 [LangBot 的平台限制说明](https://langbot.app/docs/zh/usage/platforms/proactive-messages/)。在真实租户中验证非创建者能否互动和接收跨日私信。若私发失败则保留在个人空间等待本人查询，避免回退到公开群。

## 内容来源和运行边界

- **论文**优先采用出版社和 [Crossref 的 ISSN、在线发表日期、摘要过滤](https://www.crossref.org/documentation/retrieve-metadata/rest-api/rest-api-filters/)。可先用 *npj Computational Materials*、*Physical Review Letters*、*Physical Review Materials*、*Journal of Chemical Theory and Computation* 等作候选，再按组内方向确定名单。期刊范围、每天篇数和周报时间均未定。
- **AI 资讯**可参考 [YeeKal/ai-daily](https://github.com/YeeKal/ai-daily)（MIT）的 RSS、GitHub Trending 和 Hacker News 聚合。原生推送为飞书和 Discord，接入时复用主项目的企微发送模块。若希望独立部署，可选 [TrendRadar](https://github.com/sansan0/TrendRadar)（GPL-3.0），已有企微推送。为了支持统一收藏，独立系统仍需将条目同步到共享库。
- **阿梨 AI 早晚报、文献鸟和公众号**适合作为候选线索或人工分享入口。[阿梨页面](https://www.bilibili.com/toy/AI-Daily/index.html)可见视频和图文入口，未核实稳定公开的订阅接口。优先附原始论文、官方发布说明或项目链接。无法访问正文时可请分享者补充摘要。
- **部署**可选常在线实验室主机或服务器。[GitHub Actions 文档](https://docs.github.com/en/actions/how-tos/troubleshoot-workflows)说明整点调度可能延迟。若移植 Journal-alert，注意它的[默认工作流](https://github.com/pkui1mpression-design/Journal-alert/blob/main/.github/workflows/daily.yml)会提交并推送文件变更。成员身份、收藏、私密周报和密钥应留在私有存储中。

## 最小验收场景

- 两名成员分别测试群内 @ 和私聊，其中至少一人为非创建者。确认助手能识别两人，并能在约定时间单独回发。
- 同一 DOI 同时来自 RSS、Crossref 和群友投稿，晨报只出现一次，投稿人记录仍保留。公众号或网页仅有标题时不编造结论。
- 甲分享一篇去年发表的文章，乙本周收藏，甲和乙的周报分别显示分享和收藏。丙不能查询乙的个人收藏。乙重复收藏不产生重复条目。
- 模拟多篇长摘要、推送失败和任务重试，确认文章与原文链接完整，成功投递的栏目不重复发送。
