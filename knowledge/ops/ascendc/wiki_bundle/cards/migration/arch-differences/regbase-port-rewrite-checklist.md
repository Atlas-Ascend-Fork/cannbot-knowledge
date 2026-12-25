---
title: 迁 950 的 L1/L2 重写清单：UB 扣 40KB SIMT 预留，FP32 转 INT8 要三步，寄存器与 UB 分层交接
summary: 从 2201 迁 950：L1 是机械适配（独立配置、_apt 入口、arch35 目录、config 复制）；L2 用 __VEC_SCOPE__ 加 RegTensor 重写核心计算，UB 预算先扣 SIMT_UB_SIZE_BYTE 40960，转换改 CastTrait（量化 SAT、反量化 NO_SAT），FP32 到 INT8 要三步。MemBase 迁 RegBase 保留 host 分工与 GM/UB 暂存，只重写 VF 内装载、mask 与写回。
use_when:
  - 迁 950 的 kernel 编译报寄存器式原语相关错误，或改完发现 UB 预算按旧平台容量算的
  - tiling 里用 UB_REVERSE 或 UB_RESERVED_BYTE 这类自定常量预留 UB，值远小于 40KB
  - 重写量化输出时 Cast 想一步从 FP32 到 INT8，或拿不准 CastTrait 的 SatMode
  - MemBase kernel 改 RegBase，想直接在老 API 名前加 Reg:: 前缀了事
platforms: [a3, 950]
exec_model: [regbase]
scope: [host, kernel]
tags: [domain/migration, domain/compute-regbase, mechanism/api-difference, mechanism/ub-capacity, mechanism/register-residency, api/RegTensor, api/MaskReg, api/CastTrait, api/LocalMemBar, api/IsRegbaseSocVersion, api/SIMT_UB_SIZE_BYTE, api/GetCtrlSpr]
status: stable
sources:
  - cannbot-knowledge@c3d47762cd9482933faf6f1787569cc8cd8891c2:ops/ascendc/guides/cross_gen_migration_guide/l1_implementation.md
  - cannbot-knowledge@c3d47762cd9482933faf6f1787569cc8cd8891c2:ops/ascendc/guides/cross_gen_migration_guide/l2_register_based.md
  - cannbot-knowledge@c3d47762cd9482933faf6f1787569cc8cd8891c2:ops/ascendc/guides/regbase/dataflow_layers.md
---

# 迁 950 的 L1/L2 重写清单：UB 扣 40KB SIMT 预留，FP32 转 INT8 要三步，寄存器与 UB 分层交接

## 适用条件

- 已按[迁移分级决策树](porting-tier-decision-tree.md)定为 L1（基础适配）或 L2（RegBase 重写）的算子，从 2201（910B、910_93）迁到 Ascend 950（arch35）时按本卡逐项实施。
- 内容来自迁移实施指南（L1、L2 两级）与 RegBase 数据流分层说明，在 KvRmsnormRopeCache、MoeInitRouting、DequantSwigluQuant 等算子上使用；其中数据流说明的 API 签名以 CANN 9.0.0 为准，不能无条件外推到其他版本或 a2/a3。
- 不覆盖 L3 的 SIMT 编写细节和 Subnormal 配置（后者见差异对照卡与精度卡）。

## 要点

**L1 的五处机械改动，先做完再谈优化。**

| 位置 | 改动 |
| --- | --- |
| `_def.cpp` | 950 用独立 `OpAICoreConfig`，`opFile.value` 设为 `算子名_apt` 指向 RegBase kernel，并开启动态编译静态化、动态 Rank/Shape 支持；需要新 dtype 时在同一配置里扩展 DataType |
| `_apt.cpp` | 新建 RegBase kernel 入口，include 路径从根目录改为 `arch35/`，tiling 传参可能从原始指针改为解析后的 `tempTilingGm` |
| `arch35/` | 从根目录拷贝实现头文件，删 BF16 条件编译与架构保护宏（arch35 无条件支持），tiling 改 `tempTilingGm` |
| `CMakeLists.txt` | 设 `SUPPORT_COMPUTE_UNIT` 与 `SUPPORT_TILING_DIR=arch35`；已有 ascend950 分支时直接复用，不要重复添加 |
| `config/ascend950/` | 从 `config/ascend910b/` 复制 `<算子名>_binary.json` 与 `<算子名>_simplified_key.ini` |

