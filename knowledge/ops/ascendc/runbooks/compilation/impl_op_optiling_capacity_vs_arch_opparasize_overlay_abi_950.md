---
type: Runbook
title: "IMPL_OP_OPTILING 容量与 .o/.json 免重编覆盖契约"
description: "在 cann/ops-transformer 多架构算子演进中，当异构分支（如 arch22 A2/A3）扩展结构体使共享 Host 库（libcust_opmaster_rt2.0.so）的 IMPL_OP_OPTILING(...).Tiling(fn, TILING_CAPACITY) 容量上调（如 5200->5216 B），而目标架构（Ascend 950 / arch35）受 #if __NPU_ARCH__ 隔离保持活跃 tilingKey 的 TilingData 偏移与 opParaSize（如 224 B）不变时，在确认目标调度、核函数入参列表与工作区语义均未变的前提下，既有 .o + .json 可免重编直接覆盖且重编产物逐字节一致；给出该次 overlay 排查项与核验命令。"
tags:
  - task.debugging
  - task.testing
  - topic.implementation.tiling
  - topic.compilation
  - topic.quality.compatibility.version_migration
status: draft
sources: []
created_at: "2026-11-26T14:32:00Z"
updated_at: "2026-11-26T14:32:00Z"
platforms:
  - "950"
---

# IMPL_OP_OPTILING 容量与 .o/.json 免重编覆盖契约

> **适用平台与版本**：Ascend 950（`ascend950` / `arch35` / `__NPU_ARCH__ == 3101`）、CANN 9.1 / 9.2、`cann/ops-transformer` 多架构共用 Host 注册与分架构 Device 二进制叠加（Drop-In `.o + .json` Overlay）场景。
>
> **来源说明（2026-11-26）**：共享 Host 库容量变更、跨版本 Device `.o / .json` SHA-256 不变性与免重编覆盖精度/时延对账均来自 `Ascend 950` 实测，因原始构建包与对账日志暂无法匿名公开获取，本卡按治理规范以 `draft` 收录。

## 适用场景

- 上游多架构算子仓（如 `cann/ops-transformer` 的 `QuantFlashAttn`）合入了针对其他硬件代际（如 `arch22` A2/A3 的 INT8 分页解码）的 `TilingData` 字段扩展、Host 参数校验或 AICPU 分支更新，导致 `libcust_opmaster_rt2.0.so`、`libcust_opapi.so`、`libtransformer_aicpu_kernels.so` 等宿主动态库哈希发生变化。
- 需要快速判定：面向 `Ascend 950`（`arch35`）预编译或调优锁定的 AI Core `.o + .json` 核函数产物能否**零重编直接覆盖（Drop-In Overlay）**到新版本 Host 环境上，还是必须跟随重编。

## 跨架构 Host 容量扩容与 Device ELF 解耦机制

1. **Host `IMPL_OP_OPTILING` 容量参数仅定义宿主缓冲区上限**：
   在多架构共用的 `op_host/<op>_tiling.cpp` 中，`IMPL_OP_OPTILING(<Op>).Tiling(TilingFn, TILING_CAPACITY)`（落库于 `libcust_opmaster_rt2.0.so`）声明的是所有子架构 `TilingData` 联合体/最大分支所需的**宿主原始缓冲区容量上限**（例如 `arch22` 子结构新增 `5` 个 `uint32_t` 字段从 `216 B` 增至 `232 B` 时，宿主总容量常量由 `5,200 B` 上调至 `5,216 B`。注意新增 `5 × 4 = 20 B` 而 `sizeof` 只长 `16 B`：该结构含 `uint64_t` 故 `alignof == 8`，原末段有效载荷 `212 B` 带 `4 B` 尾部对齐填充凑成 `216 B`，新增字段正好**吸收了那 4 B 填充**后落在 `232 B`（已 8 对齐、无需再补），故净增 `16 B`）。
2. **`#if __NPU_ARCH__` 编译期隔离保持 `arch35` 设备侧 `opParaSize` 恒定**：
   当 `op_kernel/` 入口通过 `#if __NPU_ARCH__ == ...`（或分目录 `arch22/` vs `arch35/` 头文件）严格隔离异构头文件时，`arch35`（`__NPU_ARCH__ == 3101`）设备翻译单元根本不会包含 `arch22` 专属的 `TilingData` 头。其设备侧反序列化结构体的字节布局与伴随 `.json` 中的 `"opParaSize"`（如固定为 `224 B`）完全不受影响——甚至在新提交上重新编译 `ascend950` 核函数，产出的 `.o` 与 `.json` 仍与旧提交 **`100%` SHA-256 逐字节一致**。
3. **正交模式门控的 Host / AICPU 变更不破坏活跃路径语义**：
   若 `libcust_opapi.so`、PyTorch 扩展 `.so` 与 `libtransformer_aicpu_kernels.so` 新增的校验及元数据生成逻辑被严格门控在正交模式分支内（如 `quantMode == 12` 且 `layoutKv` 为分页格式），原有 `MXFP8`（`quantMode == 1`）与 `HiFloat8`（`quantMode == 0`）仍走完全一致的调度与序列化代码。

## 免重编 `.o + .json` 直接覆盖的核心排查项与核验配方

针对此类跨架构 Host 容量扩容，以下三项是该次 overlay 的核心核验项（若向其他算子或跨版本推广，**还必须额外证明目标架构的 Host 调度/分支路由、设备核函数入参列表与工作区布局语义未发生变化**，三项单独并不构成通用充要条件）：

