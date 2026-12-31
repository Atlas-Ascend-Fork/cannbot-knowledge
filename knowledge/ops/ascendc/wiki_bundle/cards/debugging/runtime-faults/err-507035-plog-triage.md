---
title: 507035 向量核异常：从 plog 取出错现场并二分到最小触发单元
summary: aclrtSynchronizeStream 返回 507035 或 507015 而 stdout 只有错误码时，先取 plog 提取 errorStr/errorcode 再改代码：按位图定故障核型，按 errcode、fault kernel、入参指针表缩小范围；全量用例同时失败先强制单 tiling 路径隔离，最后用跳层二分和 DevMalloc 对账落到具体代码。
use_when:
  - 流同步返回 507035 或 507015，日志里只有错误码和调用点行号，plog 里绝大多数是 ATRACE 和 INFO 行
  - plog 的 Bit map is 行不会判读，拿不准 aicore exception 报文出在 AIC 还是 AIV
  - 同一份代码 CPU、Mock、UT 全部通过，上板才在流同步处失败
  - TilingFunc 里打了 OP_LOGI 探针，stdout 看不到任何输出，不知落在哪里
platforms: [950]
exec_model: []
scope: [kernel, host]
tags: [domain/data-movement, domain/memory-layout, symptom/device-error, mechanism/async-fault-surfacing, technique/read-plog, technique/bisect, technique/probe, tool/plog, error/507035, error/507015, error/82, error/263]
status: stable
sources:
  - cannbot-knowledge@c3d47762cd9482933faf6f1787569cc8cd8891c2:ops/ascendc/runbooks/runtime/plog_aivec_exception_diagnosis_507035.md
  - cannbot-knowledge@c3d47762cd9482933faf6f1787569cc8cd8891c2:ops/ascendc/runbooks/runtime/507035_plog_errcode_triage.md
  - cannbot-knowledge@c3d47762cd9482933faf6f1787569cc8cd8891c2:ops/ascendc/runbooks/runtime/507035_tiling_path_bisection_plog.md
  - cannbot-knowledge@c3d47762cd9482933faf6f1787569cc8cd8891c2:ops/ascendc/runbooks/runtime/kernel_runtime_fault_plog_first_triage.md
---

# 507035 向量核异常：从 plog 取出错现场并二分到最小触发单元

## 适用条件

- 用 Ascend C 写的自定义算子在 NPU 上运行时崩溃、挂死或返回错误码（507035、507015 等），stdout 只有错误码和调用位置。初判顺序适用于任何带错误码的运行期故障，不限于向量核异常。
- 在 Ascend 950（arch3510）与 CANN 9.1.0、9.2.0 上验证。plog 的字段名和位图行格式可能随 CANN 版本变化，其他版本先按下面的键名搜。
- 不覆盖 host 侧段错误、编译错误和没有错误码的挂起；host 侧段错误看 stderr 与 core dump 更直接。

## 要点

**先读位图，再读错误码。** device log 里的 `Bit map is` 行逐核标出故障核：`aivmap` 非零是向量核（AIV）故障，`aicmap` 非零才是 Cube 核。`aicore exception` 的报文和 `l1 error info` 字段都不区分核型，有一次 AIV 故障因此被读成 L1 越界，整轮排查都花在 Matmul 缓冲上。

```bash
grep -aE "Bit map is" <plog>/debug/device-0/device-*.log | head -1
```

位图前几轮可能全零（用例还在初始化），要看失败用例执行时刻附近的那一行。做单核最小化实验时，位图会收缩成一个 bit，可以反过来确认实验设计是否生效。

**先取日志，再改代码。** 任何运行期错误码的第一步是找到 plog 并提取 errorStr，之后才轮到二分 kernel。日志根目录按优先级解析：`$ASCEND_PROCESS_LOG_PATH`、`$ASCEND_WORK_PATH`、默认 `$HOME/ascend/log`，运行期明细在 `debug/plog/` 下：

```bash
LOG_ROOT="${ASCEND_PROCESS_LOG_PATH:-${ASCEND_WORK_PATH:-$HOME/ascend/log}}"
find "$LOG_ROOT/debug/plog" -type f -mmin 5   # 刚崩溃那一轮的日志
grep -rEi "errorStr|errcode|507015|507035|aicore exception|out of range|illegal instruction" \
  "$LOG_ROOT/debug/plog" | tail -30
```

不读日志就动手二分，代价有实例：一次 host 侧 workspace 声明错误被当成 int8 DataCopy 对齐问题排查了几十轮。errorStr 命中以下签名时直接定向，跳过对应方向的二分：

