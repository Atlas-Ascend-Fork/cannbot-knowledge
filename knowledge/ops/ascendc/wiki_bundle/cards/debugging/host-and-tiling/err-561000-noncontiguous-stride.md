---
title: 非连续输入的处理层选择：AutoContiguous 声明、L2 Contiguous 与死代码边界
summary: 算子按连续布局实现而输入可能非连续时，OpDef 必须声明 AutoContiguous 或 IgnoreContiguous，否则带显式 strides 的输入被框架以 226808025 拒绝并升级 561000。aclnn 直调路径上 AutoContiguous 不自动生效，L2 层要显式 Contiguous 并加 IsContiguous 守卫；CANN 9.1.0 的 tiling 拿不到 stride，自有非连续 kernel 路径不可达。
use_when:
  - aclnn 报 errno[226808025] non-contiguous tensor, policy not configured，随后 561000
  - 非连续（transpose、slice、stride=2）用例失败且 MERE 在 0.1 量级，actual 等于按物理全量计算的结果
  - 移除 l0op::Contiguous 想让非连续直达 kernel 后，连续大张量用例挂起超时
  - 打包了非连续 TilingKey 分支，运行时却从未选中，非连续用例反而 PASS
platforms: [950]
exec_model: []
scope: [host]
tags: [domain/aclnn-integration, symptom/wrong-result, symptom/hang, mechanism/dma-stride, technique/guard-check, api/AutoContiguous, api/IgnoreContiguous, api/IsContiguous, api/GetInputStride, tool/acl, error/226808025, error/561000]
status: stable
sources:
  - cannbot-knowledge@c3d47762cd9482933faf6f1787569cc8cd8891c2:ops/ascendc/runbooks/compilation/aclnn_561000_autocontiguous.md
  - cannbot-knowledge@c3d47762cd9482933faf6f1787569cc8cd8891c2:ops/ascendc/runbooks/compilation/aclnn_unconditional_contiguous_large_tensor_hang.md
  - cannbot-knowledge@c3d47762cd9482933faf6f1787569cc8cd8891c2:ops/ascendc/runbooks/precision/aclnn_direct_path_stride_metadata_lost.md
  - cannbot-knowledge@c3d47762cd9482933faf6f1787569cc8cd8891c2:ops/ascendc/runbooks/precision/noncontig_tiling_no_stride_l2_contiguous.md
  - cannbot-knowledge@c3d47762cd9482933faf6f1787569cc8cd8891c2:ops/ascendc/runbooks/compilation/noncontig_tilingkey_dead_path_three_layers.md
---

# 非连续输入的处理层选择：AutoContiguous 声明、L2 Contiguous 与死代码边界

## 适用条件

- kernel 按连续布局实现（tiling 取物理元素数、kernel 连续读 GM）的 aclnn 自定义算子，输入可能以 transpose、slice 或显式 strides 传入。
- 全部结论在 Ascend950/950PR（arch35）、CANN 9.1.0 实测；a2/a3 未验证。更高 CANN 版本若 tiling 能拿到 stride，自有非连续路径的结论需重评。
- 不覆盖 GE 图模式下 AutoContiguous 与 stride API 的行为；广播维（stride=0）、负 stride 输入未验证。

## 要点

**第一步：Input 链上声明连续性策略，否则直接被拒。** kernel 假设连续布局时用 `.AutoContiguous()`，需要原始 strides 做 view 语义时用 `.IgnoreContiguous()`（后者未验证）。缺声明时，凡是经 `aclCreateTensor` 显式传了 strides 的输入都会被拒，即使 strides 本身是行主序连续的：

```
errno[226808025] ... Parameter self of the operator is a non-contiguous tensor.
A processing policy must be configured through the AutoContiguous() or IgnoreContiguous() API of the OpDef class.
errno[561000] ... Check NnopbaseExecutorUpdateAddr(executor, workspace, workspaceLen) failed
```

`AutoContiguous()` 是 OpParamDef（`this->Input("self")` 返回值）链尾的方法，写在算子类上编译报 `has no member named 'AutoContiguous'`。调整 UB headroom 对这个错误无效，别把它当缓冲问题查。

**第二步：aclnn 直调路径要 L2 显式 Contiguous。** 实测 op_def 的 AutoContiguous 声明作用于图编译路径，aclnn 直调路径不自动生效；ST 走直调时两者都保留最稳。L2 层写法：

```cpp
    const aclTensor* contiguousInput = l0op::Contiguous(input, uniqueExecutor.get());
    CHECK_RET(contiguousInput != nullptr, ACLNN_ERR_INNER_NULLPTR);
```

**Contiguous 的挂起反例：加 IsContiguous 守卫。** 对 TensorList 每个成员（含已连续张量）无条件调 l0op::Contiguous 时，4M 元素连续一维张量用例 600 秒超时（前 18 条 PASS、卡在该用例）。守卫让已连续张量零拷贝透传：

```cpp
    if (IsContiguous(xTensor)) {
        contiguousTensors[i] = xTensor;
    } else {
        contiguousTensors[i] = l0op::Contiguous(xTensor, uniqueExecutor.get());
    }
```

