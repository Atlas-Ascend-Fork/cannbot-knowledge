---
type: Guide
title: Workspace Ring 的 Credit 与整行统计发布
description: 保存逐 tile 与批量交接，修正 flag 位置信息不足以证明协议。
tags:
- task.implementation
- topic.implementation.tiling
- topic.implementation.synchronization
- topic.precision
status: draft
sources:
- resource: https://gitcode.com/cann/cannbot-skills/blob/502e3ed33f1440aa01bdc5a5bd396e4bf539c9ea/plugins-community/tilelang2ascendc-ops-generator/skills/tilelang2ascend-translator/references/dsl2Ascendc_cross_core_sync.md
  role: primary
- resource: https://gitcode.com/cann/cannbot-skills/blob/502e3ed33f1440aa01bdc5a5bd396e4bf539c9ea/plugins-community/tilelang2ascendc-ops-generator/skills/tilelang2ascend-translator/references/dsl2Ascendc_compute_cv.md
  role: supporting
- resource: https://gitcode.com/cann/cannbot-skills/blob/502e3ed33f1440aa01bdc5a5bd396e4bf539c9ea/plugins-community/tilelang2ascendc-ops-generator/skills/tilelang2ascend-translator/references/dsl2Ascendc.md
  role: supporting
created_at: '2026-09-11T04:44:50Z'
updated_at: "2026-12-03T08:27:00Z"
platforms: []
---

# Workspace Ring 的 Credit 与整行统计发布

按tile交接可用环形workspace：生产者等待free，写槽后发布ready；消费者等待ready，读完该GM槽后发布free。head/tail按同一逻辑tile推进，depth>0，偏移(head%depth)*slotSize需明确元素/字节单位。每核独立队列还要加core基址，总容量不能只写depth*baseM*baseN*sizeof(T)而漏核数、AIV分区或附加数据。

来源InitFreeSlots把同一个flag连续Set depth次，只有硬件/封装确实有足够credit计数、每参与AIV正确初始化且无旧token时才能代表depth个可用槽。若事件只有有限深度或语义为状态位，重复Set不能当无界计数队列。启动预置、零任务、有限任务、末尾drain、下次launch及计数回绕都需定义。

遇到同一进程背靠背 launch 偶发 507014 时，沿实际分支按核组、AIV lane、flag ID、mode 和逻辑轮次对账。记录调用两端的 pipe 和槽代次，分别列出启动预置、循环发布、成对消费和尾端 drain。READY 记录 AIC 发出的信号在两条 AIV lane 上各被哪个 Wait 消费。FREE 记录各 lane 的 Set，确认哪两次共同满足一次 AIC Wait。零有效行和零任务的分支也要逐条计数。[CrossCoreSetFlag](../../apis/simd_api/basic_api/sync_control/inter_core_sync/cross_core_set_flag_isasi.md)

例如在 1C2V mode2 中，两条 AIV lane 各预置一个 FREE，随后每处理一个 tile 再各发布一次；AIC 每个 tile 成对消费。若出口没有收尾，处理 T 个 tile 后，每条 lane 的发布与消费计数相差 1。先逐条确认零任务、尾块及提前返回的实际路径，再决定能否在出口配对消费。

最后一块输出已写仍需检查退出路径。复现时记录 DSO 摘要、进程、输入、launch 间隔和停点，保留同条件无探针复跑，并用较长间隔作对照。用输出哨兵确认每个 tile 是否已写，再单独记录与参考值的逐位比较或误差度量。停点已经越过写回以及本次事件存在余额，都无法单独证明硬件计数器跨 launch 保留。

### 工作函数在哪一次消费了最后的 FREE

在 950DT、CANN 9.1.0，用同进程、同一流提交两组 1C2V。READY、FREE 的 flag 分别为 3、4，mode 均为 2。每个 AIV 先预置一次 FREE，再对每个 tile 等待 READY、读取 GM 数据、写出结果和发布 FREE。AIC 每个 tile 先消费一次 FREE，再发布 READY。另用独立的成对完成信号确认两条 lane 均已发出末次 FREE。每条设备记录保留发射序号、组、lane 和轮次。

以下恢复工作函数里的最后一次消费。对照版若提前返回，同一内核的收尾会接手并实际完成这一次等待。一次核组级 FREE Wait 同时消费两条 lane 各一份信用。

~~~diff
- if (deferTailDrain) return 0;
  CrossCoreWaitFlag<2, PIPE_S>(freeId);
  return 1;
~~~

同流连发四次时，第 1 组在第 0、2 次各处理三个 tile。每条 lane 各发布四次 FREE。提前返回版中，AIC 的工作函数只完成三次消费，故两条 lane 在该函数出口各剩一份；收尾再各清一份。恢复后，第四次消费就在工作函数内完成。一个 tile 和零 tile 的对照均在工作出口清零。

单发、紧邻四发和间隔 20 ms 四发都保留独立输出，再去掉每轮记录分别复跑。18 个进程共提交 54 次，2400 个有效输出均已写入，逐项比较差异为零，有无记录的输出逐位一致。全部发射在设备实际退出前已配平。该证据可定位一次发射中尚欠的操作，历史挂起是否涉及物理旗标跨发射保留仍需当时证据。

mode2 CV1:2通常由AIC一次Set给对应两个AIV，各AIV一次Set共同使AIC等待满足。是否逐tile或批量不改变模式的参与者合同；来源“逐AIV不同flag可用于ring但不能bulk”把两件事混淆。不同ID和单flag都必须有完整匹配的参与者/模式，不能按signal放循环内外机械决定合法性；0x8+idx还须检查合法ID和组件占用。

ProducerRelease对Fixpipe完成后ready、ConsumerRelease在MTE2读取完成后free是AIC→AIV只读GM槽的一个模型；若计算还从GM读，或该槽也被其他消费者使用，不能提前释放。默认Wait模板的pipe行为需查重载，来源省略pipe与另一指南强制显式pipe相冲突，不能直接认定完整代码可运行。

需要跨整行N统计时，可先写该row-block全部N块，单次发布后由AIV两遍读取：第一遍求max等，第二遍用最终统计量量化。批量workspace需容纳所有同时在用的row-block，而非总是全M*N或总是每核一行块。下一个row-block覆写前仍需消费者完成的反向依赖；来源bulk代码只有ready，没有复用release，不能直接无限循环使用同一区。

整行统计也能与逐tile流水组合为partial累计加后续阶段，不能因为需要全局统计就断言环形方案一概不可用。是否物化S、重算或保留partial由完整依赖、容量与成本决定。loop中或loop外的源flag位置可作为线索，不能替代数学与资源证明。
