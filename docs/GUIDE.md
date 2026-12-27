# 研讯 · 开发与部署

[返回首页](../README.md) · [Windows 使用手册](Windows-Readme.txt) · [开发计划](PLAN.md) · [原版评审记录](PLAN-review.md) · [原版验收记录](ACCEPTANCE.md)

## 源码导览

以下命令均从仓库根目录运行。个人桌面版从 [desktop.py](../desktop.py) 启动，课题组版从 [team.py](../team.py) 启动。[manage.py](../manage.py) 提供网页服务、采集、预览和备份等命令。

- [labbrief/](../labbrief/) 存放共享代码。[store.py](../labbrief/store.py) 管理数据库，[config_storage.py](../labbrief/config_storage.py) 保存用户配置。
- [信息源](../labbrief/feeds/)负责采集，[推荐](../labbrief/recommendations/)负责筛选和排序，[通知](../labbrief/notifications/)负责定时投递。现有脚本仍可通过根目录的 [sources.py](../sources.py) 读取单个来源，通过 [mobile_push.py](../mobile_push.py) 推送晨报。
- [papers/](../labbrief/papers/) 处理论文、PDF 和阅读笔记，[zotero/](../labbrief/zotero/) 负责 Zotero 集成。
- [examples/](../examples/) 提供演示数据和 RIS 样例，[tests/](../tests/) 存放回归测试。

## Windows 开发与打包

