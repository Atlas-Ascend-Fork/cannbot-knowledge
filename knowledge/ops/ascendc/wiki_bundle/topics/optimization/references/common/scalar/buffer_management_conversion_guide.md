# C API 片上存储与同步管理

> 生命周期分析是通用方法；地址空间、容量、指令与流水支持须按目标 SoC 和 SDK 核验。

## 按数据流规划存储

对每个片上区间记录存储层级、物理范围、生产者、最后消费者和可复用时点。由数据路径确定流水和事件，不由算法类名推断同步。

| 存储 | 指针或规划方式 | 生产者 / 消费者 |
|---|---|---|
| UB | `__ubuf__` 指针，编译期数组或统一地址规划 | MTE2 搬入、V 计算、MTE3 搬出 |
| L1 | `__cbuf__` 指针及目标 SDK 的地址获取方式 | MTE2 搬入、MTE1 装载到 L0 |
| L0A / L0B | `__ca__` / `__cb__` 指针 | MTE1 写入、M 流水读取 |
| L0C | `__cc__` 指针 | M 累加、FIX 回写 |

容量从目标平台和 launch 契约取得，并扣除临时空间、padding、动态 UB 与编译器预留。不能将存储层级的结构容量直接当作全部可用空间。

## 搬运与计算路径

```text
GM --MTE2--> L1 --MTE1--> L0A/L0B --M--> L0C --FIX--> GM
GM --MTE2--> UB --V--> UB --MTE3--> GM
```

- GM↔UB：`asc_copy_gm2ub_align` / `asc_copy_ub2gm_align`；严格对齐且满足重载要求时可选对应的非 align 接口。
- GM↔L1、L1→L0：按布局选择 `asc_copy_gm2l1*`、`asc_copy_l12l0a` / `asc_copy_l12l0b`；量化格式还须核对 scale 与 MX 路径。
- Cube：`asc_mmad` 完成乘加，`asc_copy_l0c2gm` 回写；核验累加初始化、K 尾轮、unit flag 和输出布局。
- UB↔寄存器：`asc_loadalign*` / `asc_storealign*`，计算链使用对应 `asc_*` 寄存器接口。

接口后缀代表不同功能或布局，不能只按名称猜测重载。传参时分别标明 byte、元素数、DataBlock 数或完整块起点 stride。

## 槽位生命周期

1. 为 ping/pong 各规划一个不重叠、满足对齐与完整末拍容量的区间。
2. 首轮将未使用槽位标记为可写，后续写入须等待上轮最后消费者完成。
3. 搬入完成后通知计算流水；计算完成后通知搬出流水。
4. 搬出或最后读者完成后才归还槽位；退出前排空尚未消费的事件。

若输入和输出区分开，输入槽在最后一次计算读取后即可复用，输出槽必须等搬出结束；若计算原地覆盖同一槽位，则以最后搬出为复用边界。

## 核内事件

```cpp
// 单个依赖边示例：MTE2 已提交该区间的搬入。
asc_sync_notify(PIPE_MTE2, PIPE_V, EVENT_ID0);
asc_sync_wait(PIPE_MTE2, PIPE_V, EVENT_ID0);
// 此后提交读取该区间的 Vector 指令。
```

事件 ID 在目标支持范围内按流水对及槽位统一分配。通知、等待必须配对，任何路径都不能等待尚未产生的事件。独立子流程不得复用尚未消费的同一事件。完整首轮初始化与排空实例见 [双缓冲设计](../../elementwise/double_buffer_design.md)。

同一流水上的数据依赖按目标要求使用 `asc_sync_pipe`；跨流水依赖用成对事件。函数返回、变量离开作用域和指针重新赋值都不代表异步硬件已完成访问。

## 跨核与融合

跨核依赖按实际参与者选择 `asc_sync_inter_*`、`asc_sync_intra_*`、`asc_sync_block_*` 或 `asc_sync_subblock_*`，核对 flag、参与数量、调用次数、trigger/wait pipeline 及 Host 调度模式。核内事件不能代替跨核协议。Cube/Vector 融合须分别记录两侧的存储所有者和最后消费者。

## 常驻与分时复用

只读参数可在循环外一次搬入；状态常驻须明确更新次序。阶段间覆盖同一物理区间前，必须证明前一阶段全部消费者已完成。将串行阶段改为重叠流水后，重新计算存活区间和缓冲数量，不能继续沿用原有分区。

验证包含单槽、双槽、空范围、单 tile、尾 tile 和多次调用；逐项确认地址边界、事件平衡、输出精度与实际流水重叠。参考声明按 devkit 仓相对路径 `include/c_api/sync/sync.h`、`include/c_api/vector_datamove/vector_datamove.h`、`include/c_api/cube_datamove/cube_datamove.h` 查找。
