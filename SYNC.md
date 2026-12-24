# 多设备统计与私人备份

只整理网页导出可以直接跳到[最后一节](#本地整理网页聊天)。网盘操作需要安装 rclone。下文用 `python` 指项目虚拟环境的解释器，命令均在仓库根目录执行。

在每台设备上独立运行 `rclone config`，配置 Google Drive 等远端，在同一个私人账号下创建专用目录。示例远端名为 `drive`，目录为 `tokens-private`。先核对账号、目录和共享权限。目录名应唯一，工具不会检查云端共享设置或替你设置加密。可使用 rclone crypt 远端保护内容，密钥另行保管。不要把 rclone 配置、个人导出或恢复目录提交到 Git。

```sh
rclone mkdir drive:tokens-private
python scripts/sync.py --remote drive:tokens-private list
```

每台电脑各用一份独立工作区，保留自己的 `.local/device.json`。两台机器不要共用设备 ID。同步期间同一目录一次只运行一个写入任务。

## 只同步统计

在每台来源电脑完成本地备份并查看报告。已有最新备份时可用 `python scripts/backup.py --report` 重算。确认要上传后执行第二条命令。

```sh
python scripts/backup.py
python scripts/sync.py --remote drive:tokens-private push-stats
```

每份统计包包含该设备的完整调用和消息账本。字段包括哈希 ID、日期、软件、模型名、token 计数、消息来源分类、字符和汉字数，以及设备 UUID、快照名和规则版本。这些数据能反映个人活动。包内不含消息正文、标题、项目路径或其他报告。若有解析错误或统计与账本不一致，先排查本地报告。

在汇总电脑执行以下命令。只读远端统计不需要插上原文备份盘。

```sh
python scripts/sync.py --remote drive:tokens-private pull
```

如需把本机尚未上传的最新报告也算进去，追加 `--include-local`。每次读取远端统计包，按设备选快照时间最新的完整版本，按事件 ID 合并，重复拉取不会累加。设备时钟错误或旧版本身份被改写时需核对来源。结果写入被 Git 忽略的 `reports/synced/`，重新拉取会更新该目录。

- `statistics/usage-card.html` 展示用量和模型分布。
- `messages.json` 列出明确人工与估计人工两种口径。
- `sources.json` 记录采用的设备、快照和规则版本。
- `events.csv` 与 `message-events.json` 可供后续本地分析。

## 备份与恢复原文

**原文包包含当前便携快照里的所有文件、源路径和清单，可能含数据库、凭据、私人对话和工具输出。** 上传前检查便携盘的 manifest 和目的地权限。ZIP 压缩不提供加密。只想比较用量时跳过本节。

先按 [U 盘增量备份](WORKFLOW.md#u-盘增量备份) 完成初始化和备份。已有绑定不重复初始化。普通本地目录也可作为便携盘。以下操作只上传当前快照，不会回填首次上传前的全部历史版本。需要长期留存的版本请在下一次备份前分别上传。

```sh
python scripts/backup.py --verify
python scripts/sync.py --remote drive:tokens-private push-raw --include-private-data
python scripts/sync.py --remote drive:tokens-private list
```

记录输出的 `snapshot-…json` 完整名称。原文与统计独立发布，上传原文不会刷新统计包。每次检查旧块的内容，包括上次未填满的末块。长会话只追加时只补传尾部和新清单。改写时按内容重新匹配。包上传并回读校验后才发布清单。中断可重跑原命令，未发布的包可能保留。旧包可能被多个快照引用，不要按日期清理。

在另一台电脑用 `list` 核对设备、时间、分包和清单，将下例的文件名替换为选中的完整名称。两个目标路径都必须尚不存在。

```sh
python scripts/sync.py --remote drive:tokens-private restore snapshot-REPLACE.json --dest .local/restored-store --files .local/restored-text
```

先创建 `.local` 父目录。省略 `--files` 只重建便携归档。恢复会验证清单、分包、分块和文件的 SHA-256。恢复失败时保留现场，重试换新目录。输出供离线分析，不会覆盖客户端目录、登录状态或当前设备绑定。只从可信目录恢复，校验值不能证明发布者身份。

此工具使用自己的 v1 格式（`snapshot-*.json`、`pack-*.zip`、`ledger-*.zip`）。请使用独立目录，其他工具生成的同名格式不能混用。

## 本地整理网页聊天

将 Claude 和 ChatGPT 官方导出中的 `conversations.json` 放在仓库外。可同时传入多个文件，也可只传一个。使用新目录输出。

```sh
python scripts/web_chats.py ../claude/conversations.json ../chatgpt/conversations.json --dest reports/web-review
```

按平台、会话 ID、消息 ID 和正文去重。同一消息出现不同正文时按导入顺序保留版本。每个会话一份 Markdown，另有统一的 `messages.jsonl` 和汇总 `summary.json`。JSONL 保留原始时间、角色、正文、来源和父节点 ID。ChatGPT 会保留不同分支，按导出顺序写出，不能把所有分支当作一条连续时间线。

只转换可读取的人类和助手文本。附件、工具调用、系统消息和隐藏过程不在转换范围，保留原始导出以便核查。网页记录不会参与编程 token 或消息统计，也不会由上述同步命令自动上传。
