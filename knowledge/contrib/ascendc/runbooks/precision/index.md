# 精度诊断

- [关闭自动同步后缺 PipeBarrier PIPE_V 的偶发精度错误](auto_sync_off_missing_pipe_barrier_v.md)：偶发单行出错、热时段更容易出现；按 `r`、`c`、`out` 逐级比对加 10^4 次量级的热时段对照定位，补齐有 UB 依赖位置的屏障后，12800 次调用里 116 次不一致降为 0。
