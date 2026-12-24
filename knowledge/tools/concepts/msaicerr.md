---
type: Concept
title: msaicerr 使用手册：环境检查、AI Core Error 分析与 Dump 解析
description: 覆盖 msaicerr 环境准备、内置算子环境检查、AI Core Error 信息三要素、Dump 解析与 dtype 转换约束，保留本地分析、RC 不支持、路径互斥、不支持算子清单和 bfloat16 依赖。
tags: [task.debugging, task.lookup, topic.implementation.debugging, topic.precision]
status: stable
sources:
  - resource: https://gitcode.com/cann/cannbot-skills/blob/2053386677bb0ab96839782a5d0ce9ebc49e0588/tools/tool-msaicerr/references/functions-and-restrictions.md
    role: constraint
  - resource: https://gitcode.com/cann/cannbot-skills/blob/2053386677bb0ab96839782a5d0ce9ebc49e0588/tools/tool-msaicerr/references/environment-preparation.md
    role: primary
  - resource: https://gitcode.com/cann/cannbot-skills/blob/2053386677bb0ab96839782a5d0ce9ebc49e0588/tools/tool-msaicerr/references/environment-check.md
    role: primary
  - resource: https://gitcode.com/cann/cannbot-skills/blob/2053386677bb0ab96839782a5d0ce9ebc49e0588/tools/tool-msaicerr/references/aicore-error-analysis.md
    role: primary
  - resource: https://gitcode.com/cann/cannbot-skills/blob/2053386677bb0ab96839782a5d0ce9ebc49e0588/tools/tool-msaicerr/references/dump-parsing.md
    role: primary
  - resource: https://gitcode.com/cann/cannbot-skills/blob/2053386677bb0ab96839782a5d0ce9ebc49e0588/tools/tool-msaicerr/references/dump-dtype-conversion.md
    role: primary
created_at: "2026-12-19T07:53:00Z"
updated_at: "2026-12-24T06:20:00Z"
platforms: ["950", a3, a2]
aliases: [msaicerr, msaicerr.py, info.txt, debug_info.txt, dump 解析, dtype 转换]
---

# msaicerr 使用手册：环境检查、AI Core Error 分析与 Dump 解析

msaicerr 用于在产生故障的本地环境中检查软硬件环境、分析 AI Core Error 故障材料、解析异常算子 Dump，并按指定 dtype 转换为 npy 文件。本卡是固定提交参考文档的使用手册；命令与约束短视图见 [msaicerr AI Core Error 分析工具的三模式命令与约束](msaicerr_aicore_error_analysis.md)。

## 能力矩阵

| 能力 | 命令 | 输出 |
| --- | --- | --- |
| 环境检查 | python3 msaicerr.py -e [-dev id] | 内置算子样例执行结果 |
| AI Core Error 分析 | python3 msaicerr.py -p 故障目录 -out 结果目录 [-dev id] | info.txt 提示与 debug_info.txt 工具日志 |
| Dump 解析 | python3 msaicerr.py -d dump路径 [-out 目录] | 算子输入、输出、workspace、tiling 等文件 |
| dtype 转换 | python3 msaicerr.py -d bin文件 -dtype 类型 [-out 目录] | 带 dtype 标识的 npy 文件 |

## 环境准备

1. 以 CANN 运行用户登录，执行 source 激活 set_env.sh。
2. 进入安装目录下的 tools/msaicerr，确认 msaicerr.py 存在。
3. （可选）预检脚本不在 Toolkit 安装目录内，位于配套 Skill 的 tool-msaicerr/scripts/preflight.sh。已安装该 Skill 时保持当前工作目录，执行 `bash "$SKILL_DIR/scripts/preflight.sh" "$REPORT_DIR"`，其中 `SKILL_DIR` 为 tool-msaicerr 的绝对路径、`REPORT_DIR` 为待分析的故障目录；未传故障目录时脚本会跳过材料与路径检查。仅有 Toolkit 时，按本卡环境与材料约束逐项人工核对，输出目录另行检查。

工具要求 Python 3.7.5 或以上，且仅支持本地分析：分析环境应与产生日志和 Dump 的环境一致。Ascend RC 形态不支持。跨环境把材料拷到开发机上运行，不符合本工具支持场景。

