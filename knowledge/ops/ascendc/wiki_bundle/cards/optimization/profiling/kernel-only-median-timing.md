---
title: 计时口径：事件法只计 kernel、去首跑取中位数、墙钟先拆解
summary: 在 host 上用 std::chrono 计端到端会把 GetWorkspaceSize、描述符创建、分配与同步的 host 开销摊进内核时间，实测带宽被低估约 6%；aclrtEvent 的时间戳由 device 推进，天然剔除 host 段。多次 run 首跑系统性偏慢（实测 +24% 到 +69%），统计丢首跑取中位数。pybind 封装的墙钟与原生算子不可直接比，先拆解再归因。
use_when:
  - 用 std::chrono 或 perf_counter 计的端到端时间报带宽，与 msprof 的 aiv_time 对不上
  - 多次 run 的 Task Duration 里第一次明显偏慢，不确定该不该计入统计
  - pybind 封装的自定义算子与原生算子比墙钟，kernel 时间有差距而墙钟看不出
  - wrapper 里 permute().contiguous() 之后端到端比 kernel 慢一大截
platforms: [950, 310p]
exec_model: []
scope: [host]
tags: [domain/profiling, domain/kernel-launch, mechanism/launch-overhead, technique/ab-compare, tool/msprof, tool/acl, api/aclrtEvent, api/aclOpExecutor]
status: stable
sources:
  - cannbot-knowledge@c3d47762cd9482933faf6f1787569cc8cd8891c2:ops/ascendc/runbooks/performance/aclnn_timing_aclrtevent_kernel_only.md
  - cannbot-knowledge@c3d47762cd9482933faf6f1787569cc8cd8891c2:ops/ascendc/runbooks/performance/ol_163_cross_arch_perf_timing_methodology.md
  - cannbot-knowledge@c3d47762cd9482933faf6f1787569cc8cd8891c2:ops/ascendc/runbooks/performance/task_prof_warmup_first_run_median_of_rest.md
  - cannbot-knowledge@c3d47762cd9482933faf6f1787569cc8cd8891c2:ops/ascendc/runbooks/performance/ol_201_pybind_wall_not_apples_to_apples_vs_native.md
  - cannbot-knowledge@c3d47762cd9482933faf6f1787569cc8cd8891c2:ops/ascendc/runbooks/performance/ol_248_layout_transformation_overhead_raw_api.md
  - cannbot-knowledge@c3d47762cd9482933faf6f1787569cc8cd8891c2:ops/ascendc/runbooks/performance/p_p202_host_path_first_perf_on_slow_host_raw_launch_ker.md
---

# 计时口径：事件法只计 kernel、去首跑取中位数、墙钟先拆解

## 适用条件

- 给自定义算子做带宽、加速比这类对毫秒敏感的测量，需要选计时口径、处理首跑偏慢、或解读墙钟差距时用这张卡。
- 实测平台：Ascend 950PR（CANN 9.0.0、9.0.0-beta.2、9.1.0、9.1.T500 各环境）与 310P（dav-m200，aarch64 host，CANN 9.0.0）。aclrtEvent 的语义由 CANN API 决定，其他版本按机制推断适用。
- 不覆盖单次调用延迟、冷启动这类本来就要含 host 开销的测量；kernel 内部计时的干扰见 [kernel 内 clock 计时的干扰与时间戳丢失排查](kernel-clock-timestamp-limits.md)。

## 要点

**主口径用 device 事件法，只计 kernel。** `aclrtEvent` 记录在 stream 上，时间戳由 device 侧推进，天然剔除 host 段。在 host 上用 std::chrono 计整批端到端时间，会把 GetWorkspaceSize 的 shape/dtype 校验与 tiling 计算、张量描述符创建、workspace 分配、同步等待全部摊进内核时间：950 上 softplus_v2_grad 的带宽基准实测，端到端口径每调用耗时比事件法高约 6%，带宽被低估约 6%，足以翻转"不低于 80% 峰值"这类阈值判定。测量骨架：

