---
type: "Runbook"
title: 同管松栅栏须按依赖三分类
description: 纯 V 链可去全排干；真跨管与标量交叉保留定向同步，独立负例与联合回退不得混淆归因。
tags: [task.optimization, topic.implementation.synchronization]
status: stable
sources: []
created_at: '2026-11-18T15:02:59Z'
updated_at: '2026-12-02T00:00:00Z'
platforms: [310p]
---

# 同管松栅栏须按依赖三分类

## 现象
在 PagedAttention 的 score、mask、softmax 和 PV 提取链中，几乎每个 Vector 操作后都跟一个 `PipeBarrier<PIPE_ALL>`。这些全排干把本可由同管 in-order 保证的 RAW/WAR 变成反复发射间隙，也让在飞 MTE2 被逐 op 清空。全部删除又会出现非确定性与短循环性能回退，因此必须分类而非“见栅栏就删”。

## 适用场景
- 工程形态：AscendC torch-extension raw-launch，冻结精度电池与 msprof 实测；不是 CPU 模拟或仅静态推断。
- 验证过的平台与 CANN 版本：Ascend310P3 / dav-m200，CANN 9.0.0；frontmatter 仅登记实际实测的 `310p`。
- 适用粒度：`same_operator`；跨算子只迁移判别方法，不迁移源算子常量、路由阈值或预期收益。
- 明确不适用 / 未验证场景：其他芯片、其他 CANN 版本、训练形态和未覆盖的输入域均未验证，推断可迁移。
- API 路径：`PipeBarrier<PIPE_ALL>`、`SetFlag/WaitFlag`、V→V 链、V↔Scalar 与 MTE3→MTE1 交接。
- 路线优先级：`recommended_fastpath`，仅限完成依赖三分类与负例审计后的删锚；盲目全局删锚属于 banned。

## 根因
冗余全排干来自把“同管顺序”误当成“跨管完成”来处理：纯 V→V 链不需要逐 op 全排干，但真跨管依赖、标量交叉与未被覆盖的完成语义仍需要定向事件对或保留 PIPE_ALL。

## 实现
逐点分为三类：D 类为同管 in-order 或方向已被现有事件覆盖，可删；P 类为真跨管依赖，保留或改定向 Set/Wait；K 类为缺乏可靠定向类的关键交接，保留 PIPE_ALL。标量 `GetValue/SetValue` 交叉使用 V_S/S_V 自配对。BuildQTCube 短循环反例有 solo 恢复证据，留在独立负卡；尾 tile V→MTE2 与 bFirst M3M1 只在同一 B1/B1r 复合删锚/回退中共同观测，作为未拆分的联合边界记录，不分别成立为独立负例。

## 设计决策
采用渐进批次+md5 阶梯+漂移即回退，而非一次性全删；保留 FIX C landing、GM 写出和联合 B1r 恢复的两处跨管锚。FE 只拥有窗内 20 个恢复点与 3 个事件对点，DW 的 gather 发射位置不在本卡归因。

## 系统信息
- v6→v7 全实现快照保存了完整 135→75 静态 PIPE_ALL 变化；v8 singlevar 实验提供 FE-only 单变量臂。
- v7 的同 session A/B 与 full50 还含分批修改，不能替代 FE-only 数据。
- BuildQTCube 的短循环锚单独恢复；partial-tile V→MTE2 锚和 bFirst M3M1 锚则由同一 B1r 联合恢复，终态保留两者但不拆分各自贡献。

## 完整代码
下面是同一纯 V mask 函数的修前/修后完整实现，展示 D 类最小完整单元；其他删除与保留点由 v6/v7 全文件快照逐字绑定。

修前：

```cpp
__aicore__ inline void BuildMaskCube(LocalTensor<float> &spanF,
                                         LocalTensor<float> &zeros, int32_t mt,
                                         int32_t tileBase, int32_t limit)
    {
        LocalTensor<float> lim = Bt<float>(B_LIM_);
        LocalTensor<float> w1 = Bt<float>(B_MASK_);
        LocalTensor<float> w2 = Bt<float>(B_MASK_ + T_ * 4);
        LocalTensor<float> mask = Bt<float>(B_MASK_ + 2 * T_ * 4);
        for (int32_t c = 0; c < T_; c += 64) {
            Duplicate(lim[c], static_cast<float>(limit), 64);
            PipeBarrier<PIPE_ALL>();
            Adds(w1[c], spanF[c], static_cast<float>(tileBase), 64);
            PipeBarrier<PIPE_ALL>();
            Sub(w2[c], lim[c], w1[c], 64);
            PipeBarrier<PIPE_ALL>();
            Min(w2[c], w2[c], zeros[c], 64);
            PipeBarrier<PIPE_ALL>();
            Duplicate(lim[c], static_cast<float>(mt - 1), 64);
            PipeBarrier<PIPE_ALL>();
            Sub(w1[c], lim[c], spanF[c], 64);
            PipeBarrier<PIPE_ALL>();
            Min(w1[c], w1[c], zeros[c], 64);
            PipeBarrier<PIPE_ALL>();
            Add(w1[c], w1[c], w2[c], 64);
            PipeBarrier<PIPE_ALL>();
            Muls(mask[c], w1[c], 1.0e30f, 64);
            PipeBarrier<PIPE_ALL>();
        }
    }
```

修后：

