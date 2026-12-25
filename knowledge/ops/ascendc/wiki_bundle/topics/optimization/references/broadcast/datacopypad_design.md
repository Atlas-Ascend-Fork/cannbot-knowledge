# 实现②：C API 连续搬入（外层广播，offset 寻址）

> 主文档：[broadcast_design.md](broadcast_design.md)。

## 思路与适用

广播轴全部位于 UB 切分轴之外时，tile 内数据连续。外层广播轴的输入 stride 为零，Host/Kernel 的 offset 计算让多个输出 tile 读取相同输入区间；搬运本身无需执行复制扩展。若 tile 内存在广播轴，按 [NDDMA 方案](nddma_design.md) 处理。

## C API 实现

`GetGmOffset` 是工程内的下标辅助函数。`ub` 指向独占 UB 槽位，当前槽位最后消费者已完成；`gm` 指向根据输入布局计算的首地址。源范围覆盖真实有效长度，UB 预留完整末拍空间。

```cpp
asc_copy_gm2ub_align(ub, gm, uint32_t(lenEle * sizeof(T)));
asc_sync_notify(PIPE_MTE2, PIPE_V, EVENT_ID0);
asc_sync_wait(PIPE_MTE2, PIPE_V, EVENT_ID0);
// 此后以 C API 执行计算；搬出和反向槽位复用事件见双缓冲设计。
```

辅助函数 `CopyInContiguous` 若用于组织代码，其函数体由上述 C API 实现，不引入张量或队列对象。输出使用 `asc_copy_ub2gm_align`，传入真实有效字节数。

## 跨 tile 复用

只有当前输入 GM offset 与该槽位缓存的 offset 相同时，才可复用已有 UB 内容。切分轴 stride 在本路径下非零，不能用它判断复用。

双缓冲须分别记录 ping/pong 的 offset 和有效状态；也可以给只读广播输入规划单一常驻区间。复用区间不得与每轮重写的数据共用，且必须先证明所有读取已完成。未证明收益时每轮连续搬入即可。

## 边界

- 单段长度以字节传入，保留真实有效范围，不将 GM 读取长度向上扩大。
- UB 容量和后续寄存器 mask 分别保证完整读取与有效 lane，不假定尾部自动为数值零。
- 多块搬运的 stride 单位对照目标 SDK；DAV_3510 align 接口的块起点 stride 不能直接使用其他接口的 gap 值。
- 缓冲与事件的完整协议见 [双缓冲设计](../elementwise/double_buffer_design.md)。