1. **容量包络核验（`TILING_CAPACITY >= opParaSize`）**：新版 Host `IMPL_OP_OPTILING` 注册的 `TILING_CAPACITY`（对应运行期 `tiling_data->GetCapacity()`）不小于待覆盖 `.json` 声明的 `"opParaSize"`（如 `5,216 B >= 224 B`）。单调扩容本身不会破坏较小 `opParaSize` 的下发；反之若缩小至 `< opParaSize`，`GetTilingData` 将返回空指针触发 `GRAPH_FAILED`。
2. **活跃 `tilingKey` 序列化字段偏移恒等**：当前算子路由命中的 `tilingKey` 值及其对应 `TilingData` 结构体的字段顺序、类型位宽、对齐偏移与 `OpDef` 输入/输出/属性顺序未发生任何插入或重排。
3. **元数据清单成对同步**：覆盖 `.o` 时必须同步覆盖同名前缀的算子描述 `.json`（承载 `opParaSize`、`kernelName`、`tilingKey`、`parameters` 等）并确保所在目录的 `binary_info_config.json` 路由项匹配；同时需对照 Host 变更确认目标分支调度逻辑、核函数参数顺序与工作区划分语义完全一致。

```bash
# 1) 核对上游提交在 op_host/ 与 op_kernel/ 中触及的 TilingData 头文件是否被架构宏隔离：
git diff <old_rev>..<new_rev> -- "**/op_host/**" "**/op_kernel/**"

# 2) 检查待覆盖的 ascend950 .json 中声明的 opParaSize 与活跃 tilingKey：
grep -En '"opParaSize"|"simplifiedKey"|"kernelName"' kernel_overlay/ascend950/<op_name>/*.json | head -n 20

# 3) 对照新版 Host IMPL_OP_OPTILING 容量常量，确认 TILING_CAPACITY >= opParaSize：
grep -rn "IMPL_OP_OPTILING" op_host/
```

## 验证信号

- 在 `QuantFlashAttn` 上游为 `arch22` INT8 分页解码扩容使 `libcust_opmaster_rt2.0.so` 的 `IMPL_OP_OPTILING` 容量从 `5,200 B` 增至 `5,216 B`（且 `libcust_opapi.so`、`libtransformer_aicpu_kernels.so` 哈希同步变化）后，受 `arch35` 头文件隔离保护的 `ascend950` 前反向核函数（`opParaSize = 224 B`）在新旧提交上重编产出的 `.o` 与 `.json` **SHA-256 100% 逐字节相等**（CANN 9.1 与 CANN 9.2 双工具链均复现）（来源平台：Ascend 950；证据等级：artifact_verified）。
- 将旧版预编译的 `ascend950` 定制 `.o + .json`（`opParaSize: 224`）免重编直接覆盖至新版 `5,216 B` Host 包后，在 `16K×32K` 非掩码与 `32K` 因果掩码全量前向测试中，输出 `(O, LSE)` 相对全量重编基线保持 **`0` BF16 ULP 与 `0` FP32 ULP（逐位完全一致）**，40 轮对称交错计时差值处于微秒级测量噪声内（`-0.0002 ~ -0.0059 ms`）（来源平台：Ascend 950；证据等级：artifact_verified）。

## 失效边界

1. **公共基类或无宏保护头文件的字段插入（高危静默错位！）**：
   若上游修改的是**跨架构共用的基类/公共 `TilingData` 头**（例如在 `arch35` 实际读取的字段之前插入了一个新 `uint32_t`），即使 `TILING_CAPACITY >= opParaSize` 仍然成立且不会报 `GRAPH_FAILED`，旧 `.o` 也会按旧偏移把错位字节反序列化为错误的分块参数，导致运行期 `507035` 或静默精度崩溃！凡公共字段偏移变化，**必须重编 `.o + .json`**。
2. **`OpDef` 输入/输出张量槽位增删**：若 Host `OpDef` 在现有参数中间插入了新的 `Input/Output` 导致核函数入口指针参数列表顺序改变，旧 `.o` 的寄存器/栈参数映射失效，不可免重编覆盖。
3. **只替换 `.o` 漏替 `.json` 或 `binary_info_config.json`**：若新旧 `.o` 的 `opParaSize`、核函数符号后缀或 `tilingKey` 集合存在差异，仅拷入 `.o` 而保留旧 `.json` 会导致 Runtime 按错误的 `opParaSize` 拷贝 Tiling 缓冲区或找不到 `tilingKey`。


**检索词**（原别名中的组合短语，按 `frontmatter.md:204` 移入正文）：`IMPL_OP_OPTILING Tiling capacity opParaSize`、`libcust_opmaster_rt2.0.so drop-in .o .json overlay`、`__NPU_ARCH__ TilingData ABI compatibility`、`binary_info_config.json opParaSize overlay`、`ops-transformer cross-arch tiling capacity expansion`

## 相关知识

- [ops-transformer 离线构建：AICPU 过滤与包解包陷阱](ops_transformer_offline_run_pkg_opkernel_aicpu_and_es_wheel_950.md)：使用 `--noexec --extract=<dir>` 静态解包新旧 `.run` 安装包以提取并比对 `.o`、`.json` 与 `libcust_opmaster_rt2.0.so` 的前置操作。
- 内置知识卡 `ops/ascendc/runbooks/compilation/tilingdata_compiled_into_build_four_probes`：单架构改动 `TilingData` 后核验 `opParaSize = 8 + sizeof(struct)` 与 `.ascendc_tiling` 段的四项静态探针。
- 内置知识卡 `ops/ascendc/runbooks/compilation/tiling_registration_settiling_vs_impl_op_optiling`：`IMPL_OP_OPTILING` 与 `OpDef::SetTiling` 注册机制及默认 `max_tiling_data_size = 2048` 背景。
- 内置知识卡 `ops/ascendc/runbooks/compilation/tilingdata_host_kernel`：Host 与 Kernel 翻译单元各自包含 `TilingData` 定义的隔离机制。
