---
title: TQue 的两种挂死：AllocTensor 当临时分配首例即挂，DeQue 不 FreeTensor 按循环卡住
summary: TQue 的 AllocTensor/FreeTensor 是流水线队列语义。Compute 里把队列 AllocTensor 当通用临时内存用，首用例即挂死，加深度或换独立队列无效；DeQue 后不 FreeTensor 则有限深度的队列被逐轮占满，小循环正常、循环超过队列容量后稳定卡住。临时内存用 TBuf；每个 DeQue 得到的张量在最后一次读取后立即 FreeTensor。
use_when:
  - Compute 里封了 AllocTmp/FreeTmp 走 queIn.AllocTensor，构建 SUCCESS 但首个用例 600 秒超时无输出
  - 少量循环能出正确结果，循环次数增大后 180 秒无输出；输出队列的 FreeTensor 在写，输入队列没有
  - 队列深度 1 调 2、另开独立 TQue 专供临时，两种变体仍然挂死
  - depth=1 的队列里 AllocTensor 后跨阶段持有，中途又对同一队列第二次 AllocTensor
platforms: [950]
exec_model: [simd]
scope: [kernel]
tags: [domain/memory-layout, domain/synchronization, symptom/hang, mechanism/deadlock, mechanism/buffer-reuse, technique/bisect, technique/ab-compare, api/AllocTensor, api/FreeTensor, api/DeQue, api/TBuf]
status: stable
sources:
  - cannbot-knowledge@c3d47762cd9482933faf6f1787569cc8cd8891c2:ops/ascendc/runbooks/compilation/tque_alloctensor_temp_alloc_hangs.md
  - cannbot-knowledge@c3d47762cd9482933faf6f1787569cc8cd8891c2:ops/ascendc/runbooks/compilation/tque_dequeue_must_end_with_freetensor.md
---

# TQue 的两种挂死：AllocTensor 当临时分配首例即挂，DeQue 不 FreeTensor 按循环卡住

## 适用条件

- 用 TPipe/TQue/TBuf 组织 UB 的 SIMD kernel：Compute 需要临时张量，或循环内走 AllocTensor→搬运→EnQue→DeQue→消费的标准流水。
- 两个形态都在 Ascend950 上实测：临时分配形态 CANN 9.0.0-beta.2（数学函数链 kernel）；槽位耗尽形态 CANN 9.0.1（softmax 逐行路径）与 9.1.0（去重算子 return_inverse 路径）。其他平台按机制推断。
- 不覆盖输入/输出本身经队列 Alloc/EnQue/DeQue/FreeTensor 的标准用法（CopyIn/CopyOut 路径不受影响）；Tensor 尚被异步指令读取、未到安全释放点的提前释放也不在此讨论范围。

## 要点

**两种挂死要先分开。**

| 形态 | 触发写法 | 判别信号 |
| --- | --- | --- |
| 队列当临时分配器 | Compute 内 DeQue 输入之后，又对同一甚至独立的队列 AllocTensor 若干次当临时 | 首个用例即挂（构建 SUCCESS、600 秒无输出）；深度 1→2、独立专供队列都无效，说明与槽位无关 |
| DeQue 不 FreeTensor | 循环消费输入后不归还，有限深度 buffer 被逐轮占用 | 小循环正确、循环次数超过队列容量后稳定无进展；把循环次数压回 depth 内会恢复 |

**临时内存一律 TBuf。** `TQue::AllocTensor/FreeTensor` 与 EnQue/DeQue 的事件配对绑定，当 malloc/free 用会让 kernel 挂起（机制未完全查明，深度与独立队列实验排除了槽位耗尽假设）。改法：`pipe.InitBuffer(buf, bytes)` 后 `buf.Get<T>()` 随取，不需要显式释放。单个大 TBuf 上多次 Get 返回同一块缓冲（别名），多个并发中间量会互相覆盖，需要并存的临时按一临时一块 TBuf 展开，并核对 UB 总预算（例如 18 × ubFormer × sizeof(T) 一类的累加）。

**每个 DeQue 都要沿所属队列闭合生命周期。** DeQue 只完成生产者到消费者的所有权传递，不归还 buffer；输出侧 FreeTensor 不代表输入侧已释放。释放点在最后一次读取该张量的指令发出之后、进入下一轮 AllocTensor 之前；提前释放会让复用覆盖仍被异步读取的数据。depth=1 的队列里，AllocTensor 之后必须在所有可能再次 Alloc 同一队列的路径之前释放，不要持有过阶段边界。

**不要把输入队列复用成别的 dtype 的输出缓冲。** 队列 buffer 按原 dtype 的元素大小分配，换大 dtype（如 int64）会先撞上死锁（深度 1 的槽位被占，第二次 AllocTensor 永久阻塞），再埋静默溢出（n 超过按原 dtype 算出的容量即越界）。去重算子的实测形态：编码完成后立即 FreeTensor 让槽位可用，inverse 输出改直写 GM，同时消除两个风险。

**判别顺序。** 先看症状形态：首例即挂指向临时分配用法，随循环数增长才挂指向槽位耗尽。把 Compute 换成不使用临时分配的单操作做对照（如只做一次逐元素写输出队列），恢复即锁定分配方式；再逐队列核对 AllocTensor、EnQue、DeQue、FreeTensor 的生命周期表。加大 queue depth 只推迟耗尽，不闭合生命周期。

## 验证与边界

- 实测（ascend950，CANN 9.0.0-beta.2）：AllocTmp 三行版本首用例挂 600 秒；Abs-only 对照 14/14 完成；恢复 AllocTensor 并把深度调 2、另开独立 queTmp 两个变体均再挂；改 TBuf 后 14/14 全过。
- 实测（950PR，CANN 9.0.1）：softmax 逐行路径补上输入 FreeTensor 后，六组递增规模探针全过、20/20 精度用例恢复。实测（950PR，CANN 9.1.0）：return_inverse=true 首用例 EXIT_CODE=124，编码后释放加输出直写 GM 后该路径恢复，全量 121 用例 107 过（余 6 失败为大 shape 已知限制，与本根因无关）。
- 队列临时分配挂起的确切机制（队列事件等待假设）未验证，其他 CANN 版本行为未知；TBuf 数量上限与 InitBuffer 分配粒度未验证。
- inverse 直写 GM 的性能代价未量化：n 较大时标量写慢于成块搬运，性能敏感算子应改独立 int64 TBuf 加成块搬运。

## 来源与关联

- 来源：tque_alloctensor_temp_alloc_hangs.md（`ops/ascendc/runbooks/compilation/`），支持临时分配形态的触发、排除实验与 TBuf 配方。
- 来源：tque_dequeue_must_end_with_freetensor.md（`ops/ascendc/runbooks/compilation/`），支持槽位耗尽形态、释放点规则与 dtype 复用陷阱。
- 队列深度与物理份数的关系见 [队列深度、InitBuffer 份数与双缓冲](../../implementation/sync-and-pipeline/tque-depth-double-buffering.md)；UB 复用与池化见 [UB 复用：InitBuffer 池化、TQueBind 与共享 scratch](../../implementation/memory-layout/ub-tquebind-shared-scratch.md)。
