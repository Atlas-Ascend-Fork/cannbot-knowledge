---
type: "Runbook"
title: "RunOpApi 延迟回调需按值捕获局部 launch vector"
description: "多 tensor 合并到一个 RunOpApi lambda 时，引用捕获局部 pointer/tiling vector 会悬空；按值捕获保住提交参数。"
tags: ["task.debugging", "topic.implementation.synchronization"]
status: stable
sources: []
created_at: "2026-08-14T03:54:37Z"
updated_at: "2026-12-03T04:32:40Z"
platforms: ["a3", "950"]
---

# RunOpApi 延迟回调需按值捕获局部 launch vector

## 现象

Host 为 TensorList 预先收集 GM pointer 和 tiling 参数，再用一个 `OpCommand::RunOpApi` 回调依次 launch 多个 kernel。构建通过，但多 tensor 冒烟在首组输出前静默挂起；相邻实现也曾表现为输出大幅错误或 NaN。

## 适用场景

- 工程形态：classic Ascend C 直调 kernel 的编译、链接或运行工程。
- API 路径：`RunOpApi`、`OpCommand`、`lambda`、`TensorList` 所在的 kernel、host 或构建接口链。
- 验证平台与版本：原局部 vector 案例为 Atlas A3，确切 CANN 版本未留存。正常的队列时序与参数身份另在 Ascend950DT、CANN 9.1.0 上实测。
- 适用粒度：`exact_task`，只覆盖相同 RunOpApi 延迟回调与局部发射状态生命周期。
- 路线优先级：`recommended_fastpath`。
- 不适用/停止边界：错误信号、API 契约或数据路径与本卡不一致时停止套用；修复后未闭合原信号则回到根因诊断。

## 根因

### Atlas A3 的原用例

唯一根因是延迟执行的 lambda 通过引用捕获局部 vector。包装函数结束后，vector 对象及其 storage 已失效；回调再读取 `size()`、pointer 或 tiling 参数即产生悬空访问。捕获标量按值而只对 vector 用引用，并不能保证 vector 生命周期。

### Host 提交到回调的时序探针

回调里读到变化的参数时，在 Host 编译单元用 `fprintf(stderr, ...)` 记录同一调用编号、单调时钟和线程 ID。依次标记提交前后、调用帧离开前、回调入口、读取捕获值前和 launch 调用前后，再保留首次 stream 同步的结果。调用编号按值捕获，日志字段不读取可能已释放的对象。用同一输入比较，避免缓冲 stdout 在崩溃时丢失标记。确认使用的扩展文件路径和散列。

同一调用号也应写入闭包构造时的记录，保存当时按值持有的选择或对象身份，再与回调实取值核对。若用相同 Host 包装和发射入口换成空核，先确认空核制品确已加载，逐点比较 launch 调用前后与首次同步记录。换空核后仍在首次同步附近失败，只能缩小排查范围；是否已发射、回调是否访问失效对象，各需对应标记。

## 解决配方

把回调执行期需要的 pointer/tiling vector 全部按值捕获。以下是同一完整 callable 的 before/after，launch 分支未改变。

### before

`csrc/ops/foreach_addcdiv_scalar/op_plugin/foreach_addcdiv_scalar_plugin.cpp`，`acl_call`，修复前：

```cpp
    auto acl_call = [=, &x1Ptrs, &x2Ptrs, &x3Ptrs, &yPtrs,
                        &totalLens, &numBlocksV, &blockLens, &tileSizes, &hostKeys]() -> int {
        for (size_t i = 0; i < x1Ptrs.size(); ++i) {
            if (dtype == torch::kFloat32) {
                launch_foreach_addcdiv_scalar_float(
                    x1Ptrs[i], x2Ptrs[i], x3Ptrs[i], yPtrs[i], scalar_f,
                    totalLens[i], numBlocksV[i], blockLens[i],
                    static_cast<uint32_t>(tileSizes[i]), hostKeys[i], stream);
            } else if (dtype == torch::kFloat16) {
                launch_foreach_addcdiv_scalar_half(
                    x1Ptrs[i], x2Ptrs[i], x3Ptrs[i], yPtrs[i], scalar_f,
                    totalLens[i], numBlocksV[i], blockLens[i],
                    static_cast<uint32_t>(tileSizes[i]), hostKeys[i], stream);
            } else if (dtype == torch::kBFloat16) {
                launch_foreach_addcdiv_scalar_bfloat16(
                    x1Ptrs[i], x2Ptrs[i], x3Ptrs[i], yPtrs[i], scalar_f,
                    totalLens[i], numBlocksV[i], blockLens[i],
                    static_cast<uint32_t>(tileSizes[i]), hostKeys[i], stream);
            }
        }
        return 0;
    };
    at_npu::native::OpCommand::RunOpApi("ForeachAddcdivScalar", acl_call);
    return out;
}
```

### after

同文件、同 callable，修复后：

