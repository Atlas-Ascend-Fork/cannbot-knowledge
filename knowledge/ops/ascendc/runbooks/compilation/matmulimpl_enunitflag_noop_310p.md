---
type: "Runbook"
title: "MatmulImpl enUnitFlag=false 在 310P 上零效果"
description: "给 310P 的 MatmulImpl 传 enUnitFlag=false 的自定义 config，重编译后 device 二进制逐字节不变，配置字段未被消费。"
tags: [task.debugging, topic.compilation, topic.implementation.api_layer.high_level_api]
status: stable
sources:
  - resource: https://gitcode.com/cann/asc-devkit/blob/8746f7ced6cef47e3fd7abd64c0eb827e28e2b56/include/adv_api/matmul/matmul_intf.h
    role: constraint
  - resource: https://gitcode.com/cann/asc-devkit/blob/8746f7ced6cef47e3fd7abd64c0eb827e28e2b56/impl/adv_api/detail/matmul/utils/matmul_config_utils.h
    role: constraint
created_at: '2026-12-04T03:44:48Z'
updated_at: '2026-12-04T03:44:48Z'
platforms: ["310p"]
---

# MatmulImpl enUnitFlag=false 在 310P 上零效果

## 现象

在 55_OutlookAttention 的 310P（dav-m200 / `__NPU_ARCH__==2002`，CANN 9.0.0）优化中，`op_kernel/outlook_attention.cpp` 的 projection linear 使用 `MatmulImpl<GmA, GmBT, GmC, GmBias>`。自一致性诊断显示该 linear 的 C 输出会偶发丢失/混淆单个 64×64 C tile（详见 [固定权重 diag_race 定位卡](../validations/fixed_weight_diag_race_c_tile_localization.md)）。怀疑是 cube→vector 的 UnitFlag 握手 early-fire，于是按 `GetNormalConfig` 的签名构造了 `enUnitFlag=false` 的 config，并通过第 5 个模板参数送入 `MatmulImpl`：

```cpp
constexpr MatmulConfig OL_LINEAR_CFG = GetNormalConfig(
    false, false, false, BatchMode::BATCH_LESS_THAN_L1, true,
    IterateOrder::UNDEF, ScheduleType::INNER_PRODUCT, /*enUnitFlag=*/false);
...
MatmulImpl<GmA, GmBT, GmC, GmBias, OL_LINEAR_CFG> mm_;
```

`make -j8` 返回 `BUILD_EXIT:0`，构建日志明确显示 `op_kernel/outlook_attention.cpp` 的 precompile/m200_obj/preprocess 三个目标都重新编译、`device_aic.o` 重新生成、`ol_ext*.so` 重新链接；但产物的 sha256 仍是改动前的

```
0c241012cae244a8b68e14029816ec037d0cf0c509d8528a66a1d7d5dfa9cb10
```

即编译出的 device 代码逐字节相同。该配置对 310P 的这条 MatmulImpl 路径没有任何作用，不能用它来排除 UnitFlag 假设。

## 适用场景

- 工程形态：kernel 直调（自研 AscendC kernel + 高阶 Matmul API）。
- API 路径：`lib/matmul_intf.h` 的 `MatmulImpl<A,B,C,Bias,MM_CFG>`；`GetNormalConfig(..., enUnitFlag)`；`MatmulApiTiling` 的 host tiling。
- 验证过的平台与 CANN 版本：Ascend310P3（dav-m200 / `__NPU_ARCH__==2002`）+ CANN 9.0.0。
- 适用粒度：`operator_family`（凡在 310P 上用 MatmulImpl 并试图用 config 字段调 C 通路同步的算子）。
- 路线优先级：`banned`（把这个 knob 当修复手段是死路）。
- 明确不适用/未验证：其它 SoC、其它 CANN 版本是否同样忽略该字段未验证；`enUnitFlag=true`（默认）之外的取值在 A5/3510 上的行为未验证。

## 判别方法

