# Tokens · 这一年，你和 AI 都干了些什么？

翻开一年的用量热力图，最深的那个格子落在一个普通的星期三。

**那天我到底在忙什么？**

你翻回当天的聊天，发现自己花了一晚上教 AI 填一张表。改了六遍，最后一句是“算了，我自己来”。几个月后，你又在聊天里看到了那张表。这次你只打了四个字，“下周排班”。

中间发生了什么？谁把这件事做成了？后来真的有人用吗？

这是一个虚构的例子。你的聊天记录里，可能也藏着几条这样的故事。

Tokens 把散落在不同编程助手里的对话备份到本地，画出每天的用量。挑一个让你好奇的日子，带着当时的原话、代码提交和后来的反馈，顺着时间往回找。你还可以试试问自己的 AI 助手。

- 我跟不同的模型说话，真的有时长篇大论，有时只回一个“行”吗？
- 哪些想法我念叨了半年，一直嫌麻烦没动手，现在一个晚上就能试出来？
- 有哪些本来只想给自己用的小工具，后来被别人用出了我没想到的花样？

[看看用量图长什么样](#真实示例) · [拿一段提示词，开始翻自己的聊天记录](YEAR_IN_REVIEW.md)

## 第一次用

用编程助手打开项目文件夹，把下面这段话发给它。如果拿到的是 ZIP，先完整解压，打开解压后的文件夹即可，无需访问 GitHub。

> 请读当前目录的 WORKFLOW.md，用这份本地工具备份我的编程助手对话，生成用量图。告诉我找到了哪些软件、记录从哪天开始、哪几天最忙。先不上传，也不清理旧记录。

已有备份、只想做回顾，可以直接用[年终回顾指南](YEAR_IN_REVIEW.md)。图表由脚本生成，找故事需要你或助手回读原文。备份和统计默认在本机运行。使用在线助手分析时，交给它的内容可能会发送给相应服务。

支持 macOS、Windows、Linux。基本备份需要 Python 3.9 或更高版本。已安装 Python 的电脑也可以双击 Windows 的 `备份.cmd` 或 macOS 的 `备份.command`。

### 换电脑、合并统计或做年终回顾

| 需求 | 入口 |
|---|---|
| 用外接盘做增量备份、校验和恢复 | [U 盘增量备份](WORKFLOW.md#u-盘增量备份) |
| 区分本人发言、自动任务和来源待确认的消息 | [消息统计](WORKFLOW.md#消息统计) |
| 对照年度 Git 提交次数和主线代码量 | [Git 年度统计](WORKFLOW.md#git-年度统计) |
| 多台电脑汇总 token、模型和消息数，原文留在各自设备 | [只同步统计](SYNC.md#只同步统计) |
| 将快照分块保存到私人网盘，长会话只补传新增部分 | [备份与恢复原文](SYNC.md#备份与恢复原文) |
| 将 Claude、ChatGPT 网页导出整理为 Markdown 和 JSONL | [本地整理网页聊天](SYNC.md#本地整理网页聊天) |
| 从聊天、提交和反馈中找回项目故事，辨别代发消息和用量高峰 | [年终回顾指南与可复制提示词](YEAR_IN_REVIEW.md) |

联网同步需要单独运行 `scripts/sync.py` 并指定自己的 rclone 目录。双击备份和 `backup.py` 都不会启动同步。

## 后续备份与会话导出

后续在同一个工作区说“帮我备份并更新图表”即可。另一台电脑也执行同样流程；多机共同对账使用你自己的统计仓库，见 [工作流](WORKFLOW.md)。

也可以说“导出 Claude 会话《会话名称》”。导出器保存原话 Markdown、离线 HTML、可展开的工具附录、日志内的图片和原始 JSONL，默认只写入被忽略的 `reports/exports/`。同名会话会先列出供确认；定位规则和完整说明见 [导出流程](WORKFLOW.md#按会话名导出-claude-对话)。

```sh
uv venv .venv                             # 已有虚拟环境时直接使用
uv pip install --python .venv/bin/python -r requirements-export.txt
.venv/bin/python scripts/export_claude.py "会话名称" --list
.venv/bin/python scripts/export_claude.py "会话名称"
```

Windows 将 `.venv/bin/python` 换成 `.venv\Scripts\python.exe`。导出只读取本机记录，不调用模型，不自动上传；支持 Claude Code JSONL。

## 手动运行

已解压 ZIP 的用户请在解压目录运行，跳过下面前两行。

```sh
git clone https://github.com/unryuu/tokens.git
cd tokens
python3 scripts/backup.py --scan           # 只扫描，结果留在 reports/discovery.json
python3 scripts/backup.py                  # 增量备份、SHA-256 校验、逐日统计
python3 scripts/backup.py --publish-stats  # 整理本地账本并生成图表，不联网、不提交 Git
```

备份完成后打开 `reports/<快照>/statistics/usage-card.html` 即可查看私有图表，无需安装前端依赖；运行 --publish-stats 后也会生成 `statistics/usage-card.html`。Windows 使用 `py -3` 替代 `python3`，也可双击 `备份.cmd`；macOS 可双击 `备份.command`。双击入口也生成 reports/ 下的私有图表。已有虚拟环境时优先使用其中的 Python。

```sh
python3 scripts/backup.py --verify        # 校验最近快照
python3 scripts/backup.py --report        # 从保留的备份重算本机用量
python3 scripts/backup.py --merge-stats   # 合并已有的多设备账本并重画图
python3 scripts/charts.py                # 仅从已有每日表重画图
python3 -m unittest discover -s tests
```

压缩的 Codex 归档需要 `zstd` 命令、Python 的 `compression.zstd` 或可选依赖 `zstandard`，安装方法见工作流。不会设置定时任务或自动上传。

## 能找到和统计什么

| 来源 | 本地记录备份 | token 统计 |
|---|---|---|
| Claude Code、Codex | 常见会话、归档、相关数据库 | 支持已识别的 usage 格式 |
| WorkBuddy / CodeBuddy | 会话、trace、相关元数据 | 支持会话 usage，trace 不重复计数 |
| Gemini / Qwen、Antigravity、豆包工作模式 | 常见存储路径 | 目前只备份 |
| OpenCode | 会话表及工具输出 | 2.5.1 支持逐日、按模型用量及发言估计，见 [口径](WORKFLOW.md#第一次使用) |
| VS Code / Cursor / Windsurf、Continue / Aider | 常见会话或数据库 | 目前只备份 |

终端、编辑器、桌面端、不同 provider 可能共享记录，也可能使用不同 profile。扫描器探测常见路径、`CODEX_HOME`、`CLAUDE_CONFIG_DIR` 和同名前缀目录；通过被忽略的 `local-sources.json` 补充自定义目录、迁移副本和备份区。WSL 要单独扫描。扫描命中目录不代表其中所有格式都能统计，具体覆盖情况以本地报告为准。

## 备份与去重

备份保留原始 JSONL，SQLite 使用一致性快照。未变化文件在备份快照之间使用硬链接，变化文件保存完整新版本；不与源文件建立硬链接。不要直接编辑快照，使用前先复制。共享存储的逻辑文件大小不等于实际占盘。

统计合并当前记录和保留的历史版本，以调用哈希去重，而不是相加文件或设备总量。Claude 主要按消息 ID，Codex 按原始事件时间与 usage，WorkBuddy 按提供商标识；路径和设备 ID 不参与调用身份。复制项目到备份区或另一台电脑，不会因此重复计算；不同机器实际分别发出的请求仍分别计数。导入工具若重新生成 ID 或修改时间，需要额外核对映射，不能按文字相似擅自扣除。

旧快照清理由 agent 按工作流检查并在授权后移入回收站；脚本不自动删除、不清空回收站。原文没有上传到 GitHub，仍需要外置硬盘或系统备份防范整盘损坏。

## 两种用量口径

**输入＋输出总 token** 包括反复读取的上下文、缓存输入，适合观察累计处理量；热力图和趋势图使用这个口径。**模型输出 token** 只计生成量，可能含推理与工具调用，不等于交付字数或成果价值。日期统一 UTC+08:00，缺失日期归入 unknown。这里统计本地日志留存的用量，不是完整历史账单。

支持按日志中的模型统计每日用量、模型排行及筛选。旧设备分片可以继续合并，缺失模型归入 unknown；模型不会改变调用身份。其他电脑拉取新版后重算自己的备份即可补全，见 [升级步骤](WORKFLOW.md#按模型统计与旧账本升级)。

字段定义见 [统计说明](statistics/README.md)，扫描、增量备份、回收站清理、多机对账及图片导出详见 [WORKFLOW.md](WORKFLOW.md)。

## 真实示例

以下图片经仓库所有者授权公开，来自三台设备合并后的记录：2026-05-03 至 2026-10-22，165,654 次调用，输入＋输出 20,067,345,525 token，模型输出 109,925,759 token。界面采用四舍五入显示；类比文案仅帮助感受数量级。

### 概览

![概览：每日用量热力图](examples/overview.png)

### 趋势

![趋势：累计用量及每日按软件分布](examples/trend.png)

### 软件

![软件：各 agent 的用量和占比](examples/apps.png)

## 授权范围

原创工具、测试和工作流文档采用 [MITNC-1.1](LICENSE)。示例图片仅获准在此展示，个人数据、对话、备份和用量记录均不在授权范围内。
