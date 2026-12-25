---
title: 纯搬运 kernel 的桥接：UB 到 UB 直拷不可用，GM 到 GM 无重载
summary: 纯搬运算子的 CopyIn 与 CopyOut 之间要有向量操作维持流水同步，用 Adds 加 0 做无操作桥，fp16/bf16 经 fp32 Cast 往返；DataCopy 与 DataCopyPad 的全部重载至少一侧是 LocalTensor，GM 到 GM 整段拷贝只能经 UB 分块中转。
use_when:
  - 实现 cat、split、pad、repeat、permute 这类纯搬运算子，CopyIn 之后想直接写 CopyOut
  - 设计里写了 GM 到 GM 的 DataCopyPad，实现时找不到能编译的重载
  - 打算用带 DataCopyExtParams 的 DataCopyPad 形态做 UB 到 UB 拷贝探针
platforms: [950]
exec_model: [simd]
scope: [kernel]
tags: [domain/data-movement, domain/synchronization, symptom/compile-error, symptom/wrong-result, mechanism/pipe-dependency, mechanism/address-space, technique/batch-copy, api/Adds, api/DataCopyPad, api/TQueBind, api/PipeBarrier]
status: stable
sources:
  - cannbot-knowledge@c3d47762cd9482933faf6f1787569cc8cd8891c2:ops/ascendc/runbooks/compilation/datacopy_no_gm_to_gm_overload_ub_staging.md
  - cannbot-knowledge@c3d47762cd9482933faf6f1787569cc8cd8891c2:ops/ascendc/optimizations/ol_37_data_movement_vecin_vecout_bridge.md
---

# 纯搬运 kernel 的桥接：UB 到 UB 直拷不可用，GM 到 GM 无重载

## 适用条件

- 写 cat、split、pad、repeat、permute 等纯搬运 kernel，或在 kernel 内做输出初始化、workspace 中转一类的 GM 整段拷贝时使用。
- 重载面结论在 Ascend 950（arch35）与 CANN 9.1.0 上经头文件 grep 核对加全量编译验证；其他 CANN 版本的重载面未核对。Adds 桥接模式来自纯搬运算子的优化实践沉淀，来源未附平台、版本与性能数字。
- 不覆盖框架层拷贝（aclrtMemcpy、L2 层 Tensor 拷贝）；单元素 GM 读写用 GetValue/SetValue 是另一条路线。

## 要点

**GM 到 GM 形态不存在。** `DataCopyPad` 与 `DataCopy` 是 MTE2（GM→UB）与 MTE3（UB→GM）搬运指令的封装，语义上就以 UB 为一级中转。对 `kernel_operator_data_copy_intf.h` 的重载逐条核对：全部重载至少一侧是 LocalTensor，没有任何 (GlobalTensor, GlobalTensor) 组合。API 文档里宽松的 "(dst, src)" 描述与设计文档里标注"已验证"的 GM→GM DataCopyPad 都不能当作存在依据，实现前先 `grep -n "void DataCopyPad" <intf 头文件>` 核对重载签名。

**GM 整段拷贝走 UB 分块中转。** 暂存用 `TBuf` 不用 TQue：拷贝没有队列语义，不需要 Alloc/EnQue/DeQue 配对。按固定字节分块循环，MTE2 进、屏障、MTE3 出：

```cpp
constexpr uint32_t COPY_TILE_BYTES = 32U * 1024U;
DataCopyExtParams copyParams;
copyParams.blockCount = 1;
copyParams.srcStride = 0;
copyParams.dstStride = 0;
DataCopyPadExtParams<D_T_DATA> padParams{false, 0, 0, 0};
for (int64_t off = start; off < end; off += copyTileNum_) {
    int64_t cur = off + copyTileNum_;
    if (cur > end) { cur = end; }
    copyParams.blockLen = static_cast<uint32_t>((cur - off) * sizeof(D_T_DATA));
    DataCopyPad(copyLocal, dataGm_[off], copyParams, padParams);  // GM→UB，MTE2
    PipeBarrier<PIPE_MTE2>();
    DataCopyPad(yGm_[off], copyLocal, copyParams);                // UB→GM，MTE3
}
```

