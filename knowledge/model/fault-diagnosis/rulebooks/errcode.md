---
type: Concept
title: CANN 错误码规则
description: 解释 CANN 6 位错误码格式、模块字母映射、按模块分类的错误类型与排查方向索引，保留首错优先、内部码处理、版本差异和错误码不能单独定根因的判读纪律。
tags: [task.lookup, task.debugging, topic.implementation.error_handling, topic.architecture]
status: stable
sources:
  - resource: https://gitcode.com/cann/oam-tools/blob/10d6f2e0695ba1444071a865fb7562fa7520b785/skills/tool-fault-diagnosis/eval-skill/references/err-messages.md
    role: primary
created_at: "2026-12-19T08:27:00Z"
updated_at: "2026-12-24T08:02:00Z"
platforms: ["950", a3, a2]
aliases: [CANN 错误码, errMsg, E10035, EI0002, EL0004, EE1002]
---

# CANN 错误码规则

本卡是 CANN 错误码的目录与调查方向索引，用于从错误码定位到组件和候选检查面。错误码或关键字不能单独确定根因、内存类型、物理链路或处置动作；表中方向都是待核候选，必须结合完整消息、实际 API、对象、版本与失败阶段核对。

## 错误码格式

CANN 错误码通常为 6 位字符，例如 E10035：

- 第 1 位表示级别：E 为错误，W 为告警，I 为提示。
- 第 2 位为模块字母。
- 后 4 位为序号：0000–8999 常见为用户类错误，9000–9999 为内部错误。

出现内部错误时应保留完整日志与上下文，按维护流程提交问题或联系技术支持，不能把内部码当作已定位根因。

## 模块字母映射

| 字母 | 模块 | 字母 | 模块 |
| --- | --- | --- | --- |
| 1 | GE | C | Auto Tune |
| 2 | FE | D | RLTune |
| 3 | AI CPU | E | RTS Runtime |
| 4 | TEFusion | F | LxFusion 与 AutoDeploy |
| 7 | Vector 算子插件 | G | AOE |
| 8 | Vector 算子 | H | ACL |
| B | TBE Pass | I | HCCL |
| J | HCCP | K | Profiling |
| L | Driver | M | Queue Schedule |
| N | DVPP | O | AMCT |
| P | Dump | Z | 算子公共与 AclNN |

## 按模块的判读入口

| 模块 | 常见方向 |
| --- | --- |
| GE | 模型文件完整性、算子输入输出、shape 与 dtype/format、动态 shape 配置、自定义融合 Pass |
| FE | 图结构、融合 Pass、OPP 路径与权限、ATC 参数 |
| AI CPU | 输入规格、OPP 包、nnprocess、cgroup、算子超时、Device 子进程状态 |
| TEFusion / TBE | Python 版本与模块、TE 工作目录、算子 Primitive、UB 容量、生成指令 |
| Auto Tune / RLTune / AOE | 调优命令参数、服务连接、工作目录权限、依赖文件与 Python 环境 |
| Runtime | stream/context/device 参数、空指针、Kernel 加载、模型执行、对象 Context 归属、流绑定解绑、Profiling 生命周期 |
| ACL | 参数与调用顺序、配置文件路径权限、平台能力 |
| HCCL / HCCP | 建链与执行超时、rank 参数一致性、ranktable、端口与 IP、RDMA/ROCE、通信内存 |
| Profiling | 配置文件、API 顺序、平台能力、Host 内存与数据量 |
| Driver | 设备状态、Device ID、参数、内存申请、Event/Stream/Notify/Model 资源、容器访问权限 |
| DVPP | 分辨率格式、通道与文件类型、Host/Device 内存、API 顺序 |
| AMCT | 量化配置、模型格式与工具参数 |
| Dump | 配置项、路径权限、磁盘空间、Dump 环境变量 |
| 算子公共 / AclNN | shape、attr、dtype/format、算子支持、AclNN 参数与运行时错误 |

## 高频候选示例

| 错误码或关键字 | 候选方向 |
| --- | --- |
| E10002 / E10031 / E10401 | 输入 shape、维度、算子输入数量或 Buffer；E10002 亦见完整消息 `The wait execution of the Notify register times out` 的变体（[进程卡住官方诊断案例集](../runbooks/runtime/hang_cases.md) CASE-HANG-007），按完整消息区分 |
| E13024 / E20002 / EE2002 | 环境变量配置，先记录实际值与版本要求 |
| E19999 / E39004 / E39005 | 内部错误或 Device 子进程状态，保留完整材料再升级处理 |
| EE1002 | Stream 同步超时；回查流内任务、首错算子与 AI Core Error 证据 |
| EE1005 / EE1006 | API、系统、设备或类型不支持；按完整消息中的 func/type 核对 |
| EE4001 / EE4002 / EE4004 | stream/model 绑定、解绑与 Profiling 生命周期；保留 extend_info |
| EI0002 | 通信超时；区分建链与执行阶段，回查两端进展、通信序列和网络证据 |
| EI0018 | UB 通信 CQE；核对两端 server/device/IP、网络与 HBM/UB 处理模块 |
| EL0004 | 内存申请失败；核对申请方、大小、Host/Device 类型、容量配额与生命周期 |
| EL0015 | 设备访问非法；核对设备归属、容器绑定与权限，不推定内存越界 |
| EZ9999 | 算子内部错误；读内嵌消息与 Runtime/Device 首错，有执行异常证据再进入 AI Core Error 流程 |
| aicore/aivec error exception | AI Core 或 Vector 执行异常；保留任务身份、完整字段与上下文 |
| Memory not enough | 先核对申请 API、大小、内存类型与有效限制，再选修复分支 |
| UB memory overflow | 区分编译期 UB 容量与运行期非法访存，按阶段核对 tiling、地址、长度与同步 |

## 判读纪律

1. **首错优先**：异步任务可能连续出现多个算子报错，先从首个报错算子开始排查；后续错误可能是连锁反应。
2. **完整消息优先**：错误码目录只给出候选方向；具体对象、参数名、Reason、extend_info 和版本语义必须在完整消息中核对。
3. **版本差异优先**：来源覆盖 8.5.0 与 9.0.0-beta.2 等参考口径，同一码在不同版本可能有不同错误类型；公开目录未收录不代表现场不会发出。
4. **命名空间不互译**：ACL、HCCL、Runtime、Driver 与 shell 退出码、进程信号属于不同命名空间；相同整数不能互相翻译。
5. **关键字不是根因**：Memory not enough、UB overflow、Device not found 等只能作为入口；最终结论须有材料证据。

## 失效边界

- 本卡是索引，不是逐码完整手册；未列出的错误码按模块字母先定位，再查现场版本官方错误码文档。
- `9000~9999` 内部码需要完整日志与维护流程支持；本卡不提供根因推断。
- Runtime 六个模型/流/Profiling 码、EI0018 与 EL0015 的语义在来源中已核对固定版本，但仍不能证明所有后端都会发出该码。
- AI Core Error 的证据链、错误类型与优先级归专项 Runbook；本卡只提供入口。

## 与相邻卡的分工

- [CANN 日志规则](log.md)：先判断日志格式、路径、时间与材料完整性，再读错误码。
- [AI Core Error 诊断](../runbooks/runtime/aicore.md) 与 [OOM 诊断](../runbooks/runtime/oom.md)：两张专项 Runbook 均为 stable；错误码只作入口，不要仅凭错误码给出根因。
- [asys 设备维测手册](../../../tools/concepts/asys.md) 与 [msaicerr 使用手册](../../../tools/concepts/msaicerr.md)：错误材料收集与 AI Core Error 专项分析。
