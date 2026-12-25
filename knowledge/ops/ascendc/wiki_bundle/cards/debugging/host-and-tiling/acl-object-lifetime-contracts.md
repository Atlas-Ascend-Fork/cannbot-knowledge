---
title: aclnn host 对象生命周期：executor 每轮新建，TensorList 接管成员所有权
summary: 同进程循环或连跑 aclnn 时崩在 double free 或下一个用例段错误，多为销毁了框架仍在使用的 host 对象。CANN 9.1.0 上 aclOpExecutor 由框架管理，跨调用复用或手动释放都会 double free；框架还可能跨调用缓存 tensor 指针；aclDestroyTensorList 已销毁成员 tensor，再逐个销毁成员是二次释放。
use_when:
  - glibc 报 free(): double free detected in tcache 2 或 corrupted size vs. prev_size in fastbins
  - 单用例独跑通过，同进程连跑第 2 个用例在 GetWorkspaceSize 阶段 Segmentation fault（exit 139）
  - 上一用例清理打印 done，下一个用例在创建张量时才段错误
  - 性能循环只调一次 GetWorkspaceSize，循环体反复用同一个 executor 调 aclnn 接口
platforms: [950]
exec_model: []
scope: [host]
tags: [domain/aclnn-integration, symptom/crash, mechanism/executor-cache, mechanism/buffer-reuse, technique/probe, api/aclDestroyTensorList, api/aclDestroyTensor, api/aclDestroyAclOpExecutor, api/aclrtFree, tool/acl, error/139]
status: stable
sources:
  - cannbot-knowledge@c3d47762cd9482933faf6f1787569cc8cd8891c2:ops/ascendc/runbooks/compilation/acl_op_executor_reuse_double_free.md
  - cannbot-knowledge@c3d47762cd9482933faf6f1787569cc8cd8891c2:ops/ascendc/runbooks/compilation/aclnn_cached_tensor_pointer_destroy_segfault.md
  - cannbot-knowledge@c3d47762cd9482933faf6f1787569cc8cd8891c2:ops/ascendc/runbooks/runtime/acldestroytensorlist_owns_member_tensors.md
---

# aclnn host 对象生命周期：executor 每轮新建，TensorList 接管成员所有权

## 适用条件

- aclnn 两段式接口（`aclnnXxxGetWorkspaceSize` + `aclnnXxx`）的 host 侧代码在同一进程里多次调用：性能压测循环、批量推理、多用例 ST、PyTorch 适配层。单次调用建一次 executor 调一次后由框架回收的模式从未因本卡问题崩溃。
- 三条契约都在 Ascend950PR、CANN 9.1.0 上经修复前后对照实测；其他 CANN 版本的生命周期语义未验证。
- 不覆盖同进程相同 shape、不同属性交替执行导致的结果错乱，那是框架缓存旧执行上下文的另一个问题。

## 要点

**先按崩溃形态对号。**

| 崩溃形态 | 破坏的契约 |
| --- | --- |
| 性能循环第二轮起 `free(): double free detected in tcache 2` 或 `corrupted size vs. prev_size in fastbins` | executor 被跨调用复用 |
| 计算全部正确，进程收尾时 tcache abort | TensorList 与成员被重复销毁 |
| 单跑通过，同进程第 2 个用例在 GetWorkspaceSize 的 L0 调用内段错误 | tensor host 对象销毁后框架缓存悬空 |
| 上一用例清理打印 done，下一用例在创建张量时段错误 | 同上，堆破坏延迟爆炸 |

**契约一：executor 由框架管理，一次调用一个。** CANN 9.1.0 的公共头文件没有显式释放 executor 的接口；`aclDestroyAclOpExecutor` 虽由 libnnopbase.so 导出、链接可解析，手动调用实测 double free。GetWorkspaceSize 返回的 executor 在执行段内被框架析构，同一个 executor 用于第二次 aclnnXxx 调用即触发堆损坏；复用必崩、每轮新建稳定，是黑盒对照结论。

性能循环的稳定写法是每次迭代完整重建调用上下文，workspace 按首次探测的大小分配一次、跨迭代复用（裸 device 内存，无生命周期语义）：

```cpp
auto runFull = [&]() {
    aclTensor* inTensor = CreateAclTensor(inputDev, shape, dtype);
    aclTensor* outTensor = CreateAclTensor(outputDev, outShape, dtype);
    uint64_t ws = 0;
    aclOpExecutor* exec = nullptr;
    aclnnXxxGetWorkspaceSize(inTensor, dim, outTensor, &ws, &exec);
    aclnnXxx(workspace, wsSize, exec, stream);
    aclrtSynchronizeStream(stream);
    aclDestroyTensor(inTensor);
    aclDestroyTensor(outTensor);
};
```

GetWorkspaceSize 单次开销远小于大 shape 用例的 kernel 时间；小 shape 由多次统计取均值摊薄，计时窗口因此略偏高。

