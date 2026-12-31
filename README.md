# 研讯 · Lab Brief

从自己的 Zotero 文献库或几个关键词开始，跨期刊追踪新论文。研讯每天筛选相关论文和公众号文章，生成科研晨报，并根据各个项目的阅读反馈调整推荐。

**[下载 2.2.0 · Windows x64 免安装版](https://github.com/haonanqumingz/academic_news/releases/download/v2.2.0/LabBrief-2.2.0-windows-x64.zip)**　·　[新手指南（PDF）](docs/Quickstart.pdf)　·　[使用手册](docs/Windows-Readme.txt)　·　[版本记录](https://github.com/haonanqumingz/academic_news/releases)

适用于 Windows 10 / 11 x64，需要系统 WebView2。解压后双击 `LabBrief.exe`，无需安装 Python。程序未签名。

## 已经装过研讯？

- **2.1.0 及以上**　打开「设置 → 检查更新」，点击「检查更新」，选择 GitHub 官方下载或第三方加速镜像 gh-proxy.com。确认后，研讯会校验安装包、备份资料库并重启。两条线路都需要访问 GitHub API。
- **2.0.0 及更早版本，或检查更新失败**　先备份资料，在系统托盘右键退出研讯。解压上方的 Windows 包，将其中三个文件覆盖到原程序目录，再打开 `LabBrief.exe`。保留原路径可继续使用原快捷方式和启动项。以后可在软件内更新。

同一 Windows 账户下的订阅和阅读记录保存在 `%LOCALAPPDATA%\LabBrief`。升级无需卸载或清空资料。

<details>
<summary>查看检查更新与数据管理界面</summary>

![设置里的检查更新入口](docs/screenshots/updates.png)

「设置 → 数据管理 → 重新引导」会带入当前关注词。想用空白资料库试一遍，点「开始体验」。关闭体验窗口即可丢弃临时数据，原资料库保持不变。

![重新引导、体验模式、重置与卸载](docs/screenshots/management.png)

[了解恢复默认设置、清空个人数据和卸载的区别](docs/GUIDE.md#windows-个人版的数据管理)

</details>

## 生成第一份晨报

新资料库没有预设研究方向、期刊或公众号。

- **已有 Zotero 文献库**　打开本机 Zotero，允许本机通信。点「从 Zotero 生成研究方向」，选整个文库或某个分类，预览并勾选关键词，再点「保存并同步」。
- **按研究方向检索**　输入中英文关键词，选择 OpenAlex 或 arXiv，可补充同义词。默认不限期刊，检索词会发送给所选平台。
- **按期刊或清单追踪**　点「添加期刊」，按刊名或 ISSN 搜索并订阅。已有题录可点「导入 RIS」。

![首次设置研究方向、Zotero、期刊与检索来源](docs/screenshots/first-settings.png)

在「设置 → 论文订阅 → 从 Zotero 更新关键词」可开启每周学习。建议选择确认后添加，先审核新词，再用它们检索。

## 阅读和追踪

[![晨报中的中文摘要、创新点和研究参考价值](docs/screenshots/morning.png)](docs/screenshots/morning.png)

| 查全文、存笔记 | 查看推荐效果 |
| :---: | :---: |
| [![按需查找全文并保存到 Zotero 或 Obsidian](docs/screenshots/detail.png)](docs/screenshots/detail.png) | [![按项目查看兴趣画像和阅读反馈](docs/screenshots/insights.png)](docs/screenshots/insights.png) |

以上三张阅读界面截图使用 1.0.0 版的示例数据。

- **追踪论文**　查看来源与推荐理由，追踪引文和相似论文。标记「想读」后按需查全文，支持 Zotero 和 Obsidian。
- **中文导读**　可选用 DeepSeek 翻译标题、摘要并提炼创新点和参考价值。需要配置模型，按量计费。
- **微信晨报**　可通过 Server酱接收晨报，每天最多额外附上 2 篇匹配的[公众号文章](docs/GUIDE.md#个人版公众号与微信晨报)。推送默认关闭。
- **GitHub 周报**　每周一可单独接收 10 个热门项目，还可关注指定仓库的更新。

[添加期刊和公众号](docs/GUIDE.md#添加自己的期刊和公众号)　·　[备份与恢复](docs/GUIDE.md#个人版备份与恢复)　·　[从源码构建](docs/GUIDE.md#windows-开发与打包)　·　[课题组部署](docs/GUIDE.md#本机课题组版与企业微信)　·　[原项目](https://github.com/zzzy5460/academic_news)