1. 记录构建前后 `_kernel.so` 的 sha256。
2. 确认 kernel 源文件确实重新编译（构建日志里出现该 .cpp 的 precompile/m200_obj/preprocess 目标，且 `device_aic.o` mtime 更新）。
3. 若 sha256 仍相同，则说明该 config 字段没有进入生成的 device 代码；此时不要继续在这个 knob 上做消融，换配置维度（tiling、C 位置、输出通路）。

关键事实：`enUnitFlag` 在 CANN 9.0.0 的 `matmul_config_utils.h` 访问器中被读取，但“字段存在且被读取”不等于“在本平台的这条模板实例化路径上被消费”。本 trace 中 `.so` 重链接后逐字节相同，是判定 no-op 的直接证据。

## 尝试实现

```cpp
// 文件：op_kernel/outlook_attention.cpp（Build A1，未生效）
constexpr int32_t MT = 128;

// Projection-linear Matmul config: disable the hardware UnitFlag cube->vector
// handshake.  The intermittent single-C-tile corruption (diag_race: exactly one
// 64x64 C tile wrong, run-to-run different) is localized to ol_linear's output
// path; UnitFlag is the hardware L0C-ready handshake, so force the explicit
// cross-pipe path instead.
constexpr MatmulConfig OL_LINEAR_CFG = GetNormalConfig(
    false, false, false, BatchMode::BATCH_LESS_THAN_L1, true,
    IterateOrder::UNDEF, ScheduleType::INNER_PRODUCT, /*enUnitFlag=*/false);

class OlLinear {
public:
    // ...
private:
    MatmulImpl<GmA, GmBT, GmC, GmBias, OL_LINEAR_CFG> mm_;
};
```

## 预防

- 用二进制 hash 判定配置类改动是否真正生效，而不是只看“编译成功”。
- 对高阶 API 的每个 config 字段，先在最小 kernel 上做“改字段→二进制是否变化”的校验，再投入消融预算。
- 若字段无效，转向结构性方案（换 C 位置/换数据格式/换调度），不要反复调同一组 config。

## 系统信息

- 平台：Ascend310P3（dav-m200 / `__NPU_ARCH__==2002`），CANN 9.0.0。
- 复核头文件：CANN 9.0.0 的 `lib/matmul_intf.h`（`MatmulImpl` / `GetNormalConfig`）与 `matmul_config_utils.h`（`enUnitFlag` 访问器）。本结论固定在该版本；换 SDK 版本后需重新做“改字段→二进制 hash 是否变化”的校验。

## 验证信号

以下信号来自 55_OutlookAttention 在 310P 上的 A1 构建实验：agent 构造 `enUnitFlag=false` 的 config 后重编译，并对比改动前后的产物 hash。

- 改动前后 `ol_ext*.so` / `ol_kernel/_kernel.so` 的 sha256 均为 `0c241012cae244a8b68e14029816ec037d0cf0c509d8528a66a1d7d5dfa9cb10`，逐字节相同（来源平台：310p；证据等级：artifact_verified）。
- 构建日志显示 `op_kernel/outlook_attention.cpp` 在 precompile/m200_obj/preprocess 三个阶段均重新编译，`kernels_merge_obj_dir/device_aic.o` mtime 更新，`.so` 在 09:59:44 重新链接（来源平台：310p；证据等级：tool_observed）。

## 失效边界

- 只在 Ascend310P3（dav-m200）+ CANN 9.0.0 上实测；其它平台/版本可能真正消费该字段。
- 本卡只证明“该 knob 在本机这条路径上不可作为修复手段”，不证明 UnitFlag 本身无害；损坏是否与 UnitFlag 有关仍未验证。
- 未决项（优先）：用 `if constexpr`/模板实例化路径或反汇编确认 `enUnitFlag` 在 `__NPU_ARCH__==2002` 的 MatmulImpl 实例中为何没有改变代码生成；若确认该字段被编译期丢弃，应在配置层显式标注不可用。

## 坏实践

- 看到 struct 里有 `enUnitFlag` 字段就假定它对 310P 生效，并把消融结果解释成“UnitFlag 不是原因”。实际是“实验根本没改变代码”，结论无效。
- 只跑 `make` 看 `BUILD_EXIT:0` 就认为改动生效；必须比对产物 hash 或符号。
