---
title: host 侧缓存 device 常量与标量消除 H2D：单次调用口径下零收益
summary: 直启工程的 host 层每次调用重复做静态权重打包、tiling 上传和 device 标量 D2H 读，pageable 拷贝每次几十微秒且与数据量脱钩。按对象分三条路：静态准备 CPU 侧字节等价预构建后单次 H2D；内容寻址缓存 tiling device buffer；按对象身份加 version 缓存标量读。评测每 case 只调用一次时跨调用缓存全部 miss，收益为零。
use_when:
  - 端到端时间对数据量脱钩，6MB 与 96MB 的 case 耗时几乎相同
  - msprof 里 kernel 时间远小于 wall，差值恒定不随 shape 增长
  - wrapper 每次 forward 都重复 pad、cat、permute、contiguous 一套静态准备
  - 优化器类算子每次调用都 cpu().item() 读 device 标量，付出流同步
platforms: [a2]
exec_model: []
scope: [host]
tags: [domain/kernel-launch, domain/profiling, mechanism/launch-overhead, technique/batch-copy, api/aclrtMemcpy, api/DataCopyPad, tool/msprof]
status: stable
sources:
  - cannbot-knowledge@c3d47762cd9482933faf6f1787569cc8cd8891c2:contrib/ascendc/optimizations/evolution_strategies/cards/p164_static_prep_host_offload.md
  - cannbot-knowledge@c3d47762cd9482933faf6f1787569cc8cd8891c2:contrib/ascendc/optimizations/evolution_strategies/discovered/f16_batch_caliber_single_call_host_caches_null.md
  - cannbot-knowledge@c3d47762cd9482933faf6f1787569cc8cd8891c2:ops/ascendc/optimizations/ascendc_performance_strategy/vec_a3/content_addressed_tiling_device_cache.md
  - cannbot-knowledge@c3d47762cd9482933faf6f1787569cc8cd8891c2:ops/ascendc/optimizations/ascendc_performance_strategy/vec_a3/version_keyed_host_scalar_cache.md
---

# host 侧缓存 device 常量与标量消除 H2D：单次调用口径下零收益

## 适用条件

- 直启型工程（torch plugin、pybind 直调）的 host 层：每次调用重复分配小 CPU tensor、填 tiling、同步 H2D，或读 device 标量构造 kernel 参数。标准 aclnn 框架算子的 tiling 由 runtime 机制管理，host 不经手，不适用。
- 实测集中在 a2（910B）系列：910B2C（缓存零收益判例）、910B3（内容寻址 tiling 缓存与标量缓存）。静态准备外移与合批按 a2 口径（task-time）全量 case 测得，具体型号来源未写明。
- 不覆盖权重每步更新的训练、掩码依赖输入内容的动态 mask、要求端到端包含全部预处理的评测口径。

## 要点

**先用指纹确认是 host 固定开销。** 三条同时成立即可定性：端到端时间与数据量脱钩（6MB 与 96MB 的 case 同为约 105us）；E2E 减 msprof 纯 kernel 时间差值超过 30% 且不随 shape 增长；torch 原生等价实现随数据量正常缩放而本算子平坦。代码形态特征：每次调用做小 CPU tensor 分配（64B 量级）、填常量字段、`tensor.to(device)` 或 `aclrtMemcpy`，或 `cpu().item()` 读 device 标量。pageable 内存的 `.to(device)` 是同步阻塞拷贝，单次几十微秒；`cpu().item()` 的 D2H 加流同步每次 30 到 100us。

**先判口径，再决定要不要缓存。** 评测若每个 case 每进程只调用一次（quick-batch 类口径），每次被计时的调用都是首次调用，跨调用缓存必然全部 miss，repack 成本在有无缓存两版里都恰好付一次，收益为零。缓存类改动只在同进程内同参数反复调用（推理服务、逐迭代训练）才有价值。这种口径下单次调用内的固定开销（10 段 launch 链、核派发地板、workspace 分配）只能靠合并无依赖的相邻 kernel、纯核 task type、删掉会被完整覆盖的 buffer 的 zeros、按 shape 缩减 grid 来吃，缓存帮不上。

**静态权重与掩码：CPU 侧字节等价预构建。** 只由配置和 shape 决定的准备（pad、cat、permute、contiguous、mask 构建）在 CPU 一次做完，一次 H2D。权重必须用与 device 路径相同的 CPU rng 和相同的 cast 重建，再用 torch.equal 逐字节验证，不能用 device RNG 重建后期待一致。掩码在 CPU 构建后一次上传。不能外移时的退路：把 per-head 的 `narrow().copy_()` 合成每投影一次整块 copy，每次 forward 的 aten copy kernel 从约 100 个降到约 15 个。实测（全量 50 case 背对背，task-time 口径）：LocalAttention 静态准备外移后设备时长 383.9us 降到 207.5us（约 -46%），FlashAttentionV2 合批后 0.8756ms 降到 0.5664ms（1.55 倍）。

