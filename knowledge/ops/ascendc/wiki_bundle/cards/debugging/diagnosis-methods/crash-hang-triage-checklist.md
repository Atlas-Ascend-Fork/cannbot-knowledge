---
title: "程序崩溃、Kernel 挂起超时与偶发异常的分流定位流程"
summary: "面对进程崩溃、Kernel 卡死超时或偶发难以复现的设备异常时，先按崩溃走 coredump/GDB、卡死走 plog 提取首错与挂起位置、堆栈不明或偶发异常走 mssanitizer 内存检测三条主线分层取证，避免盲改代码。"
use_when:
  - "算子运行发生段错误崩溃、长时间卡死无返回或偶发异常且堆栈信息不清晰"
  - "需要在 coredump、plog 错误码解析与 mssanitizer 内存越界检测之间选择首选定位手段"
platforms: [a2, a3, 950]
exec_model: []
scope: [host, kernel]
tags: [domain/verification, symptom/crash, symptom/hang, mechanism/async-fault-surfacing, technique/read-plog, tool/plog]
status: stable
sources:
  - "https://gitcode.com/ascendc-agent/workbench/blob/9a65db69b98e07b0e5779209529c8c64ad46e0a3/modules/skills/debug/asc-harness-debug-diagnose-runtime-fault/references/crash_workflow.md"
---

# 程序崩溃、Kernel 挂起超时与偶发异常的分流定位流程

## 适用条件

适用于算子在主机侧或设备侧执行过程中发生进程段错误、非法指令崩溃、Kernel 挂起超时以及偶发性内存破坏等运行期故障的初期定性分流。在修改任何源码之前都应先按以下决策树锁定首选证据链。

# 卡死/崩溃调试工作流程

### 快速决策树

```
程序无法运行完或偶发崩溃
    │
    ├─ 程序崩溃？
    │   └─ Coredump 调试
    │       ├─ GDB 分析 coredump 文件
    │       └─ 如堆栈不清晰 → 流程3：mssanitizer 主动检测内存错误
    │
    ├─ 程序卡死/超时？
    │   └─ Kernel挂起调试 → 查看plog → 定位卡死位置
    │
    └─ 偶发崩溃/怀疑内存错误导致异常？
        └─ 流程3：mssanitizer 主动检测内存错误
            ├─ 堆栈不清晰
            ├─ 偶发崩溃无法复现
            └─ aic error 代码逻辑复杂
```

## 要点

### 三条主线取证与定位策略

1. **进程崩溃（Coredump 路径）**：立即确认系统已开启 `ulimit -c unlimited` 并保留 core 文件与同版本带符号二进制，使用 GDB 执行 `bt` 核查崩溃帧落在 Host Tiling、aclnn 接入层还是运行时库；若栈帧被破坏或指向驱动内部而无清晰业务源码位置，说明存在上游内存写坏，应转入 msSanitizer 主动检测。
2. **Kernel 卡死或超时（plog 路径）**：第一时间归档 `$ASCEND_PROCESS_LOG_PATH` 或默认 `~/ascend/log/debug/plog` 下的首条报错日志，检索 `AICORE`、`507015`、`507035`、`timeout` 等错误码与异常 PC，区分同步事件未配平导致的死锁、非法 DMA 越界触发的异步错误，还是超长计算循环引发的超时。
3. **偶发崩溃或复杂 AIC 错误（msSanitizer 路径）**：当故障仅在特定多核并行度或批量回归下偶现、GDB 堆栈不可靠或设备侧同步逻辑复杂时，直接使用 msSanitizer 对 GM、UB、L1、L0 做实时越界、未初始化读与数据竞争检测。

### 流程1：Kernel挂起调试

### Step 1: 查看plog日志

```bash
# plog 默认路径
ls $HOME/ascend/log/debug/plog/plog-pid_*.log

# 或开启日志打屏
export ASCEND_SLOG_PRINT_TO_STDOUT=1

# 使用 parse_plog.py 解析日志（脚本位于 crash-debug skill 的 scripts/ 目录）
python3 scripts/parse_plog.py <plog_file>
```

### Step 2: 分析plog内容

**核心超时**

```
症状：日志中出现 "timeout" 或程序长时间无响应

可能原因：
    ├─ Buffer 复用冲突 → 检查 UB 地址范围、生命周期及复用前同步
    ├─ 死锁 → 检查 asc_sync_notify/asc_sync_wait 配对
    ├─ 无限循环 → 检查循环终止条件
    └─ 阻塞操作 → 检查同步点
```

**内存访问越界**

```
症状：aic error 或 程序长时间无响应

可能原因：
    ├─ asc_copy_gm2ub/asc_copy_ub2gm 长度错误 → 检查 size 参数（单位为字节）
    ├─ GM 地址错误 → 检查 offset 计算
    ├─ UB 访问越界 → 检查 buffer 大小
    └─ 非对齐访问 → 检查 32 字节对齐
```

### Step 3: Kernel调试方法

**方法1：Printf调试**

```cpp
// 在 Kernel 中打印关键变量
printf("blockLength=%llu, tileNum=%llu\n", blockLength_, tileNum_);
```

**方法2：asc_dump_ubuf调试**

```cpp
// 打印 UB 数据内容（需包含 "utils/debug/asc_dump.h"，xUb 为已有 UB 数据指针）
__ubuf__ T* xLocal = xUb;
asc_dump_ubuf(xLocal, 0, 128);  // 打印前128个元素
```

**方法3：单步调试（msDebug）**

```bash
# 使用 msDebug 工具进行单步调试
# 参考：https://www.hiascend.com/document/redirect/CannCommunityToolMsdebug
```

### 流程2：Coredump 调试（程序崩溃）

**适用场景**：程序崩溃、Segmentation Fault、Abort

### Step 1: 启用 coredump

```bash
ulimit -c unlimited  # 启用 coredump
```

### Step 2: 生成并分析 coredump

```bash
# 运行程序（崩溃时生成 core 文件）
./your_executable

# 使用 GDB 分析 coredump
gdb <executable> <core_file>

# GDB 常用命令
bt              # 查看调用栈
bt full         # 查看完整调用栈（包含局部变量）
frame N         # 切换到第 N 层栈帧
info locals     # 查看局部变量
p variable      # 打印变量值
```

### Step 3: 定位问题

常见崩溃原因：

## 验证与边界

定位阶段必须保留首错 plog、复现输入 shape 与实际加载的算子库路径，避免多次重试冲掉原始现场。验证修复时应在最小复现用例与多核完整批量场景下连续回归，确认不再触发超时、段错误或隐性越界。

通过最小隔离实验确认根因后再实施修正，修复后须覆盖正常、边界与极端输入回归全部精度及功能用例，确保未引入副作用或性能异常。

## 来源与关联

- 原始参考：[`crash_workflow.md`](https://gitcode.com/ascendc-agent/workbench/blob/9a65db69b98e07b0e5779209529c8c64ad46e0a3/modules/skills/debug/asc-harness-debug-diagnose-runtime-fault/references/crash_workflow.md)（CANN Open Software License Agreement Version 2.0）。
- 相关知识卡：[关联主题](../runtime-faults/err-507035-plog-triage.md)。
