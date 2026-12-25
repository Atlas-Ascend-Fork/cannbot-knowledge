---
type: "Runbook"
title: ASCENDC_DUMP 默认开启的 UB 预留与全 UB 预算冲突（设备端同 PC trap）
description: 编译/校验通过但设备端多核同 PC trap（SC_ERR=0xffffffff、error 286）且无越界地址时，检查 kernel 是否引用 assert/printf/dump 调试头、tiling 是否按物理 UB 100% 预算；ASCENDC_DUMP 默认开启会为调试接口预留 UB（SIMD VF 每 AIV 核 2KB），与全 UB 假设冲突。生产需显式 -DASCENDC_DUMP=0 或扣减预留。
tags: [task.debugging, topic.memory, topic.compilation]
status: draft
sources: []
created_at: '2026-12-14T09:00:00Z'
updated_at: '2026-12-25T01:05:26Z'
platforms: ["950"]
---

# ASCENDC_DUMP 默认开启的 UB 预留与全 UB 预算冲突（设备端同 PC trap）

## 现象

融合算子（混合 AIC/AIV 组合核）执行时设备端确定性异常：

- 任务超时/失败，AIC/AIV 全部核（如 core 0~33）**同一 PC** 报错，`SC_ERR_INFO=0xffffffff`，AIVEC error code=286（trap instruction）
- **无 MTE 详细越界地址、无页错误 fault_va、无 SMMU fault**，`mte error: 0`
- 宿主侧异常 dump 解析失败（如 dump 头 magic 校验不匹配），因为 dump 区本身未被有效写入
- 8 卡 × 多轮稳定复现，排除随机硬件故障

这类"检查都通过、但设备端直接 trap"的外观，容易与地址越界混淆；但没有 fault_va 时，优先怀疑**编译配置与资源预算冲突**而非地址计算。

## 适用场景

- 工程形态：Ascend C kernel（含 SIMD/SIMD VF 场景）；kernel 或公共头引用 `utils/debug/asc_assert.h`、printf/dump 调试接口
- 资源配置：host tiling / `InitBuffer` 按**物理 UB 100%** 规划（未扣任何调试预留）
- 验证过的平台：Ascend 950（SIMD VF，调试接口预留 UB）；其他平台预留规格未验证
- 明确不适用：有明确 `fault_va` 的越界（走量值对账流程）；参数校验失败（tiling 层错误码）

## 根因

`ASCENDC_DUMP` 宏控制 assert/printf/asc_dump 等调试接口，**默认开启**（生产环境需显式关闭）。调试接口需要预留 UB：

- SIMD VF 场景：每个 AIV 核使用 2KB 预留 UB 临时保存调测数据，`assert`/`printf`/`asc_dump` 共享该空间
- 编译选项 `--cce-disable-asc-reserved-ubuf` 可关闭该预留（同时调试接口不可用）

当 kernel 引用了 assert 头（隐式引入调试接口）而 tiling 按"关闭 dump、全 UB 可用"规划时：

```
实际可用 = 物理 UB − 调试预留（如 2KB/核） < tiling 预算
→ UB 冲突/越界 → 设备端 trap
```

## 解决配方

规则：

1. 生产构建显式关闭：CMake `ascendc_compile_definitions(<target> PRIVATE ASCENDC_DUMP=0)` 或 `add_ops_compile_options(ALL OPTIONS -DASCENDC_DUMP=0)`
2. 或 tiling 为调试接口扣减 UB 预算（预留量按平台规格）
3. 或移除 kernel 中不用于生产的调试头/接口引用

对账步骤：

```bash
grep -rn "asc_assert.h\|kernel_operator_assert\|printf\|asc_dump" <op>/op_kernel/
grep -rn "ASCENDC_DUMP" <op>/ CMakeLists.txt
grep -rn "UB_SIZE\|ubSize\|TOTAL_UB" <op>/op_host/op_tiling/
```

## 预防

- tiling 声称"用满 UB"时，必须同时声明编译宏前提（`ASCENDC_DUMP=0`），在构建脚本中固化
- 调试接口用完即删或在生产构建中显式关闭；不要把"默认值"当作"关闭"

## 验证信号

- 对账成立：kernel 引用 assert/dump 头 + tiling UB 预算等于物理 UB + 构建未显式 `-DASCENDC_DUMP=0`（来源平台：950；证据等级：tool_observed）
- 关闭 `ASCENDC_DUMP` 后重建，同用例 trap 消失（或预留扣减后运行通过），即可确认冲突（来源平台：950；证据等级：tool_observed）
- 无 `fault_va` 且全核同 PC trap，与"排除了地址计算"相互印证（来源平台：950；证据等级：tool_observed）

## 失效边界

- 不同场景（SIMD / SIMD VF / SIMT）预留规格不同，2KB/核仅为 SIMD VF 场景说明
- 仅凭"引用了 assert 头"不能单独定罪，必须叠加 UB 预算 100% 与 trap 无 fault_va 两个条件
- 未在其他平台/版本复现时，不下"平台固定语义"结论

## 误诊

- 误诊为"kernel 越界地址计算错误"：无 fault_va、无 MTE 地址，PC 反汇编只会看到 trap 指令，查不到错误地址
- 误诊为"dump 机制自身 bug"：dump 头 magic 不匹配是结果（dump 区未有效写入），不是根因
- 误诊为"硬件故障"：8 卡多轮确定性复现，且关闭宏后消失，指向配置冲突而非硬件