| errorStr / 报文签名 | 优先方向 |
| --- | --- |
| errcode 95，The DDR address of the MTE instruction is out of range | host workspace 与 GM 偏移：先查 TilingFunc 的 ws[0] 声明 |
| 507015、subErrType:4 带 fixp_error、快速返回 | host 侧 NPU 争用，先看 `npu-smi` 的 AICore 占用 |
| 507015、subErrType:4 且 L0 read/write conflict in the MTE (same address) | MIX catlass 的每核一个 Arch::Resource 约束被破坏，先查资源对象生命周期 |
| 507015、subErrType:4 且 The configuration of FIXP is illegal | 静态 Fixpipe 配置错（layout/stride 构造参数）；快速返回是硬件陷阱，watchdog 超时才是挂起 |
| 507035 报文含 illegal instruction | UB 越界、队列误用一类 |
| 段错误且无任何设备诊断 | msopgen 生成代码的参数顺序、MIX 的 clearWorkspace |
| 只结果错、不崩 | 转精度与多核竞争路径 |

**打开 plog。** 设备侧的 errcode、fault kernel 和入参指针只写进 plog，stdout 覆盖不到：

```bash
export ASCEND_GLOBAL_LOG_LEVEL=1 ASCEND_SLOG_PRINT_TO_STDOUT=0 ASCEND_PROCESS_LOG_PATH=~/plog
rm -rf ~/plog/* && ./test_aclnn
```

`ASCEND_PROCESS_LOG_PATH` 不要指到 `/tmp` 下面，可能 Permission denied。不设置时默认写在 `~/ascend/log/debug/plog/`，设备日志在 `~/ascend/log/debug/device-0/`。日志里 ATRACE 和 INFO 行占绝大多数，只按下面几类键搜：

```bash
grep "Bit map is :" ~/plog/debug/device-0/*.log | tail -10
grep -iE "errcode|errorStr|out of bounds|tilingKey|fault kernel_name" ~/plog/debug/plog/*.log | head -10
grep "GetArgsInfo.*AIC_INFO.*args" -A2 ~/plog/debug/plog/*.log | head -20
grep -i "DevMalloc" ~/plog/debug/plog/*.log | grep -v "size=64" | head -20
```

**四类证据各回答一个问题。**

| plog 里的内容 | 回答什么 |
| --- | --- |
| `The extend info: errcode:(N) errorStr: ...` | 哪一类访存越界，见下表；括号里是（主码, 子码）二元组，不是错误码列表 |
| `fault kernel_name=<Op>_<hash>_<k>` | 崩的是哪个 tilingKey 变体，`_k` 后缀可直接定位模板实例 |
| `GetArgsInfo: ... args(0 to N) after execute:0x...` | kernel 实际收到的指针，占位地址和空指针在这里现形；AIC_INFO 段还带 blockDim 与 tiling 数据逐 int64 展开 |
| `ProcessDavidStarsCoreErrorInfo ... error code = N, pc ...` | 哪个核出错、PC 偏移、MTE 和 VEC 的错误位 |

实测过的 errcode：

| errcode | errorStr | 指向 |
| --- | --- | --- |
| 95 | The DDR address of the MTE instruction is out of range | MTE 搬运的 GM 地址越界：查输出指针、workspace 指针和 GM 偏移 |
| 264 | The address for scalar to access GM is invalid | 标量读写 GM 的地址无效：查 workspace 大小和指针 |
| 271 | The address for scalar to access the internal buffer is out of bounds | 标量读写 UB 越界：查 ubFactor、缓冲大小和索引上界 |
| 82 | The address for MTE2 to write UB and MTE3 to write L1/UB is out of bounds | MTE2 写 UB（或 MTE3 写 L1/UB）越界：核 CopyIn 的 tile 字节数与缓冲大小 |
| 82 叠加 341 | 上述串加 The address for VEC to access UB is out of bounds | 向量单元访问 UB 也越界，越界 tile 常同时触发两段 |
| 263 叠加 82 | The address for scalar to use is unaligned or out of bounds ... | 标量/GM 地址未对齐越界或 GM 地址超 48 位，多为源地址算错 |

其他 errcode 到 `$ASCEND_HOME_PATH/include/acl/error_codes/rt_error_codes.h` 和 plog 上下文里查。

**全量用例同时失败时先做路径隔离。** 多 TilingKey 路径的算子从第一条用例起全部失败（超时或 507035），先在 TilingFunc 里临时硬编码走最简路径再重编重跑：

```cpp
uint32_t tilingPath = isContiguous ? 1 : 2;
// DEBUG: 临时强制单路径隔离
tilingPath = 1;
```

全量转 PASS 说明问题在被禁用的路径；仍崩说明问题在公共路径或环境。一轮重编砍掉一半搜索空间。在可疑分支用 `OP_LOGI(context, "DEBUG ...", ...)` 打点后，host 侧 OP_LOGI 不进 stdout，落在**运行用户**家目录的 plog 里：

