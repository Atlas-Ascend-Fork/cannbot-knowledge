# 数据与模式维护

模型的数据在 `data/` 下，一张表一个 CSV。本文面向维护事实、模式、来源和问题集的人；Agent 查询使用模型目录下的 `query.py`，只读访问按数据指纹缓存于用户目录的 SQLite 数据库（首次缺失时按需自动构建）。

## 模型目录里有什么

| 路径 | 作用 |
| --- | --- |
| `schema.sql` | 表结构的唯一定义。每张表、每个字段都有注释，注释同时就是数据字典 |
| `checks.sql` | 构建时运行的数据校验，一条不过就拒绝构建 |
| `build_db.py` | 把 CSV 装进 SQLite 并运行校验，支持构建到指定路径或默认用户缓存目录 |
| `query.py` | 查询入口（18 个查询子命令，含 `throughput`）；另有 `check`、`build` 两个维护子命令，共 20 个，清单见 [README](../README.md#怎么查) |
| `data/` | 数据文件，写法约定见其中的 `README.md` |
| `tests/questions.json` | 典型问题集，每个问题带预期答案 |
| `scripts/build_docs.py` | 由注释和问题集生成表字典、问题库和来源清单 |
| `scripts/render_erd.py` | 由 `schema.sql` 画物理实体关系图 |
| `scripts/render_erd_conceptual.py` | 由 `schema.sql` 画概念数据模型图 |

## 改一条事实

1. 在 `data/` 下找到对应的 CSV，改那一行。取值和引用的写法见 `data/README.md`。
2. 运行 `python3 build_db.py --output /tmp/hardware.sqlite3 --force`。全部校验会跑一遍，不通过时会指出是哪张表、哪一行。
3. 运行 `python3 query.py check --db /tmp/hardware.sqlite3` 可单独查看校验项；再用 `python3 query.py … --db /tmp/hardware.sqlite3` 验证查询结果。
4. 运行 `python3 -m unittest discover -s tests`。问题集里的预期答案是写死的，数据一改，受影响的问题会立刻报出来。确认变化合理之后，同步修改 `tests/questions.json` 里对应的预期值。
5. 运行 `python3 scripts/build_docs.py`，更新问题库、表字典和来源清单。
6. 提交后，下次查询会自动检测到新的数据指纹并在用户缓存目录重建本地数据库。

需要新的指标、条件、特性或组件类型时，先在词表（`data/vocabulary/`）或 `data/topology/component.csv` 里补上，再写事实。

## 登记一份新来源

在 `data/provenance/source_document.csv` 里加一行，然后让事实的 `source` 列写它的 `source_key`。

| 列 | 怎么填 |
| --- | --- |
| `source_key` | 稳定的短标识，习惯写成“来源-类型-架构”，如 `devkit-arch-3510` |
| `tier` | `official-doc` 官方文档 / `vendor-spec` 厂商规格 / `knowledge-card` 社区知识卡 / `community-derived` 社区整理 |
| `doc_kind` | 文档类型，如 `arch-spec`、`hardware-constraints`、`migration-guide`、`api-reference`、`whitepaper`；编译器目标表这类开源仓里的规格表写 `compiler-target-table`，官方开源仓的使用文档写 `opensource-doc` |
| `repo`、`path` | 托管仓库名和仓库内路径；不属于仓库的文档只填 `path` |
| `url` | 在线地址。仓库文档要固定到提交号 |
| `commit_hash` | 取数时仓库的提交号，40 位 |
| `sha256` | 取数文件的哈希，用来确认本地副本就是登记的那一版 |

填的时候注意几条：

- 行号要能复核。事实的 `source_line` 是文件里的行号，PDF 是页码。`evidence` 为 `verified` 的事实必须带 `source_quote`，而且这句话要能在对应的那一行里找到。构建时会检查摘录是否填写，`sources --verify-root` 会到原文里逐条比对。
- 数值是按单个 AIV、单个 AIC、整个 AI Core 还是单个 Die 计，用 `conditions` 里的 `scope` 条件标出来；算不出来的说明写在 `notes`。
- 从多份资料里归纳的规则（如 SoC 版本号的编号规则）、原文没有写明对应关系的归类（如带宽归到哪个内存档）如实标成 `partial`，并在 `notes` 里写明依据。
- 来源之间有分歧时不要擅自取舍。在 `data/caveat/doc_conflict.csv` 里登记两侧的说法，`resolution` 写模型采用哪一边和理由，相关事实的 `evidence` 相应降级。
- 来自社区整理、实测或配置文件的事实，`evidence` 写 `partial`，不要升成 `verified`。

## 登记规格分档和规格型号

相关的四个文件是 `data/identity/` 下的 `binning.csv`、`sku.csv`、`sku_binning.csv`、`sku_code_rule.csv`（连同 `sku_code_rule_segment.csv`），写法见 `data/README.md`。步骤：

1. 先看系列里已有哪些档位：`query.py binning --arch 架构 --db /tmp/hardware.sqlite3`。档位按规格轴登记，新档位先补 `binning.csv` 和它的取值。
2. 登规格型号到 `sku.csv`，`code` 写完整的 SoC 版本号，来源要能证明这个版本号存在（编译器目标表、设备读数）。
3. 在 `sku_binning.csv` 里登记归属，每条轴至多一行。核数档可以按编译器目标表登记；内存档必须有设备读数或社区资料作依据，没有依据就留空。
4. 整芯片参数写在档位上，不要重复写到规格型号上；只对这个版本成立的读数（主频、实测带宽）才写在规格型号上。
5. 新系列的编号规则在 `sku_code_rule.csv` 里写整条匹配的正则，命名分组就是位段，再在位段表里登记每个取值对应的档位。已登记的规格型号必须能按它所在系列的规则解析出来，测试会检查这一点。

目前没有登记、补到资料后可以加的：

- 310B、310P、910 各型和 A6（如 9201 / Ascend960DT）的分档与编号。编译器目标表里 310B 各型的核数都是占位值 1，不能采信。
- 编译器目标表中 6 个未出现在 CANN 9.2.2 `platform_config` 的 950PR SKU（`957a`、`958a`、`958c`、`958d`、`959a`、`959b`）的内存档归属；以及 3 个 `x` 后缀衍生配置（`Ascend950DT_9581x`、`9582x`、`Ascend950PR_957bx`，规格与基型相同，暂记于基型备注中以保持 4 位编号规则稳定）。
- 说明：昇腾 950DT 的 144 GB / 96 GB（及 CANN 9.2.2 细分内存档）归属已按 CANN 9.2.2 `platform_config` 与 `Ascend950DT_9582` 实机回读完成补齐；早期名称 `Ascend910_95xx` 已由 CANN 9.2.2 `platform_ascendc.h`（第 67 行 `ASCEND910_95 = ASCEND950 // Deprecated`）确认为废弃别名，不再单独登记。

## 对照本地原文复核

```bash
python3 query.py sources --verify-root asc-devkit=/path/to/asc-devkit --db /tmp/hardware.sqlite3
python3 query.py sources --verify-root cannbot-knowledge=/path/to/cannbot-knowledge \
                        --verify-root whitepaper=/path/to/dir-with-the-pdf --db /tmp/hardware.sqlite3
python3 query.py sources --verify-root AscendNPU-IR=/path/to/AscendNPU-IR --verify-root mind-cluster=/path/to/mind-cluster --db /tmp/hardware.sqlite3
```

`NAME=PATH` 里的 `NAME` 可以是仓库名（如 `asc-devkit`，此时 `PATH` 是检出目录，每份文档按登记的 `path` 去找），也可以是某一份文档的 `source_key`（此时 `PATH` 是这个文件本身）。白皮书没有仓库，统一用 `whitepaper=目录`。

每份来源会得到一个状态：

| 状态 | 含义 |
| --- | --- |
| `verified` | 文件哈希一致，它支撑的每条事实都能在对应行找到原文摘录 |
| `hash_mismatch` | 本地文件与登记的哈希不一致，多半是版本不同 |
| `quote_mismatch` | 哈希一致，但有事实在登记的行里找不到摘录 |
| `not_found` | 按给定路径找不到文件 |
| `not_provided` | 没有为这份来源指定路径 |

有 `hash_mismatch`、`quote_mismatch` 或 `not_found` 时退出码为 1，错误的 `details.summary` 里有各状态的计数。白皮书是 PDF，需要 `pdftotext` 在 PATH 里，或者用环境变量 `ASC_PDFTOTEXT` 指定路径；没有它时只核对哈希，并在结果里注明原文没有逐条核对。

## 新增一个典型问题

在 `tests/questions.json` 里加一项，字段如下：

| 字段 | 内容 |
| --- | --- |
| `id`、`question`、`intent` | 编号、问题的自然语言说法、它考查什么 |
| `command` | 一条查询命令的参数列表，不含 `query.py` 本身 |
| `sql` | 能得到同样答案的一段 SQL |
| `expect_sql` | SQL 的预期结果：`columns`、`rows`，结果与顺序有关时再加 `"ordered": true` |
| `expect_command` | 命令的预期结果：`table` 是第几张结果表，`rows` 列出必须出现的行，`count` 是可选的行数 |
| `note` | 回答这个问题的要点 |

预期值从当前的查询结果里抄，不要手算。加完后运行测试，再运行 `scripts/build_docs.py`。

## 改了模式或数据之后

改 `schema.sql` 时还要给新表和新字段写注释（缺少注释构建会失败），在 `checks.sql` 里补上对应校验，然后重新生成文档和关系图：

```bash
python3 scripts/build_docs.py
python3 scripts/render_erd.py
python3 scripts/render_erd_conceptual.py
```

数据库文件名里带数据指纹；下次查询或运行 `python3 build_db.py` 时会自动检测到模式或数据变化，在用户缓存目录重建新库并清理旧文件。

## 测试

```bash
cd knowledge/common/hardware_bundle
python3 -m unittest discover -s tests
```

测试在临时目录里构建数据库，不碰用户缓存。它们覆盖构建与校验、每个查询命令、只读 SQL 的防护、来源复核、问题集里的全部预期答案，以及生成文档和实体关系图的检查。
