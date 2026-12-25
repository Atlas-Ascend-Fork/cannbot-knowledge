---
title: 小算子的入口与收尾开销：TPipe 建在类外、ShapeInfo 维数设 0、workspace 不判空、尾部 DCI
summary: TPipe 对象定义在算子类内部会关掉该类 Scalar 变量的常量折叠，建在 kernel 入口再传指针，实测平均耗时 281us 降到 236us。不用 SetShapeInfo 时把 K_MAX_SHAPE_DIM 设为 0 省栈空间。kernel 形参 workspace 已是用户 workspace，不必判空，也不必再设置和获取一遍。950 上加 --cce-no-dcache-flush，尾部用 DCI 代替 DCCI。
use_when:
  - 算子类里定义着 TPipe 对象，profiling 的 aiv_scalar_time 或 aiv_scalar_ratio 偏高
  - kernel 入口有 if (workspace == nullptr) return 和对 userWS 的判空
  - kernel 里不用 SetShapeInfo 和 GetShapeInfo，栈变量又多
  - 算子尾部的 DCCI 收尾有开销，想用编译选项 --cce-no-dcache-flush 换成 DCI
platforms: [950]
exec_model: [simd]
scope: [kernel, toolchain]
tags: [domain/kernel-launch, symptom/perf-regression, mechanism/launch-overhead, mechanism/scalar-bound, api/TPipe, api/K_MAX_SHAPE_DIM, api/SetSysWorkspace, api/GetUserWorkspace, api/DataCacheCleanAndInvalid, api/GlobalTensor.SetValue]
status: stable
sources:
  - cannbot-knowledge@c3d47762cd9482933faf6f1787569cc8cd8891c2:ops/ascendc/guides/operator_practice/simd_operator_optimization/overhead_optimization/avoid_tpipe_init_in_object.md
  - cannbot-knowledge@c3d47762cd9482933faf6f1787569cc8cd8891c2:ops/ascendc/guides/operator_practice/simd_operator_optimization/overhead_optimization/remove_workspace_redundancy.md
  - cannbot-knowledge@c3d47762cd9482933faf6f1787569cc8cd8891c2:ops/ascendc/guides/operator_practice/simd_operator_optimization/overhead_optimization/dci_compile_option.md
  - cannbot-knowledge@c3d47762cd9482933faf6f1787569cc8cd8891c2:ops/ascendc/guides/operator_practice/simd_operator_optimization/memory_access/reduce_shapeinfo_optimize_stack.md
---

# 小算子的入口与收尾开销：TPipe 建在类外、ShapeInfo 维数设 0、workspace 不判空、尾部 DCI

## 适用条件

- 耗时在微秒级、单核计算量少，入口初始化和收尾在总耗时里占一定比例的 SIMD 算子。
- 四项写法出自 SIMD 算子优化指南的固定开销部分。DCI 编译选项的文档写明适用于 Ascend 950PR&950DT 系列产品；另外三项的文档没有标注产品型号，TPipe 一项的实测图用的是 `aiv_scalar_time` 和 `aiv_scalar_ratio` 口径，其他平台先核对。
- 不覆盖核数与 kernel 类型的选择，也不覆盖首次搬运的前移，见文末关联。

## 要点

**TPipe 对象建在 kernel 入口，算子类里只存指针。** TPipe 用来管理全局内存和同步，用户可以调用它的接口为 TQue、TBuf 分配内存。常量折叠和常量传播是编译器在编译时做的优化：变量只初始化过一次或只赋值过一次时，变量值尽量驻留在寄存器中，后续使用变量时减少读内存的操作。TPipe 对象在算子类里定义并初始化时，它的内存空间处在算子类对象的内存空间之内；创建 TPipe 对象会设置全局变量的 TPipe 指针，算子类对象的内存有被外部污染的风险，编译器于是采取保守策略，不对算子类里的 Scalar 变量做常量折叠和常量传播。任何场景下都建议把 TPipe 对象创建在算子类外部：

```cpp
// 反例：TPipe 是算子类的成员
private:
    TPipe pipe;

// 正例：kernel 入口创建，算子类的 Init 接收指针
extern "C" __global__ __aicore__ void example_kernel(...)
{
    TPipe pipe;
    KernelExample<float> op;
    op.Init(..., &pipe);
}
```

实测 Scalar 优化效果显著：平均时间从 281us 减少到 236us，下降 17%；平均 scalar_time 时延占比从 21% 下降到 17%。Scalar bound（达到上限）的场景可以使用这项优化。

**不用 ShapeInfo 时把维数设为 0。** GlobalTensor 和 LocalTensor 通过 ShapeInfo 类型的成员变量保存 shape 信息，`SetShapeInfo`、`GetShapeInfo` 设置或获取，默认支持的最大维度为 8：

```cpp
struct ShapeInfo {
    uint32_t shape[K_MAX_SHAPE_DIM];
    uint32_t originalShape[K_MAX_SHAPE_DIM];
};
```