编译环境两件事：自动生成的 bisheng 包装脚本缺 `#!/bin/bash` 会报 `OSError: [Errno 8]` Exec format error，补上 shebang 即可，但 `rm -rf ./build` 后文件重新生成、要再修一次；`--soc` 是双横线。构建日志里 `[ERROR] TBE` 对应 kernel 编译问题，`Error 137` 是进程被杀（多为 OOM）。

**UB 预算先扣 SIMT DCache 的 40KB。** 950 的 SIMT DCache 复用 UB 空间，必须预留 `SIMT_UB_SIZE_BYTE = 40960`；自定的 1KB 常量（UB_REVERSE、UB_RESERVED_BYTE 一类）远小于要求，有 UB 越界风险：

```cpp
uint64_t ubSizePlatForm;
ascendcPlatform.GetCoreMemSize(platform_ascendc::CoreMemType::UB, ubSizePlatForm);
aicoreParams_.ubSize = ubSizePlatForm;
if (IsRegbaseSocVersion(context_)) {
    aicoreParams_.ubSize = ubSizePlatForm - SIMT_UB_SIZE_BYTE;  // 40960
}
```

950 的 UB 总容量按 256KB 计（2201 侧 910b 为 128KB、910_93 为 192KB），扣除 40KB 后是算子真正可分配的上限；涉及排序的算子还有 mrgSortListMaxElement 从 1024 到 2048 的粒度调整。

**L2 重写的最小要素。** 950 的 Vector Core 从 MemBase 变为 RegBase，数据可以不落 UB 直接在寄存器里算：

- 计算全部包在 `__VEC_SCOPE__` 里；数据声明用 `RegTensor<T>` 替代 `LocalTensor<T>`；掩码用 `MaskReg` 显式管理，`UpdateMask<float>(count)` 按实际元素数、`CreateMask` 配 `MaskPattern::ALL` 取全 1。
- 类型转换不再用裸 RoundMode，改 `CastTrait` 四字段结构：RegLayout（常用 ZERO）、SatMode、MaskMergeMode（常用 ZEROING）、RoundMode。SatMode 规则：量化（高精度到低精度）用 `SAT` 防溢出，反量化用 `NO_SAT`。
- 加载用 `LoadDist::DIST_UNPACK_B16`（B16 解包成 fp32），存储用 `StoreDist::DIST_PACK_B32`（fp32 打包回 B16），方向相反，不要混用。半精度输入加载后立即升 fp32，计算链全程 fp32 寄存器。
- 内存屏障用 `LocalMemBar<MemType::UB>` 替代 SetFlag/WaitFlag 配对；它只能在 VF 内使用。
- 溢出模式控制：RMSNorm、Softmax 这类输出范围可控的算子可用 SPR 关溢出检测提速。`GetCtrlSpr` 保存原值、`SetCtrlSpr(0)` 关闭、算完恢复，全程用 `__NPU_ARCH__ == 3510` 包住，2201 平台不支持这个 SPR。

**FP32 到 INT8 没有直接 Cast 指令，两代平台都要中转。** 950 寄存器路径是 FP32 到 INT16 到 FP16 到 INT8，之后两级 `Pack` 压到 8 位再 `DataCopyUnAlign` 非对齐写出；910b 内存路径是 FP32 到 INT32，`SetDeqScale` 后转 FP16，再 CAST_TRUNC 到 INT8，每步之间要 `PipeBarrier<PIPE_V>`。950 用 INT16 中转更省寄存器，且不需要 SetDeqScale。其他量化输出一步 Cast 即可，但都要两级 Pack 后才能非对齐写出：

