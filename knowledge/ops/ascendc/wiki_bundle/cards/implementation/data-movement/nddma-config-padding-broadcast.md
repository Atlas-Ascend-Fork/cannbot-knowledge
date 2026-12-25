---
title: NDDMA 尾轴要显式右填充，最内层 srcStride=0 不广播而是连读
summary: 950 上 NDDMA 搬非 32B 对齐尾轴要显式设 NdDmaConfig 右填充，且只有 loop0 的填充进硬件指令，UB 到 GM 回写用 DataCopyPad 按字节给长度。随路广播时最内层 srcStride=0 不会被硬件当成广播，而是按 stride=1 连读 GM 造成越界或错位；含广播维的输入不要改成 1D 拷贝循环。
use_when:
  - NDDMA 转置或广播用例报 DYN_COMPILE_FAILURE，尾轴字节数不是 32 的倍数
  - 广播输入只有首个元素正确其余错值，最内层维 shape 为 1
  - plog 出现 errcode:(263, 82)，报文含 GM address exceeds 48 bits
  - 打算把 NDDMA 随路广播 CopyIn 改写成逐行 1D DataCopy 循环
platforms: [950]
exec_model: [simd]
scope: [kernel]
tags: [domain/data-movement, symptom/compile-error, symptom/wrong-result, mechanism/dma-stride, mechanism/dma-alignment, api/DataCopy, api/DataCopyPad, api/DataCopyExtParams, api/NdDmaConfig, api/MultiCopyLoopInfo, error/263, error/82]
status: stable
sources:
  - cannbot-knowledge@c3d47762cd9482933faf6f1787569cc8cd8891c2:ops/ascendc/runbooks/compilation/nddma_nddmaconfig_datacopypad.md
  - cannbot-knowledge@c3d47762cd9482933faf6f1787569cc8cd8891c2:ops/ascendc/runbooks/precision/nddma_srcstride_0.md
  - cannbot-knowledge@c3d47762cd9482933faf6f1787569cc8cd8891c2:ops/ascendc/runbooks/compilation/errcode_263_82_nddma_broadcast_1d_loop_banned.md
---

# NDDMA 尾轴要显式右填充，最内层 srcStride=0 不广播而是连读

## 适用条件

- 950（arch3510）上用 NDDMA（`DataCopy<T, dim, NdDmaConfig>` 配 MultiCopyParams）做 GM 到 UB 的多维搬运，且尾轴非 32B 对齐或输入需要随路广播时使用。CANN 9.1.0 上实测。
- 尾轴填充的三层语义读自 CANN 9.1.0 的 arch35 实现头与接口头（kernel_struct_data_copy.h、kernel_operator_data_copy_impl.h），属代码契约；按它补 loopRpSize 加 DataCopyPad 回写的修复没有闭环，改完先上板。
- a2、a3 未实测，同构语义按推断对待。不覆盖尾轴已 32B 对齐的常规搬运，也不覆盖 elewise（无广播）路径。

## 要点

**非对齐尾轴先查 padding。** 尾轴字节数 `D0 * sizeof(T)` 不是 32 的倍数时，动态编译验证报 `STATUS: FAIL` 加 `DYN_PERF: DYN_COMPILE_FAILURE`、`DYN_GOLD: DYN_COMPILE_FAILURE`，而对齐尾轴用例编译通过。默认配置 kDefaultNdDmaConfig 的 loopLpSize、loopRpSize 是 unsetPad（0xffff），硬件不会自动补齐。判别式：尾轴是 MultiCopyLoopInfo 索引 [0]（最内层），`D0 * sizeof(T) % 32 != 0` 且没设填充即命中。

处理按三层语义（读自 arch35 实现头）：

1. `NdDmaConfig.loopLpSize`、`loopRpSize` 是所有维度统一的左右填充，非 unsetPad 时覆盖 MultiCopyLoopInfo 逐维的 `loopLpSize[i]`、`loopRpSize[i]`。
2. 只有 loop0 的填充进硬件指令（loop0LeftPadSize、loop0RightPadSize 直传 `nddma_out_to_ub_b8/b16/b32`），loop1 到 4 的填充只压缩进一个 padCount。尾轴即 loop0，是填充唯一真正生效的维度，在外层维上设不起作用。
3. 设右填充 rp 后，硬件每次 loop0 迭代向 UB 写 D0+rp 个元素补到 32B 边界，UB 内的 loopDstStride[0] 要按补齐后的宽度算；回写 GM 用 `DataCopyPad` 配 `DataCopyExtParams`，blockLen 按字节填 `D0 * sizeof(T)`，srcGap 填补齐元素数。普通 DataCopy 的 `DataCopyParams.blockLen` 以 32B 块为单位（实现里 `burstLen = blockLen * ONE_BLK_SIZE`，ONE_BLK_SIZE 为 32），表达不了不足 32B 的长度，硬填会截断或越界。

