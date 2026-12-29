# 研讯 · Lab Brief

研讯按研究方向筛选新论文和公众号文章，生成每日晨报。每个科研项目会根据你的收藏、评分和「不感兴趣」反馈单独调整推荐。

**[下载研讯 2.0.0 · Windows x64 免安装版](https://github.com/haonanqumingz/academic_news/releases/download/v2.0.0/LabBrief-2.0.0-windows-x64.zip)**　·　[新手指南（PDF）](docs/Quickstart.pdf)　·　[使用手册](docs/Windows-Readme.txt)

适用于 Windows 10 / 11 x64，依赖系统 WebView2，无需安装 Python。程序未签名。

## 界面预览

以下为 1.0.0 个人版界面，使用模拟数据。点击图片可放大。

[![我的晨报，查看中文摘要、创新点和对当前课题的参考价值](docs/screenshots/morning.png)](docs/screenshots/morning.png)

| 查全文、存笔记 | 查看推荐效果 |
| :---: | :---: |
| [![在论文详情选择科研项目、查开放全文或通过机构登录获取](docs/screenshots/detail.png)](docs/screenshots/detail.png) | [![近 28 天的兴趣画像和推荐论文的收藏、已读与评分统计](docs/screenshots/insights.png)](docs/screenshots/insights.png) |

## 生成第一份晨报

解压后双击 `LabBrief.exe`。新资料库不预设研究方向、期刊或公众号。任选一种方式开始。

- **按主题**　输入中英文关键词，勾选 OpenAlex 或 arXiv，点「保存并同步」。检索词会发送给所选平台，默认不限期刊。
- **按期刊**　点「添加期刊」，按刊名或 ISSN 查询 Crossref，核对后点「订阅」。
- **已有题录**　点「导入 RIS」，预览并确认。

<details>
<summary>查看首次设置界面</summary>

![自选研究主题、检索来源或按期刊订阅](docs/screenshots/first-settings.png)

</details>

**从旧版升级**　先从系统托盘退出研讯，解压新版后运行 `LabBrief.exe`。在同一 Windows 账户下，原有订阅和阅读记录会保留。

标记「想读」后可按需查全文。你还可以把论文添加到 Zotero，将笔记保存到 Obsidian。个人数据保存在 `%LOCALAPPDATA%\LabBrief`。

## 2.0 版功能

**微信读书同步**　电脑需安装 Chrome 或 Edge。先在微信读书把公众号加入书架。打开「设置 → 公众号」，点「扫码登录」，再点「从书架导入」。研讯只同步你选中的账号，按科研兴趣筛选推文。[查看登录与晨报设置](docs/GUIDE.md#个人版公众号与微信晨报)

- **键盘阅读**　在晨报或文献库按 `J`、`K` 选择下一篇、上一篇，`Enter` 查看详情，`Esc` 关闭。按 `1` 收藏、`2` 标为想读、`3` 标为已读。
- **桌面与备份**　窗口会记住上次的大小、位置和最大化状态。在「设置 → 备份与恢复」[备份个人文献库或恢复历史版本](docs/GUIDE.md#个人版备份与恢复)。
- **追踪研究方向**　新库默认跨期刊检索，按本地词典补充中英文同义词。打开论文的「来源与推荐理由」核对渠道和匹配词，点「查引文与相似论文」继续阅读。
- **自订来源**　在「设置 → 论文订阅 → 我的期刊」添加期刊。在「设置 → 公众号」点「添加公众号」，输入账号名或主题，找不到时自动更新公开目录。也可粘贴推文或 RSS/Atom 链接。[查看添加步骤](docs/GUIDE.md#添加自己的期刊和公众号)
- **中文导读**　在文献库开启「自动导读」，为新增相关公开论文翻译标题和摘要、提炼创新点与参考价值。与晨报共用译文。需 Node.js 和已登录的 DeepSeek Harness，按量计费。
- **微信晨报**　默认关闭。在「设置 → 微信推送」配置 Server酱。开启[公众号精选](docs/GUIDE.md#个人版公众号与微信晨报)后，每天最多额外收到 2 篇相关推文。可选的「推文中文导读」使用 DeepSeek，提炼主要内容、可核对的定量结果和科研建议，按量计费。
- **GitHub 周报**　在「GitHub 周报 → 管理订阅」订阅每周热门的 10 个项目或关注指定仓库。周榜每周一可单独推送。

[从源码构建](docs/GUIDE.md#windows-开发与打包)　·　[课题组部署与备份](docs/GUIDE.md#本机课题组版与企业微信)　·　[原项目 zzzy5460/academic_news](https://github.com/zzzy5460/academic_news)