```cpp
// 计时窗口之外：预构建 executor 与 workspace，host 准备不进窗口
aclnn<Op>GetWorkspaceSize(<...>, &ws_size, &executor);
aclrtMalloc(&workspace, ws_size, ACL_MEM_MALLOC_HUGE_FIRST);

aclrtCreateEventWithFlag(&evt_start, ACL_EVENT_TIME_LINE);
aclrtCreateEventWithFlag(&evt_end, ACL_EVENT_TIME_LINE);
aclrtRecordEvent(evt_start, stream);
for (int i = 0; i < N; i++) {          // N 次提交共享一个事件窗口
    aclnn<Op>(workspace, ws_size, executor, stream);
}
aclrtRecordEvent(evt_end, stream);
aclrtSynchronizeEvent(evt_end);
aclrtEventElapsedTime(&ms, evt_start, evt_end);
```

配套纪律：每次迭代用独立的 `aclOpExecutor`，贴近真实调用形态，避免单个执行器引入额外串行化；先 warmup 再计时，排除首次加载抖动；kernel-only 与端到端两个口径同程序同输入输出并列报告，注明分母字节量；需要绝对印证时用 msprof `op_summary.csv` 的 `aiv_time` 对账，实测差小于 1%。两个失效条件：kernel 极短（微秒级）而 launch 间隙大于执行时长时，事件窗口包含流上空泡，带宽仍被低估，加大 N 并确认提交端不成瓶颈；每个迭代独立 executor 占 N 份 workspace 内存，workspace 大时用小 N 或复用（复用会轻微改变串行行为，需注明）。

**多次 run 去首跑取中位数。** 上板采集时首跑系统性偏慢：950 上 7 条用例实测首跑相对稳态中位数偏移 +24.0% 到 +69.4%（多核用例约 +24% 到 +58%，单核最高 +69.4%），去首跑后其余各次波动约 ±2%。把首跑计入统计会把耗时高估四分之一到近七成。自算稳态值的口径：取 `op_summary_*.csv` 全部 kernel 行的 `Task Duration(us)`，丢弃第一行，其余取中位数。判别信号：全部 N 次的中位数与报告值对不上、而去首跑后 N-1 次的中位数对上，说明报告值就是去首跑口径；首跑与稳态之比大于 1.2 即存在显著 warmup 效应。采集次数 N 不小于 3，建议 5，去首跑后剩 4 次，中位数对偶发抖动更稳；单次 run 的冒烟执行只作连通性检查，其耗时值不进性能对照。

**跨后端比较对齐计时窗口，不对齐 API。** 两个后端的 API 表面不同（一边 aclnn 入口、一边 ACLRT_LAUNCH_KERNEL 宏）不影响可比性，要求对称的是计时窗口的定义。首选两边都用各自平台的 device 事件包住自然调用形态（C++ 侧 `aclrtEvent`、Python 侧 torch.npu.Event），host 准备移到窗口外；退一步用 perf_counter 加 torch.npu.synchronize 计端到端，但要在报告里写明两边 wrapper 各含什么。"API 不同所以没法比"不成立。

**墙钟先拆解，再归因。** pybind 封装的自定义算子与原生 vendor 算子的端到端墙钟不可直接比：前者每次调用多付 pybind 编组与同步开销。实测一例 kernel 时间降 24%（349 到 264µs）而墙钟对照看不出变化；拆解后墙钟 105µs = kernel 36.6µs 加约 68µs 的 pybind 与每调用同步。判别规则：墙钟差距远大于 kernel 差距时，先分解墙钟（host 前后处理、launch、pybind、同步），标注哪些是测量形态造成的、哪些是真实用户成本，再把差距归因给 kernel。拆解时区分两类成本：wrapper 里的 `permute().contiguous()` 是经 CANN 派发的 device 操作，实测 adaptive_avg_pool3d 一例 layout 转换合计占总时间 62%（输入 0.031ms、输出 0.044ms、kernel 0.113ms），这是真实成本，做法是提供接收预转换布局的 raw 入口把转换交给调用方再对比，layout 开销超过 20% 时 raw 口径是诚实数字的前提；pybind 编组与每调用同步这类开销在真实集成里通常不存在（绑定成原生算子后不需要），不算算子的账。

