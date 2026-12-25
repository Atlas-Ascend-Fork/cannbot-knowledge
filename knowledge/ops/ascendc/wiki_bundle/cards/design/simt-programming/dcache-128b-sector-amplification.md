---
title: "SIMT 细粒度随机访存的 128B Data Cache 扇区读放大机理与选型边界"
summary: "SIMT 直读 GM 经由 Data Cache 按 128B 扇区传输，单次随机访问覆盖字节 e 小于 128B 会触发 128/e 倍读放大，须按连续访问、DCache 驻留与 UB 规整中转三种形态决策而非默认逐元素直读。"
use_when:
  - "SIMT kernel 按索引随机查表或间接寻址，DRAM 实测流量远超张量有效字节数"
  - "判断 SIMT 算子何时直接读写 GM，何时显式搬进 UB 做线程共享或缓存驻留"
  - "调整线程数、迭代序或缓存提示后随机读带宽仍无明显改善"
platforms: [950]
exec_model: [simt]
scope: [kernel]
tags: [domain/compute-simt, domain/memory-layout, mechanism/bandwidth-bound, mechanism/cache-reuse]
status: stable
sources:
  - "https://gitcode.com/ascendc-agent/workbench/blob/1957a528696c71f2c77d4815426626722b2024f2/modules/skills/design/asc-harness-design-plan-simt-kernel/references/data-transfer.md"
---

# SIMT 细粒度随机访存的 128B Data Cache 扇区读放大机理与选型边界

## 适用条件

适用于 Ascend 950（DAV_3510）上采用 `__simt_vf__` 编写的 SIMT 算子。设计期在决定数据搬运通路前，先确认访存模式属于连续规则访问还是按运行期索引触发的细粒度随机访问，并结合目标架构的 Data Cache 与动态 UB 预算判断。

## 要点

1. **首要判据是单次访存连续粒度，而非算子外形是否逐元素**。GM 经 Data Cache 以 128B 扇区为最小传输单位（msprof DRAM 计数口径）。连续或等距规则访问由硬件自动合并，直接 GM 读写（`GM_DIRECT`）带宽友好；但细粒度随机读每次仅命中少量有效字节 `e` 时仍拉回整条 128B 扇区，理论读放大倍数为 `128 / e`：`int8` 为 128 倍、`fp16`/`bf16` 为 64 倍、`int32` 为 32 倍、`int64` 为 16 倍。
2. **调参无法消除扇区放大**。当单次随机访问连续字节 `e < 128B` 时，DRAM 总线被无效字节占满，单纯调整线程数、循环顺序或缓存提示不能改变硬件扇区放大倍数，必须先从数据布局或规整分块入手。
3. **三条数据搬运路径的选择顺序**：
   - `GM_DIRECT`（直接读写 GM）：适用于连续或规则步长访问，以及单次随机访问连续字节 `e >= 128B` 的整扇区访存。
   - `UB_MIDDLE`（UB 核内共享）：核内线程间需要交换中间结果时，在 Host 规划动态 UB 空间，Kernel 侧通过 `asc_get_phy_buf_addr` 获取对齐地址并转换为 `__ubuf__` 指针传入 VF，且不可与数组方式申请 UB 混用。
   - `UB_CACHE`（显式 UB 缓存驻留）：同一份小表（如索引或权重）反复复用且工作集超出 Data Cache 容量、被流式 GM 访存持续驱逐时，先一次性搬入 UB 驻留，再在循环内读取 `__ubuf__` 避免反复回落 HBM。
4. **读侧与写侧分开决策**。读侧重点评估扇区读放大与局部性；若随机索引落于写侧（散写），首要风险是多写者同址冲突导致丢更新与原子排队串行化，应转入写侧散写策略处理。

## 验证与边界

使用 msprof 采集 DRAM 实际读写字节数并与理论有效数据量比对，若比值接近 `128 / e` 即可确认存在扇区读放大。UB 驻留处方仅在随机轴工作块可规整为紧凑块且占用不超过剩余 UB 容量时成立；全域无局部性的离散随机读属于数据布局与算法级选型问题，不能仅靠局部搬运技巧解决。

## 来源与关联

- 来源文档：`data-transfer.md`（https://gitcode.com/ascendc-agent/workbench/blob/1957a528696c71f2c77d4815426626722b2024f2/modules/skills/design/asc-harness-design-plan-simt-kernel/references/data-transfer.md）。
- 写侧散写与线程排布策略见 [SIMT 线程步进排布与写侧散写冲突的策略选型指南](../../implementation/compute/simt-stride-write-conflict.md)。
