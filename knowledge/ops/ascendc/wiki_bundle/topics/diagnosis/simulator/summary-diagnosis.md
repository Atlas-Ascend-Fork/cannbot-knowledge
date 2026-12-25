# 仿真 summary 的瓶颈归因

## 性能分析（Performance Analysis）

分析已有 `summary.json`（无需重跑仿真），定位瓶颈并给出优化方向。

> **summary.json vs trace — 如何选择**：从这里开始。`summary.json` 成本很低（几 KB 的聚合指标），下方快速诊断流程能解决大部分问题。只有当 summary 已指明瓶颈类型但未定位具体原因时（例如 overlap 偏低但源码中已开启双缓冲，或需要查看具体哪条指令在何时阻塞流水线），才需要下钻到 trace 级空泡分析（上方 §4，`references/pipeline-bubble-analysis.md`）。先用 summary，再用 trace 确认因果链。

### 分析工作流

1. **生成报告** — 执行 `npusim record --gen-report` 或 `npusim report`
2. **读取 `summary.json`** — 位于 `<npusim_output>/report/results/kernel_*_reports/summary.json`
3. **检查 `top_level_diagnosis`** — 读取 `dominant_pipeline` 和 `imbalance_ratio` 获得初步判断
4. **识别瓶颈类型** — 按下方快速诊断表定位，然后查阅对应的 reference
5. **推荐优化方案** — 从对应 issue reference 中提取具体修复动作
6. **迭代验证** — 重新运行仿真，对比指标变化

### summary.json 结构

`summary.json` 包含 9 个段落；其中 7 个始终存在，另外 2 个（`cache`、`bandwidth`）可能缺失，`simd_vf_metrics` 始终存在但可能为空 `{}`。只读调用 NPU 仿真（`skill:asc-harness-tools-simulate-npu`） 查询字段定义，按[指标来源与适用范围](../metric-sources.md)核实版本、字段含义和缺失值，再决定哪些判断可用。

### 快速诊断（Quick Diagnosis）

**Step 0 — 核数检查**：检查 `kernel_info.ai_core_active`。如果在多核芯片上 `== 1`，先确认确实是单核运行：用 `blockDim` 或 `per_core` 数组长度核对——若 `blockDim > 1` 但仅采到一个核的数据，则属于 profiler 采样假象（kernel 实为多核，`imbalance_ratio` 仍为 1.0、`per_core` 缺失，真实不均衡仍可能存在），此时不要给出"开满核"的结论，应按多核不均衡走结构化检查。确认确为单核后 — 让所有核都参与计算是最优先的修复，优先级高于下方所有瓶颈类型规则。此时 `imbalance_ratio` 会是 `1.0`（只追踪了一个核），**不应**被理解为"负载均衡"；所有接近零的 overlap 都是单核运行的假象，不是双缓冲问题。请跳转到 [通用问题 §1.1](performance-issues-general.md)，在 kernel 变为多核运行之前不要继续执行下方瓶颈类型表。

**Step 1 — 多核负载均衡**：检查 `top_level_diagnosis.imbalance_ratio`
- `> 1.3` → 需要做负载均衡 tiling，按 [通用问题 §1](performance-issues-general.md) 的 "Locating the slow core" 流程用 `per_core[]` 定位慢核；也可查看 `aicore_utilization.json` 获取逐核活跃时段和利用率百分比
- `> 2.0` → 严重不均衡，应在处理其他问题前优先解决此问题

**Step 1.5 — Kernel 利用率合理性检查**：如果 `dominant_pipeline_util < 0.50` **且** 所有 `pipeline_overlap.*` 接近零 **且** 计算流水空闲 — 对于 **Cube** 型 kernel `AIC_CUBE.mean < 0.10`，对于 **纯 Vector** 型 kernel `AIVx_SIMD.mean` **与** `AIVx_SIMT.mean` 均 `< 0.05` — 说明 kernel 工作量不足以支撑分析（可能是 `blockDim` 对 shape 而言过大，或 shape 本身太小）。`imbalance_ratio` **不**是必要条件（均衡但 shape 过小同样适用）。请跳转到 [通用问题 §2 Kernel 利用率不足](performance-issues-general.md)；不要继续执行 Step 2 — 瓶颈类型规则会误判。

**For SIMD VF kernels** (`__simd_vf__` + `asc_vf_call`): §2's shrink interacts with §6.1 fold — see [general §2 Pitfall](performance-issues-general.md) and [aiv §6 General principle](performance-issues-aiv.md). Do not apply §2 blindly — compare `kernel_total_clocks` across blockDim values.