**慢 host 上先拆账再动手。** aarch64 host（310P）上小 shape 逐元素算子的每次调用成本由 host 主导：n=1024 fp32 实测 pybind 边界约 9µs、at::empty 约 8µs、aclrt launch 约 7µs、宏 arg-pack 约 10µs，kernel 执行约 5µs。不发射 launch 的空调用（pybind 加分配）实测 102.5µs，完整调用 129µs，kernel 部分在全部规模上都是噪声。kernel 内部优化在 host 路径瘦身之前测不出来。顺手查 wrapper 里隐藏的标量同步：shape 类标量张量的 `.item()` 走 D2H 同步，实测约 100µs 每次，把标量留在 host、作为 launch 参数传给 kernel 后，事件窗口从 165µs 降到 66 到 88µs。

## 验证与边界

- 事件法与端到端的 6% 口径差、aiv_time 交叉印证差小于 1%：950PR 加 CANN 9.1.0 实测，N=100 成对对比。
- 首跑偏移 +24.0% 到 +69.4% 与去首跑中位数口径：950PR 加 CANN 9.0.0-beta.2，7 条用例、每条 5 次 run 实测。偏移幅度是实测分布，不是通用常数；"首跑显著偏慢须剔除"的定性结论在该环境全部成立。首跑偏慢的硬件根因（冷 cache、首次 launch 路径）未验证。
- 墙钟拆解数字（105µs = kernel 36.6µs + 约 68µs）：950PR 加 CANN 9.0.0 的单次观测，pybind 与同步的确切分摊未单独测量。
- layout 转换 62%：950PR 加 CANN 9.1.T500 单次观测；layout 开销超过 20% 用 raw 口径的门槛来自同一观测。
- 慢 host 分解数字（pybind 约 9µs 等）：310P 的 aarch64 host 加 CANN 9.0.0，多个算子重复验证；x86_64 host 的往返成本不同，数字不可搬，分解表可作为诊断起点。
- aclrtEvent 在其他 CANN 版本的语义一致是推断，未逐一实测。
- 端到端口径本身不是错误口径：真实部署每调用都要付 host 段，用户视角成本报端到端并注明口径即可；错误的是拿它当 kernel 时间报带宽，或两个口径混用做对比。

## 来源与关联

- 来源：aclnn_timing_aclrtevent_kernel_only.md（`ops/ascendc/runbooks/performance/`），支持事件法骨架与 6% 口径差；task_prof_warmup_first_run_median_of_rest.md（同目录），支持首跑偏慢幅度与去首跑中位数口径；ol_163_cross_arch_perf_timing_methodology.md（同目录），支持跨后端计时窗口对称的做法；ol_201_pybind_wall_not_apples_to_apples_vs_native.md（同目录），支持墙钟拆解与归因规则；ol_248_layout_transformation_overhead_raw_api.md（同目录），支持 layout 转换 62% 与 raw 入口做法；p_p202_host_path_first_perf_on_slow_host_raw_launch_ker.md（同目录），支持慢 host 分解与 `.item()` 同步教训。
- A/B 对照的噪声控制与判读纪律见[A/B 测量纪律](ab-measurement-discipline.md)。
- msprof 采集的限制与 CSV 字段见[msprof 采集与 CSV 字段](msprof-collection-csv-fields.md)。
- host 路径瘦身的具体手段见[启动与初始化的固定开销](../pipeline/launch-init-overhead.md)。
