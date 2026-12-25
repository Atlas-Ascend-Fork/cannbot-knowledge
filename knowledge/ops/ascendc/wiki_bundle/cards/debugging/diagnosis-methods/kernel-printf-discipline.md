---
title: kernel 打印与 dump 的纪律：调用形式、输出路由、无输出判别与无打印复验
summary: kernel 侧 printf 和 dump 是带副作用的观测通道：调用形式按版本选，输出按运行入口落到 stdout 或 plog，无输出先排五类原因，dump 数值不可信先核对通道本身。带打印与不带打印结果不同时，一切结论以无打印复验为准。
use_when:
  - 报 no member named 'Printf' in namespace 'AscendC'，或裸 PRINTF 报 use of undeclared identifier
  - kernel 里加了打印，stdout 却看不到输出，怀疑分支没执行
  - 带 PRINTF 的调试构建全对，去掉 PRINTF 就失败，或反向
  - asc_dump 打出的值与同位置预期不符，同一份数据在别处观测是对的
platforms: [950, a2, a3]
exec_model: [simd, simt]
scope: [kernel]
tags: [domain/compute-vector, symptom/test-false-pass, symptom/compile-error, mechanism/macro-expansion, mechanism/vf-context, mechanism/stale-artifact, technique/printf-dump, api/PRINTF, api/ASCENDC_DUMP, api/ASCEND_GLOBAL_LOG_LEVEL, tool/printf, tool/plog]
status: stable
sources:
  - cannbot-knowledge@c3d47762cd9482933faf6f1787569cc8cd8891c2:ops/ascendc/runbooks/runtime/kernel_printf_ascendc_macro_ascendc_dump_bisect.md
  - cannbot-knowledge@c3d47762cd9482933faf6f1787569cc8cd8891c2:ops/ascendc/runbooks/runtime/printf_perturbs_timing_verify_without_printf.md
  - cannbot-knowledge@c3d47762cd9482933faf6f1787569cc8cd8891c2:ops/ascendc/runbooks/runtime/ascendc_printf_plog_routing.md
  - cannbot-knowledge@c3d47762cd9482933faf6f1787569cc8cd8891c2:contrib/ascendc/runbooks/runtime/kernel_printf_no_output_diagnosis.md
  - cannbot-knowledge@c3d47762cd9482933faf6f1787569cc8cd8891c2:contrib/ascendc/runbooks/runtime/kernel_asc_dump_data_untrusted_diagnosis.md
---

# kernel 打印与 dump 的纪律：调用形式、输出路由、无输出判别与无打印复验

## 适用条件

- 在 kernel 里加 printf 或 dump 探针、探针没有输出、dump 读数可疑、或"带打印与不带打印结果不同"时使用。
- 实测平台为 Ascend 950：宏写法与 `ASCENDC_DUMP=1` 在 CANN 9.0.0-beta.2 验证；输出路由、紧同步循环扰动与无打印复验协议在 CANN 9.2.0（Ascend950PR）验证。无输出五类排查与 dump 四项核对来自 asc-devkit 公开调试 Skill 的参考资料（固定 commit），覆盖 950、A3、A2 的 SIMD 支持面，属文档结论，未经上板逐项实测。
- 不覆盖 host 侧打印、CPU 侧调试手段、算子入图框架自身的日志通道，也不覆盖崩溃与错误码的根因分析。

## 要点

**调用形式按实测版本定。** CANN 9.0.0-beta.2（950）上四种写法只有一种编译通过：`AscendC::PRINTF`（大写宏、命名空间限定），宏经 `kernel_operator.h` 的包含链引入，不需要也不能 `#include "kernel_printf.h"`（该头文件不存在，报 fatal error）。前三种写法的报错原文：

```text
error: no member named 'Printf' in namespace 'AscendC'; did you mean 'printf'?
error: use of undeclared identifier 'Printf'
error: use of undeclared identifier 'PRINTF'; did you mean 'AscendC::PRINTF'?
```

