# 部署、缓存与使用

硬件事实与核内指令吞吐库是跨组件共享的自包含 `hardware_bundle`（位于 `cannbot-knowledge/knowledge/common/hardware_bundle/`），与 [`wiki_bundle/`](../../../ops/ascendc/wiki_bundle/README.md) 保持完全对称结构：规范化 CSV 真源、SQLite 构建与查询脚本、门禁、测试套件及原子 Query Skill（`asc-harness-query-find-hardware-facts`）同目录维护。

只用 Python 标准库，要求 Python 3.10 及以上且自带 `sqlite3` 模块（SQLite 3.6.19 及以上），不需要 NPU、CANN 或第三方包；Windows、Linux、macOS 和 WSL 的行为一致。唯一可能需要额外本地程序的场景是对照本地原文复核 PDF 白皮书，此时需要 poppler 的 `pdftotext`。

## 缓存与按需构建

首次查询时，如果默认缓存目录下尚未存在与当前数据指纹匹配的 SQLite 数据库，`query.py` 会自动调用 `build_db.py` 执行表结构约束和全部数据校验，并把 CSV 数据构建到用户缓存目录：

```text
~/.cache/asc_harness/hardware/hardware-<数据指纹>.sqlite3
```

（Windows 原生为 `%LOCALAPPDATA%\asc_harness\cache\hardware\hardware-<数据指纹>.sqlite3`，Linux/macOS 支持 `$XDG_CACHE_HOME/asc_harness/hardware/`；也可通过环境变量 `ASC_HARDWARE_DB` 直接指定数据库文件，或通过 `ASC_HARNESS_CACHE_DIR` / `ASC_DEVKIT_CACHE_DIR` 指定缓存根目录。所有派生 SQLite 缓存均写入本地缓存目录，严禁提交到仓库。）

数据或 `schema.sql` 变化时，数据指纹自动变更，下次查询自动构建新指纹数据库并清理旧指纹文件；未变化时直接以只读方式复用已有缓存。如需手动预构建，可直接运行：

```bash
python3 knowledge/common/hardware_bundle/build_db.py
```

## 目录

```text
knowledge/common/hardware_bundle/
├── bundle.json               Bundle 契约声明（facts.v1）
├── check_bundle.py           自包含准入门禁脚本（读取同级共享 ../skill-spec.json）
├── README.md                 入口：是什么、能回答什么
├── schema.sql                表结构（47 表 + 24 视图），注释就是数据字典
├── checks.sql                构建时运行的 35 项数据校验
├── build_db.py               把 CSV 装进 SQLite
├── query.py                  统一查询入口（含 throughput）和 check、build 维护子命令
├── data/                     数据文件，一张表一个 CSV（36 份）
├── docs/
│   ├── erd/
│   │   ├── erd-physical.md   物理实体关系图（Mermaid）
│   │   └── erd-conceptual.md 概念数据模型图（Mermaid）
│   ├── design.md             建模说明
│   ├── table-dictionary.md   表与字段字典（生成）
│   ├── question-bank.md      典型问题、查法与答案（生成）
│   ├── sources.md            来源清单（生成）
│   ├── agent-guide.md        Agent 使用指南
│   ├── deployment.md         本文
│   └── maintenance.md        数据与模式维护手册
├── scripts/
│   ├── build_docs.py         生成 5 份文档（含 Skill 随包参考与速查）
│   ├── render_erd.py         生成物理实体关系图
│   └── render_erd_conceptual.py 生成概念数据模型图
├── skills/
│   └── asc-harness-query-find-hardware-facts/
│                             同仓维护的原子 Query Skill（单一 hardware_query.py）
└── tests/                    单元测试和 44 题问题集
```

## 直接运行模块脚本

在 `hardware_bundle/` 目录下运行查询或构建命令：

```bash
python3 query.py specs --arch 3510 --component UB --metric capacity
python3 query.py throughput --arch 3510 --op exp --dtype fp32
python3 query.py specs --arch 3510 --component UB --metric capacity --db /path/to/hardware.sqlite3
python3 build_db.py --output /tmp/hardware.sqlite3
```

`query.py` 的 `build`、`check` 子命令和 `sources --verify-root` 参数用于维护或校验；`check_bundle.py --json` 用于执行完整自包含准入门禁。

## 更新与验证

改了数据、schema 或问题集之后：

```bash
python3 build_db.py --output /tmp/hardware.sqlite3 --force    # 重建并运行全部 35 项数据校验
python3 -m unittest discover -s tests                         # 模块测试，包括 44 题问题集预期答案
python3 scripts/build_docs.py                                 # 重新生成 5 份文档（含 Skill 参考）
python3 scripts/render_erd.py                                 # 改了 schema.sql 时重画物理 ERD
python3 scripts/render_erd_conceptual.py                      # 改了 schema.sql 时重画概念模型图
python3 check_bundle.py --json                                # 运行 Bundle 准入门禁
python3 query.py sources --verify-root asc-devkit=/path/to/asc-devkit --db /tmp/hardware.sqlite3
```

`scripts/build_docs.py --check` 只检查全部 5 份生成物是否最新，过期时退出码为 1，并已纳入 `tests/test_docs.py` 与 `check_bundle.py` 门禁。数据修改步骤见 [数据文件说明](../data/README.md) 和 [维护手册](maintenance.md)。

## Python 缺少 sqlite3 时

运行环境需要带 `sqlite3`（>= 3.6.19）的 Python 3.10+。常见修复方式：

- Debian/Ubuntu：`sudo apt-get update && sudo apt-get install -y python3 libsqlite3-0`。用 pyenv 或自编译 Python 时，先装 `libsqlite3-dev` 再重建该 Python。
- RHEL/Fedora：`sudo dnf install -y python3 sqlite-libs`。自编译 Python 时先装 `sqlite-devel` 再重建该 Python。
- macOS：使用 python.org 官方安装包，或 `brew install python`。
- Windows：使用 python.org 官方安装包或 `py -3`，不要用缺少 `_sqlite3.pyd` 的 embeddable 包。

修复后用对应解释器运行 `python3 -c "import sqlite3; print(sqlite3.sqlite_version)"`（Windows 用 `py -3`），确认版本不低于 3.6.19。