**Step 1.7 — SIMD VF 代码形态检查**：如果 `summary.json` 中 `simd_vf_metrics` 块非空（kernel 使用了 `__simd_vf__` + `asc_vf_call`），在进入 pipe-bound 诊断（Step 2）**之前**先检查 [AIV §6 SIMD VF Code-Shape Patterns](performance-issues-aiv.md)（§6.1–§6.3）。代码形态问题（VF 碎片化、串行依赖、二叉折叠）常表现为 pipe-bound 症状（SCALAR overhead、MTE2 主导）—— 先修复 VF 结构，再重新 profile 并重新诊断新的主导流水线。

**Step 2 — 识别瓶颈类型**，基于 `top_level_diagnosis.dominant_pipeline`（下表用于初筛，须用相同统计范围的指标和源码复核）：

| 主导流水线                        | 瓶颈类型       | 下一步检查的关键指标                                                                         | 主要优化动作                                                                                         |
| ---------------------------- | ---------- | ---------------------------------------------------------------------------------- | ---------------------------------------------------------------------------------------------- |
| `AIC_CUBE` (mean > 0.80)     | CUBE 瓶颈    | `pipeline_overlap.AIC_MTE2_vs_AIC_CUBE`、`AIC_MTE1_vs_AIC_CUBE`                     | 核间 Cube/Vector 交错；对 L0A/L0B 和 L1 开启双缓冲                                                         |
| `AIVx_SIMD` (mean > 0.50)    | VECTOR 瓶颈  | `aiv_vector_instructions.ub_traffic_ratio`                                         | 若 `ub_traffic_ratio ≥ 1.0`，使用 VF Reg C API                                                        |
| `AIVx_SIMT`（最高）              | SIMT 瓶颈    | `SIMT_ExecIPC`、`SIMT_BranchIPC`                                                    | 已是 SIMT 模式；若分支发散（`SIMT_BranchIPC` 偏低），降低分支发散。参见 [AIV §5](performance-issues-aiv.md) |
| `AIC_MTE2` / `AIVx_MTE2`     | MTE2 瓶颈    | `bandwidth.*.avg_transaction_gbps`                                                 | 开启双缓冲；若 DMA 粒度较小，使用 UB 批量搬运                                                                    |
| `AIC_MTE1`                   | MTE1 瓶颈    | `pipeline_overlap.AIC_MTE1_vs_AIC_CUBE`                                            | 对 L0A/L0B 开启双缓冲                                                                                |
| `AIC_FIXP`                   | FIXPIPE 瓶颈 | `pipeline_overlap.AIC_FIXP_vs_AIC_CUBE`                                            | 若 < 0.30：CUBE 因排空 L0C 而阻塞 → 增大 N 轴 tile 尺寸                                                     |
| `AIC_SCALAR` / `AIVx_SCALAR` | SCALAR 瓶颈  | `scalar_instructions.*.load_store_ratio`、`pipeline_overlap.AIC_SCALAR_vs_AIC_CUBE` | 若 ratio ≥ 0.30 则存在溢出；若 SCALAR_vs_CUBE overlap 偏低（< 0.20）则为反压（按 CUBE Bound 处理）                  |

**Step 3 — 带宽/搬运交叉验证**（独立于 `dominant_pipeline`）：
- 若 `bandwidth` 存在：扫描是否存在*冗余搬运* — 最常见的是 `AIC_FIXPIPE_L0C_TO_OUT` + `AIVx_MTE2_OUT_TO_UB` 搬运相同数据。此特征说明 matmul tile 经由 GM 绕了一圈，可通过 C API `asc_copy_l0c2ub` 消除。
- 若 `bandwidth` 缺失：使用备用信号 — 在一个不应需要 AIV 侧 GM 输入的 kernel 中 `pipe_utilization.AIVx_MTE2.mean > 0`，加上 `pipeline_overlap.AIC_CUBE_vs_AIVx_VEC = 0`。根因相同，修复方法相同。

参见 [performance-issues-aic.md §5](performance-issues-aic.md)。C API 依据：`asc-devkit: docs/zh/api/SIMD-API/c_api/cube_datamove/cube_compute_store/asc_copy_l0c2ub.md`；Reg 接口：`asc-devkit: docs/zh/api/SIMD-API/c_api/reg_compute/`。接口支持类型按各页面及 `asc-devkit: include/c_api/` 声明核对，不沿用 C++ API 类型集合。

详细诊断树和修复方法：
- [performance-issues-general.md](performance-issues-general.md) — 多核负载不均衡
- [performance-issues-aic.md](performance-issues-aic.md) — CUBE / MTE2 / MTE1 / FIXPIPE 瓶颈（AIC）、Cube→Vector L0C→UB 直连、SCALAR 瓶颈（AIC）
- [performance-issues-aiv.md](performance-issues-aiv.md) — VECTOR 瓶颈、MTE2/MTE3 瓶颈（AIV）、流水线重叠