**内容不变的 tiling 块：内容寻址缓存。** tiling 内容是 (shape, 标量参数, 切分策略) 的纯函数，首次上传后即为只读常量，跨 stream 只读安全，命中路径是一次查表加指针返回。正确性红线：key 覆盖结构体全部字段含 padding，并含 device index；float 字段按 IEEE-754 位模式比较；首次上传阻塞完成；条目设上限（如 1024），超限走不缓存的慢路径；缓存 at::Tensor 而非裸指针。tiling 依赖张量内容（按数据 max 动态定标）时不能用内容 key，这是唯一正确性风险点。实测（910B3）：E2E 104us 降到 23us，host 开销占比 74% 降到约 5us。

**device 标量：对象身份加 version 缓存。** host 为构造参数必须读 device 上的 0 维标量（优化器 state_steps、grad_scale、found_inf）时，用 TensorImpl 指针加 version 计数器做键缓存读到的值；in-place 写必然递增 version，缓存自动失效重读。键必须同时含对象身份与 version；条目持有一份 at::Tensor 使 impl 地址不可复用；对已被 Tensor 持有的 impl 调用 intrusive_ptr::reclaim 会 double free。version 取 `version_counter().current_version()`。缓存加 mutex 保护。实测（910B3）：命中后单 case host 开销约 157us 降到约 35us。

**不要把标量读下沉进 kernel。** 910B3 加 CANN 9.0.0 实测：kernel 内裸读 GM 标量（`(__gm__ float*)ptr[0]` 与 volatile 读）出现间歇性 stale 值，只有依赖该标量的输出错，其余全对；用 MTE2 队列读（DataCopyPad 加 DeQue 后 GetValue）在 Init 里 507035 崩溃（AllocTensor 先于 InitBuffer），挪到 Process 开头仍崩；单标量 4B 的 DataCopyPad 违反 MTE 32B 最小事务。host 读加标量 kernel 参数全部稳定。

## 验证与边界

- 实测：910B2C（缓存零收益判例）；910B3 内容寻址 tiling 缓存 E2E 104us 到 23us、geo speedup 0.963x 到 4.470x，标量缓存叠加标量参数直传后 10 case geo speedup 2.17x 到 9.05x（aten 原生基线口径），CANN 9.0.0，bisheng -xasc。静态准备外移与合批为同设备背对背、两轮复现、精度 50/50；FlashAttentionV2 有 6 个 case 回退，最差 0.48 倍，极小 shape 为主时保留逐次路径或按 shape 分桶。
- `F.pad` 在 NPU 上常比 zeros 加索引赋值慢 4-9%，打包路径保留后者。
- 静态准备的一次性 H2D 抬高首次调用延迟，计入预热，不算稳态性能；device kernel 算法未变，收益来自预处理位置与次数变化，报告口径要写清，不能当 kernel 提速。
- 每帧 shape 都变化的场景：tiling 缓存退化为原路径，不劣于基线；标量每轮必变时只剩每轮 miss，组数多时批量读仍优于逐组读。
- 多线程并发写同一 tensor 时 version 仍正确，但读、判、用之间有 TOCTOU，需要在调用入口持流锁。
- 标量缓存失效语义要实测：对同一 tensor 做 `fill_(新值)` 后再调用，输出必须反映新值。

## 来源与关联

- 来源：p164_static_prep_host_offload.md（contrib/ascendc/optimizations/evolution_strategies/cards/），支持静态准备外移、合批与实测数字；f16_batch_caliber_single_call_host_caches_null.md（同目录 discovered/），支持口径判别与零收益结论；content_addressed_tiling_device_cache.md、version_keyed_host_scalar_cache.md（ops/ascendc/optimizations/ascendc_performance_strategy/vec_a3/），支持两类缓存的指纹、红线与实测。
- 缓存条目持有 tensor 引用防地址复用，背后的生命周期契约见 [acl 对象生命周期契约](../../debugging/host-and-tiling/acl-object-lifetime-contracts.md)。
- 标量 4B 搬运违反 MTE 32B 最小事务的相关表现见 [DataCopyPad CopyIn 小输入时 32B DMA 越界](../../debugging/runtime-faults/err-507035-datacopypad-overrun.md)。