每个 Tensor 对象都带着这两个数组。算子不用 ShapeInfo 功能时，在包含 Ascend C 相关头文件之前定义 `K_MAX_SHAPE_DIM` 为 0：

```cpp
#define K_MAX_SHAPE_DIM 0        // 必须在包含 Ascend C 相关头文件之前
#include "kernel_operator.h"
```

每个 Tensor 占用 `K_MAX_SHAPE_DIM * sizeof(uint32_t) * 2` 字节的栈空间，样例里 GlobalTensor 和 LocalTensor 共 4 个，默认值 8 时合计浪费 `K_MAX_SHAPE_DIM * sizeof(uint32_t) * 2 * 4` 字节。减小该值可缩减栈空间，减少 scalar 指令和 cache miss 几率。

**workspace 形参不用再处理。** 编写 kernel 时传入的参数 workspace 已经直接赋值为用户 workspace，无需再通过 `SetSysWorkspace` 和 `GetUserWorkspace` 设置和获取。减少这些冗余判断后，编译器可以在不使用该参数的情况下进一步优化未用到的 workspace 变量：

```cpp
// 反例：冗余判断
if (workspace == nullptr) {
    return;
}
SetSysWorkspace(workspace);
__gm__ uint8_t* userWS = GetUserWorkspace(workspace);
if (userWS == nullptr) {
    return;
}
```

**950 上用 DCI 收尾。** 算子执行结束时要把 DCache 置为无效，防止后续算子继续使用 DCache 中的数据而受到影响。不开启编译选项时，默认增加 DCCI（DataCacheCleanAndInvalid）指令；编译选项加上 `--cce-no-dcache-flush` 后，改为在算子尾部增加 DCI（DataCacheInvalid）指令。DCI 省掉了数据从 DCache 同步到 GM 的 Clean 过程，性能上有一定优势。

DCCI 是一种额外的容错保证：用 `* __gm__` 的方式改写 GM 内存，或调用 `GlobalTensor.SetValue` 时，如果没有正确调用 `DataCacheCleanAndInvalid` 保证 Cache 一致性，编译框架自动插入的 DCCI 恰好能保证算子精度正常。所以只在两种场景开启这个选项：用 `* __gm__` 改写 GM 内存或调用 `GlobalTensor.SetValue` 时，已正确调用 `DataCacheCleanAndInvalid` 手动把数据从 DCache 回刷到 GM，不依赖框架自动插入的 DCCI；或者算子里没有这两类写法。

## 验证与边界

- TPipe 一项有实测数字（281us 到 236us，scalar_time 占比 21% 到 17%），指南未注明测试产品与 CANN 版本；其余三项只有机制说明，没有耗时数据，收益按算子成对测量。
- `K_MAX_SHAPE_DIM` 的宏定义位置必须在包含 Ascend C 相关头文件之前。算子里用到 `SetShapeInfo` 或 `GetShapeInfo` 时不能设为 0。
- 去掉 workspace 判断的前提是 kernel 形参已经是用户 workspace。REGISTER_NONE_TILING 工程由框架 wrapper 完成这段偏移，kernel 写 workspace 形参就是写用户段；声明大小不对和纯 AIV 取址的例外见[写 workspace 就报 507035 errcode 95](../../debugging/host-and-tiling/err-507035-workspace-reserved.md)。
- 开启 `--cce-no-dcache-flush` 后不再有框架自动插入的 DCCI 兜底，精度异常先查 `* __gm__` 写 GM 和 `GlobalTensor.SetValue` 的地方是否漏了 `DataCacheCleanAndInvalid`。
- 另一份 A2 策略建议把栈变量改成成员变量来减少访存，见[启动到首搬的头开销](launch-init-overhead.md)；成员变量要能被常量折叠，前提是 TPipe 对象不在这个类里。

## 来源与关联

- 来源：avoid_tpipe_init_in_object.md、remove_workspace_redundancy.md、dci_compile_option.md（`ops/ascendc/guides/operator_practice/simd_operator_optimization/overhead_optimization/`），reduce_shapeinfo_optimize_stack.md（`ops/ascendc/guides/operator_practice/simd_operator_optimization/memory_access/`），分别支持 TPipe 位置、workspace 冗余、DCI 选项和 ShapeInfo 维数四项。
- 首次搬运前移到初始化里的做法见[启动到首搬的头开销](launch-init-overhead.md)；TilingData 结构大小的限制见[TilingData 结构要小](../../implementation/tiling-and-launch/compact-tiling-data-struct.md)。
- 微秒级算子减少启动核数见[分核先核对发射核数](../tiling-and-dispatch/activate-all-cores-partitioning.md)，kernel 类型对启动核数的影响见[纯向量 kernel 声明 AIV_ONLY 消除空转 AIC](../tiling-and-dispatch/kernel-ratio-aiv-utilization.md)。
- 手动清 DCache 的写法见[代码顺序不等于可见顺序](../../implementation/sync-and-pipeline/memory-consistency-cache-flush.md)。