```bash
ls -lt ~<运行用户>/ascend/log/debug/plog/ | head -5
grep -i "DEBUG DetectContiguity" ~<运行用户>/ascend/log/debug/plog/plog-<pid>_*.log
```

找不到日志先确认运行用户（ps 看属主）再按 PID 取最新时间戳文件，`/var/log/npu` 与其他用户目录大概率扑空。跑测试二进制加 `stdbuf -o0` 关 stdout 缓冲；判超时逐条看 FAIL 文本而不是整体 exit code（124 既可能是慢也可能是逐条超时）。探针定位完成后移除。

**plog 只给到指令类，给不到代码行。** 把可疑路径逐层短路，每轮重新编译后只跑失败用例：先把某一层换成已知正确的旧路径，仍然失败就排除这一层；只短路其中的 workspace 写函数后全部通过，最小触发单元就是它。计算链也可以这样裁，把某一段换成最简拷贝，看访问哪块 GM 时崩。

**用读试验区分两种原因。** 把可疑的 GM 写改成读 32 字节到 UB：读也崩，是指针无效；读正常而写才崩，问题在写法，比如对齐或 blockLength。

**用 DevMalloc 对账。** tiling 声明了 880 字节的 workspace，plog 里却只有 `size=64` 的分配记录（tiling data），说明上层返回的 workspaceSize 是 0，这块缓冲从未分配。对账只能证明没有分配，为什么没有分配要回到 `aclnnGetWorkspaceSize` 去查。

**崩溃可能没有 plog 标记。** 个别 507035 场景在 plog 里搜不到任何错误关键字，这时跳层二分和读试验是仅有的手段。

## 验证与边界

- 以上流程在两条独立联调（CANN 9.1.0 与 9.2.0，Ascend 950）上反复使用；位图判读在 507015 的 MIX 形态下经单核实验印证。
- errcode 82、263 及 (82,341) 组合在 softplus_v2_grad 等广播用例的 plog 原文观测到，并各自对应一类缺陷（tile 超 UB 的切分轴错位、1D 拷贝循环源地址越界）；子码 341 的精确硬件含义未查到官方对照，解读以 errorStr 文本为准。
- 路径隔离与 OP_LOGI 探针在 Ascend950PR、CANN 9.1.0 的双 TilingKey 算子上完整闭环（强制路径后全量转 PASS，探针命中 stride 未填充）。OP_LOGI 落 plog 的结论限该实测环境；另一环境（CANN 9.0.0-beta.2 的 opp/vendors 安装算子）曾观测到 host OP_LOGI 不进 stdout 也无对应 plog，跨版本使用前先确认日志可达性。
- 强制单路径法要求路径间可独立编译执行；故障在两路径公共段时二分不收敛（第一轮仍崩即暴露）。
- 位图的分段和 bit 与核号的对应是从行为实验归纳的，没有找到官方字段文档，换 CANN 版本先确认再用。
- `l1 error info` 非零而故障在 AIV 的反例只观测到一次，成因没有解释。
- 跳层二分要求被短路的那一层不影响判据；短路本身改变语义时（比如去掉了同步），结论只对被试路径成立。
- 507035 和 507015 是流同步层面的错误码，内存越界、非法地址都会走到这里。errcode 95 且和 workspace 有关时，看关联卡片；errcode 271/82 的 UB 预算类成因见同目录的预算对账卡。

## 来源与关联

- 来源：plog_aivec_exception_diagnosis_507035.md（`ops/ascendc/runbooks/runtime/`），支持位图判读、四类证据、跳层二分与 DevMalloc 对账；507035_plog_errcode_triage.md（同目录），支持 errcode 82/263/341 语义与 AIC_INFO 解读；507035_tiling_path_bisection_plog.md（同目录），支持强制单路径隔离与 OP_LOGI 探针；kernel_runtime_fault_plog_first_triage.md（同目录），支持先取日志再改代码的初判顺序与 errorStr 分诊表。
- errcode 95 的一种常见成因（workspace 声明少了系统保留区）见 [写 workspace 就报 507035](../host-and-tiling/err-507035-workspace-reserved.md)。
- errcode 271 等预算对账类成因见 [tiling 的 UB 预算与 kernel 实际分配对不上](err-507035-tiling-ub-budget.md)。
- 区分环境争用、卡状态异常与批跑状态连带见 [507035 与 507015 先判环境与隔离重跑](../diagnosis-methods/err-507035-isolated-probe-triage.md)。
- 507035 与 507015 的分级恢复与设备复位边界见 [507035 与 507015 分级恢复与设备复位边界](../diagnosis-methods/err-507035-recovery-reset.md)。