```cpp
    auto acl_call = [=]() -> int {
        for (size_t i = 0; i < x1Ptrs.size(); ++i) {
            if (dtype == torch::kFloat32) {
                launch_foreach_addcdiv_scalar_float(
                    x1Ptrs[i], x2Ptrs[i], x3Ptrs[i], yPtrs[i], scalar_f,
                    totalLens[i], numBlocksV[i], blockLens[i],
                    static_cast<uint32_t>(tileSizes[i]), hostKeys[i], stream);
            } else if (dtype == torch::kFloat16) {
                launch_foreach_addcdiv_scalar_half(
                    x1Ptrs[i], x2Ptrs[i], x3Ptrs[i], yPtrs[i], scalar_f,
                    totalLens[i], numBlocksV[i], blockLens[i],
                    static_cast<uint32_t>(tileSizes[i]), hostKeys[i], stream);
            } else if (dtype == torch::kBFloat16) {
                launch_foreach_addcdiv_scalar_bfloat16(
                    x1Ptrs[i], x2Ptrs[i], x3Ptrs[i], yPtrs[i], scalar_f,
                    totalLens[i], numBlocksV[i], blockLens[i],
                    static_cast<uint32_t>(tileSizes[i]), hostKeys[i], stream);
            }
        }
        return 0;
    };
    at_npu::native::OpCommand::RunOpApi("ForeachAddcdivScalar", acl_call);
    return out;
}
```

## 设计决策

按值捕获复制的是 GM pointer 与 tiling 标量 vector，不复制 tensor payload。若要捕获 Tensor handle，也应按值复制 handle 以延长引用计数。只有 API 明确保证同步立即调用时，引用捕获局部对象才安全。

## 预防

- 所有交给异步/延迟 API 的 lambda 做 capture-lifetime 审查。
- 在回调入口检查 vector 长度与第一个 pointer，避免把 Host 悬空误诊为 kernel 算术错误。
- 多 tensor 合并 launch 后同时覆盖 L=1、L>1 和多 dtype 冒烟。

### 已持有的参数也可能选错

在 Ascend950DT、CANN 9.1.0 的真实队列回调中，调用方保存两个合法的偏置张量直到同步结束。构造闭包时选择 0，并按值保存该编号。在提交闭包前，调用方把当前编号更新为 1。回调的实际单行修复如下。

```diff
- const unsigned selected = current->load();
+ const unsigned selected = saved;
```

## 验证信号

### Atlas A3 的原始验证

以下信号均来自本次开发会话修复前后的实际构建、运行或评测输出。

- 修复前：运行只打印首个 fp32 多元素用例标题，未产出该用例结果或完成标记。（来源平台：a3；证据等级: tool_observed）。
- 修复后：fp32/fp16 定向矩阵每项 max_diff=0。（来源平台：a3；证据等级: tool_observed）。
- 修复后：完整运行 20/20，exit=0。（来源平台：a3；证据等级: tool_observed）。

### 正常队列的实际提交与回调

在 Ascend950DT_9582、CANN 9.1.0、torch_npu 2.10.0.post4.dev20260715 上，固定同一线性算子扩展与三个 FP16 用例，分别启动 `TASK_QUEUE_ENABLE=0` 和 `TASK_QUEUE_ENABLE=1`。用同一调用号串联提交、回调、`RunOpApi` 返回和 stream 同步。回调按值持有输入、权重、可选偏置、输出和 tiling 张量，核对这五项的设备存储与实际传给 launch 的指针。无 bias 时仍按该算子的参数约定使用输入占位。（来源平台：950；证据等级：tool_observed）

| 队列配置 | 提交与回调线程 | RunOpApi 返回与回调观察 |
| --- | --- | --- |
| 0 | 三例均同线程 | 三例先记录回调 |
| 1 | 三例均跨线程 | 单 K 段例先记录回调；两个双 K 段例先记录返回 |

三例在两组中的五项存储身份均一致，设备输出与 CPU FP64 参考均为 0/256 差异，两组输出逐位相同。启用队列的进程在同步和结果记录完成后退出 137，禁用队列的进程退出 0。该实验判断实际参数身份和可见时序。单次回调的先后顺序要按运行记录判断，进程退出的原因仍待查。（来源平台：950；证据等级：tool_observed）

### 两个有效偏置的跨线程回调结果

两个带偏置输入各有 256 个 FP16 输出。三个版本使用同一批输入，错值数均为 0→256→0；错误输出逐位符合备用偏置的 CPU 参考。无偏置对照始终正确。九次调用的实际回调均在另一线程，正常和修复用提交前保存的偏置，三版的底层张量全程存活。因此可以在独立核实张量寿命的同时，用选项本身和实际传入的存储定位参数改变的环节。（来源平台：950；证据等级：tool_observed）

## 失效边界

- vector 中若存裸指针，仍需保证底层 tensor/GM storage 生命周期覆盖回调。
- 长期缓存 callable 会延长所有按值捕获对象寿命，应定义释放时点。
- 原局部 vector 引用失效的案例闭环仅覆盖 Atlas A3。950DT 的结论限已持有参数的正常队列运行。

按值复制 vector 可保留其元素；如果元素是裸指针，复制不会延长 pointee 的寿命。跟踪实际 tensor、tiling 存储或其他 owner 的释放点，按调用方所有权合同保留到回调读取及设备消费结束。按值保存 Tensor 句柄是否覆盖设备异步寿命，要按对应的 Torch 和 Runtime 路径核对。

## 坏实践

- 混合 `[=, &localVectors...]` 并假定 `RunOpApi` 一定立即执行。
- 看到 NaN 或随机大误差就修改 kernel 数学逻辑，未先确认 Host launch 参数仍有效。
- 只用 L=1 测试 TensorList wrapper；它不能覆盖 vector 遍历和生命周期问题。

## 误诊

多 dtype、多个输出同时异常且复现位置随运行变化时，应先检查 callback 生命周期；单个 AscendC 指令精度问题通常不会让 Host vector 的控制数据失效。
