---
title: 非连续输入的 ST 构造：视图与存储分离，storageDims 传物理大小
summary: aclCreateTensor 的 viewShape/strides 描述逻辑视图，storageDims 描述物理缓冲区，两者只在连续时相等；误传逻辑 shape 时 slice 型用例在 GetWorkspaceSize 报 561103，transpose 型不触发。torch 侧先 .npu() 再 .t()，CPU 转置后 .npu() 物化成连续副本；构造后断言 is_contiguous 为假，防止覆盖度误报。
use_when:
  - GetWorkspaceSize 返回 561103，只有 stride 大于 1 的 slice 型用例失败而 transpose 型通过
  - 非连续用例静默通过，覆盖度报告显示非连续已覆盖，实际没有走过非连续路径
  - 脚手架只会建连续 tensor，要补用例驱动 aclnn 层 l0op::Contiguous 真实执行
platforms: [950]
exec_model: []
scope: [host]
tags: [domain/verification, symptom/oob, symptom/test-false-pass, mechanism/address-space, technique/guard-check, api/aclCreateTensor, error/561103]
status: stable
sources:
  - cannbot-knowledge@c3d47762cd9482933faf6f1787569cc8cd8891c2:ops/ascendc/runbooks/validations/st_noncontiguous_stride_view_construction.md
  - cannbot-knowledge@c3d47762cd9482933faf6f1787569cc8cd8891c2:ops/ascendc/runbooks/validations/561103_storagedims_physical_not_view_shape.md
  - cannbot-knowledge@c3d47762cd9482933faf6f1787569cc8cd8891c2:ops/ascendc/runbooks/validations/torch_st_noncontiguous_npu_then_transpose.md
  - cannbot-knowledge@c3d47762cd9482933faf6f1787569cc8cd8891c2:ops/ascendc/runbooks/validations/st_noncontiguous_padded_strides_tensor.md
---

# 非连续输入的 ST 构造：视图与存储分离，storageDims 传物理大小

## 适用条件

- aclnn 自定义算子 ST 的非连续输入用例构造，含 C++ 原生测试与 torch 接入测试两条路径。
- 实测在 Ascend950PR、CANN 9.1.0：转置视图用例矩阵（Mock 113/113、Real 115/115）、slice/transpose 的 561103 修复（Real 102/102）、padded 存储驱动 Contiguous、torch 侧 72/72。stride 视图语义属 aclnn 框架行为，跨平台按推断迁移。
- 不覆盖高维组合非连续（slice 叠 transpose）、负 stride、重叠视图（as_strided 类）；算子本体缺陷导致的 561103 另有根因，不适用本卡判别。

## 要点

**561103 的判别：物理缓冲区是否大于逻辑视图。** `aclCreateTensor` 的 storageDims 描述底层物理缓冲区的形状，GetWorkspaceSize 用它校验按 strides/offset 展开的全部访问是否落在声明存储内。误传逻辑 view shape 时：SLICE 型（逻辑 {1003}、strides {2}、物理 2006 元素）的最大访问偏移 (1003-1)×2=2004 超过声明的 1003，报 561103；TRANSPOSE 型（物理 1073 等于逻辑）不触发。手工核对用 `maxOffset = offset + Σ (dim_i - 1) × stride_i` 与 storageDims 总元素数比较。Mock 模式不调用真实校验，这类错误只在 Real 模式暴露，Mock 全绿不能说明描述符正确。修复：storageShape 统一传一维 `{物理元素数}`。

**三件套语义与两种构造形态。** viewDims/strides/offset 描述视图，storageDims 描述物理缓冲区；物理存储按 storageShape 整体分配，按视图元素数分配会越界。把 `shape.data(), shape.size()` 同时当 viewDims 和 storageDims 传，连续时恰好等价，非连续时静默埋雷。