```cpp
__aicore__ inline void BuildMaskCube(LocalTensor<float> &spanF,
                                         LocalTensor<float> &zeros, int32_t mt,
                                         int32_t tileBase, int32_t limit)
    {
        LocalTensor<float> lim = Bt<float>(B_LIM_);
        LocalTensor<float> w1 = Bt<float>(B_MASK_);
        LocalTensor<float> w2 = Bt<float>(B_MASK_ + T_ * 4);
        LocalTensor<float> mask = Bt<float>(B_MASK_ + 2 * T_ * 4);
        // v7 B3: pure V->V chain per 64-chunk (see vector BuildMask note);
        // per-op PIPE_ALLs removed.
        for (int32_t c = 0; c < T_; c += 64) {
            Duplicate(lim[c], static_cast<float>(limit), 64);
            Adds(w1[c], spanF[c], static_cast<float>(tileBase), 64);
            Sub(w2[c], lim[c], w1[c], 64);
            Min(w2[c], w2[c], zeros[c], 64);
            Duplicate(lim[c], static_cast<float>(mt - 1), 64);
            Sub(w1[c], lim[c], spanF[c], 64);
            Min(w1[c], w1[c], zeros[c], 64);
            Add(w1[c], w1[c], w2[c], 64);
            Muls(mask[c], w1[c], 1.0e30f, 64);
        }
    }
```

## 性能影响
v8 载体、DW 关闭时，FE-only 相对 base 为 +6.6% 到 +16.4%；DW+FE 的更高提升不得归给 FE 单项。v7 相对 v6 的整轮 +17.9% 含多个批次与回退后的净效应，只作路线背景，不作 FE 单变量数值。

## 预防
- 先列 producer/consumer 的管线方向和 buffer 生命周期，再决定 D/P/K。
- V↔Scalar 交叉必须保留显式同步，不能因两侧都是“score 代码”而删除。
- 每批删锚跑重复 md5；出现 NONDET 立即回退并缩小分类。
- 短延迟循环同时看位级输出与性能，位级相同不代表无时序病。

## 验证信号
- v7 官方 verifier 50/50、det×3 50/50；四臂有效电池 62/62，保留形态输出与 v6 锚逐位一致（来源平台：310p；证据等级：artifact_verified）。
- v8 FE-only 四臂在 16 案例与其余三臂输出逐位一致，性能相对 base 为 +6.6% 到 +16.4%（来源平台：310p；证据等级：artifact_verified）。
- BuildQTCube 短循环反例有独立删锚与 solo 恢复记录，位级不变但性能在恢复后复原；B1 同时删除尾 tile 与 bFirst 两锚，B1r 同时恢复后 `DRIFT_COUNT=0`，只证明联合恢复形态（来源平台：310p；证据等级：artifact_verified）。
- 2026-12-02 复现：同一“纯 V 链去屏障、每对管一次 gate”纪律落到该算子 11 个向量 kernel，同芯片背靠背配对、参照未瘦身的上一轮版本，geomean 1.0902×（C≤512 子集 1.1553×）（来源平台：310P；证据等级：tool_observed）。

## 失效边界
- 同管 in-order 不蕴含跨管 completion；B1/B1r 的 NONDET 与恢复只构成尾 tile V→MTE2、bFirst M3M1 两锚的复合边界，不能分别证伪任一单锚。对应 c37/c38 保持 defer，需各自 solo 恢复复跑后才能独立归因。
- “带宽地板翻案”的数值是按几何字节数推导，不是 profiler 直接引擎计数，本卡不把它作为验证信号。
- 未决项：短循环回退的微引擎原因未追到机制层；优先复现并追根因，而不是再次盲删。

## 坏实践
把所有 PIPE_ALL 都视作冗余；把 v6→v7 或 DW+FE 合并收益全部归给 FE；只验证 md5，不检查删锚后的发射时序回退。

## 误诊
“位级输出相同，所以删锚一定更优”被 BuildQTCube 独立反例推翻；“联合回退恢复确定性能分别证明两处锚各自必要”则超出 B1/B1r 证据，两处只能作为复合边界保留。

## 复现记录（2026-12-02，WeightedPermuteMLP 310P）

本轨迹把“纯 V 链去屏障、每对管一次 gate”的纪律落到同一算子的 11 个向量 kernel 上（`SplitLimbs`、`StoreRowNz` 以及 softmax3 / meanlim / gelu / combine / final 等调用点），未改算子 schema 与累加顺序；门禁仍为完整精度 + 重复前向 bit-exact。

- 收益：同芯片背靠背配对、参照路线 = 同一算子未做屏障瘦身的上一轮版本，10 例 geomean 1.0902×，C≤512 子集 1.1553×（来源平台：310P；证据等级：tool_observed）。该相对值只对应本类小 shape 向量胶水场景，不得写成通用预期收益。
- 必须保留 gate 的三类跨管边界：
  - MTE2→V：一组载入全部发完后保留一条 gate，再让 V 读取；不能把载入与首个 V op 之间的 gate 也删掉。
  - V→MTE3：V 产出写回 GM 前保留一条 gate，用于发布 hi16/lo16 或 softmax 结果。
  - V→scalar（以及标量写后 V 读取）：`GetValue/SetValue` 交叉仍要定向同步，不能因两侧都是“胶水代码”而删除。
- `StoreRowNz` 去掉逐 store 尾屏障后，必须由调用方在每个写组（hi+lo 与所有平面）末尾补一条统一 gate；组内相邻 store 之间无需逐条屏障。多平面载入同理：多路 `DataCopy` 发完后一条 MTE2→V gate。
- 本轨迹首轮曾出现 48/50 精度失败但确定性 50/50 bit-exact；定位为 meanlim 的 lo16/hi16 偏移重叠（见同批“UB 半字偏移”卡），与屏障瘦身无关。修复后 50/50 PASS + 50/50 bit-exact（来源平台：310P；证据等级：tool_observed）。
