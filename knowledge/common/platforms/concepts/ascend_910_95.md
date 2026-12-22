---
type: Concept
title: Ascend 910_95（NpuArch 3510）硬件速查
description: Ascend 910_95/950PR/950DT 系列（NpuArch 3510，Reg-based A5 架构）的核数、UB/L1/L0C 容量、对齐约束、专有数据通路与
  910B 差异速查；dav-c310/dav_c310 仅为 BishengIR target 与 CANN 变体名，--npu-arch 编译参数写成 dav-3510（dav- + 架构号数值）。
tags: [task.lookup, topic.architecture, topic.implementation.memory_management, topic.programming_model.execution_unit.cube, topic.programming_model.execution_unit.vector]
status: stable
sources:
- resource: https://gitcode.com/Ascend/triton-ascend/blob/c22984baa55e1506eadd7c72955d9bf669b1c959/third_party/ascend/backend/runtime/cv_autotune/hardware_consts.py
  role: implementation
created_at: '2026-08-14T00:00:00Z'
updated_at: '2026-12-12T04:21:11Z'
platforms: ['950']
---
# Ascend 910_95（NpuArch 3510）硬件速查

适用：目标设备为 Ascend910_95 / 950PR / 950DT 系列（NpuArch `3510`，**Reg-based A5**）时的内存分配、Pipeline 选择、SIMT VF 模式判断。**本卡所有数值均为 910_95 平台值，与 910B（NpuArch 2201，Mem-based A2/A3）显式分列，禁止混用。** 产品名、SocVersion、NpuArch 与 BishengIR target 是四个不同层次的标识；`dav-c310` 不是架构号，不能用于 `--npu-arch`，详见下节。

## 四层标识口径

| 标识层次 | 910_95 系列的取值 | 说明 |
|---|---|---|
| 产品名 | `Ascend950PR` / `Ascend950DT`；SoC 型号如 `Ascend950PR_9579`、`Ascend910_9589` | 人读的机型名。`_NNNN` 后缀是硅片 bin（与具体服务器相关），由运行时 `GetSocName()` / `npu-smi` 识别，不可当架构版本 |
| SocVersion | `ASCEND950` | 软件层的片上系统版本字符串 |
| NpuArch / `__NPU_ARCH__` | `3510` | 芯片架构号，本卡所称“架构号”均指此值；`bisheng --npu-arch` 写作 `dav-3510` |
| BishengIR target / CANN 变体 | `dav-c310`；AIV 变体 `dav-c310-vec`；CANN 变体目录 `dav_c310` | 仅 BishengIR target 与变体名，不能用于 `--npu-arch`（`bisheng --npu-arch=dav-c310` 报 "NPU arch is not supported"） |

