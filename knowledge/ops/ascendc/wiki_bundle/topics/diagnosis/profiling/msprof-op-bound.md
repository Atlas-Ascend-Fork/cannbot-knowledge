# msprof op 指标判定与优化

## 从原始字段判断瓶颈

先在 `OpBasicInfo.csv` 中按 Op Name 核对 kernel。`Task Duration(us)` 是该任务的微秒耗时，`Block Dim` 是启动的 block 数。再查看同次采集的 `PipeUtilization.csv`，保留逐 block 数据以便比较负载分布。

| 字段 | 单位与范围 | 解读 |
| --- | --- | --- |
| `aiv_vec_ratio`、`aiv_scalar_ratio` | 每个 block 的流水占比，本仓汇总脚本按 0–1 输入换算为百分比 | 在 SIMT kernel 中，scalar、vector 与搬运流水可以重叠，占比之和可能超过 100%。 |
| `aiv_mte2_ratio`、`aiv_mte3_ratio` | 每个 block 的搬运流水占比 | 高占比说明搬运流水活跃。判断带宽瓶颈还需结合对应通路的带宽及任务耗时。 |

上游字段口径见 asc-tools `7dfc222c` 的 `skills/tool-perf-analysis/references/input-contract.md`。读取其他版本时先确认比值或百分比单位，缺项及 `NA` 按未采集或不适用处理。下文阈值是本仓诊断参考，优化收益按任务约定的正式计时协议验证。

## Step 4：性能标准判定

对照下表与各流水占比，判定算子性能是否达标。**性能达标**指：主导流水与算子类型匹配（见 4.3）、表 4.2 中严重项未集中触发，且核间负载、带宽等未同时恶化。

### 4.1 总体判定流程

```
读取 OpBasicInfo.csv → Task Duration、Block Dim
    ↓
读取 PipeUtilization.csv → 各流水占比最高的单元（主导流水）
    ↓
对照 4.2 阈值与 4.3 算子类型预期
    ↓
综合结论
    ├── 指标整体健康、主导合理 → 达标或已接近硬件极限
    ├── 多项警告或主导与类型不符 → 有优化空间 → Step 5
    └── 多项严重项 → 严重瓶颈，须优化 → Step 5
```

### 4.2 各指标达标标准

| 指标 | 达标条件 | 警告条件 | 严重问题 |
|------|---------|---------|---------|
| **核间负载均衡** | 各核 `ai*_time(us)` 差异 <10% | 差异 10-30% | 差异 >30% |
| **Block Dim** | 与目标设备可用核数和任务规模匹配 | 远小于适合当前任务的核数 | 大任务仅使用 Block Dim = 1 |
| **VEC ratio** | 与算子类型匹配（见 4.3） | VEC ratio >80% | VEC ratio >90% 且无优化空间 |
| **MTE2 ratio** | <30%（计算型算子） | 30-50% | >50%（搬运成为瓶颈） |
| **fixpipe_ratio** | <5% | 5-15% | >15%（地址未对齐） |
| **icache_miss_rate** | <5% | 5-15% | >15%（代码量过大） |
| **bank conflict 总占比** | `aiv_vec_total_cflt_ratio` <5% | 5-15% | >15% |
| **L2 Cache 总命中率** | >80% | 50-80% | <50% |
| **头开销** | <总耗时的 10% | 10-30% | >30% |
| **DoubleBuffer 效果** | MTE2/VEC 重叠 >30% | 重叠 10-30% | 重叠 <5% |
| **带宽利用率** | `bw_usage_rate` >60% | 30-60% | <30% |

### 4.3 不同算子类型的预期 ratio 分布

| 算子类型 | 主导流水 | 预期 ratio | 异常信号 |
|---------|---------|-----------|---------|
| **Elementwise**（Add/Mul/Relu） | VEC | vec_ratio 50-80% | MTE2 ratio > VEC ratio |
| **Reduction**（求和/最大值归约） | VEC | vec_ratio 40-70% | scalar_ratio >20% |
| **Activation**（Softmax/Gelu） | VEC | vec_ratio 60-85% | 大量 cast 指令 |
| **MatMul** | CUBE | cube_ratio 40-70% | vec_ratio > cube_ratio |
| **纯搬运**（Transpose/Concat） | MTE2/MTE3 | mte2+mte3 合计 >50% | VEC ratio >30% |

---

## Step 5：瓶颈定位与优化

1. **先读 `summary.txt`** — 全局概览
2. **结合 `csv_fields_reference.md`** — 理解字段含义和阈值
3. **发现异常时再展开原始 CSV**
4. **再按下表与 [`optimization_quickref.md`](optimization_quickref.md)** — 确认瓶颈并查找优化方法

确认瓶颈类型后，以 `optimization_quickref.md` 中的具体方法为准。

**快速查找**：

| 瓶颈类型 | 判定条件 | 首选优化 |
|---------|---------|---------|
| **VEC Bound** | `aiv_vec_ratio` 最高 | UB 融合、减少 Cast、融合指令 |
| **MTE2 Bound** | `ai*_mte2_ratio` 最高 | 增大搬运粒度 ≥16KB、512B 对齐、3510 搬运接口的 L2 策略 |
| **CUBE Bound** | `aic_cube_ratio` 最高 | L0C 累加、L1 数据复用 |
| **SCALAR Bound** | `ai*_scalar_ratio` >30% | 缩小 TilingData、减少核数 |
| **核间不均衡** | 各核耗时差异 >10% | 调整 Tiling 切分策略 |
| **Bank Conflict** | `vec_bank_cflt_ratio` >5% | 调整 UB 地址、添加 padding |
| **头开销大** | 头开销占比 >30% | 减少核数、缩小 TilingData、将循环不变量移到 Host |
| **DoubleBuffer 未生效** | MTE2/VEC 无重叠 | 检查两组独立 UB 区域及 `asc_sync_notify`/`asc_sync_wait` 的就绪与复用依赖 |
| **流水线气泡** | 多单元均 30-50%，无主导 | 增加 workspace 份数、异步迭代 |

---
