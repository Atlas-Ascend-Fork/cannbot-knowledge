# 运行时故障

- [OOM 诊断](oom.md)：从 EL0004、requested/available、退出码 137 和内核 OOM 记录区分 Device 容量、Host OOM Kill、框架预算、生命周期与业务需求变化。
- [Coredump 诊断](coredump.md)：关联 Host Linux core、Host tracer Stackcore 与 Device Stackcore，核对符号和保存链路后解释直接执行点与通信伴随信号。
- [进程卡住与通信超时诊断](hang.md)：从 EI0002、EE1002、Notify Wait 和通信字段建立同一操作依赖图，区分互等、缺席下发、预算到期、加载延迟与 collective 不一致。
- [进程中断诊断](crash.md)：从信号、退出码、Device subProcPid 与 Stackcore 建立中断事实，区分直接触发、上游原因和传播结果。
- [掉卡诊断](dropcard.md)：核对故障时可见性、PCIe/RAS/ECC、网络计数与设备映射，区分物理掉卡、设备 OS panic、链路异常和已知机制候选。
- [AI Core Error 诊断](aicore.md)：提取嵌套错误字段、首错、event/ECC、dump 与算子产物，按硬件、索引/地址、tiling、args 生命周期与官方案例闭合证据链。
- [UB 灵衢链路故障诊断](ub_fault.md)：从 ub_fault 入口与 EI0018/UB CQE 分流传输等待、HIXL 注册与 Unified Buffer 混淆，按两端日志与阶段定位链路、注册或生命周期根因。
- [OOM 官方诊断案例集](oom_cases.md)：NPU 内存耗尽致 QP 分配失败、Host 内存不足致调优失败、NUMA 水位耗尽致 SVM 映射失败三条已定界案例。
- [Coredump 官方诊断案例集](coredump_cases.md)：析构重复释放、跨版本通信域类型不兼容、栈对象溢出与析构期回调失效四条已定界案例。
- [进程卡住官方诊断案例集](hang_cases.md)：SQ/CQ 耗尽、建链无超时、AIV 多通信域、死循环残留、MoXing 挂死、AICPU 超时与下发不一致七条已定界案例。
- [进程中断官方诊断案例集](crash_cases.md)：stream context 不一致与指标 dtype 跨节点不一致两条已定界案例。
- [掉卡官方诊断案例集](dropcard_cases.md)：DISP RAS、SIOE/L2BUFFER FATAL、L1 子板 link down、日志刷屏 soft lockup与 ECC 物理缺陷五条已定界案例。
- [AI Core Error 官方诊断案例集](aicore_cases.md)：RAW 同步缺失、非法地址访问、SDMA 地址越界、CheckShape 误用与 DTensor 混用五条已定界案例。
- [UB 官方诊断案例集](ub_cases.md)：传输前内存未注册、链路 CQE 错误、UBX 单平面下电建链无容错与 NDR 注册内存未对齐四条已定界案例。