公开文档描述的调用形式是 `#include "utils/debug/asc_printf.h"` 配合 `AscendC::printf(...)`，并按工程样例补充 `kernel_operator.h`。两个口径对应不同版本，动手前先 `grep -rn "define PRINTF" <CANN 安装根>/` 确认宏本体。

**输出路由取决于运行入口。** 直连 aclnn 的自建程序里，kernel 打印直接出现在进程 stdout（形如 `[AIV Block 0/1] FP32PATH enter ...`），可管道 grep；经评测套件黑盒运行时 stdout 完全没有打印，输出只落 plog，且要先 `export ASCEND_GLOBAL_LOG_LEVEL=1` 再跑，然后到 `~/ascend/log/debug/plog/` 下 grep：

```bash
rm -f ~/ascend/log/debug/plog/*.log
<重新运行用例>
grep -oE "FP32PATH useFp32Acc=[0-9]+" ~/ascend/log/debug/plog/*.log | head
```

"stdout 没有打印"不能下"分支没执行"的结论，先按上面的路由查 plog。另外 `ASCENDC_DUMP=1` 是 printf 输出落盘的开关（9.0.0-beta.2 实测不加不落盘），打印加唯一可 grep 的前缀并带 `GetBlockIdx()` 块号，多核输出交错时没有块号无法对齐；打印 64 位地址时 `%lx` 单次输出不可靠，拆高低 32 位分别打印。

**无输出按五类排查。** 编译通过但运行期没有任何文本输出时依次排除：一是平台与模式支持，公开文档中 printf 支持面为 950 的 SIMD/SIMT/SIMT VF/SIMD VF、A3 与 A2 的 SIMD，310P/310B 与 910 当前文档不支持；二是头文件与命名空间，确认没有误用 CPU-only 的 `printf` 或落错地址空间重载；三是 `ASCENDC_DUMP=0` 会同时关闭 printf、断言与 dump；四是容量与 FIFO，SIMD 单次调用打印总量默认约 30 KB（`simd_printf_fifo_size_per_core` 可配，该配置不支持 PyTorch 与算子入图场景），SIMT 默认约 2 MB FIFO（`simt_printf_fifo_size` 在 1 MB 到 64 MB 间配置），SIMD VF 中 printf 与断言、asc_dump 共享预留 UB 空间，单条记录必须完整放入；五是执行路径，确认分支真的被执行、没被 Block 或线程条件过滤、kernel 没有在到达该语句前提前失败。五类排完用一条无参数短字符串做最小复验，通路成立后再逐步加回格式参数。

**dump 数值不可信时先核对通道。** 按四项逐条核对：地址空间与重载对应（`__gm__` 对 `asc_dump_gm`、`__ubuf__` 对 `asc_dump_ubuf`、`__cbuf__` 对 `asc_dump_l1buf` 即 L1、`__cc__` 对 `asc_dump_cbuf` 即 L0C，SIMD VF 寄存器用 `asc_dump_reg`）；模板类型 `T` 与内存实际存储类型一致；`dump_size` 是元素个数不是字节数，超过实际元素数是未定义问题；起始地址指向要看的数据开头而非偏移位置或上一轮残留。容量按 32B 补齐估算（ceil(元素字节/32)*32），单次超限表现为该次不打印而不是全部消失；Fixpipe Buffer 里存的可能是硬件参数位域，dump 结果不等于上游原始数据。验证顺序：先用长度已知、值已知的小数组 dump 1 个元素，数组至少 32 个元素才试 32 个，主通路 GM/UB 确认后再扩展 L1/L0C/VF。只想看 `LocalTensor` 常规内容时优先评估公开的 `DumpTensor`。

**收结论前必须无打印复验。** PRINTF 参与编译与执行，会改变指令调度与访存时序，两个方向扭曲结论：掩盖真实竞态（带打印的调试构建中间值与 golden 全对，同一代码去掉打印后 6/23 用例失败）和制造幽灵异常（两个打印点之间没有任何指令写的 UB 值变了）。判别协议：

