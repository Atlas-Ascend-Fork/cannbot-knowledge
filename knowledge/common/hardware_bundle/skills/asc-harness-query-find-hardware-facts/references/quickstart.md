# 快速上手

## 调用

`scripts/hardware_query.py` 找到硬件事实模型，把参数转给模型的查询入口，只允许只读查询。在 Skill 目录下运行：

```bash
python3 scripts/hardware_query.py discover
python3 scripts/hardware_query.py specs --arch 3510 --component UB --metric capacity
python3 scripts/hardware_query.py sql "SELECT subject, display FROM v_spec WHERE arch_code = '3510' LIMIT 5"
python3 scripts/hardware_query.py --module-root        # 只打印找到的模型目录
```

从工作区根调用时，把 `scripts/hardware_query.py` 换成 `$ASC_WORKSPACE/.agent/skills/asc-harness-query-find-hardware-facts/scripts/hardware_query.py`（或该 Skill 目录的实际路径）。

模型目录按下面的顺序查找，用第一个同时有 `query.py`、`build_db.py` 和 `schema.sql` 的：

1. 环境变量 `ASC_HARDWARE_HOME`（兼容 `ASC_HARNESS_HARDWARE_HOME`）指定的目录。
2. 与 Skill 同目录的 `hardware_bundle/`（即 `cannbot-knowledge/knowledge/common/hardware_bundle/`）。

SQLite 数据库在执行 `.asc_harness/README.md` 工作区初始化时预建至用户缓存目录 `~/.cache/asc_harness/hardware/hardware-<数据指纹>.sqlite3`。若缓存未预建且目录可写，首次查询会自动按需构建并校验，随后以只读方式打开。若处于只读沙盒且缓存缺失，或显式 `--db` 指定的文件不存在、结构不匹配时，脚本会返回错误；请将错误信息报告给用户，不要在只读 Skill 中绕过执行维护命令。

`hardware_query.py` 只接受下面 18 个只读查询命令：`discover`、`identity`、`binning`、`specs`、`compare`、`constraints`、`paths`、`dtype`、`queue`、`throughput`、`features`、`changes`、`conflicts`、`search`、`evidence`、`sources`、`sql`、`dictionary`。

模型目录下的 `query.py` 还有 2 个维护子命令 `check`、`build`，以及 `sources` 的 `--verify-root` 复核参数。它们都只用于模块维护，`hardware_query.py` 会拒绝。

## 输出格式

默认输出给人读的表格。`--format json`（或简写 `--json`）输出结构化结果，`--format csv`、`--format markdown` 输出对应的表格。给 Agent 用时建议加 `--json`。

JSON 的外层字段：

| 字段 | 含义 |
| --- | --- |
| `schema_version` | 信封的版本，目前是 1 |
| `command` | 实际执行的命令，如 `hardware specs` |
| `ok` | 是否成功 |
| `status` | `success`、`error` 或 `interrupted` |
| `exit_code` | 退出码 |
| `elapsed_s` | 耗时，秒 |
| `generated_at` | 生成时间，ISO 8601 格式 |
| `warnings` | 提醒。例如 `--arch` 里写了型号名，结果按它所属的架构过滤时，这里会说明；SoC 版本号没有登记、按编号规则推断时也在这里说明。结果被 `--limit` 截断不在这里提示，看 `data.truncated` |
| `error` | 失败时的错误对象：`code`、`message`、`cause`、`actions`（下一步建议）、`details`（候选值等） |
| `data` | 成功时的结果 |

`data` 里除了 `database`（数据库路径、数据指纹、行数）之外，就是各个结果表。每张表有 `columns` 和 `rows`，`rows` 里每一行是以列名为键的对象。`data.count` 是筛出来的总行数，`data.truncated` 为真表示只返回了一部分。`data.resolved` 是命令解析出来的对象（架构、型号、规格型号、它归属的档位等）。

`specs --sku 版本号` 另外带两样：`data.conclusion` 是一句话的结论，列出这个规格型号各关键参数采用的取值；`data.resolved.parameters` 是同一结论的结构化形式，每项带 `subject_kind`（取自规格型号自己、档位还是型号）、`evidence` 和 `source`。

退出码：

| 退出码 | 含义 |
| --- | --- |
| 0 | 成功 |
| 1 | 查询失败。常见错误码：`not_found` 名称对不上或本地数据库不存在，`state_invalid` 数据库结构不匹配，`io_error` 文件读写失败 |
| 2 | 参数错误（`invalid_argument`）或使用了 Skill 不支持的维护命令 |
| 130 | 被中断（`interrupted`） |

## 通用参数

所有子命令都接受下面这些参数：

| 参数 | 说明 |
| --- | --- |
| `--format FORMAT` | 输出格式：`human`（默认）、`json`、`csv`、`markdown`；`--json` 是 `--format json` 的简写 |
| `--limit N` | 最多返回多少行，默认 200，写 0 表示不限制（上限 5000） |
| `--columns A,B` | 只输出这些列 |
| `--full` | 表格格式默认只输出常用列，加上这个参数输出全部列。JSON 和 CSV 始终输出全部列 |
| `--width N` | 表格的显示宽度，默认取终端宽度 |
| `--db FILE` | 直接使用这个数据库文件（只读） |
| `--module-root DIR` | 模型目录，默认是 `query.py` 所在目录；只打印 `hardware_query.py` 找到的模型目录时使用 `python3 scripts/hardware_query.py --module-root`（不带其他参数） |

`--arch A` 不是所有子命令都接受。它用于按架构查询的 14 个命令：`discover`、`identity`、`binning`、`specs`、`constraints`、`paths`、`dtype`、`queue`、`throughput`、`features`、`conflicts`、`search`、`evidence`、`sources`。可以写架构号（`3510`）、dav 名（`dav-c310`）、枚举名（`DAV_3510`）、系列编码（`A2`、`A3`、`A5`）。写了芯片型号、规格分档或规格型号时，按它所属的架构过滤，并在 `warnings` 里提醒改用对应的选项。

`compare` 用 `--a` 和 `--b` 指定比较的两端，`changes` 用 `--from` 和 `--to` 指定迁移前后的架构，`sql` 和 `dictionary` 不按架构参数过滤。

名称写错时，错误信息的 `details` 里会列出候选值。

## 数据库放在哪里

不指定 `--db` 时，数据库按下面的顺序确定：

1. 环境变量 `ASC_HARDWARE_DB`（兼容 `ASC_HARNESS_HARDWARE_DB`）指定的文件。
2. 环境变量 `ASC_HARNESS_CACHE_DIR`（兼容 `ASC_DEVKIT_CACHE_DIR`）下的 `hardware/hardware-<数据指纹>.sqlite3`（适用于严格隔离 `$HOME` 的沙盒场景）。
3. 默认用户缓存目录：Linux / macOS / WSL 为 `~/.cache/asc_harness/hardware/hardware-<数据指纹>.sqlite3`（尊重 `XDG_CACHE_HOME`），Windows 原生为 `%LOCALAPPDATA%\asc_harness\cache\hardware\hardware-<数据指纹>.sqlite3`。

数据库以只读方式打开，不改动模型目录里的任何文件。需要表结构或字段含义时用 `scripts/hardware_query.py dictionary --table 表名`，或查看 [数据库结构参考](database-reference.md)。