`IsContiguous` 在 opdev/tensor_view_utils.h，host 侧元数据检查。另一算子的对照观测是 l0op::Contiguous 对连续输入 no-op 直通、百条连续用例无性能异常，与挂起反例的行为差异说明不能依赖"内部会跳过"，调用形态（TensorList 与单张量）可能不同。细节：OP_CHECK_NULL 宏只接受两个参数，带日志的三参写法编译失败，要记日志改用 OP_CHECK。加非连续支持后必须跑大张量用例，小张量冒烟暴露不了搬运开销。

**自有非连续 kernel 路径在 CANN 9.1.0 不可达。** tiling 层拿不到输入 stride：`GetInputStride(0)` 返回未填充的 gert::Stride（GetDimNum()==0、全 0），直调路径 `GetDynamicInputStride` 对非连续张量也观察为 nullptr，OriginShape 与 StorageShape 同为物理 shape。框架有三层把输入连续化后送进 kernel：op_def 的 AutoContiguous、L2 的 l0op::Contiguous 加 ViewCopy、tiling 里可能硬编码的 `isContiguous = 1`。三层叠加时，打包进安装包的非连续 TilingKey binary 永远不被选中，是死代码；"三层同放加 tiling 动态判定"已实测失败回退（12 条非连续用例 MERE 0.09 到 0.20 全错）。立项前先按三层逐层 grep 核查，再确认 GetInputStride 是否返回有效数据；只改 tiling 的 isContiguous 无效，上层两层照拦。已验证的正确形态是保留框架连续化。

**失败画像与数值判别。** 非连续被当连续按 C-order 线性读时，元素排列错乱，MERE 在 0.1 量级，与 dtype 舍入问题（1e-3 到 1e-2）可分辨。1D stride=2（逻辑 [512]、物理 [1024]）的实测：golden=22.619326 是逻辑 512 元素的 L2 范数，actual=32.008255 与物理 1024 元素全量范数一致，说明 kernel 在按物理存储算。判别口诀：多轮 host 与 kernel 修复后 actual 一字不变，说明修改没到真正生效的层，先查输入描述（shape/stride）在框架内的传递路径，再改 kernel；代码注释（如"autogen 已处理 Contiguous"）不等于实测。

**验收陷阱。** 非连续输入用例 PASS 不构成自有非连续路径的覆盖证据，测到的可能是框架连续化路径的正确性；必须确认非连续 TilingKey binary 真被选中（tiling 日志或分支计数）。Mock 全过不代表通过：Mock 不经过 tiling 与 kernel，非连续路径必须 Real 模式验证。

## 验证与边界

- 连续性策略声明（Triu，ascend950、CANN 9.1.0）：声明前多个用例 226808025 加 561000，Input 链尾追加 AutoContiguous 后非连续 view 用例通过。
- L2 Contiguous 加 AutoContiguous 恢复（SwiGlu，950PR、CANN 9.1.0）：修复前 12 条非连续用例全错、103 条连续 PASS；恢复后 115/115，非连续用例 MERE 降到 8.24e-06 到 1.80e-04。
- IsContiguous 守卫（ForeachNorm，950PR、CANN 9.1.0）：4M 用例由 600 秒超时转 PASS（MERE=0.00e+00）；挂起机制（executor 内加入多余搬运）是推断，未直接观测。
- stride 不可得（ForeachNorm，950PR、CANN 9.1.0）：tiling 改逻辑 shape 加 TilingData 传 stride、改用 GetDynamicInputStride 两次修复后 actual 均一字不变；"GetDynamicInputStride 返回 nullptr"是行为观测推断，机制层原因未追到。
- IgnoreContiguous 路线、ndim>1 的部分非连续场景、l0op::Contiguous 的开销均未验证或未计量；死代码判定依据安装包 binary_info_config.json 的 simplifiedKey 与运行时选择记录。

## 来源与关联

- 来源：aclnn_561000_autocontiguous.md（`ops/ascendc/runbooks/compilation/`），支持连续性策略声明缺失的判别与 AutoContiguous 归属；aclnn_unconditional_contiguous_large_tensor_hang.md（同目录），支持无条件 Contiguous 的挂起反例与 IsContiguous 守卫；aclnn_direct_path_stride_metadata_lost.md（`ops/ascendc/runbooks/precision/`），支持 stride 丢失的数值判别与两次无效修复；noncontig_tiling_no_stride_l2_contiguous.md（同目录），支持 GetInputStride 空 Stride 观测与 L2 恢复配方；noncontig_tilingkey_dead_path_three_layers.md（`ops/ascendc/runbooks/compilation/`），支持三层拦载与死代码判别。
- 非连续用例的 ST 构造方法（物理与逻辑 shape、torch 侧先 npu 再转置）见 [非连续输入的 ST 构造](../../precision/verification/st-non-contiguous-tensor-construction.md)。
- 输出异常值的分层探针见 [输出垃圾值的分层探针](../diagnosis-methods/garbage-output-layered-probe-chain.md)。