开发时使用 Windows x64 和 Python 3.12。用 PowerShell 运行以下命令，已有虚拟环境时跳过第一行。

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements-desktop.txt -r requirements-test.txt
.\.venv\Scripts\python.exe -m unittest discover -s tests
.\build-desktop.ps1
```

[构建脚本](../build-desktop.ps1) 使用 [PyInstaller 配置](../packaging/windows/LabBrief.spec) 和[应用图标](../packaging/windows/LabBrief.ico)，生成 `dist\LabBrief.exe`，并把程序和 [Windows 使用手册](Windows-Readme.txt) 打入 `dist\LabBrief-1.0.0-windows-x64.zip`。托盘、EXE 文件属性和压缩包名使用 [labbrief/__init__.py](../labbrief/__init__.py) 中的版本号。

个人版在顶部「添加公众号」输入名称、微信文章链接或公开 HTTPS RSS/Atom 地址。可以直接订阅目录外单个公众号的公开源，地址不能带登录信息、查询参数或重定向。首次读取会检查频道名称和微信原文链接。仅有短链接时依赖提供方标注的频道名。未找到持续更新源时仍能收藏单篇。

内置[主目录快照](../labbrief/feeds/wechat_accounts.json)来自 [Wechat-Scholar](https://github.com/osnsyc/Wechat-Scholar/blob/main/channels.json) 及其 RSS，保留频道文件名、名称和公开文章链接中一致的 `__biz`。[扩展目录](../labbrief/feeds/wx_directory.json)来自 [Wechat2RSS](https://wechat2rss.xlab.app/list/all) 和 [DecemberPei](https://decemberpei.cyou/wechatrss/)，仅保存频道名称和公开订阅路径。点「更新目录」分别刷新三个列表，失败的列表保留旧数据。陌生短链接尝试读取微信公开页面，遇到验证可改用名称添加。

学术之友、计算材料学可通过 [ABACUS 新闻索引](https://mcresearch.github.io/abacus-user-guide/news.html) 和 [西安交大教师主页](https://gr.xjtu.edu.cn/pli/zh_CN/zdylm/1068311/list/index.htm) 中署名明确的链接追踪。仅部分收录。关联主题与推文原题分开标注。缺少文章日期的记录可浏览，不进入近期晨报。

「更多 → 公众号」默认只显示符合论文关注条件的文章。「文献库 → 相关」使用同一套订阅筛选和个人排序，保留主动收录与阅读记录，不受晨报名额限制。通过顶部检索可查找默认列表以外的条目。

微信接收推文时，先开启「订阅设置 → 论文筛选与来源 → 公众号精选」，再到「订阅设置 → 文献工具」勾选「随微信晨报附上公众号精选」。要让手动订阅也参与筛选，再勾选「包含我订阅的公众号」，点击「保存推送设置」并确认。新开关默认关闭，升级后沿用原来的推送范围。

开启后，当前和今后手动订阅的 Wechat-Scholar、公开 RSS/Atom 和公开科研索引与内置来源共用每天最多 2 个推文名额。只选近 7 天内日期明确、符合科研兴趣的公开推文，不足不凑数。取消订阅后，该来源不再参与推送。随论文仅发送公众号名称、推文标题、日期和微信原文链接，不发送 RSS 地址或个人收藏摘录。推文不进入自动模型解读。

桌面晨报复用微信的中文导读，支持在今日及往期晨报中手动补译。手动补译与微信发送记录独立。两端的「中文科研导读（DeepSeek 账号）」依赖当前 Windows 用户已登录的 DeepSeek Harness 和 PATH 中的 Node.js。本机验证使用 Harness 0.2.2-rc.5、Node.js 24.12.0 及 npm 默认用户安装目录 `%APPDATA%\npm\node_modules\@deepseek-ai\dsh`。这些依赖和个人账号均不打包。其他晨报模式可独立使用。用量与数据范围见 [Windows 使用手册](Windows-Readme.txt)。

单独调试窗口可运行 `.\.venv\Scripts\python.exe desktop.py`，默认与打包程序共用当前用户的个人库。开发测试时可在独立进程中将 `LOCALAPPDATA` 指向临时目录。

如果构建目录继承 Windows 低完整性标签，直接从 `dist` 启动可能显示 `Could not create temporary directory!`。可用 `icacls.exe .\dist\LabBrief.exe` 查看标签。将自己构建的 ZIP 解压到本地用户的「下载」目录后运行，保留系统安全设置。

## 本机课题组版与企业微信

1. 首次安装需在项目虚拟环境执行 `python -m pip install -r requirements-bot.txt`。双击 [start-team.cmd](../start-team.cmd)，打开 [课题组阅读室](http://127.0.0.1:18764/)。如果服务已在运行，直接打开网址。此入口启用调度，使用单独的 `runtime/team.sqlite3`。本机访问以外的场景需另行部署。
2. 从 `runtime/首次登录.txt` 复制一次性邀请码，点「持有邀请码？激活账号」并设置至少 10 位口令。默认管理员名为「海洋」。未激活前，每次启动会换码，有效期 24 小时。激活后邀请码失效。新库可在管理后台同步公开来源。正式库和演示库的条目编号独立。
3. 在企微「工作台 → 智能机器人」创建专用机器人，手动创建时选择 API 模式、使用长连接，先限制可见范围。管理员在「管理后台 → 企业微信 → 配置长连接」输入 Bot ID 和 Secret，点击连接，几秒后刷新状态。凭据仅在当前服务内存中使用，重启需重填。认证成功后用 Bot ID 的摘要锁定此库，以免换机器人后混用身份。只有本机入口开放这个表单，部署到服务器时用环境变量并关闭 `LAB_LOCAL_SETUP`。参照[接入步骤](https://cloud.tencent.com/document/product/1831/137051)和[官方 SDK](https://github.com/WecomTeam/wecom-aibot-python-sdk)。
4. 状态显示在线后，管理员点「绑定我的企微」，普通成员点右上角账号菜单生成个人绑定码。10 分钟内只在机器人私聊中发送完整的「绑定 …」指令，切勿发进群。回网站刷新状态。
5. 将机器人加入指定内部群。在管理后台点「关联课题组群」，10 分钟内由生成指令的管理员本人在群里 @机器人，发送「关联群 …」。每个库只关联一个互动群，切换前先解除，原群卡片随即失效。群关联不启用定时外发。邀请成员之前，请核对机器人的可见范围和群成员名单。

| 使用位置 | 指令与操作 |
| --- | --- |
| 私聊或已关联群中 @机器人 | `卡片 R0001`、`收藏 R0001`、`取消收藏 R0001`、`帮助`。换成课题组版中的实际编号。群中不公开回显个人收藏结果 |
| 私聊或已关联群中 @机器人 | `收录 论文 https://doi.org/… 标题`。把链接替换为实际网址，可选板块为论文、AI、国际。私聊仅本人可见，群投稿向全组公开，开启收藏后会回复卡片 |
| 收藏卡片 | 已绑定成员点「收藏到研讯」，网站刷新后即可在个人收藏和个人周报查看。按钮 7 天有效，这是项目设置。每人每张卡片只生效一次，取消后可用文字指令重新收藏。卡片回显仅指定点击者，未成功更新时可私聊查询 |
| 仅私聊 | `我的收藏`、`我的周报`、`退订`、`订阅晨报`。订阅只更新偏好，实际发送需另行开启调度和外发 |

