---
title: kernel 调试接口按平台与编程模式路由：assert 与 __trap 的能力边界
summary: 在 kernel 里加断言、打印或打点却不确定接口在目标平台和编程模式下是否可用时，先按能力选型，再查平台矩阵。__trap 只在 950 的 SIMT/SIMT VF 场景公开支持且中断时不带原因；断言该响不响时先核对条件与执行路径，再查 NDEBUG 与 ASCENDC_DUMP。
use_when:
  - 想对 kernel 里的非法索引或越界长度做防护，不确定该用 assert 还是 __trap
  - 断言写了但从未触发而算子继续跑出错误结果，或 __trap 触发后失败现场查不出原因
  - __trap 在 A2、A3 上也能编译通过，拿不准算不算可用，头文件里的条件编译分支能不能当证据
  - printf 写了没有输出，需要先排除该形式在当前平台或模式下本就不支持
platforms: [950, a2, a3, 310p]
exec_model: [simd, simt]
scope: [kernel]
tags: [domain/compute-simt, domain/compute-vector, symptom/device-error, mechanism/platform-capability, mechanism/compile-support, technique/probe, api/ascendc_assert, api/NDEBUG, api/ASCENDC_DUMP, api/ASCENDC_TIME_STAMP_ON, tool/printf]
status: stable
sources:
  - cannbot-knowledge@c3d47762cd9482933faf6f1787569cc8cd8891c2:contrib/ascendc/runbooks/runtime/kernel_assert_and_trap_failure_diagnosis.md
  - cannbot-knowledge@c3d47762cd9482933faf6f1787569cc8cd8891c2:contrib/ascendc/runbooks/runtime/kernel_debug_api_platform_mode_matrix.md
---

# kernel 调试接口按平台与编程模式路由：assert 与 __trap 的能力边界

## 适用条件

- 在 kernel 侧加调试输出、断言、打点之前选接口，或某个调试接口"写了没反应"时，先排除该形式在当前平台与编程模式下本就不被支持。
- 接口的平台与模式可用性来自 asc-devkit 公开调试 Skill 的参考资料（固定 commit），属文档结论，未经上板逐项实测；落到具体调用前以目标 CANN 版本的公开 API 文档、公开头文件和实际编译为准。
- 不覆盖崩溃、卡死与 plog 错误码的根因分析，也不覆盖 AI CPU 侧 assert 的调用与链接约束。

## 要点

**先按能力选型。**

| 目标 | 首选接口 | 关键差别 |
| --- | --- | --- |
| 打印标量、索引、地址或字符串 | `printf` | 格式字符串加变参，要控制打印线程数和数据量 |
| 检查不变量并让算子失败 | `assert` / `ascendc_assert` | 条件为假时输出断言上下文并触发异常 |
| 条件满足时立即中断 SIMT | `__trap` | 无参数、无返回值，中断时不携带原因信息 |
| 查看 GM/UB/L1/L0C/寄存器数据 | asc_dump 系列 | 按地址空间选重载，检查元素数与对齐 |
| 计算局部执行周期 | `clock` | 返回 uint64_t，通常取 end 减 start |
| 写出结构化时间戳记录 | `asc_time_stamp` | 需 `ASCENDC_TIME_STAMP_ON` 编译开启 |

`assert` 与 `ascendc_assert` 在 AscendC 内提供相同的断言能力，头文件为 `utils/debug/asc_assert.h`：条件为真继续执行，条件为假输出断言上下文并触发异常，算子执行失败。`__trap` 没有条件表达式、源码位置和消息，需要这些能力时选断言；也不要用"打印一句然后继续执行"替代需要的中止语义。

**再过平台矩阵。**

| 接口 | 950 | A3 | A2 | 310P/310B | 910 |
| --- | --- | --- | --- | --- | --- |
| `printf` | SIMD、SIMT、SIMT VF、SIMD VF | 主要为 SIMD | 主要为 SIMD | 当前文档不支持 | 不支持 |
| `assert`/`ascendc_assert` | SIMD 与 SIMT/VF 变体 | SIMD | SIMD | 310P SIMD 文档支持，310B 不支持 | 不支持 |
| `__trap` | SIMT/SIMT VF | 不支持 | 不支持 | 不支持 | 不支持 |
| asc_dump | SIMD，另有受限 VF/Buffer 变体 | SIMD | SIMD | 当前文档不支持 | 不支持 |
| `clock` | SIMD、SIMT | SIMD | SIMD | 当前文档不支持 | 不支持 |
| `asc_time_stamp` | SIMD、NPU 上板 | SIMD、NPU 上板 | SIMD、NPU 上板 | 当前文档不支持 | 不支持 |

