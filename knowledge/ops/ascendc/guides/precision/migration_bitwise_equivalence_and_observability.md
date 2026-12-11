---
type: Guide
title: 迁移比较的逐字节等价与可观测范围
description: 区分数值正确性、确定性和逐位迁移等价，覆盖动态输出、原地状态和真实执行。
tags:
- task.testing
- topic.precision
status: draft
sources:
- resource: https://gitcode.com/cann/cannbot-skills/blob/502e3ed33f1440aa01bdc5a5bd396e4bf539c9ea/ops/ascendc-blaze-migration/references/blaze-acceptance.md
  role: primary
- resource: https://gitcode.com/cann/cannbot-skills/blob/502e3ed33f1440aa01bdc5a5bd396e4bf539c9ea/ops/ascendc-blaze-migration/references/design-and-harness.md
  role: supporting
- resource: https://gitcode.com/cann/cannbot-skills/blob/502e3ed33f1440aa01bdc5a5bd396e4bf539c9ea/ops/ascendc-blaze-migration/references/original-baseline.md
  role: supporting
- resource: https://gitcode.com/cann/cannbot-skills/blob/502e3ed33f1440aa01bdc5a5bd396e4bf539c9ea/ops/ascendc-blaze-migration/references/serial-workflow.md
  role: supporting
- resource: https://gitcode.com/cann/cannbot-skills/blob/502e3ed33f1440aa01bdc5a5bd396e4bf539c9ea/ops/ascendc-blaze-migration/references/workspace-and-evidence.md
  role: supporting
- resource: https://gitcode.com/cann/cannbot-skills/blob/502e3ed33f1440aa01bdc5a5bd396e4bf539c9ea/ops/ops-precision-standard/references/non_compute.md
  role: supporting
- resource: https://gitcode.com/cann/cannbot-skills/blob/502e3ed33f1440aa01bdc5a5bd396e4bf539c9ea/ops/ops-precision-standard/scripts/bitwise_match.py
  role: implementation
created_at: '2026-09-11T03:15:06Z'
updated_at: '2026-12-03T04:09:43Z'
platforms: []
---

# 迁移比较的逐字节等价与可观测范围

逐字节等价与容差等价是不同合同。来源 Blaze 迁移场景选择以前实现的稳定输出为基线，目标有效输出字节、必要动态元数据和 inplace after-state 全部一致；这种合同下 rtol/atol、平均误差和独立 Golden 不能替代字节比较。它是该迁移场景的验收选择，不能提升为所有 Ascend C 算子必须逐位一致。

从 MemBase 迁移到 RegBase 时，记录两边实际的除法模式或近似算法、次正规数清零（FTZ）、Cast 舍入及输出饱和设置。两版的配置、分块和输入固定后，再逐 case 比有效输出；若有意换档，在同一实现上只切换该设置，覆盖次正规值和量化舍入临界值，并保存 Cast 前结果与最终编码。把正确性差分与耗时分别核对。保留配置下的回归可以验收迁移，只有额外的单变量对照能量化换档影响。

逐位比较保留 +0/-0、NaN payload、Inf 的真实表示；仅对定义的有效输出范围比较，不比较未定义 padding。动态 shape、length、index、count 与最终数据共同决定结果，不能只比固定最大 buffer。原地算子需比较修改后的对象，并在重复测量前恢复规定输入状态，否则各轮执行的已不是同一问题。

原始实现重复输出稳定只证明这些条件下的确定性，不证明数学正确；两侧同错也能逐字节相等。非确定性算子不能在未确认支持条件、执行模式和累加顺序时直接套稳定二进制基线，确定性要求与误差要求分别确认。文档支持但基线失败的 case 仍暴露待定位问题，失败不能自动成为缩小公开支持域的依据。

退出码 0、目标符号存在、输出文件存在均不证明目标 Kernel 本轮实际执行。需对应输入、路由、执行次数和真实产物；合法 fallback 检查其输出与实际路线，非法输入检查拒绝阶段和行为。完整结果包括全部输出与失败/未执行项，不能只汇总通过样本。

