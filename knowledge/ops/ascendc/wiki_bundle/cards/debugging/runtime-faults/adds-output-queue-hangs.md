---
title: Adds 以输出队列张量为目标时 kernel 挂起，先落 TBuf 再拷出
summary: 构建 SUCCESS 但首用例超时无输出时，若计算链里有 Adds（标量加）直接写 TQue AllocTensor 得到的输出张量，先换目标试试：同一目标下 Muls、Abs 正常，同一指令写 TBuf 正常，只有 Adds 写输出队列张量挂起。规避写法是 Adds 先写 TBuf，再用向量指令拷出到输出张量。
use_when:
  - 构建 SUCCESS，首用例无输出、shell 超时，kernel 无任何报错与日志
  - 计算链最后一步是 Adds(yLocal, src, scalar)，yLocal 来自 queOut 的 AllocTensor
  - 换成 Muls 或把目的改成 TBuf 后同样代码就能跑完
platforms: [950]
exec_model: [simd]
scope: [kernel]
tags: [domain/compute-vector, domain/synchronization, symptom/hang, mechanism/deadlock, technique/ab-compare, api/Adds, api/Muls, api/AllocTensor]
status: stable
sources:
  - cannbot-knowledge@c3d47762cd9482933faf6f1787569cc8cd8891c2:ops/ascendc/runbooks/compilation/adds_dst_output_queue_tensor_hang.md
---

# Adds 以输出队列张量为目标时 kernel 挂起，先落 TBuf 再拷出

## 适用条件

- Ascend C 标准 API 的计算链（TQue 输入输出加 TBuf 中间量）里，`Adds(dst, src, scalar, count)` 以 `queOut.template AllocTensor<T>()` 得到的输出张量为目标时 kernel 挂起。现象是构建成功、首用例无输出、外层超时，无报错也无日志。
- 实测平台：Ascend 950，CANN 9.0.0-beta.2，fp32 逐指令二分矩阵验证。该结论绑定这一实测环境，其他 CANN 版本与平台未验证，不要直接搬用。
- 机制未定位，本卡是规避路线而非根因修复；根因有官方结论后应以官方说明为准。

## 要点

**先跑指令 × 目标的最小对照矩阵。** 挂起无日志可查，按下面矩阵各跑一轮（构建 SUCCESS 加首用例超时即挂起）：

| 指令 | dst=TBuf | dst=输出队列张量 |
| --- | --- | --- |
| `Muls`（标量乘） | 正常 | 正常 |
| `Abs`（向量） | 正常 | 正常 |
| `Adds`（标量加） | 正常 | 挂起 |

判别式是"指令 × 目标缓冲类别"的组合：不要把它泛化成"输出队列不可写"（Muls、Abs 写输出张量正常），也不要泛化成"标量指令不可用"（Adds 写 TBuf 正常）。自读自写的 RAW 假设先排除：`Adds(yLocal, t, scalar)` 用独立 TBuf 作源同样挂起，与别名无关。

**规避写法：Adds 先落 TBuf，再用向量指令拷出。**

```cpp
auto t2 = bufOnes.Get<T>();                 // TBuf 中转
AscendC::Adds(t2, t, T(-2.0f), c);          // 标量加写 TBuf
AscendC::Abs(yLocal, t2, c);                // 向量指令拷出到输出张量
```

拷出指令按语义选：源恒非负时 `Abs` 是零代价搬运；需要保号时用 `Muls(yLocal, t2, T(1.0f), c)` 恒等乘。带 NaN 语义的数据注意 `Abs` 会改符号，`Muls(1.0)` 保号。代价是多一次向量读改写，未测量，直觉可忽略。定位完成后确认把临时对照分支清理掉。

**同型风险未枚举。** 只验证了 Muls、Abs、Adds 对 TBuf 与输出队列张量的组合；`Subs` 等其他标量指令写输出队列张量的行为未验证，遇到同形态挂起时先按同一矩阵做对照再下结论。

## 验证与边界

- 矩阵各组合与修复后的数值正确性均为 ascend950、CANN 9.0.0-beta.2 的实测（14 用例全部完成的运行值与 |x|×0.5−2.0 的数值核对），逐指令二分每轮构建成功。
- 挂起的机制（指令发射或队列事件层面）未定位，无 plog 细化信息；"规避写法在别的 CANN 版本同样有效"未验证。
- 版本边界：结论来自 9.0.0-beta.2，升级后该约束可能已消除或形态变化，复现时先重跑对照矩阵确认仍然成立。
- VF（regbase）路径的 Adds 受另外的约束（hoisted 要求），与本卡的队列目标问题无关。

## 来源与关联

- 来源：adds_dst_output_queue_tensor_hang.md（`ops/ascendc/runbooks/compilation/`），支持对照矩阵、规避写法与全部验证信号。
- TQue 的 AllocTensor 作临时分配、DeQue 后不释放导致的另一类挂死见 [AllocTensor 临时分配与队列复用陷阱](tque-alloc-without-free-hangs.md)。
- TBuf 流水缺少显式同步的另一类挂起与崩溃见 [TBuf 没有隐式同步](err-507015-tbuf-missing-sync.md)。
