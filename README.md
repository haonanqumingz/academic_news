# 研讯 · Lab Brief

研讯按研究方向筛选新论文和公众号文章，生成每日晨报。每个科研项目会根据你的收藏、评分和「不感兴趣」反馈单独调整推荐。

**[下载 Windows 免安装版 1.0.0（x64）](https://github.com/haonanqumingz/academic_news/releases/download/v1.0.0/LabBrief-1.0.0-windows-x64.zip)**　·　[版本说明](https://github.com/haonanqumingz/academic_news/releases/tag/v1.0.0)　·　[使用手册](docs/Windows-Readme.txt)

适用于 Windows 10 / 11 x64，依赖系统 WebView2，无需安装 Python。程序未签名。

## 界面预览

以下为 1.0.0 个人版界面，使用模拟数据。点击图片可放大。

[![我的晨报，查看中文摘要、创新点和对当前课题的参考价值](docs/screenshots/morning.png)](docs/screenshots/morning.png)

| 查全文、存笔记 | 查看推荐效果 |
| :---: | :---: |
| [![在论文详情选择科研项目、查开放全文或通过机构登录获取](docs/screenshots/detail.png)](docs/screenshots/detail.png) | [![近 28 天的兴趣画像和推荐论文的收藏、已读与评分统计](docs/screenshots/insights.png)](docs/screenshots/insights.png) |

## 生成第一份晨报

1. 将压缩包解压到新文件夹，双击 `LabBrief.exe`。升级前先从系统托盘退出旧版。
2. 在「订阅设置」填写论文关注词，例如「界面热导」或「声子输运」，点「保存设置」。
3. 回到「我的晨报」，点「同步公开来源」。打开感兴趣的论文，标记「想读」后可按需获取全文。

你可以把论文添加到 Zotero，将阅读笔记保存到 Obsidian。个人数据保存在 `%LOCALAPPDATA%\LabBrief`。

**中文导读** 可翻译标题和摘要，提炼创新点和对课题的参考价值。桌面手动生成需要 Node.js 和已登录的 DeepSeek Harness，会消耗模型额度。

**微信晨报** 默认关闭。在「订阅设置 → 文献工具」配置 Server酱。通过「添加公众号」按名称、微信文章链接或公开 RSS/Atom 订阅，开启公众号精选并勾选「随微信晨报附上公众号精选」和「包含我订阅的公众号」后，每天可额外收到最多 2 篇相关推文。部分来源仅收录公开索引中的文章。

[从源码构建](docs/GUIDE.md#windows-开发与打包)　·　[课题组部署与备份](docs/GUIDE.md#本机课题组版与企业微信)　·　[原项目 zzzy5460/academic_news](https://github.com/zzzy5460/academic_news)