1. 先排除 binary 缓存未刷新，确认两次对比的构建都真正重编安装了 kernel。
2. 判"掩盖"：代码不动，只切换打印宏对应的编译宏，正式构建与调试构建各跑同一用例集，逐用例对比。
3. 判"幽灵"：去掉全部 PRINTF 重编译做基线，保持无打印按怀疑方向做最小干预（如在全部向量调用与 `DataCopyPad` 之间插 `PipeBarrier<PIPE_ALL>`）再跑；两者逐用例完全一致，异常就是打印自身引入的扰动。
4. 收尾：移除全部 PRINTF 后重建并全量复跑，确认结论仍成立；交付前 grep 确认无残留。

**紧同步循环里的打印会破坏正确性。** MTE2 到 S 到 MTE3 的紧同步循环（逐元素 GM 读改写、SetFlag/WaitFlag 密集区）内插入 PRINTF 后，实测 bf16 add 2M 用例 `mism=1100275/2000000`、`lostUpd=1089973`；全部移除重建后同用例 `mism=0/2000000`。任何留在紧同步循环里的调试打印必须在回归前移除。

**打印输出只是缩围证据。** MTE2/MTE3 是异步队列，"打印停在 X 附近"只说明 X 附近的异步操作出事。一次实测中打印把嫌疑指向 ReduceSum（blk=3 打印 before 后无 after），逐段禁用二分最终证明崩溃在其后的 MTE3 拷出。PRINTF 缩小范围，二分锁定根因。移除调试宏用编辑工具整段删，宏定义带续行符，`sed` 按行删会留下孤立续行导致编译错。

## 验证与边界

- 实测：`AscendC::PRINTF` 写法与四种编译报错、`ASCENDC_DUMP=1` 开关（950，CANN 9.0.0-beta.2）；stdout 与 plog 路由、`ASCEND_GLOBAL_LOG_LEVEL=1` 条件、紧同步循环 RMW 扰动数字、无打印复验协议（Ascend950PR，CANN 9.2.0）。扰动只建立了"存在即出错、移除即恢复"的相关性，指令级机制未定界。
- 文档结论（固定 commit 的公开调试参考资料，未上板实测）：无输出五类原因与 FIFO 容量数字、dump 四项核对与容量口径、格式符限制（仅 `%d/%u/%x/%p/%f/%s`，不支持精度与宽度修饰符及 `%e/%g/%lf`）。这些以目标 CANN 版本公开文档为准。
- "带打印全对"不能反推代码正确；掩盖程度因 kernel 结构而异。去掉打印后仍异常的属真实缺陷，走常规排障。
- 松散循环内插打印未见异常（未系统验证）；评测套件升级后 stdout/plog 路由行为可能变化。
- 文本打印只提供局部观测，不替代功能校验。

## 来源与关联

- 来源：kernel_printf_ascendc_macro_ascendc_dump_bisect.md（`ops/ascendc/runbooks/runtime/`），支持宏写法、编译报错签名与"打印缩围、二分定因"；printf_perturbs_timing_verify_without_printf.md（同目录），支持无打印复验协议与两个扰动方向；ascendc_printf_plog_routing.md（同目录），支持输出路由与紧同步循环扰动数字；kernel_printf_no_output_diagnosis.md（`contrib/ascendc/runbooks/runtime/`），支持无输出五类排查与 FIFO 容量口径；kernel_asc_dump_data_untrusted_diagnosis.md（同目录），支持 dump 四项核对与最小验证顺序。
- 断言与 `__trap` 的选型及平台矩阵见 [kernel 调试接口路由](kernel-assert-trap-routing.md)。
- dump 读数可信但张量内容确实是垃圾值时，走分层探针链，见[输出垃圾值的分层探针](garbage-output-layered-probe-chain.md)。
- 打印扰动引发的时序类非确定见[同一 kernel 两次运行结果不同](../runtime-faults/nondeterminism-four-hazards.md)。