| 形态 | 构造 | 适用 |
| --- | --- | --- |
| 转置视图 | 连续数据的 stride 交换两维，viewShape 同步交换，storageShape 取原始 shape | 框架最常见的用户态非连续（tensor.T）|
| padded 存储 | 数据存进 [rows, cols+PAD]，strides=[cols+PAD,1]，storageShape=[rows,cols+PAD] | 让 IsContiguous 判假，驱动 l0op::Contiguous 真实执行 |

padded 形态取 PAD=4 留对齐余量，填充 0 不参与计算；输出 tensor 保持连续创建，便于读回比对。把 view shape 改成存储 shape（[rows,cols+PAD]）来"制造非连续"是错的：那改变的是逻辑形状，算子会多算 PAD 列。

**golden 从物理存储 gather。** 非连续 golden 从发往设备的物理存储字节 decode 后按 stride gather 成逻辑连续再计算，保持 golden 输入与 kernel 输入一致；对 gather 前的数据直接算会引入量化加布局双重不一致。

```cpp
for (int64_t linear = 0; linear < total; linear++) {
    int64_t offset = 0;
    for (int64_t d = 0; d < rank; d++) offset += indices[d] * viewStrides[d];
    contiguous[linear] = storage[offset];
    /* row-major 递增 indices */
}
```

**torch 侧先 .npu() 再 .t()。** `.npu()` 把 CPU tensor（含非连续视图）物化为 device 上的连续副本：CPU 转置后 `.npu()` 得到的是连续 tensor，非连续性不跨设备保留；再补一次 `.t()` 只是把数据转回去，恰好恢复连续布局，用例完全失效且静默通过。正确写法 `x_npu = x_cpu.npu().t()`，golden 用 CPU 侧转置版本计算。

**构造后断言非连续。** 非连续用例必须断言构造结果 `is_contiguous()==False`，覆盖度报告的"非连续已覆盖"以该断言为准。用例矩阵同时保留"物理大于逻辑"（slice/stride 采样）与"物理等于逻辑"（transpose）两类模式，只有前者能暴露 storageDims 误传；只做 transpose 覆盖会漏掉这一整类描述符错误。

## 验证与边界

- 转置视图矩阵实测：新增 40 条（非连续 12、空 tensor 9、最小 shape 6、非对齐 9、最大元素数 4，覆盖 FP16/FP32/BF16），Mock 113/113、Real 115/115 通过；转置视图经框架 Contiguous 链路回读与 gather golden 全部匹配，可作构造正确性的旁证。
- 一维 `{物理元素数}` 的 storageShape 写法只在 1D SLICE 与 2D TRANSPOSE 上验证；非零 storageOffset、组合非连续视图未验证。GetWorkspaceSize 用 storageDims 校验的内部实现未读源码，机制链从修复前后行为反推。
- 转置形态覆盖 2D/3D；更高维、负 stride、重叠视图未构造未验证。
- 空 tensor 在 Real 模式快速 PASS 的语义依赖算子 L2 层确有空输入早退，无该路径的算子须实测。
- 该配方验证的是"非连续输入经框架 Contiguous 规整后进连续 kernel"的链路；算子自有非连续 kernel 路径启用后要用同一矩阵重新回归，避免用例全绿的覆盖错觉。

## 来源与关联

- 来源：st_noncontiguous_stride_view_construction.md（`ops/ascendc/runbooks/validations/`），支持转置视图构造、gather golden 与用例矩阵；561103_storagedims_physical_not_view_shape.md（同目录），支持 storageDims 语义与 561103 判别；torch_st_noncontiguous_npu_then_transpose.md（同目录），支持 torch 侧构造顺序与断言；st_noncontiguous_padded_strides_tensor.md（同目录），支持 padded 存储形态。
- 标量列表输入按目标 dtype 宽度序列化的姊妹问题见 [标量列表输入按目标 dtype 宽度逐元素序列化，宽类型源数组禁整块拷贝](st-list-input-serialization.md)。
- aclnn 直调路径的 stride 丢失与 AutoContiguous 声明见 [非连续输入的 stride 丢失与 AutoContiguous](../../debugging/host-and-tiling/err-561000-noncontiguous-stride.md)。
