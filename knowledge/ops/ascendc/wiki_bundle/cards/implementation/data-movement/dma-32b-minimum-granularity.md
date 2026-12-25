---
title: 950 上 DMA 最小粒度 32B：单 float 标量静默不搬或报 507015
summary: 950 的 GM 与 UB 之间 DMA 引擎最小传输单元是 32B，fp32 即 8 个元素。单 float 用 DataCopy 静默不传输、UB 残留旧值，用 DataCopyPad 小 blockLen 报 507015；按 8 元素取整搬运而 GM 分配没按 32B 取整则越界读 Segfault。标量改 GetValue、SetValue 直读直写，数组的 count 与 GM 分配同步按 32B 取整。
use_when:
  - aclrtSynchronizeStream 返回 507015，搬的是单 float 标量或几字节短数组
  - 标量参与计算的输出像用了上一轮旧值，且无任何报错
  - 大 shape 用例 Segfault Exit 139，小 shape 正常，某一维不是 8 的倍数
  - 逐元素 DataCopyPad gather 跨步列，输出是 1.29e20 量级的垃圾值
platforms: [950]
exec_model: [simd]
scope: [host, kernel]
tags: [domain/data-movement, domain/migration, symptom/device-error, symptom/wrong-result, mechanism/platform-capability, mechanism/dma-alignment, api/DataCopy, api/DataCopyPad, api/GetValue, api/SetValue, api/GetData, error/507015]
status: stable
sources:
  - cannbot-knowledge@c3d47762cd9482933faf6f1787569cc8cd8891c2:ops/ascendc/runbooks/compilation/ascend950_dma_32b_minimum_block_granularity.md
---

# 950 上 DMA 最小粒度 32B：单 float 标量静默不搬或报 507015

## 适用条件

- kernel 内需要从 GM 读标量或短数组（fp32 单标量、非 8 倍长数组）并在 950 上运行时使用。结论在 Ascend950、CANN 1.0.0（202602）上以 fp32 实测；另一失效形态（逐元素 gather 垃圾值）在 Ascend950PR、CANN 9.2.0 上复现。
- a2、a3 未实测，块模型推断同源；采用前先在目标平台用单 float 的 DataCopy 复现一次 507015 确认。fp16 等其他 dtype 的块长按 `32 / sizeof(T)` 推导（fp16 为 16 个元素），未逐个实测。

## 要点

**判别：三种表现对应同一约束。** DMA 引擎以 32B 为最小传输粒度，小于一个块的请求不被支持，表现随写法不同：

| 写法 | 表现 |
| --- | --- |
| `DataCopy(dst, src, 1)` 搬单 float | 不报错但静默不传输，UB 残留上一轮旧值，下游用旧值算出错结果 |
| `DataCopyPad` 配 blockLen=4 或 blockLen=32 对 4B 标量 tensor | `aclrtSynchronizeStream` 返回 ACL error 507015，用例 FAILED (execution error) |
| `DataCopyPad` 配 isPad=true、rightPadding=7 对 4B 标量 | 同样 507015 |
| 逐元素 `DataCopyPad`（blockLen=2B 或 4B）gather 跨步列 | 输出为量级混乱的垃圾值（fp16、bf16、fp32 都命中） |
| count 取整到 8 的倍数但 GM 分配没取整 | 越界读出分配之外的字节，大 shape Segfault（Exit 139） |

数组越界的判别：入口打印各 GM 缓冲字节数，与 kernel 内 `alignedCount * sizeof(T)` 比对，取整后字节数大于实际分配即为越界读。实测例：M=65 的 fp32 缓冲 260B，取整到 72 个元素是 288B，越界读 28B。

**标量走标量通路，不走 DMA。** 单 float 输入用 `GlobalTensor::GetValue(offset)` 直读（标量加载，不经 MTE），写回用 `SetValue(offset, val)`。换原语时注意同步：SetValue 走 S 流水线，EnQue、DeQue 只同步 MTE 侧，后续 V 流水线（如 Axpy）读同一 UB 前要显式 `PipeBarrier<PIPE_ALL>()` 再 EnQue，漏掉这一步是新写法的伴生坑。实测：逐元素 DMA 改成 GetValue 加 SetValue 加 S 到 V 屏障后，stride 大于 1 的用例全部转通过（MERE 从 8.06 量级降到 2.38e-07，同轮 dilation 用例不动保持通过，归因唯一）。

**数组按块取整，GM 分配同步取整。** 数组用 DataCopy，count 取 `alignedCount = (count + 8 - 1) / 8 * 8`（fp32），同时 host 侧 GM 分配字节数按 32B 取整（不小于 32 且 32 对齐）。只改 kernel 侧不改分配就是越界读。尾块的显式补齐方向是 DataCopyPad 配 isPad 与 rightPadding，但要注意分配本身必须容纳补齐后的读取范围：对 4B 分配加 rightPadding=7 实测仍报 507015。

**别用这两条路读标量。** tiling 上下文里 `GetData<float>()` 返回的是设备指针而非标量值，解引用直接 Segfault；`aclrtMemcpy` 在 device kernel 内不可用，编译失败。

**编译过、跑不对时先排除旧二进制。** 本平台存在 kernel binary 缓存，源码改动可能不生效；改动里加一个 PRINTF 可顺带验证新代码路径真的在跑。

## 验证与边界

- 三种 DMA 失败表现（静默不搬、507015、取整越界 Segfault）在 Ascend950、CANN 1.0.0（202602）fp32 上实测；标量换 GetValue 写法后小 shape 用例运行成功。
- 逐元素 gather 垃圾值形态与 GetValue 修复在 Ascend950PR、CANN 9.2.0 上板实测：修复后全量 53 用例通过 49，剩余 4 条与 strided 无关。
- "blockLen 小于 32B 行为未定义、最小传输单元 32B"是机制推断，A/B 证据只证明该原语在此粒度不可用；32B 对齐的块状 gather（把跨步列凑成不小于 32B 的段搬）能否恢复 DMA 路径未验证。
- 大 shape 的最终挂起（逐元素 SetValue 写慢、屏障问题还是多核协同）未定位，本卡只覆盖搬运写法本身。
- a2、a3 与其他 dtype 未实测，迁移前先复现确认。

## 来源与关联

- 来源：ascend950_dma_32b_minimum_block_granularity.md（`ops/ascendc/runbooks/compilation/`），支持三种失效表现、标量与数组的正确写法及全部实测数字。
- 507015 的 plog 定位与初判顺序见 [507035 向量核异常排查](../../debugging/runtime-faults/err-507035-plog-triage.md)。
- 310P 没有 DataCopyPad 时的替代决策见 [310P 没有 DataCopyPad：按四分支换写法，ragged 尾巴在核内补齐](datacopypad-fallback-replacement.md)。
- 旧二进制缓存的排查见 [增量构建沿用旧二进制](../../environment/build-and-package/stale-kernel-binary-after-rebuild.md)。