四层标识的 canonical 映射见 [AscendC 芯片别名与 NpuArch 映射表](ascendc_chip_alias_and_npu_arch_map.md) 与 [Ascend950PR (David V100) -- Target Platform](target_ascend950pr.md)；`--npu-arch=dav-c310` 不被支持的实测记录与变体目录证据见文末[参考](#参考)。

**跨卡口径**：仓库内其他卡片中出现的 `dav-c310` 可能是 BishengIR target / CANN 变体名，也可能是芯片代称；它不是 NpuArch 数值，架构号以本节的 NpuArch `3510` 为准。

**编译参数的确切写法**：AscendC/bisheng 工具链的 `--npu-arch` 取 NpuArch 规范名的小写带连字符形式，即 `dav-` + `__NPU_ARCH__` 数值：

```bash
bisheng hello_world.asc --npu-arch=dav-3510 -o demo
```

`3510` 与 `dav-3510` 指同一架构，但出现在不同入口，不能互换：`3510` 是 Device 代码中 `__NPU_ARCH__` 宏的取值（源码里写 `#if __NPU_ARCH__ == 3510`），也是 CANN ini 的 `NpuArch` 字段值；命令行 `--npu-arch` 的规范取值是 `dav-3510`，不要写裸数值 `3510`。取值规则见 [bisheng 拒绝大写 --npu-arch=DAV2201 须用小写 dav](../../../ops/ascendc/runbooks/compilation/bisheng_npu_arch_requires_lowercase_dav_2201.md) 与 [AscendC 目标架构与构建环境的选择依据](../../toolchains/concepts/ascendc_target_arch_and_build_env_selection.md)。另注意 catlass-dsl 的 `tla.compile(..., options="--npu-arch 3510")` 传数字是该 DSL 自己的编译选项（内部映射到 target `c310`，见 [Kernel、编译与运行时](../../../ops/catlass-dsl/concepts/compile_and_runtime.md)），不要把数字形式带到 bisheng 命令行。

## AI Core 架构

```text
每个 AI Core = 1 Cube (AIC) + 2 Vector (AIV) + Scalar
VectorCoreCount = 2 * CubeCoreCount = 2 * AiCoreCount
```

## 910_95 系列型号规格表

| 型号 | AI Core | Cube | Vector | UB | DCache | L1 | L0A | L0B | L0C | NpuArch |
|------|---------|------|--------|-----|--------|-----|-----|-----|-----|------|
| Ascend910_950z | 4 | 4 | 8 | 248KB | 32~120KB | 512KB | 64KB | 64KB | 256KB | 3510 |
| Ascend910_9579/957b/957d | 28 | 28 | 56 | 248KB | 32~120KB | 512KB | 64KB | 64KB | 256KB | 3510 |
| Ascend910_9581/9589/958a/958b | 32 | 32 | 64 | 248KB | 32~120KB | 512KB | 64KB | 64KB | 256KB | 3510 |
| Ascend910_9599 | 36 | 36 | 72 | 248KB | 32~120KB | 512KB | 64KB | 64KB | 256KB | 3510 |

> UB 248KB = 256KB - 8KB（预留 8KB 给编译器），源码值 `UbSize=2031616 bits`。
>
> 表内 `NpuArch` 列即 `__NPU_ARCH__` 编号，910_95 全系列均为 `3510`；BishengIR target 名 `dav-c310`（CANN 变体目录 `dav_c310`、AIV `dav-c310-vec`）只用于 target/变体标识，不要写进 `--npu-arch`。

## 内存层次速查（910_95 vs 910B）

| 层次 | IR 标识符 | 枚举值 | 910_95 | 910B | 对齐 | 所属单元 |
|------|-----------|--------|--------|------|------|----------|
| GM | `gm` | 1 | HBM/L2 | HBM/L2 | - | 共享 |
| L1 | `cbuf` | 2 | 512KB | 512KB | 32B | Cube |
| L0A | `ca` | 3 | 64KB | 64KB | - | Cube A 端 |
| L0B | `cb` | 4 | 64KB | 64KB | - | Cube B 端 |
| L0C | `cc` | 5 | **256KB** | 128KB | 512B | Cube C 端 |
| UB | `ub` | 6 | **248KB** | 192KB | 32B | Vector |
| DCache | - | - | **32~120KB** | 无 | - | SIMT Vector |

对齐要求（所有架构一致）：UB 32B（256 bits）、L1 32B、L0C 512B（4096 bits）。

专用缓冲区：BT Buffer（BiasTable，1KB，64B 对齐，`copy_cbuf_to_bt`）；FP Buffer（FixPipe，7KB，128B 对齐，`hivm.fixpipe` 隐式使用）。

## 910_95 与 910B 关键差异

| 特性 | 910B（NpuArch 2201） | 910_95（NpuArch 3510） |
|------|-----------------|-------------------|
| 架构类型 | Mem-based (A2/A3) | **Reg-based (A5)** |
| SIMT VF 模式 | 不支持 | **支持**（InferVFMode 推断 SIMD/SIMT/MIX） |
| UB / L0C | 192KB / 128KB | 248KB / 256KB |
| DCache | 无 | 32~120KB |
| L0C -> UB 直通 | 不支持 | **支持**（FixPipe） |
| UB -> L1 通路 | 不支持 | **支持**（PIPE_MTE3） |
| 紧耦合缓冲区 | 不支持 | **支持** |
| Fixpipe Dual Dst / NZ2DN | 不支持 | 支持（ROW_SPLIT / COLUMN_SPLIT） |
| 同步方式 | FFTS（基于内存） | SetFlag/WaitFlag（基于寄存器） |
| Pipe Barrier | 对所有 Pipe 生成 barrier | **跳过 PIPE_V 的 barrier** |
| 归约标量降级 | i64 归约、整数 argmax/argmin 降级 | 基本归约不降级 |
| vcmp(NE) | 规范化为 vnot(vcmp(EQ)) | 不做规范化 |

关键通路差异（CV 融合算子性能分水岭）：

```text
910_95: GM -> L1 -> L0A/L0B -> L0C -> UB -> V -> UB -> GM
                                       L0C 直通 UB（省 GM 中转）
910B:   GM -> L1 -> L0A/L0B -> L0C -> GM -> UB -> V -> UB -> GM
                                       必须经 GM 中转
```

## Pipeline 与源-目标映射

| 枚举 | 数值 | 数据流 | 典型操作 |
|------|------|--------|----------|
| PIPE_S | 0 | 标量 | 循环控制 |
| PIPE_V | 1 | UB -> UB | `vadd`, `vmul`, `vcast`, `vreduce` |
| PIPE_M | 2 | L0A/L0B -> L0C | `mmadL1` 矩阵乘 |
| PIPE_MTE1 | 3 | L1 -> L0A/L0B/BT | `mmadL1` 加载, `l12ub` |
| PIPE_MTE2 | 4 | GM <-> L1/UB | `load`, `nd2nz` |
| PIPE_MTE3 | 5 | UB -> GM/L1 | `store`, `nz2nd`, UB->L1（仅 950） |
| PIPE_FIX | 10 | L0C -> GM/L1/UB | `fixpipe`（L0C->UB 仅 950） |

> 其余枚举：PIPE_ALL(6), PIPE_MTE4(7), PIPE_MTE5(8), PIPE_V2(9), VIRTUAL_PIPE_MTE2_L1A(11)/L1B(12), PIPE_NUM(13), PIPE_UNASSIGNED(99)。

## 紧耦合缓冲区（910_95 特有）

IR 表示 `#hivm.tightly_coupled_buffer<id : optional<i32>>`，两种模式：

| 模式 | 数据流向 | 说明 |
|------|---------|------|
| MoveToUb | L0C -> UB | Cube 结果直通 Vector 工作区 |
| MoveToL1 | UB -> L1 | Vector 结果回传 Cube 输入缓存 |

Pipeline 选择逻辑：950 且开启布局优化 → `InsertCVDataMovement`；950 未开启 → `InsertCVTightCoupledBuffer`；非 950 → `InsertLoadStoreForMixCV`（必须 GM 中转）。

## VFMode 与核心类型枚举（仅 Reg-based 使用 VFMode）

| VFMode | 说明 |
|--------|------|
| SIMD(0) | 传统 Vector 执行，基于 UB |
| SIMT(1) | 类 GPU 线程级并行，基于寄存器 |
| MIX(2) | 混合模式，`--enable-simd-simt-mix-compile` 启用 |

操作级 `TCoreType`：`CUBE` / `VECTOR` / `CUBE_OR_VECTOR` / `CUBE_AND_VECTOR`（需 CV 同时执行）。函数级 `TFuncCoreType`：`AIC` / `AIV` / `MIX`。


## 参考

官方源码参考（链接已锁定 2026-08-17 上游 HEAD；行号锚点继承自源文档，上游演进后可能漂移）：

- [NPUTargetSpec.td](https://gitcode.com/Ascend/AscendNPU-IR/tree/d2a6661365ef65ca738cb66299449b2740c857eb/bishengir/include/bishengir/Dialect/HACC/Targets/NPUTargetSpec.td)
- [HIVMAttrs.td](https://gitcode.com/Ascend/AscendNPU-IR/tree/d2a6661365ef65ca738cb66299449b2740c857eb/bishengir/include/bishengir/Dialect/HIVM/IR/HIVMAttrs.td)

相关知识卡与 Runbook：

- [AscendC 芯片别名与 NpuArch 映射表](ascendc_chip_alias_and_npu_arch_map.md)：产品名 / 统一调用名 / SocVersion / `__NPU_ARCH__` 的 canonical 映射（950PR/DT → `3510`）。
- [Ascend950PR (David V100) -- Target Platform](target_ascend950pr.md)：同平台完整规格；`DAV_3510` / arch35 为 canonical 架构标识。
- [950 mix(1,2) mode=2 漏 AIV1 flag 致全零](../../../ops/ascendc/runbooks/precision/950_mix_1_2_mode_2_aiv1_flag.md)：记录 `--npu-arch=dav-c310` 报 "NPU arch is not supported"，正确参数为 `dav-3510`。
- [ReduceSum RA(c310)累加序：16宽平衡寄存器树](../../../ops/ascendc/runbooks/precision/reducesum_ra_pattern_tree_order_bitwise.md)：记录 Ascend950PR 的 AIV 变体 `dav-c310-vec` 与生效变体目录 `dav_c310`。
