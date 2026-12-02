# CANNBot-DSL 性能诊断与优化

按当前观察到的问题查找候选，再阅读全文核对触发条件。历史实测范围、收益归因、退化与失败边界分别保留；包含已接受经验和保留证据边界的草稿，倒数缓存记录已淘汰路线。

- [同一份中间数据反复读取：复用数据并保护归约状态](register_reuse_with_state_stores.md)：向量计算重复读取中间数据时，检查寄存器复用、状态布局和活跃期；分别保留 SFA 与 Attention 的版本及归因边界。
- [每次只搬一行、搬运命令很多：合并请求并保持索引一致](paired_gather_preserve_indices.md)：稀疏取数每次搬运的数据很少、拷贝命令很多时，检查能否合并相邻请求；说明如何保护数据与 mask 的共同索引、重复行和尾部，并核对额外控制成本。
- [数据格式转换指令多：合并相邻读写并保留正确布局](vectorized_nd_nz_transform.md)：数据布局转换出现很多小段向量读写时，检查相邻访问能否加宽；以 ND→NZ 为有界实例，保留物理行距、有效行和尾部处理，记录收益、退化和编译边界。
- [流水控制反复读写任务信息：减少均匀任务的标量访问](uniform_tick_metadata.md)：流水循环为保存和读取任务字段产生较多标量指令时，检查任务数量是否一致、消费延迟是否固定；满足条件才从循环进度重建信息，保留填充、排空和 buffer 顺序。
- [同一分母重复做除法：倒数缓存的额外成本与失败经验](exact_reciprocal_cache.md)：归一化的多个输出块反复对同一分母做除法时，评估提前计算倒数的代价；本次缓存候选没有建立净收益并被淘汰，保留状态覆盖、额外写入和数值失败边界。