反例：尾轴已 32B 对齐时设 loopRpSize 会向 UB 注入垃圾 0 元素污染数据。

**广播输入先查最内层 srcStride。** NDDMA 的最内层维（nd=0）不支持 srcStride=0：需要广播时硬件不会重复读同一元素，而是按 stride=1 连读 GM。标量 `mask=[1]` 广播到 [N] 时表现为 1 个正确加 7 个错值，唯一正确位置对应 gmMask[0]；`mask=[449,1,1]` 时 224/512 不匹配，相邻内存是合法数据时表现为读错位置而非越界垃圾。外层维的 srcStride=0 不受影响：`mask=[1,3]`（广播在外层 nd=1）的用例通过。

判别三步：打印或断言 `loopSrcStride[0]`，为 0 即命中；把 shape 从 [1] 改成 [N] 消除最内层广播，同一用例转通过即确认是搬运问题而非逻辑错。修复方向：loopSize[0] 设 1，循环多次 DataCopy 填充广播数据，实测修复后用例通过率从 342/604 升到 560/604。

**别用 1D 拷贝循环替代随路广播。** 1D 循环的隐含假设是切分轴以内的元素在 GM 连续、只有切分轴方向要跳 stride。inner 范围内含 stride=0 的广播维时假设不成立：grad `[1,16,1,56]`（切分轴为 1）的 inner 范围是 56×56=3136，但 d2 是广播维，真实连续数据只有 16×56=896 个，按 3136 连读越过张量实际数据，大面积错值并触发 `errcode:(263, 82)`（The address for scalar to use is unaligned or out of bounds，GM 地址超过 48 位）。逐行 DataCopyPad 循环让 507035 从 9 条增到 21 条；对齐走 1D DataCopy、未对齐回退 NDDMA 的混合方案只有 29/48；回退成 NDDMA 随路广播后同一 tiling 立即恢复全过。自检判别式：NDDMA 覆盖维内存在 size=1 的维，一律用随路广播。

**先证伪假设再改搬运。** 上面那轮 1D 改写建立在"loopSrcStride 有 240 上限"的未验证假设上，同批一个外层 stride 为 3136 的用例能通过，直接证伪了它。改搬运方案前先做这类最小对照。

## 验证与边界

- 三个现象都在 950、CANN 9.1.0 实测：masked_fill 广播用例修复前后 342/604 到 560/604；softplus_v2_grad 的多维广播用例回退 NDDMA 后同一 tiling 恢复 9/9；errcode (263, 82) 的报文取自 plog 原文。
- 尾轴填充修复没有端到端闭环（DYN_COMPILE_FAILURE 链在该来源未解），三层语义是对实现头与接口头的读取判读；据此改写后先在动态编译验证与非对齐用例上确认。
- "最内层 srcStride=0 不支持"是硬件限制还是未写进文档的 API 约束没有官方说明，换 CANN 版本先复验。
- 纯标量 mask [1] 且 actualRank 大于 5 时，还要配合外层循环计数（nddmaOuterIters_）修复，两者独立但常同时触发。
- 1D DataCopyPad 循环在一个无广播用例上也出过错值，机制未查清（怀疑 MTE2 方向的 LocalTensor 偏移或 DataCopyPadExtParams 默认值问题，未验证）；纯连续输入的 1D 拷贝不受本卡结论限制。
- a2、a3 未实测，arch35 的填充契约在其他架构实现中同构存在属推断。

## 来源与关联

- 来源：nddma_nddmaconfig_datacopypad.md（`ops/ascendc/runbooks/compilation/`），支持尾轴填充的三层语义与 DataCopyPad 字节粒度回写。nddma_srcstride_0.md（`ops/ascendc/runbooks/precision/`），支持最内层 srcStride=0 的判别信号与修复方向。errcode_263_82_nddma_broadcast_1d_loop_banned.md（同目录），支持 1D 循环替代随路广播的失败边界。
- NDDMA 与 burst 引擎的选型对照见 [NDDMA MultiCopy 与 burst 引擎的选型](nddma-vs-burst-engine-substitution.md)。
- errcode 263、82 的完整语义与 plog 定位方法见 [507035 向量核异常排查](../../debugging/runtime-faults/err-507035-plog-triage.md)。
- 310P 没有 DataCopyPad 时的替代写法见 [310P 没有 DataCopyPad：按四分支换写法，ragged 尾巴在核内补齐](datacopypad-fallback-replacement.md)。
