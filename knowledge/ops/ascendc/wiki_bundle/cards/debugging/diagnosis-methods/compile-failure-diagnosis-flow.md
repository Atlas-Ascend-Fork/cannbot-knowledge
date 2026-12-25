---
title: 编译失败诊断流程：固定首错、按签名分流、沿原构建配方验证
summary: 已有算子工程编译失败时，先从同一轮构建日志固定首错与失败现场，后续错误多为级联；按错误类别分流判读，版本敏感条目先核对目标 CANN 版本；修复在原构建配方的独占副本上验证，确认失败前态可复现而只看退出码；同一首错两轮修复无新证据时，停下检查修改是否真的进入编译单元。
use_when:
  - "构建日志一屏几十个 error，不知道从哪条查起"
  - "包装脚本显示编译通过，改动是否真正修复失败无法确认"
  - "报错文本含 include/driver 路径段，工具链是 9.1 及以上版本"
  - "同一报错反复修了两轮仍然失败"
platforms: [950, a2, a3]
exec_model: []
scope: [toolchain]
tags: [domain/build, symptom/build-failure, symptom/compile-error, mechanism/compile-support, mechanism/stale-artifact, technique/probe, tool/cmake]
status: stable
sources:
  - cannbot-knowledge@c3d47762cd9482933faf6f1787569cc8cd8891c2:ops/ascendc/debugging/compile/failure_diagnosis_flow.md
---

# 编译失败诊断流程：固定首错、按签名分流、沿原构建配方验证

## 适用条件

- 已有 Ascend C 自定义算子工程的编译期失败定位与修复验证，Linux，CANN 9.0 及以上版本域。流程在 950、a2、a3 目标的工程上归纳；版本敏感条目按 CANN 版本而非平台成立。
- 只覆盖编译期失败。编译通过不代表运行期、精度、性能问题已解决；纯运行时问题走对应的排查方法。

## 要点

**先固定首错与失败现场。** 从同一轮构建的完整日志取第一条错误，后续错误多为它的级联。同时固定现场：工程状态、完整日志、目标接口与功能、构建命令与环境，修复过程中不替换用户要求的接口、功能与目标。`--soc` 传准确 SKU（如 Ascend910B1、Ascend950），不能传 2201、3510 这类架构号。诊断与验证产物写到工程外的独立目录，安装目录保持只读。

**按错误类别分流，不默认全查。**

| 签名 | 方向 |
| --- | --- |
| find_package(ASC) 缺失、enable_language(ASC) 未启用、找不到 kernel_operator.h | 构建配置与依赖 |
| undefined reference、cannot find -l | 链接顺序与库路径 |
| 模板不匹配、重载解析失败 | 模板或 API 签名 |
| Tiling、Schema 字段错位 | 结构定义与注册两侧不一致 |
| tar 文件名过长 | 缩短 OpType、Comment、vendor_name |
| json 未生成 | 先修上游构建步骤 |
| 报错含 include/driver 路径段 | CANN 9.1.0 起该头迁移到 pkg_inc/driver，改 include 路径而非找依赖；9.0 域旧路径仍合法 |

版本敏感条目先核对目标 CANN 版本的官方声明；工具知识库缺项不能推出接口不存在。

**沿原构建配方验证。** 修复后在独占副本上按原构建入口（工作目录、全部目标、CMake 选项、build.sh 参数、环境）验证，保留原参数。结论不能只看包装脚本的退出码：本次编译通过只说明能编过，确认失败已修复还需要三个条件同时成立：失败前态可复现、构建目标与失败时一致、改动覆盖相关源码。没有可复现的失败前态时只报告本次结果，是否修复保持未知；dry-run、超时、缺日志或工具链不可用不算编译成功。每轮分别保存日志与结果，不覆盖原始失败证据；出现新首错时回喂首轮诊断。各类一致性检查通过也不能证明语义等价，接口、dtype、shape 要结合实际声明与源码差异核对。

**两轮无新证据就停下来查编译单元。** 同一首错经历两轮以上修改加真实编译仍失败时，停止同路径重试，先确认：修改是否进入实际编译单元、是否存在影子定义或生成链。典型情形是头文件改动未触发重编、安装目录旧产物遮蔽新构建，这类工具与构建配方故障先处理，不计入源码修复的统计。

## 验证与边界

- 首错纪律、类别分流与验证条件是多条编译失败联调的流程归纳；单条错误的具体处置（161001/161002 系列、增量旧二进制、宏误用等）由对应的专项卡覆盖。
- include/driver 迁移条目为 CANN 9.1.0 声明，旧路径计划 2027-06-30 下线；其他版本敏感条目使用前逐条核对目标版本声明。
- 流程不覆盖运行期问题；编译修复通过后仍需按原口径回归功能与精度。

## 来源与关联

- 来源：failure_diagnosis_flow.md（`ops/ascendc/debugging/compile/`），支持四步流程、版本敏感条目与修复验证纪律。
- 链接阶段的报错噪声见 [ld.lld cannot open .o 多为上游编译失败的链接噪声](../compile-errors/ld-lld-cannot-open-object.md)。
- 修改后测旧行为的构建态成因见 [改了 kernel 却测旧行为](../../environment/build-and-package/stale-kernel-binary-after-rebuild.md)。