-e 运行一个内置算子样例，用于区分环境问题和业务算子问题。若样例失败，先排查驱动、固件与 CANN 版本匹配，再继续业务日志分析；-p 分析已自动执行该检查，无需重复 -e。怀疑单卡异常时，用 -dev 逐卡验证。

## AI Core Error 分析

分析前确认故障目录三要素齐全：dfx/data-dump 下存在 Dump 文件；存在异常算子编译产物 o 与 json；dfx/log/host/cann 下存在 CANN 日志。任一缺失时 msaicerr 无法提取 AI Core Error 信息。

不要进入 -p 目录或其子目录执行；-out 也不能等于 -p 或位于其子目录，否则解析可能卡住或失败。建议在工具安装目录执行，并让输入与输出分别指向独立目录。

执行后读终端提示的 info.txt 做问题分析；工具执行过程记录在 debug_info.txt 或 info_timestamp/debug_info.txt。若材料中存在多个 AI Core Error，只按日志时间解析第一次出现的问题。

## Dump 解析与 dtype 转换

-d 必须包含文件名；-out 不填时结果与 Dump 同目录。-dtype 常用类型为 float32、float16、float64、int8、int16、int32、int64、uint8、uint16、uint32、uint64、bool、bfloat16——以上为官方参考文档列举的常用值，代码实际校验集更广（43 个值），以现场工具版本实际校验为准。

dtype 必须与算子原型一致。工具在指定类型与源类型不一致时只给 Warning，并按用户指定类型强行解析，生成的文件可能是数值错误但看起来成功的结果；不要拿这种结果做精度判断。输出文件名带 dtype 标识，同一 bin 用多个类型转换不会互相覆盖，可用于反推真实类型，但最终仍应以算子原型或源数据类型为准。

debug_info.txt 提示不能读取 bfloat16 时，需安装 bfloat16ext 后重试；不能随意换一个 dtype 碰运气。

## 支持边界

固定提交声明以下算子暂不支持用本工具分析 AI Core Error：MatmulAllReduce 类算子、MatmulAllReduceAddRmsNorm、MatmulAllReduceInplaceAddRmsNorm、AllGatherMatmul、MatmulReduceScatter、GroupedMatmulAllReduce、MemSet、NonMaxSuppressionBucketize。

遇到这些算子，应转向运行时错误码诊断、单独复现算子，或采集更完整材料交由对应责任方分析。

## 推荐使用顺序

1. 确认算子不在不支持清单，并确认环境是 EP、Python 与 CANN 环境就绪。
2. 采集或确认故障材料，核对 Dump、算子编译产物、CANN 日志三要素。
3. 先用 -e 或复用 -p 内置环境检查区分环境问题与业务问题。
4. 在工具目录执行 -p，输入与输出目录互不包含，读 info.txt。
5. 需要检查数值时用 -d 解析，再按算子原型 dtype 转换；工具异常看 debug_info.txt。

## 失效边界

- 本卡覆盖固定提交中的命令契约与约束，不包含 AI Core Error 错误类型解码和根因优先级。
- 环境检查通过只说明内置样例可运行，不能证明所有业务算子、拓扑或长时间负载都正常。
- 多个 AI Core Error 时，本工具固定取第一次出现的问题；后续错误需清理复现材料后另行分析。
- Dump 转换成功不代表 dtype 正确；数值判读必须回到算子原型与原始数据类型。

## 与相邻卡的分工

- [msaicerr AI Core Error 分析工具的三模式命令与约束](msaicerr_aicore_error_analysis.md)：已标记 deprecated 并由本卡替代（`replaced_by` 指向本卡），保留旧版命令短视图供历史引用。
- [asys 设备维测手册](asys.md)：collect 生成材料，analyze 的 aicore_error 模式调用本工具的分析能力。
- [msnpureport 设备维测手册](msnpureport.md)：导出 Device 侧系统维测材料。
- [AI Core Error 系统化诊断工作流](aicore_error_diagnosis_workflow.md)：错误类型识别、证据链汇聚与根因优先级。