MTE3 读 copyLocal 前必须确保 MTE2 写完成，屏障不能省。UB 暂存预算要进 tiling：可用 UB 减系统保留、减 copyBuf，后续 tile 尺寸随之收紧；多核按核均分每核拷贝量后结构不变。

**VECIN 与 VECOUT 之间要有桥。** 纯搬运 kernel 的 GM→UB 与 UB→GM 之间没有向量操作时，流水同步无从建立。规范禁止 UB 到 UB 直拷 `DataCopy`，且实测它对源地址有 32B 对齐要求，非对齐源直接硬件 fault。桥接写法：

```cpp
Adds(out, data, (T)0, cs);              // 无操作桥，fp32 直接用
// fp16/bf16：Cast 到 fp32 → Adds 加 0 → Cast 回，无损往返
```

带 `DataCopyExtParams` 的 `DataCopyPad` 形态没有 UB→UB 重载，编译直接报 `no matching function for call to 'DataCopyPad'`；UB 到 UB 的探针拷贝用 `Adds` 加 0 最稳（对任意元素数可用）。更高效的替代是 TQueBind，省掉 Adds 桥的开销，见[UB 复用](../memory-layout/ub-tquebind-shared-scratch.md)。

**采用中转骨架前先验证写回有效。** 后续上板观测到：该 GM→UB→GM 骨架的 UB→GM 段（MTE3、DataCopyExtParams 形态）存在写入静默失效，最终 Phase1 与 Phase2 改用 GetValue/SetValue 标量通路；GM→UB 段实测正常。落地这套骨架时先跑一条最小用例确认 GM 写回真的落盘，再扩展，判别与替代通路见 [arch35 上 UB 到 GM 的 DataCopyExtParams 写入静默失效](../../debugging/runtime-faults/ub-gm-datacopyextparams-fail.md)。另外分块循环里"上一轮 MTE3 读 copyLocal、下一轮 MTE2 重写 copyLocal"之间没有显式屏障，依赖 MTE 指令队列保序，上板前补齐口径。

## 验证与边界

- 重载核对与编译验证是实测：DataCopyPad 全部重载为 MTE2（Local←Global）、MTE3（Global←Local）、UB↔UB 三类；DataCopy 的全部 GlobalTensor 目的重载源都是 LocalTensor；替换后全量编译 0 error 0 warning（950，CANN 9.1.0）。
- UB→GM 段写入静默失效是同一实验后续上板的行为级观测，机制未定位；本卡的中转配方在编译级验证，未完成上板精度闭环。
- Adds 桥、fp16/bf16 的 Cast 往返与 TQueBind 替代来自优化实践沉淀，无性能数字；Use Adds 桥时若目的张量是输出队列张量有挂起反例，见[Adds 写输出队列张量挂起](../../debugging/runtime-faults/adds-output-queue-hangs.md)。
- 单核场景验证；多核路径推断可迁移。逐元素 GetValue/SetValue 做整段连续拷贝功能可行，但把批量 MTE 搬运退化成标量循环，只作正确性优先的退路。

## 来源与关联

- 来源：datacopy_no_gm_to_gm_overload_ub_staging.md（`ops/ascendc/runbooks/compilation/`），支持重载面核对、UB 分块中转配方与 UB→GM 写入静默失效的边界；ol_37_data_movement_vecin_vecout_bridge.md（`ops/ascendc/optimizations/`），支持 Adds 无操作桥接、fp16/bf16 的 Cast 往返与 TQueBind 替代。
- 搬运的 32B 对齐约束与 UB 到 UB 源对齐要求见 [DataCopy 与 DataCopyPad 的 32B 对齐陷阱](datacopy-32b-alignment-traps.md)。
- TQueBind 与缓冲复用的机制见 [UB 复用](../memory-layout/ub-tquebind-shared-scratch.md)。
