---
title: 事件 id 池每核每类 HardEvent 只有 8 个：加 buffer 后静默挂死先数池
summary: 挂死紧跟在新增 buffer 之后、无错误码无 plog 报错无编译告警时，先查事件 id 预算再查数据通路。每核每个 HardEvent 一个独立 id 池，QUE_MAX_EVENT=8；一个 Buffer<>::Init 吃掉两个 id，L0A/L0B/C2 共用同一对池。超额时 AllocEventID 的断言在 device 构建下被编空，返回越界 id，核停在 100% 利用率。
use_when:
  - 新增一个 L1 buffer 后 kernel 挂死，NPU 利用率停在 100%，最终 rc=124 超时被杀
  - 挂死无 error code、plog 无报错、编译无告警；退到 5 个 buffer 就能跑完
  - 数 buffer 时按 L0A、L0B 各自计数；或直接手写 TPipe::AllocEventID<HardEvent>()
platforms: [950]
exec_model: [cube]
scope: [kernel]
tags: [domain/synchronization, symptom/hang, mechanism/deadlock, technique/bisect, technique/probe, api/AllocEventID, api/QUE_MAX_EVENT, api/AllocBuffer, tool/plog]
status: stable
sources:
  - cannbot-knowledge@c3d47762cd9482933faf6f1787569cc8cd8891c2:ops/ascendc/runbooks/runtime/que_max_event_budget_exhaustion_hangs.md
---

# 事件 id 池每核每类 HardEvent 只有 8 个：加 buffer 后静默挂死先数池

## 适用条件

- 单核内持有多个同向 `Buffer<>`（ops_transformer attention 系的 `fa_base_matmul::Buffer<>`、`BuffersPolicySingleBuffer`、`BuffersPolicyDB` 一类封装），或直接用 `TPipe::AllocEventID<HardEvent>()` 管理核内同步 id 的 kernel。
- 在 Ascend950（arch35）上验证：常量、宏展开与源码行号读自 CANN 9.1.0-beta.1 头文件，运行期二分在 9.2.0 完成（Ascend950DT，MXFP8 FA 反向）。
- 计数表只覆盖 AIC 侧；AIV 侧是另一组池，不适用本卡的按池对照。非 ops_transformer 的 buffer 封装不适用"每 buffer 2 个 id"这条计数规则，但池深规则仍适用。

## 要点

**判别：时序即信号。** 挂死紧跟在"新增一个 buffer（或一个带 Init 的 buffer 策略）"之后，无 error code、plog 无报错、无编译告警、无运行期断言，NPU 利用率 100% 直到被超时杀掉；失败与数据内容、shape、dtype 无关。事件预算问题不污染数据，只让核停下，先花两分钟数池再查 DataCopy 的 stride 和 tiling。

**按 HardEvent 池数，不按 BufferType 数。** 每个 HardEvent 一个独立 id 池，L0A、L0B、C2 三者共用同一对池，按 BufferType 分别数到 8 会漏算：

| BufferType | EventP2C 池 | EventC2P 池 |
| --- | --- | --- |
| L1 | MTE2_MTE1 | MTE1_MTE2 |
| L0A | MTE1_M | M_MTE1 |
| L0B | MTE1_M | M_MTE1 |
| C2 | MTE1_M | M_MTE1 |
| L0C | M_FIX | FIX_M |
| GM | MTE2_S | S_MTE2 |

计数规则：每个 `BuffersPolicySingleBuffer` 每池占 1 个 id，`BuffersPolicyDB` 占 2 个；L0A 与 L0B 的计数加在一起；只有走 `ASCEND_IS_AIC` + `INNER_CORE_SYNC` + `SET_WAIT_FLAG` 路径的 Init 才分配（跨核同步与 LOCK_UNLOCK 走别的资源）。任何一个池的总数超过 8 即中招。

**为什么静默。** `AllocEventID` 唯一的边界检查是 `ASCENDC_ASSERT`，而它在 device 构建下被定义为空：低 8 位占满后 scan-for-first-zero 返回 8，越界 id 照常置位返回，随后的 `SetFlag`/`WaitFlag` 在等一个硬件上不存在的事件。编译期不知道运行期的分配序列，运行期的断言被编掉，返回值没人校验，没有任何一层会报错。CPU 孪生调试（`ASCENDC_CPU_DEBUG=1`）或定义 `ASCENDC_DEBUG` 才会触发这条越界检查，可直接用作排查手段。

**处理按代价从低到高。** 其一，只要地址范围就不要调 Init：`BufferManager::AllocBuffer<>(size)` 只做地址算术、不碰事件池，配 `Buffer::GetTensor()` 取 tensor；陷阱是 `BuffersPolicySingleBuffer` 的 Init 紧跟在 AllocBuffer 之后会被调用，事件照样分配，必须直接持有 BufferManager。其二，生命周期不重叠的 buffer 用 `Init<IdSource::EXTERNAL>(id)` 共享一个 id。其三，分阶段使用的 buffer 阶段结束就 `UnInit`，`ReleaseEventID` 还池让预算复用。

**池深常量按架构条件编译。** `QUE_MAX_EVENT` 在 `__NPU_ARCH__` 为 2002、2201、3002、3102、3510、5102 时是 8，不在列表内的目标是 4。查这个常量时注意 `tikcfw/` 整个是符号链接农场，`grep -r` 默认不跟进，用 `grep -R` 或直接 grep 解析后的实体路径。

**反向证明。** 砍到明显安全的数量（如 5）跑通，再加回去，确认挂死随 buffer 数单调出现、与功能改动无关。

## 验证与边界

- 实测：Ascend950DT（CANN 9.2.0 运行期），MXFP8 FA 反向。5 个 L1 buffer rc=20 跑完；9 个 rc=124 挂死（100% util），在两组分别关闭不相关特性的配置下各复现一次；改用 `AllocBuffer` + `GetTensor`（不调 Init）后恢复正常返回。
- 精确阈值是推断：8 过 9 挂由 `QUE_MAX_EVENT=8` 与"每 buffer 2 个 id、分属两池"推出，实测只把阈值夹在 (5, 9]，6/7/8 未逐个测。挂死时 8 个 L1 buffer 正好占满 MTE2_MTE1 与 MTE1_MTE2 两池各 8 个 id，第 9 个必然越界，计数与观测吻合。
- 常量与宏展开读自 CANN 9.1.0-beta.1 头文件；9.2.0 的同名常量与断言展开未逐字节比对。ops_transformer 侧行号来自其 master checkout，非登记固定提交，行号未在登记版本核对。
- `TPipe::Reset()` 会释放整个全局事件池，是同一资源的生命周期失败面：带 Reset 的多阶段 MIX kernel 即使预算没超也会挂，见关联卡片。a2/a3 的池集合未验证。

## 来源与关联

- 来源：que_max_event_budget_exhaustion_hangs.md（`ops/ascendc/runbooks/runtime/`），支持池深常量、按池计数表、静默机制与三条修复路线。
- Reset 清全局事件池的生命周期失败面见 [MIX 下 pipe Reset 清全局事件池](err-507015-mix-cube-handshake.md)；逐轮配平的账目规则见 [SetFlag/WaitFlag 按轮配平](err-507014-setflag-waitflag-pair.md)；挂死且无错误码时的通用排查见 [507035 向量核异常排查](err-507035-plog-triage.md)。
