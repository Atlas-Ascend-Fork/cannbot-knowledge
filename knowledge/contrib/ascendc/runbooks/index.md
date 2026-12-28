# Ascend C Runbook

- [性能优化与测量](performance/index.md)：覆盖优化 Playbook 以及 Kernel `clock`/`asc_time_stamp` 测量诊断。

- [精度诊断](precision/index.md)：共 1 张知识卡（关闭自动同步后缺 `PipeBarrier<PIPE_V>` 的偶发精度错误）。

- [运行时诊断](runtime/index.md)：共 10 张知识卡（如 asc_dump 数据不可信诊断：四项核对与最小验证、Kernel 侧 assert 与 __trap 选型及失败诊断、Kernel 调试接口路由矩阵：症状 × 目标平台与编程模式、AI CPU 侧调试接口边界、MIX kernel 偶发输出错与挂死排查 等）。