个人订阅中可选「个人晨报每个板块首条用收藏卡片发送」，默认关闭。启用后，每个有内容的板块首条单独发卡片，其他条目按原方式合并为文字，可能增加分段数量。模板卡片依据[官方交互示例](https://github.com/WecomTeam/aibot-node-sdk#模板卡片交互)。实际群卡片权限、客户端显示和跨日主动触达需在目标企业单独验证。

## 团队版通过 WechRss 添加公众号

1. 每位成员在[公众号页](http://127.0.0.1:18764/#wechat)点击「微信扫码登录」，用自己的微信扫码授权微信读书。管理员无需也不再统一代登录。登录、公众号查询与取文均直连腾讯微信读书与微信接口，不依赖第三方中转服务。
2. 登录后粘贴任意一篇公开公众号文章链接（`https://mp.weixin.qq.com/s/…` 或带 `__biz` 参数的完整链接，也支持直接填 `MP_WXS_…`），选择板块，点击「识别并订阅」。若尚未登录或暂时无法识别，链接会保存在个人「待识别」列表，稍后可点「重试」或移除。
3. 每位成员的微信读书凭据独立保存在 `runtime/wechrss/user-<id>.json` 中，与 `team.sqlite3` 分离，不会随 `manage.py backup` 导出，也不会被管理员或其他成员查看或共用。成员点击「退出登录」或被管理员移除时立即清除凭据。每次同步保留最新至多 10 篇不同题录，缓存 10 分钟，不调用大模型。个人订阅不会自动进入群推荐。

## 团队版每日投递与公众号

双击 [start-team.cmd](../start-team.cmd) 启动时允许第一位在用管理员和已关联群定时收报。只给管理员私发时运行 `python team.py`。两种入口均需管理员打开「真实投递」并保持机器人在线。检查后台中个人、群两行的时间与就绪状态，个人投递和群投递分别在订阅设置中开关。服务重启后重新填写原机器人的凭据，无需重复绑定。电脑关机、休眠或断网时无法保证送达。错过时间后启动或唤醒只补生成当日网页存档，不补发企微。投递状态见「往期与投递」。

在[公众号页](http://127.0.0.1:18764/#wechat)按名称检索，选择公众号和板块，点击「订阅并同步」。新安装先点「更新目录」。目录主要来自 [Wechat-Scholar](https://github.com/osnsyc/Wechat-Scholar)。每个内置或个人订阅公众号每次最多同步最新 10 篇不同链接的文章，先按时间排序，再去重截取。上游可能仍返回较大的 RSS 文件。历史条目、收藏和往期存档保留。07:30 和 09:00 定时采集，也可手动同步。上游通常在 08:15 才发布当天第一批，08:00 的晨报只能选择当时已取得的文章。

「AI4Mat前沿 · 转载索引」使用[开物量子文章列表](https://kaiwu.qboson.com/forum.php?mod=forumdisplay&fid=4)，只接受明确署名并附微信原文链接的转载，按转载日期排序。首次从已核实的页面和列表中的新条目建立索引，每次最多检查 10 个未处理页面，缓存一小时。收录可能延迟或缺篇，不能保证覆盖该公众号的最新 10 篇。可在文章旁点「核对出处」。

网站托管、RSS 抓取、转载出处核对、标题过滤、关键词推荐和企微投递本身不调用大模型。仅在配置模型并启用「AI 归纳」后，公共摘要和 AI 周报会请求 `LAB_LLM_URL` 指向的 Chat Completions 兼容接口。模型名称由 `LAB_MODEL` 指定，服务端从 `LAB_LLM_KEY` 读取凭据。公共摘要按内容与模型缓存，个人 AI 周报会向所选服务发送相关标题、摘要和个人操作。模型用量以配置的服务商账单为准。

主动订阅的公众号参与个人晨报筛选，受关键词、来源、板块与条数限制。内置的公众号默认不参与，需在对应板块勾选「收录公众号线索」。标题命中推广、培训、招聘招生、会议推广等规则的文章会从正常列表和推荐中隐藏。点击「标为广告」可补充过滤，在「已过滤」中恢复。个人标记不影响其他成员，历史存档与收藏仍保留。上游通常只有标题与链接，无法识别正文内嵌广告。

## 本机演示版

访问 [本机阅读室](http://127.0.0.1:18763/)。服务关闭后，双击 [start-daily.cmd](../start-daily.cmd) 恢复定时采集和网页晨报，也可双击 [start.cmd](../start.cmd) 仅阅读已有资料。两个入口共用演示库，均关闭企微和外部模型。保持一个服务运行即可。不要把演示服务映射到公网或导入机密材料。

**每天怎么读**　默认北京时间 07:30 同步已开启的公开来源，08:00 按各自订阅生成当期晨报，09:00 再同步一次。只要本机服务持续运行即可。若电脑在 08:00 休眠，本地演示版会在当日启动或唤醒后补生成，保留原定时刻和实际生成时间。不会补生成更早日期的报告，也不会因此触发企微消息。

**查看往期**　点击首页的日期或打开「往期与投递」，可切换个人和课题组，查看最近 60 期选文、当时的摘要和来源状态，导出 Markdown。归档时保存标题、链接、入选理由和摘要，缺少摘要时最多保留 260 字摘录。打开原文可获取最新内容。网页晨报跳过该账号在以往网页晨报中已收到的条目。修改规则不会改写当天的报告，点「订阅预览」可以立即查看新规则匹配的候选。停用整个板块会在往期阅读页隐藏相应条目。平台交互的投递日志单独保留。

1. 点击右上角的成员姓名或头像切换账号。海洋关注机器学习势、分子动力学和第一性原理，林溪关注电池，关闭了 AI 新闻。账号仅用于体验。群推荐有第三套独立规则。
2. 打开「订阅设置」，按板块设置任一命中、全部包含、排除词、来源和数量。先预览匹配，再保存。短英文词按完整词匹配，可同时加中英文表达。默认每板块最多 5 条，按命中分数、日期、摘要可用性排序。分数等于命中词数加上标题命中词数。标签来自 [sources.py](../labbrief/feeds/sources.py) 的中英文词典，可自行扩展。
3. 在刊头检索 DOI、作者或题名，点标题看来源与入选原因。按 `/` 聚焦检索，`J` 和 `K` 逐篇选择，`Enter` 打开，`Esc` 退出。手机上点左上角菜单切换页面。选择 AI 新闻可打开[阿梨 AI 早晚报](https://www.bilibili.com/toy/AI-Daily/index.html)。该链接供手动阅读。
4. 使用「收录内容」录入 DOI、链接、标题或摘录。默认私有。主动勾选公开会公开此次填写的内容。对已经私存的条目点分享，只公开确认页所示题录与链接，已有公共出处时复用公共记录。分享前检查链接是否含个人凭证。公开记录出现在「群内推荐 → 成员分享」。分享不会立即向企微广播。
5. 点书签收藏，进入「每周回顾」导出 Markdown。个人按收藏和分享时间归档，同一条合并操作，取消收藏会移出收藏统计。团队仅汇总主动分享。网页按含今天的七个自然日展示，定时周报统计上一次理论触发时刻至本次触发前的七天。
6. 「管理后台」可单独刷新或关闭来源、查看错误、调整群推荐规则。关闭来源停止后续采集，已有资料保留。关闭整个板块会隐藏该板块。预览展示当前匹配候选，正式投递另行排除已投条目。

## 新电脑安装

实测 Python 3.12。网站依赖与 SDK 分开。以下使用 PowerShell，在项目根目录执行。

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe manage.py serve
```

干净演示库首次启动载入 [离线题录](../examples/reading.json)。访问后台点击「同步已开启来源」可采集公开内容。该操作会访问外部网站。后台抓取有超时和单源失败隔离，页面显示上次成功与本次结果。无需 Node.js 构建前端。

## 按需复用

| 所需功能 | 入口与依赖 |
| --- | --- |
| 文献鸟或文献管理器导出的 UTF-8 RIS | 仅复制 [labris.py](../labris.py) 即可。使用标准库。可通过根目录 [pyproject.toml](../pyproject.toml) 构建独立的 RIS 转换器 wheel |
| 期刊、公众号和新闻源 | [sources.py](../labbrief/feeds/sources.py) 依赖 `labris.py`、requests 和 defusedxml。编辑 `SOURCES` 注册同协议的公开来源，重启后后台自动显示 |
| 规则与报告 | [editor.py](../labbrief/recommendations/editor.py) 和 [store.py](../labbrief/store.py)。用 `manage.py preview` 从现有数据库预览报告，可选 JSONL 输出。调用 `summarize(item)` 需配置模型并提供可用摘要 |
| 页面和成员 | [server.py](../server.py)、[static/](../static/) 和[基础依赖](../requirements.txt) |
| 定时、群 Webhook、智能机器人 | [delivery.py](../labbrief/notifications/delivery.py) 和 [wecom.py](../labbrief/notifications/wecom.py)。仅智能机器人连接需要 [requirements-bot.txt](../requirements-bot.txt) |

前两条命令在本地转换 RIS，使用 `-o` 时目标目录须已存在。第三条联网读取指定订阅源并输出 JSONL，第四条联网刷新来源并写入当前数据库。最后三条以演示库的成员和群组为例预览报告，`--weekly` 需要开启周报功能。

```powershell
python -I -S labris.py examples/sample.ris
python -I -S labris.py examples/sample.ris -o runtime/new-reading.jsonl
.\.venv\Scripts\python.exe -m labbrief.feeds.sources wxmat
.\.venv\Scripts\python.exe manage.py refresh npj crossref prl
.\.venv\Scripts\python.exe manage.py preview --user 海洋 --jsonl
.\.venv\Scripts\python.exe manage.py preview --group
.\.venv\Scripts\python.exe manage.py preview --user 林溪 --weekly
```

RIS 写入新文件，拒绝覆盖已有文件。每行一个 UTF-8 JSON 对象，包含 schema、version 和 data。题录用 lab.source，报告用 lab.report，当前版本为 1。labris.decode(lines, kind) 校验类型与版本，错误定位到行。输出到文件优先用 -o，避免旧版 PowerShell 重定向改变编码。CLI 与数据库文件放在可信主机上，主机运维者能够读取各成员数据。

## 内容依据与限制

- 期刊源包括 [npj Computational Materials](https://www.nature.com/npjcompumats.rss)、[Nature Materials](https://www.nature.com/nmat.rss)、[PRL](https://feeds.aps.org/rss/recent/prl.xml)。Crossref 自动读取 [npj Computational Materials](https://api.crossref.org/journals/2057-3960/works?sort=published&order=desc&rows=30)、[JCTC](https://api.crossref.org/journals/1549-9618/works?sort=published&order=desc&rows=30)、[Physical Review B](https://api.crossref.org/journals/2469-9950/works?sort=published&order=desc&rows=30) 和 [The Journal of Chemical Physics](https://api.crossref.org/journals/0021-9606/works?sort=published&order=desc&rows=30)。各刊按 ISSN 核对，依次查询最近 30 条题录，保留期刊论文，独立开关。自动采集不保证历史覆盖完整。手动 DOI 核验可查其他出版物。DOI 归并，同一记录保留多条可见来源。无 DOI 用 URL 或题录指纹。摘要缺失保留题录。
- AI 来自 [OpenAI](https://openai.com/news/rss.xml)、[Hugging Face](https://huggingface.co/blog/feed.xml)，国际新闻来自[联合国新闻](https://news.un.org/feed/subscribe/zh/news/all/rss.xml)和 [BBC World](https://feeds.bbci.co.uk/news/world/rss.xml)。不同媒体报道分别保留，当前没有自动判断同一事件。
- [Wechat-Scholar](https://github.com/osnsyc/Wechat-Scholar) 提供材料人、材料科学与工程、机器之心的公开订阅文件。它们是第三方线索，可能延迟、缺正文。默认不进晨报，可按板块单独开启。显式 DOI 仅作候选，点击「核对并关联 DOI」人工确认，可反复关联多篇。成员提交的任意网页不会由服务器自动下载。
- 文献鸟目前走 RIS 文件，先核对去重结果再确认。示例为按公开题录构造的样本。没有读取邮箱或使用真实邮件。授权邮件导入仍需要脱敏样例。B 站图文与视频仅提供入口。
- 演示解读放在 [reading.json](../examples/reading.json) 和 [notes.json](../examples/notes.json)。后者以 DOI 为索引，使用本次公开采集中的论文摘要撰写。演示解读不进入正式库。其他资料无模型时显示原始摘录或证据不足提示。

## 正式成员模式

先本机试运行。在新 PowerShell 会话中执行。端口 18764 可与本机演示并存。

```powershell
$env:LAB_MODE='team'
.\.venv\Scripts\python.exe manage.py invite 组管理员
.\.venv\Scripts\python.exe manage.py serve --port 18764
```

在 http://127.0.0.1:18764/ 用邀请码激活并设置至少 10 位口令。首次邀请管理员的命令仅供主机运维使用。普通成员在后台创建，通过私密渠道交付有效期 24 小时的一次性邀请码。登录使用 scrypt 口令摘要和 HttpOnly 会话。移除成员即停用其账号、撤销会话与企微绑定。当前由管理员手动维护名单，未接入企业通讯录自动同步或扫码登录。

正式库默认 runtime/team.sqlite3，演示库 runtime/demo.sqlite3。LAB_HOME 可指定独立目录。不同范围先过滤证据，再合并同 DOI。用户只能查询自己的私人资料，管理员页面无权查阅其他人的收藏、个人推送正文和订阅设置。数据库、备份和主机账号需另行保护。多人远程访问需在受控网络另配 HTTPS 反向代理，将 LAB_HOSTNAME 设为外部域名、LAB_HTTPS 设为 1，保留原始 Host。服务按单工作进程设计，保持回环监听。未部署外网服务。

## 可选模型

环境变量只从启动进程读取，未自动加载 .env 文件。密钥交给主机密钥管理器，避免写进代码、页面和日志。设置 LAB_MODEL、LAB_LLM_KEY 和 LAB_LLM_URL，最后一项是完整的 OpenAI 兼容 Chat Completions HTTPS 地址，也支持本机回环 HTTP 服务。重启后管理员仍需在功能开关中启用「AI 归纳」。

公共摘要只处理有摘要证据的论文和带摘录的公开新闻，每次最多 10 条，论文提示词要求约 200 字。公开的成员投稿也可能进入模型。私人 RIS、收藏和私聊记录不会进入公共摘要批次。周报手动归纳会先提示，也可在订阅设置独立同意自动归纳。自动归纳按板块发送标题、编号、已有摘要与操作标签，每板块最多 40 条，模型失败保留原始周报。使用外部模型可能产生费用。请先确认数据使用范围。

## 企微和调度

已有 CLI 登录和接收过单条消息的记录，单独的长连接服务仍需自己的配置。接口参考[企业微信官方 Python SDK](https://github.com/WecomTeam/wecom-aibot-python-sdk)和[企微接入说明](https://cloud.tencent.com/document/product/1759/121473)。本次没有连接真实机器人，也没有请求发送任何消息。

| 选项 | 使用条件 |
| --- | --- |
| LAB_JOBS=1 | 运行调度。北京时间 07:30 采集并尝试生成解读，09:00 再采一次，覆盖晚到的线索。这是首版选用的时间。晨报默认 08:00，周报默认关，可改星期和时间。进程需保持运行，电脑休眠或停机期间不会自动补发 |
| LAB_BOT=1 | 正式模式安装 requirements-bot.txt，配置 WECOM_BOT_ID、WECOM_BOT_SECRET，在后台单独启用企微交互。启用会建立连接并回应明确的交互指令。不要与其他进程共用同一个长连接机器人 |
| LAB_WECOM_GROUP_ID | 可选，固定允许互动的群，优先于后台配对。未设置时通过管理员的一次性群关联指令指定。未关联时仅接受配对 |
| WECOM_GROUP_PAPER、WECOM_GROUP_AI、WECOM_GROUP_WORLD | 对应三个群推荐 Webhook。可共用 WECOM_GROUP_DEFAULT。未配置的群路由不发送。所有公共路由都应面向同一获授权课题组 |
| LAB_SEND=1 | 正式模式另外在后台启用「真实投递」，才允许定时外发。私聊还需要智能机器人在线和本人已绑定。启用前须另行获准核验非创建者跨日私聊、群范围、消息长度和频控 |
| LAB_SEND_GROUP=1 | 群推使用关联群的长连接，缺少关联或机器人离线时不发送。默认关闭，此时群推仅走已配置的独立 Webhook。解除互动群关联不会停用独立 Webhook |
| LAB_GROUP_SHARED=1 | 仅当所有成员都能看到全部群路由才可设为 1。还需本人选择跳过群重复。只跳过已获平台成功响应的条目。其他情况个人和群独立 |

定时报告按成员、日期、报告类型、分段号持久化，单段采用 3600 字节的本地保守预算。已接收、结果未知和已跳过的条目不自动再次投递。明确拒绝或渠道不可用的条目可在后续晨报重新入选。可在投递记录查看网页副本，群记录仅管理员可见。超时和中断不盲重发。平台接收不代表已读。没有自动转发到群、邮件或自建应用。当前没有安装开机任务，直接运行 start.cmd 只会启动演示。

## 验收与备份

```powershell
.\.venv\Scripts\python.exe -m pip install -r requirements-test.txt
.\.venv\Scripts\python.exe -m unittest discover -s tests -v
.\.venv\Scripts\python.exe manage.py backup runtime/snapshot.sqlite3
$env:LAB_HOME="$PWD\runtime\recovery"
.\.venv\Scripts\python.exe manage.py restore runtime/snapshot.sqlite3
```

备份前确定 LAB_MODE 与目标库一致。使用 SQLite 在线备份和完整性快速检查。恢复仅写入新文件，拒绝跨模式和覆盖。备份会清除会话及未用令牌，关闭模型、企微和外发开关。恢复后核对成员、订阅、收藏及投递记录，再切换服务目录。升级前保留旧版代码与同版本备份。回退时停止进程，恢复旧代码和对应备份到新目录。禁止把备份和真实凭据打包分享。

[离线测试](../tests/test_lab.py)使用临时数据库、模拟回执和模拟模型。真机企微、邮箱、付费模型、外网部署均需单独验收。早期版本的测试范围和结果见[历史验收记录](ACCEPTANCE.md)。