- [用有界游标替换流水控制记录中的动态取模，一定能降低主核耗时吗？](attention_bounded_cursor_net_cost.md)：有界游标代替取模可能增加 compare/select 与依赖成本；本例实际 REM 减少但完整主核净退化，候选未接受。
- [怎样减少 Sparse Attention 的 VF 发射，又保留同值读写承担的缓冲所有权？](attention_first_last_ack_vf_fusion.md)：首末 tile VF/ACK 融合须验证完整生产消费、两半确认及零活跃 head；删调用前证明下一同槽覆盖条件。
- [双方都已成对 gather 时，怎样继续诊断稀疏 KV 搬运开销？](attention_gather2.md)：paired gather 已存在时，先验证索引顺序与搬运布局，再检查发射和等待开销；源码接口相同不代表等时延。
- [怎样用 NPU 指令时间线定位优化方向，而不把采样等待直接当作可获得的加速？](attention_instruction_timeline_evidence.md)：指令 timeline 诊断先绑定采样、源码与执行段；静态指令数、流水占比和主核微秒属于不同证据。
- [稀疏 KV 为什么先到 UB 再转 NZ，布局优化还要看什么？](attention_layout_banks.md)：KV NZ padding 或 bank 问题须结合物理行距、分配和实际访问判断；逻辑布局相同不保证物理代价相同。
- [怎样为 attention 调度优化建立可验证的模型，避免只凭 shape 推断等价性和收益？](attention_metadata_semantic_model.md)：metadata 调度建模先定义任务、顺序、worker 分配及边界；模型通过不自动覆盖实际 AICPU、同步与总成本。
- [Sparse MLA 主计算核已更快，为什么完整调用仍落后？应怎样选择优化方向？](attention_metadata_total_cost.md)：metadata 加速不等于完整调用或主核加速；分别记录 producer、主核和编译加载成本，避免重复或遗漏计时。
- [为什么流水阶段齐全仍可能让 Cube 空等？](attention_pipeline_issue_order.md)：流水等待偏高时，检查 scalar 发射、DMA 与 Cube/Vector 依赖顺序；调整等待必须保留 buffer 所有权和首末行为。
- [Sparse MLA 的 PV 输出块从 N64 扩到 N128，为什么指令数减半仍可能变慢？](attention_pv_width_prefetch_tradeoff.md)：PV 分块加宽会改变预取与共享资源压力；核对槽、所有权和生成物，保留吞吐收益与短 case 退化。
- [扩大 QK 的 K 分块时，怎样核对共享 L0B 布局与预取成本，避免把指令数减少当作提速？](attention_qk_width_shared_buffer_tradeoff.md)：QK 分块加宽影响共享 L0B、PV 预取与槽压力；保持数值与所有权后测完整主核，不只按矩阵指令数判断。
- [怎样借鉴 FlashMLA 的向量地址准备，在同一索引槽中生成64位字节偏移，并判断是否值得采用？](attention_same_slot_wide_byte_offset.md)：同槽宽字节偏移须绑定物理根、地址宽度和复用时序；槽名相同不保证访问同一数据，最终转宽不修复溢出。
- [VF stack和argument stack均为0，能认定整个融合kernel没有新增栈或spill吗？](attention_scalar_frame_audit.md)：scalar frame 审计绑定完整编译规格、X29/X30 和真实访存区间；VF stack=0 不代表全核零 spill，也不直接证明提速。
- [把稀疏 Gather 的成对索引排序从标量搬到 VF，是否一定能降低主核耗时？](attention_simd_pair_sort_net_cost.md)：SIMD 成对排序应保持索引语义并测完整主核；局部指令减少可能被其他成本抵消，保留所有正负样本。
- [online softmax 的 skip-scale 为什么可能减少 FixPipe 和 Vector 压力？](attention_skip_scale.md)：跳过 online softmax scale 前证明缩放恒等与消费者一致，保护首末块及数值顺序；省乘法不等于完整主核提速。
- [已经通过测试的高占用UB内核，看起来还剩512B，就能直接新增一个缓冲区吗？](attention_ub_reserve_admission.md)：UB 剩余容量须核对生成高水位、框架保留区及真实编译参数；VF stack 为零不证明可安全新增缓冲。
- [用等成本行压缩 attention metadata，何时有收益，怎样避免把回退成本漏算？](attention_uniform_metadata_net_benefit.md)：均匀 metadata/tick 重建须验证任务条件、填充排空和完整净成本；控制简化可能被新增除余抵消。
- [Sparse attention 流水的无效拍，怎样减少控制记录初始化与读取开销？](attention_validity_guarded_control_record.md)：流水控制记录简化须有有效性保护，覆盖填充、排空和空周期；未初始化字段不能进入等价性模型。
- [把量化 Sparse MLA 的标量页寻址移到向量地址预处理时，为什么还要保存 gather 的重排规则？](quantized_address_prepass_order.md)：量化地址预处理顺序影响重叠和初始化；核对生命周期及完整计时，不能靠移出统计范围获得提速。
- [分核归约如何兼顾负载与精度合同？](quantized_decode_fd_amortization.md)：FD 分核归约应同时评估并行度、合并成本与舍入变化；比较完整路径，保留原 checker 和精度负例。
- [两边哪些流水机制相同，哪些有明确差别？](quantized_decode_pipeline.md)：量化 KV 多缓冲流水需检查 gather、反量化、QK/PV 和同步的生产消费顺序，并验证完整主核净收益。
- [短 K 专用化如何区分容量、静态代码与完整主核收益？](quantized_short_specialization.md)：短 K 专门化需区分地址容量、静态函数与主核收益；保护原路由、动态 K/page 及 Native ABI，保留全 24 例结果。
- [怎样同时建立量化稀疏注意力的数学工作量模型和真实请求/指令成本模型？](quantized_tail_request_demand.md)：量化尾块按有效需求检查 gather 和反量化；区分容量、请求量及实际执行，保护零需求与动态长度。
- [什么时候值得把量化 Sparse MLA 的页寻址改成向量地址预计算？](quantized_vector_address_prepass_cost.md)：向量地址预处理也增加 UB、同步及准备成本；算术减少不等于主核收益，按固定集合保留完整样本。