| 输出类型 | 路径 | Cast 步数 | Pack | SatMode |
| --- | --- | --- | --- | --- |
| int8_t | FP32→INT16→FP16→INT8 | 3 | 两级 | SAT |
| hifloat8_t | FP32→HiFloat8 | 1 | 两级 | NO_SAT |
| fp8_e5m2_t | FP32→FP8_E5M2 | 1 | 两级 | SAT |
| fp8_e4m3fn_t | FP32→FP8_E4M3FN | 1 | 两级 | SAT |

**MemBase 到 RegBase 只重写计算层，边界各管各的。** 典型通路是 GM 到 UB 到 RegTensor 到 UB 到 GM。`DataCopy`/`DataCopyPad` 负责 GM 与 UB 之间，不产生 RegTensor；UB 与寄存器之间是 VF 内的 LoadAlign/StoreAlign，两类调用的参数对象、地址空间和执行上下文不能互换。外层保留 TQue 或 LocalTensor 不妨碍计算链走 RegBase：host 的切分分工与 GM/UB 暂存设计如果已正确，迁过来复用；只重写 VF 入口内的寄存器装载、数学链、mask 和写回。给老 API 名加 `Reg::` 前缀完成不了迁移，同名函数签名与 dtype 支持可能不同。单次 VF 内短暂使用的中间值留在寄存器减少 UB 往返；跨 VF 调用或供其他阶段消费的状态走明确的 UB/GM 交接并满足同步约束。融合的收益看实际减少的搬运、转换与同步，函数数量减少不代表数据流成本下降；资源预算仍要含输入、输出、scratch、转换缓冲和实际分配的份数。

## 验证与边界

- L1 清单与 L2 要素来自迁移实施指南（多个 950 迁移算子的实施记录），40KB 预留与三步 INT8 链在其中被反复使用；一例算子按 1KB 自定常量预留被标记为不合规待改。
- 数据流分层说明是设计文档，其中的伪代码不承诺直接可编译；LoadAlign/StoreAlign 等签名以目标 SDK 头文件为准。
- 量化路径表（步数、SatMode）来自指南对 int8/hifloat8/fp8 输出的整理；新 dtype 的 CastTrait 取值以头文件为准。
- 验证时分层检查：GM 输入、UB 暂存、VF 输出与最终 GM 输出分别确认，用例覆盖单 VL、多 VL 与尾块；短输入通过后还要验证跨块状态与缓冲复用。
- UB 容量 256KB 与 bank 结构变化的关系见[2201 到 3510 差异对照](diff-a2-950-api-hardware.md)。

## 来源与关联

- 来源：l1_implementation.md 与 l2_register_based.md（`ops/ascendc/guides/cross_gen_migration_guide/`），支持 L1 机械清单、UB 预留规范、CastTrait/SatMode、三步 INT8 量化与溢出模式控制；dataflow_layers.md（`ops/ascendc/guides/regbase/`），支持 MemBase 到 RegBase 的分层边界与交接规则。
- RegTensor 驻留计算链的展开写法见[中间结果驻留 RegTensor 的计算链](../../implementation/compute/regtensor-resident-compute-chains.md)。
- LocalMemBar 的使用上下文限制见 [LocalMemBar 上下文与 507035](../../debugging/runtime-faults/err-507035-localmembar-context.md)。
- RegBase VF 编译错误的修复顺序见 [RegBase VF 编译错误修复顺序](../../debugging/compile-errors/regbase-vf-compile-fix-order.md)。
- 移植前先判 UB 驻留量是否放得下见 [A3 到 A5 移植先判 UB 驻留量](diff-a3-950-ub-porting.md)。
