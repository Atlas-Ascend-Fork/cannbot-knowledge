---
type: Runbook
title: CATLASS unit-flag 分支的 l0CEventList[0] 未初始化（initcheck 可检出）
description: arch22 上 CATLASS BlockMmadTla 在 unit-flag 分支不初始化 l0CEventList[0]，主循环却用它在 MTE1_M 上 Set/Wait。mssanitizer initcheck 在 S=96 报 48 条候选，算子侧用 UnitFlagEventInitBlock 置 0 后为 0；只加初始化没有消除 2026-11-24 一次 C soak 的偶发不一致。
tags:
- task.debugging
- topic.implementation.synchronization
- topic.programming_model.execution_unit.cube
- topic.precision
status: stable
sources:
- resource: https://gitcode.com/Ascend/flashinfer-ascend/merge_requests/174
  role: evidence
- resource: https://gitcode.com/Ascend/flashinfer-ascend/blob/33ed4c963910527df4b5a4111a9715e46ef0f405/csrc/kernels/models/deepseek_v4_1/mla_epilogue_a3/op_kernel/arch22/mla_epilogue_catlass_unit_flag_event_fix.h
  role: implementation
- resource: https://gitcode.com/Ascend/flashinfer-ascend/blob/33ed4c963910527df4b5a4111a9715e46ef0f405/csrc/kernels/models/deepseek_v4_1/mla_epilogue_a3/op_kernel/arch22/mla_epilogue_gemm.h
  role: implementation
- resource: https://gitcode.com/Ascend/flashinfer-ascend/blob/33ed4c963910527df4b5a4111a9715e46ef0f405/csrc/kernels/models/deepseek_v4_1/mla_epilogue_a3/op_kernel/arch22/mla_epilogue_gemm_large.h
  role: implementation
- resource: https://gitcode.com/cann/cannbot-knowledge/issues/209
  role: evidence
created_at: '2026-12-24T12:20:00Z'
updated_at: '2026-12-25T07:02:42Z'
platforms:
- a3
---

# CATLASS unit-flag 分支的 l0CEventList[0] 未初始化（initcheck 可检出）

## 适用场景

arch22 上使用 CATLASS `BlockMmadTla` unit-flag 模式的 MIX kernel，用 mssanitizer initcheck 排查偶发错，或要在不改 CATLASS 源码的前提下消除 unit-flag 分支的未初始化读取时使用。

## 症状

- mssanitizer initcheck 报告 unit-flag 分支读取未初始化的事件 ID：MlaEpilogue 在 S=96 上报 48 条候选。
- 这类读取与"多数调用正常、少数调用局部数据错误"相容，但本项目没有单独证明它就是偶发错的根因，见"失效边界"。

## 触发条件

`MmadPingpong` 的 `ENABLE_UNIT_FLAG=true`。MlaEpilogue 的实参是 `MmadPingpong<AtlasA2, true, false, 1, false, 2, 2, 3, 2>`，即 unit-flag 开、`L0C_STAGES=1`、L1 常驻关。

## 根因

CATLASS `block_mmad_pingpong_tla.hpp` 的构造函数只在 `!ENABLE_UNIT_FLAG` 分支给 `l0CEventList[i]` 赋值并 `SetFlag<FIX_M>`；unit-flag 分支只设 `l0CTensorList[0]`。数组成员声明 `int32_t l0CEventList[L0C_STAGES];` 没有默认初始化，而主循环无条件用它做 `SetFlag/WaitFlag<MTE1_M>(l0CEventList[l0CListId])`。

审计用的 CATLASS v2.2.0（固定提交 `6c0a3242b2effd861ac91aab1999f2226b643614`）里，对应位置是构造函数第 221–229 行、主循环第 520–530 行、成员声明第 609 行。固定提交 `33ed4c96` 的 `mla_epilogue_catlass_unit_flag_event_fix.h` 第 18–20 行注释记录了同一结论。

## 修复

不改 CATLASS 源码，在算子侧包一层：构造 Block 时把 `l0CEventList[0]` 置 0。`mla_epilogue_catlass_unit_flag_event_fix.h` 第 21–30 行（固定提交 `33ed4c96`）：

```cpp
template <class Base>
class UnitFlagEventInitBlock : public Base {
public:
    __aicore__ inline explicit UnitFlagEventInitBlock(Catlass::Arch::Resource<Catlass::Arch::AtlasA2>& resource)
        : Base(resource)
    {
        static_assert(Base::ENABLE_UNIT_FLAG, "wrapper is only for CATLASS unit-flag mode");
        this->l0CEventList[0] = 0;
    }
};
```

所有构造 Block 的位置都换成这个包装：`mla_epilogue_gemm.h` 第 102、113、175 行，`mla_epilogue_gemm_large.h` 第 226、241、305、334 行。

## 验证信号

- （来源平台：Ascend 910_9382；证据等级：tool_observed）官方 OPC `-g -sanitizer` 构建的 initcheck：S=96 的未初始化候选 48 → 0，报告 "No error detected"，同构建数值正常。
- （来源平台：Ascend 910_9382；证据等级：artifact_verified）非插桩候选：真实 ST L0 6/6 通过；S=1/96/97/100/168/480/481/16385 八个形状各 5 次，输出与基线逐位一致。
- （来源平台：Ascend 910_9382；证据等级：artifact_verified）最终版本整体回归：官方数值 7 项、图捕获 10 项通过；2000 轮图重放与普通调用交错（16000 次重放 + 16000 次普通调用）0 不一致。

## 失效边界

- 只加初始化没有消除 2026-11-24 一次 G1-only C soak 的偶发不一致：探针在第 8 次调用仍复现（10132 个元素与参考不符）。之后没有再做同一 soak 的对照，归档里没有它被单独消除的记录；不要把这张卡当作"偶发错的已证明根因"。
- 证据来自 Atlas A3（Ascend 910_9382，arch22）上使用 CATLASS 的 MlaEpilogue；A2 共用 arch22 源码。
- 双 L0C 累加器与 unit-flag 有兼容性冲突，不要在同一 kernel 内叠加。
- 包装只处理 `L0C_STAGES=1`；stage 数更多时要按 stage 逐个初始化。

## 相关知识

- [CATLASS unit-flag 析构不等待 FIX 写出：核退出前排空流水](catlass_unit_flag_fix_not_drained_before_exit.md)：同一 unit-flag 模式的另一个问题。
- [第二次 launch 卡死时排查 event 配平](event_credit_not_balanced_second_launch_hang.md)