三条使用规则：

- "主要为 SIMD"只表示公开文档没有为 A2/A3 承诺 SIMT 或 VF 变体，既不能推出所有形式可用，也不能推出都不可用。
- `__trap` 以目标版本公开文档为准，公开支持面仅 Ascend 950PR 与 950DT 的 SIMT/SIMT VF；编译头文件里存在其他条件编译分支，也不能当作其他平台可用的证据。
- 目标架构不明时先取 `__NPU_ARCH__` 或 SoC 信息再选接口，不用产品名称反推每个接口都支持。

"API 支持"还要过调用场景这一关：跑在 CPU 调试还是 NPU 上板、直接调用还是算子入图、编译模式与编译选项、CANN 版本。任一维度不满足，表现都是接口支持却没输出、不生效。SIMD VF 的 reserved UBUF 与 FIFO 限制要单独检查，不套用普通 SIMD 的容量结论。

**断言该响不响，按五类排查。** 先做链路自证：构造一个让断言条件必然为假的最小输入，确认输出出现断言上下文且算子失败；自证成功而真实条件不触发，按下面逐类排除。自证用的临时条件验证完立即恢复。

1. 条件确实为真：把条件和实际输入值对一遍，不因"不可能成立"跳过。
2. 路径没执行：分支没走到、被线程条件过滤，或 kernel 在到达该语句前已经失败。
3. `NDEBUG`：Release 工程通常定义它，断言不生效，确认构建是调试配置。
4. `ASCENDC_DUMP=0`：该开关把断言、dump、`printf` 这类调试接口一起关掉。
5. 宏被覆盖：需要 `<cassert>` 时先包含 `<cassert>` 再包含 `kernel_operator.h` 或 `asc_assert.h`，顺序颠倒后标准库覆盖 AscendC 的宏定义，断言行为异常。

不要为了让输出出现而放宽真实边界检查，把越界条件改宽看到的断言是无效证据。

**失败分流。** 算子失败本身不能证明断言触发，先核对失败是否发生在目标断言的条件和执行路径上。标准断言上下文出现且条件、源码位置归属明确时，断言链路已触发；CPU 调试、SIMT VF、SIMD VF 等场景可能只输出标准上下文而不带自定义 fmt/args，这是消息模式限制，不当成断言未生效。

**__trap 路径先留痕。** `__trap` 只中断不输出，触发前就要把判据取值、索引、阶段标识用 `printf` 或写回可观测位置记录，判据要能事后复核（如 `isnan(x[idx])`），不用无法复现的中间量。需要条件表达式、源码位置或消息时改用断言。

**断言可被禁用。** 断言影响性能，且可被 `NDEBUG` 或 `ASCENDC_DUMP=0` 禁用，不能当生产路径唯一的输入校验或安全防护；调试完成后清理临时断言与留痕代码。

## 验证与边界

- 平台矩阵与选型规则是文档结论（asc-devkit 公开调试 Skill 参考资料的固定 commit），未经上板逐项实测；版本或平台不明确时先查当前版本的公开 API 文档、头文件和示例。
- 逐级验证顺序：接口能编译，语句确实执行，输出或异常符合预期，再扩大到真实数据与多核，最后关闭或删除调试代码；每一步只增加一个变量。
- `__trap` 公开支持面仅 Ascend 950PR 与 950DT（SIMT/SIMT VF）；A2、A3、310P/310B、910 在公开文档中不支持。
- 断言支持面：950 的 SIMD 与 SIMT/VF 变体、A3 SIMD、A2 SIMD；310P 的 SIMD 断言在文档中有支持面，使用前按目标版本文档复核。
- 不覆盖：崩溃、卡死、plog 错误码的根因分析；AI CPU 侧 assert；`DumpTensor`、`DumpAccChkPoint`、`PrintTimeStamp` 与 profiling 打点接口（asc_prof_start 等）的路由结论。

## 来源与关联

- 来源：kernel_assert_and_trap_failure_diagnosis.md（`contrib/ascendc/runbooks/runtime/`），支持断言与 `__trap` 的能力边界、断言不触发的五类排查与失败分流；kernel_debug_api_platform_mode_matrix.md（同目录），支持接口选型表、平台矩阵与调用场景判定。
- `printf` 无输出的开关、FIFO 与执行路径排查见 [kernel printf 纪律](kernel-printf-discipline.md)。
- 断言或 trap 引出的运行期错误码取证见 [507035 向量核异常排查](../runtime-faults/err-507035-plog-triage.md)。
