# 昇腾 NPU 硬件事实模型

这里把昇腾 NPU 各架构的硬件事实整理成一个只读 SQLite 数据库：芯片型号与规格分档、存储容量和对齐要求、数据通路、指令队列深度、各执行单元支持的数据类型与算力、硬件约束、特性支持，以及架构迁移时的变化。每条事实都带来源文档、行号和原文摘录。

它是自包含的跨组件只读 `hardware_bundle`（位于 `knowledge/common/hardware_bundle/`），与 [`wiki_bundle/`](../../ops/ascendc/wiki_bundle/README.md) 保持完全对称结构：规范化 CSV 真源、统一 SQLite 构建与查询引擎、测试套件及原子 Query Skill（`asc-harness-query-find-hardware-facts`）同目录维护。查询时默认按数据指纹将本地 SQLite 数据库缓存到 `$ASC_HARNESS_CACHE_DIR/hardware/hardware-<数据指纹>.sqlite3`（首次查询若缓存缺失会自动按需构建）。只用 Python 标准库，要求 Python 3.10 及以上且自带 `sqlite3` 模块，不需要 NPU。

## 能回答什么

| 问题 | 例子 |
| --- | --- |
| 型号与架构 | 昇腾 950PR 和 950DT 是什么关系，各属于哪个系列 |
| 规格分档 | 昇腾 950PR 有哪些核数档和内存档；Ascend950PR_957b 是多少核、多大内存；SoC 版本号里的 9589 是怎么编号的 |
| 存储层次 | 3510 的 UB 多大，按 AIV 计还是按 AI Core 计，框架预留了多少 |
| 对齐与约束 | 往 L0C 写数据要按多少字节对齐，不满足会怎样 |
| 数据通路 | GM 能不能直接搬到 L0A，迁到 3510 之后哪些通路没了 |
| 数据类型与精度 | Cube 支持 FP4 吗，用 FP32 比 FP16 慢多少，Fixpipe 量化能把 int32 转成什么 |
| 同步资源 | 核间同步的 flagId 有多少个，CrossCoreSetFlag 有哪些硬约束 |
| 特性 | 3510 支不支持 SIMT，4:2 结构化稀疏在哪些架构上可用 |
| 架构迁移 | 从 2201 到 3510，搬运单元有哪些变化，各影响哪些接口 |

覆盖的架构是 1001、2002、2201、3002、3510。2201 和 3510 的事实最全，2002 和 3002 只有官方架构说明和硬件约束里的内容，1001 的来源是社区整理的参数。`discover` 会列出每个架构在各领域登记了多少条事实。

## 怎么查

模型目录下的 `query.py` 共提供 20 个子命令：18 个查询子命令（下表）和 2 个维护子命令 `check`、`build`。运行 `python3 query.py --help` 查看全部子命令，运行 `python3 query.py <子命令> --help` 查看单个子命令的用法。

### 查询子命令（18 个）

| 命令 | 用途 |
| --- | --- |
| `discover` | 总览：架构、覆盖范围、条件编码、指标、组件树 |
| `identity` | 架构、系列、型号、规格分档、规格型号、编号规则的对应关系 |
| `specs` | 规格数值，按架构、组件、型号、规格型号、规格分档、指标、条件筛选 |
| `binning` | 规格分档一览：每条规格轴上有哪些档、各档的关键参数、哪些规格型号属于这一档 |
| `compare` | 两个架构、型号或规格型号并排比较；比较型号时连各规格分档的取值一起列出 |
| `constraints` | 硬件约束与解决建议，可以按组件、接口、类别筛 |
| `paths` | 存储单元之间的数据通路 |
| `dtype` | 各执行单元支持的数据类型、矩阵乘分形、量化组合与相对算力（底层为 5 张规范化窄表） |
| `queue` | 各核的指令队列深度 |
| `throughput` | 核内指令理论每周期吞吐与单核发射微基准（SIMD / SIMT / Cube） |
| `features`、`changes`、`conflicts` | 特性支持、架构变更、文档之间的分歧 |
| `search` | 全文检索，不确定查哪张表时用 |
| `evidence` | 一条事实的出处 |
| `sources` | 来源清单；带 `--verify-root NAME=PATH` 时对照本地原文复核 |
| `dictionary` | 数据字典：表、视图和字段的含义 |
| `sql` | 只读 SQL，视图已经把常用的连接写好 |

### 维护子命令（2 个）

`check` 和 `build` 是 `hardware_bundle/query.py` 的子命令：

- `python3 query.py check --db /path/to/hardware.sqlite3`：对已有数据库运行 `checks.sql` 里的全部校验。
- `python3 query.py build [--output /tmp/hardware.sqlite3] [--force]`：调用 `build_db.py` 重建数据库并执行校验（省略 `--output` 时构建到默认用户缓存目录）。

`python3 query.py check --help` 和 `python3 query.py build --help` 列出各自的完整参数。

名称可以按平时习惯写：`--arch 3510`、`--arch dav-c310`、`--arch A5` 都行，`--component UB` 会解析成 `AI_CORE/AIV/UB`。`--arch` 的范围始终是一个架构，写型号名时按它所属的架构过滤；看某个型号的整芯片规格用 `--product`，看某个规格型号用 `--sku`。

同一个型号下不同规格型号的核数和内存可以不同。昇腾 950PR 有 28 核和 32 核的版本，内存有 128 GB、112 GB、84 GB 几档，核数档和内存档是两条独立的规格轴。`specs --sku` 先给出这个规格型号采用的取值，再给出明细；没登记的 SoC 版本号按编号规则解析，结果会标明是推断。