**契约二：框架可能在 op_cache 里缓存 tensor 指针，逐用例清理要保守。** 同进程多用例场景下，cleanup 逐个 `aclDestroyTensor` 后，第 2 个用例崩在 GetWorkspaceSize 内部的 L0 调用（`ADD_TO_LAUNCHER_LIST_AICORE`）；加 `fprintf(stderr, ...); fflush(stderr);` 打印指针，可见第 2 个用例 L0 层收到的输出 tensor 指针与第 1 个完全相同，说明框架跨用例复用了缓存对象，销毁动作留下悬空指针。已验证的处理分两档：

- 第一档，列表只销毁列表：`aclDestroyTensorList` 会一并释放成员 tensor 的元数据，所以列表创建成功后只调 `aclDestroyTensorList`，再 `aclrtFree` 设备内存；`aclDestroyTensor` 只用于从未入列的 tensor（列表创建失败的回退清理）。RAII 析构按"列表已创建走列表分支、否则逐个销毁成员"分支化。
- 第二档，host 对象全部不销毁：第一档之后第 2 个用例仍段错误时（框架缓存命中该算子），cleanup 只保留 `aclrtFree` 设备内存并把指针清零，tensor、list、IntArray 留给进程退出回收。实测同进程 13 用例全过；每个 tensor host 头部几百字节，用例规模不大时泄漏可忽略。

**契约三的第三种暴露形态是挂起而非崩溃。** 同一份双重释放代码，独立示例进程不崩也不报错，而是清理段挂死：`timeout 120` 得 EXIT=124，且 stdout 重定向到文件时全缓冲，进程被杀前缓冲未刷出，形成"零输出假挂起"。排查顺序：先 `setbuf(stdout, NULL)` 或改 `fprintf(stderr, ...)` 排除缓冲假象，再用同源码手工编译对照锁定源码。计算结果正确但收尾异常，优先回看清理代码而不是计算链。

**长驻进程是最灵敏的测试器。** 同一份"列表加成员都销毁"的清理代码，在短命 C++ ST 的错误回退路径里活了下来，PyTorch 长驻进程收尾必报 tcache abort。封装 acl 资源时先明确哪些句柄被容器接管，析构只销毁自己拥有的；不要把错误路径的防御性全量销毁复制进成功路径。

**定位手段：打印二分清理与创建序列。** 在清理各步骤与下一用例创建张量处逐步打点（`cleanup: aclDestroyTensorList x1List`、`cleanup: done`、`creating tensors[0]...`），崩在创建处就回看上一用例的清理。曾假设 executor 未释放是根因，先销毁 executor 再销毁 tensor 引发 double free，证明 executor 归框架管，悬空源是 tensor 对象；曾怀疑 `l0op::Contiguous` 把 tensor 注册进缓存，跳过后段错误依旧。

## 验证与边界

- 三条契约分别经修复前后对照实测闭合：executor 每轮新建后 9 个用例加 2 个算子全部出数无崩溃；第二档清理后同进程 13 用例 13/13 PASS；第一档清理后 C++ ST 在另修一个独立的 tiling 缓存问题后 5/5 通过、PyTorch 适配层 65/65，进程正常退出。全部在 Ascend950PR、CANN 9.1.0。
- 复用必崩的内部机制（哪块内存被谁释放两次）未读到实现层；"CANN 所有版本 executor 不可复用"不能由此外推，升级版本先重验。
- aclDestroyTensorList 的所有权语义由行为实验闭合，内部实现未读源码；若后续版本列表改为不接管成员，配方需反向调整（逐个销毁成员加只释放容器）。
- 两档清理的关系：第二档适用的算子连销毁 TensorList 都会崩（缓存指向成员 tensor）；另一算子上销毁列表即可稳定连跑。差别大概率在框架是否缓存该算子的 tensor 指针，判别方法是打印第 2 个用例 L0 层收到的指针是否复用。
- `aclDestroyTensorList` 是否释放成员关联的 device 内存未单独验证；device 内存始终由调用方 `aclrtFree`。
- 已验证无效的替代方案：`aclrtResetDevice` 加重建 stream；父进程已初始化 ACL 时 fork 子进程（设备上下文失效，`aclrtSetDevice`/`aclrtMalloc` 报错）。
- 大规模用例或长驻进程下 host 对象累计泄漏量未量化，需要进程级回收策略时另行设计。

## 来源与关联

- 来源：acl_op_executor_reuse_double_free.md（`ops/ascendc/runbooks/compilation/`），支持契约一的复用崩溃、每轮新建配方与 workspace 复用；aclnn_cached_tensor_pointer_destroy_segfault.md（同目录），支持契约二的缓存悬空判别与第二档清理；acldestroytensorlist_owns_member_tensors.md（`ops/ascendc/runbooks/runtime/`），支持契约三的列表所有权与延迟爆炸、收尾 abort、清理段挂起三种暴露形态。
- 框架缓存旧执行上下文引起的属性陈旧与结果错乱见 [单跑通过、批跑失败](err-161002-batch-run-failure.md)。
- fork 隔离作为兜底时的进程形态与驱动耗尽边界见 [fork 隔离与驱动耗尽](../../environment/toolchain/acl-fork-isolation-driver-exhaustion.md)。
