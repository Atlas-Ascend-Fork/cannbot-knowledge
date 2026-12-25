---
title: errcode 341：tmpBuffer 按中间结果 dtype 分配、却按输入 dtype 步长访问触发 UB 越界
summary: UB 上存 fp32 中间结果的 tmpBuffer 按 float 的 32B 对齐元素数分配，访问行步长却误用输入 dtype 的 32B 对齐元素数时，低精度输入下访问总量超过分配，硬件报 error code 341（VEC access UB out of bounds），常是 blockDim 个核全报。判别靠解 AIC_INFO 的 tiling data 加重建分配/访问字节算式；修法是让访问跟分配走。
use_when:
  - 编译一次通过，测试工具或直调运行立即报 error code = 341，无编译告警
  - 同一 tilingKey 下 blockDim 个核同时全报错，tiling data 与源码逐字段一致
  - bfloat16/float16 输入崩溃而 int32 输入同 shape 不崩
platforms: [950]
exec_model: [regbase]
scope: [kernel]
tags: [domain/memory-layout, symptom/device-error, symptom/oob, mechanism/dma-stride, technique/read-plog, technique/probe, api/InitBuffer, api/DataCopy, tool/plog, error/341]
status: stable
sources:
  - cannbot-knowledge@c3d47762cd9482933faf6f1787569cc8cd8891c2:ops/ascendc/runbooks/compilation/tmpbuffer_ub_341.md
---

# errcode 341：tmpBuffer 按中间结果 dtype 分配、却按输入 dtype 步长访问触发 UB 越界

## 适用条件

- kernel 在 UB 上存与输入 dtype 不同的中间结果（典型：输入 bfloat16/float16，中间结果 float32），对这块缓冲做按行步长的 `DataCopy` 或向量访问。报错形态是运行期 341，编译无告警。
- 实测平台：Ascend 950（arch35/DAV_3510），CANN 9.1.0，直调运行的 nlast kernel，bfloat16 输入在行宽非 8 倍数时触发；int32 输入同 shape 不触发的反证亦实测。
- 不覆盖 tiling data 本身算错的场景（判别流程先排除 tiling），不覆盖 GM 侧 stride 问题；arch22/a2/a3 上同型双步长代码未验证，迁移前先核对对应头文件是否含同一访问模式。

## 要点

**判别三步：取错误、解 tiling data、重建字节账。**

1. 取 AIC_INFO 段的错误行，确认 `error code = 341`、errorStr 为 `The address for VEC to access UB is out of bounds. subErrType: 0x4`，并核对是否 blockDim 个核全报。全体核同报通常意味着系统性越界，偶发对齐类问题的可能性低。
2. 解码 tiling data 排除 tiling 侧：AIC_INFO 的 args 前 6 个是 GM 地址指针，从 `args[6]` 起才按 TilingData 结构体字段顺序逐字段解析。凭字段名相似跨段配对会得出"FormerBlock/TailBlock 参数被交换、要重装 tiling 库"的假结论，实测反例中 tiling data 与源码逐字段一致，根因在 kernel。
3. 重建分配与访问的 字节算式。从 kernel 源码取两条式子：分配 `InitBuffer(tmpBuffer, rows * <分配步长> * sizeof(float))` 的分配步长，与访问 `tmpXPtr + i * <访问步长>` 的行步长。用 tiling data 里的行数计算两侧总量，访问总量大于分配总量即定位；越界行号约为 `分配总量 / (<访问步长> * sizeof(float))`。

实测算式（bfloat16 输入、行宽 36、303 行）：float32 的 32B 对齐元素数是 `ceil(36/8)*8 = 40`，输入 dtype 的 32B 对齐元素数是 `ceil(36/16)*16 = 48`。分配按 40 走：`303 * 40 * 4 = 48480` 字节；访问按 48 走：`303 * 48 * 4 = 58176` 字节，越界点在第 252 行附近。int32 时两个步长同为 40，故不触发。

**处理：让访问跟分配走，不让分配跟访问走。** 中间结果是 float32，统一用 float32 的 32B 对齐步长访问（40 比 48 省空间），反方向改分配会多占 UB，在紧张的 nlast 场景挤掉别的缓冲。引入双步长变量时逐处核对每个 `i * <步长>` 访问点用的哪个变量：主循环、尾循环、dst 写、y 写覆盖不同分支，只改一处漏掉其余仍会在对应分支越界。

**预防。** 中间结果 dtype 与输入 dtype 不同时，分配步长与访问行步长必须同源；引入成对的步长变量后，把每个访问点与变量名核对一遍再提交。

## 验证与边界

- 触发形态（bfloat16、行宽 36、56 核全报）与反证（int32 两步长同值 40 不触发）均为 950、CANN 9.1.0 实测；字节账 48480 对 58176 由 AIC_INFO tiling data 解码加 kernel 源码步长算式重建。
- 修复侧的边界：4 处访问点改步长的逐字代码与修后回归未从原始记录完整恢复，"改步长即修复"是强推断而非已闭环实测；提交修复后应跑全量用例确认 341 消失。
- 行宽恰为 16 的倍数（bfloat16）或 8 的倍数（float32）时两步长相等，不触发；差值缩小但不为零的组合仍需按算式核对。
- a2/a3 未验证：同名算子的 arch22 实现是否使用相同 buffer 布局未核对，迁移前先查对应头文件是否有 `i * <输入 dtype 步长>` 访问中间 fp32 缓冲。

## 来源与关联

- 来源：tmpbuffer_ub_341.md（`ops/ascendc/runbooks/compilation/`），支持判别三步、实测字节账与全部边界。
- plog 的取法与 errcode 分诊见 [507035 向量核异常排查](err-507035-plog-triage.md)。
- 搬运侧 stride 单位与尾块取整见 [DataCopyExtParams 的 stride 单位与尾块取整](../../implementation/data-movement/datacopyextparams-stride-tail-round.md)。
- 向量 API 基址 32B 对齐的另一类越界见 [向量 API 基址与切片须 32B 对齐](err-507035-vector-32b-align.md)。