输出有表格、JSON、CSV、Markdown 四种格式。`--json` 返回统一的信封，带退出码、错误码、下一步建议和候选值，适合 Agent 使用：

```bash
python3 query.py specs --arch 3510 --component UB --metric capacity --json --db /path/to/hardware.sqlite3
```

```json
{
  "schema_version": 1, "command": "hardware specs", "ok": true, "status": "success", "exit_code": 0,
  "warnings": [], "error": null,
  "data": {
    "count": 2,
    "resolved": {"arch": "3510", "component": "AI_CORE/AIV/UB", "metrics": ["capacity"]},
    "tables": [{
      "columns": ["spec_id", "spec_key", "arch_code", "subject", "metric_code", "display", "conditions",
                  "evidence", "source_key", "source_line", "source_quote"],
      "rows": [
        {"spec_key": "3510-ub-capacity-per-ai-core", "display": "512 KiB", "conditions": "per_ai_core",
         "evidence": "verified", "source_key": "whitepaper-ascend950", "source_line": 25},
        {"spec_key": "3510-ub-capacity", "display": "256 KiB", "conditions": "per_aiv",
         "evidence": "verified", "source_key": "devkit-arch-3510", "source_line": 86}
      ]
    }]
  }
}
```

（节选，省略了时间戳、数据库信息和每行的其余字段。）直接调用模块的 `query.py` 时通常不需要传 `--db`，查询入口会按数据指纹自动复用或按需构建 `~/.cache/asc_harness/hardware/` 下的本地缓存数据库；也可通过 `--db` 或环境变量 `ASC_HARDWARE_DB` / `ASC_HARNESS_CACHE_DIR`（兼容 `ASC_DEVKIT_CACHE_DIR`）指定路径。

同一个 UB 有两个数，区别在口径。回答这类问题时要把口径一起说出来。

## 数据怎么保证正确

模型只登记能回到原文的事实。四十二份来源都记录了仓库提交号和文件哈希，行号指向固定版本。采信程度分三级：`verified` 已对照官方原文核对，`partial` 来自社区整理或实测，`unverified` 表示来源之间有矛盾。

CSV 装进数据库时要通过表结构约束和三十五项数据检查（含禁止在核内吞吐表中混入 GM/HBM/DDR/L2 片外实测带宽的护栏），任何一条不过都不会生成数据库，避免发布损坏的缓存数据库。

问题集里的四十四个典型问题都带预期答案，每次运行测试会重新核对。数据改了之后哪些答案会变，测试会直接指出来。

有本地原文时，`query.py sources --verify-root 名称=路径 --db 数据库` 会比对该文件的哈希，并到登记的行里找原文摘录（核对时需先检出 [docs/sources.md](docs/sources.md) 中固定的对应提交，直接对照最新主干分支可能出现版本漂移）。

文档之间的说法不一致时，模型不自行取舍，而是把两种说法和取舍理由登记在 `doc_conflict` 里。

## 目录

| 位置 | 内容 |
| --- | --- |
| [schema.sql](schema.sql) | 表结构。每张表、每个字段都有注释，注释就是数据字典 |
| [data/](data/) | 数据文件，一张表一个 CSV。写法见 [data/README.md](data/README.md) |
| [query.py](query.py) | 查询入口和 `check`、`build` 两个维护子命令；查询使用安装或显式构建的 SQLite 数据库 |
| [build_db.py](build_db.py)、[checks.sql](checks.sql) | 构建与校验 |
| [docs/design.md](docs/design.md) | 建模说明：领域划分和关键取舍 |
| [docs/erd/erd-physical.md](docs/erd/erd-physical.md) | 物理实体关系图（Mermaid `erDiagram`）；生成脚本见 [scripts/render_erd.py](scripts/render_erd.py) |
| [docs/erd/erd-conceptual.md](docs/erd/erd-conceptual.md) | 概念数据模型图（Mermaid `erDiagram`）：只画实体和关系，关联表折叠成多对多连线 |
| [docs/table-dictionary.md](docs/table-dictionary.md) | 每张表、每个字段的含义（生成） |
| [docs/agent-guide.md](docs/agent-guide.md) | 给 Agent 的使用指南，含 SQL 写法和常见误区 |
| [docs/question-bank.md](docs/question-bank.md) | 典型问题、查法与答案（生成） |
| [docs/sources.md](docs/sources.md) | 来源清单（生成） |
| [docs/deployment.md](docs/deployment.md) | 独立部署、缓存策略、使用与维护说明 |
| [docs/maintenance.md](docs/maintenance.md) | 数据与模式的维护手册 |
| [tests/](tests/) | 测试和问题集 |
| [scripts/](scripts/) | 生成文档和实体关系图 |

## 测试

```bash
python3 -m unittest discover -s tests
```

测试在临时目录里构建数据库，不碰用户缓存。它们检查构建与校验、每个查询命令、只读 SQL 的防护、来源复核、问题集的预期答案，以及生成文档和实体关系图是否与当前 schema、数据一致。

## 不包含什么

指令延迟、功耗、微架构时序和具体算子的性能数据不在模型范围内。某个架构没有某项事实时，模型不写占位数值，查询返回空表示来源没有记载。

规格分档的资料也不全，查不到的没有补：310B、310P、910 各型和 A6 的分档与编号没有可靠的公开来源；昇腾 950DT 的 144 GB、96 GB 两个内存档没有查到对应的规格型号；编号规则是从编译器目标表归纳的，厂商没有公开编号规范。详见 [建模说明](docs/design.md) 的“边界与已知局限”。