ACLNN runner 只能直接检查自己控制的 Host buffer canary、输出初始化、字节数、动态元数据及可观测 after-state；不能凭外层 guard 断言内部 padding/workspace 无越界。设备内部访问另需对应分析或检测证据。本文来源未在本批进行设备复现。

以下设备实验覆盖 RegBase 单次除法和量化尾段。

## RegBase 除法精度换档的量化临界对照

在 Ascend950DT、CANN 9.1.0 上，把三档 `Reg::Div<float, &mode>` 编入同一探针。固定编译选项 `--cce-ftz=true`、掩码零填充、`precisionMode=false`、分块和输入，只替换 `DivSpecificMode` 的算法枚举。读回 FP32 商和最终 int8。三个输入组各 4096 项，分别覆盖普通有限数、正负半整数和饱和阈值邻点、输出下溢。量化固定用 FP32 的 `CAST_RINT` 先取最近偶数，夹到 `[-127,127]`，再经 half 写 int8。

| 输入组 | 更换算法后读回的商 | 最终 int8 |
| --- | --- | --- |
| 普通有限数 | `INTRINSIC` 相对 `PRECISION_0ULP_FTZ_TRUE` 有 393 项相差 1 ULP。两种 `PRECISION_0ULP` 的结果相同，均与 CPU 降为 FP32 的参考逐位一致。 | 0 项改变 |
| 量化临界 | `INTRINSIC` 相对 `PRECISION_0ULP_FTZ_TRUE` 有 220 项相差 1 ULP。输入 `0x3e6f9001 / 0x3eef9000` 的商由 `0x3f000000` 变为 `0x3f000001`。 | 14 项改变 ±1，上例由 0 变为 1。 |
| 下溢 | `INTRINSIC` 与 `PRECISION_0ULP_FTZ_TRUE` 均得到 2840 个零和 0 个非零次正规数。`PRECISION_0ULP_FTZ_FALSE` 得到 216 个零和 2182 个非零次正规数，仍有 368 项与同一 CPU 参考相差 1 ULP。 | 0 项改变 |

三份独立构建补验依次使用 `PRECISION_0ULP_FTZ_TRUE`、`INTRINSIC`、从变体改回 `PRECISION_0ULP_FTZ_TRUE` 并重编，三组共九次运行均正常退出。按精确有理数确定 FP32 最近偶数位型，再按同一舍入和饱和规则生成 int8 参考。临界组错码数依次为 0、14、0，14 项各差 ±1。如果验收允许绝对误差 1，三版均达标。三组的正常与恢复输出逐字节相同。

普通组独立采集九轮流事件，每轮每档发射 64 次。`INTRINSIC`、`PRECISION_0ULP_FTZ_TRUE`、`PRECISION_0ULP_FTZ_FALSE` 的单次中位耗时依次为 3.930、3.829、15.749 µs。该计时包含探针的数据搬运、除法、量化和发射批次。下溢组两次取得逐位相同的输出，两个进程落盘后均以 137 退出，原因未定。该组仅用于比较已读回的数值。

档位名对应接口配置。换档后逐项核对 Cast 前位型、最终编码和计时。上述数据适用于本探针、固定的 SDK 和负载；迁移到其他版本须以同版输入及实际制品复核。

## 数值相等不等于逐字节相等

固定来源 `bitwise_match.py` 实际调用 np.array_equal；该函数的数值相等语义不能直接称作 bitwise。NumPy 1.26.4 的可复现反例包括：float32 的 +0.0 与 -0.0 返回相等，int8 的 [1] 与 int64 的 [1] 返回相等，而字节相同的 NaN 默认返回不相等。比较器名称和返回字段 bitwise_match 都不能改变这些语义。

字节合同比较需先约定 dtype、shape、元素顺序、字节序、有效输出范围和是否要求相同物理布局，再比较规定的表示；不能把非连续视图的整个底层 buffer 或未定义 padding 一并比较。Cast 等算子的输出合同还取决于目标类型、舍入和特殊值，不能把所有“非计算”类别都要求输入输出原始字节不变。
