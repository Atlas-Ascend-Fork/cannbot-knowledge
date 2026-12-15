---
type: "Runbook"
title: "k2 跨迭代 L0A 覆写竞态：延迟 M_S 等待不足"
description: "把 L1 重载提速（plain DMA）后，k2 的'前一次 Mmad 完成'延迟等待没能护住 L0A；偏积回归（agent_reported，未独立复测）指示 g=0 的 Mmad 读到 g=1 的 A，逐 Mmad 自对等待可修。"
tags: [task.debugging, topic.precision]
status: stable
sources:
  - resource: cann-docs-raw/asc-devkit/docs/zh/api/SIMD-API/basic_api/sync_control/intra_core_sync/SetFlag_WaitFlag_ISASI.md
    role: supporting
  - resource: cann-docs-raw/asc-devkit/docs/zh/api/SIMD-API/basic_api/cube_compute_ISASI/mmad_compute/Mmad.md
    role: supporting
created_at: '2026-12-03T12:38:37Z'
updated_at: '2026-12-12T03:28:04Z'
platforms: ["310p"]
---

# k2 跨迭代 L0A 覆写竞态：延迟 M_S 等待不足

## 现象

FlashAttentionBwd 纯 kernel 迁移中，k2 负责 `for g: for rb: dk += dsT@q, dv += pT@dy`，A 侧从 L1（`l1ds/l1pt`）经 `LoadData3D` 装进 L0A，B 侧经 `LoadData2D`（带转置）装 L0B。为了提速，L1 装载从 Nd2Nz 软件模拟换成了 plain DMA（8KB 一次搬完）。

全量精度跑到中段时，一批**cap>0** 的用例出现同一种失败：dq、dv 与参考逐位一致，只有 dk 单项超门，误差值在多个用例上完全相同（3.59e-2 量级），呈确定性错位而非随机噪声。最初按"cap 路径"去查（所有失败例都带 cap），后来又发现 T4（完整 cap 配置）能过、T2/T3 反而挂，说明 cap 只是改变了时序。

真正的定位靠一次最小二乘回归：把 dk 输出拆成四个偏积基底 `P_ab = dsT_a @ q_b`（a,b∈{0,1} 对应 g=0/1），解出

```
dk_ours = 0·P00 + 0·P01 + 1.0·P10 + 1.0·P11   (residual 1.1e-8 = exact!)  # agent_reported（会话拟合，非独立复测）
```

偏积回归（agent_reported，未独立复测）指示：`dk_ours = dsT_1@q_0 + dsT_1@q_1`——**g=0 的 Mmad 用的 A 是 g=1 的 tile**。dv 的对应回归却是正确的 `p_0ᵀ@dy_0 + p_1ᵀ@dy_1`。

## 适用场景

- 工程形态：kernel 直调，Cube/Vec 混合核内的 Mmad 流水（L1→L0A/L0B→L0C）。
- API 路径：`DataCopy`(GM→L1)、`LoadData`(L1→L0A/L0B，pA64/pB64T)、`Mmad`、`HardEvent::M_S`、`HardEvent::MTE1_M`。
- 验证过的平台与 CANN 版本：Ascend 310P3（DAV_2002 / m200）+ CANN 9.1.0。
- 适用粒度：operator_family（所有"多迭代累加 Mmad + 每轮重载 L1"的算子）。
- 路线优先级：recommended_fastpath（逐 Mmad 自对等待；性能次优但正确）。
- 明确不适用/未验证场景：单迭代（每核只做一次 Mmad）不会暴露；未在 A2/A3 验证。

## 根因

k2 原有的同步纪律是"延迟等待"：每个 Mmad 之后只 `SetFlag<M_S>`，在**下一次循环把 L1 装载都发出去之后**、`LoadData` 覆写 L0A 之前，再 `WaitFlag<M_S>` 等前一次 Mmad 完成：

```cpp
                DataCopy(l1ds, gmDS[tOff], cpT8k);      // 下一轮 L1 重载（先发）
                ...
                if (g > 0 || rb > 0) {
                    WaitFlag<HardEvent::M_S>(eMsK);      // 前一次 Mmad 完成
                    WaitFlag<HardEvent::M_S>(eMsV);
                }
                LoadData(l0aA, l1ds, pA64);              // 覆写 L0A
```

Mmad 是**异步执行**的：`SetFlag<M_S>` 的令牌在 M 管执行到该点后才产生，M 管真正读 L0A 也是在其执行时。这套"延迟等待"在 r1 里能工作，是因为 r1 的 A 侧是 Nd2Nz 软件模拟——内部有大量 V 管工作与 MTE3_MTE2 事件对，把时间轴拉长，L0A 覆写永远发生在 Mmad 读完之后。换成 plain DMA 后装载变快，`WaitFlag(eMsK)` 在 g=1 没能拦住覆写（偏积回归（agent_reported，未独立复测）指示 g=0 的 Mmad 读到的是 g=1 的 A），dv 因为相对位置不同恰好免疫。

误差指纹的判别价值：**dk 确定性单错、dq/dv 逐位对，且误差值在同类用例上完全一致**。确定性说明不是竞态抖动而是"系统性地把下一轮的数据用了"；dq/dv 正确说明 L1 内容、B 侧转置、A 的朝向都没问题（朝向错误会让 dq 也错）。

## 判别方法

1. 先按"单项确定性错"与"多项随机错"分流：本卡是 dk 单项、误差值跨用例相同（3.59e-2 级）。
2. 做偏积基底回归（最有力的探针）：把输出表示为 `{dsT_a@q_b}` 的最小二乘，系数接近 0/1 且残差 <1e-7 时，就能读出"A 用了哪一轮"。参考脚本：

```python
dsg = ds.half().float()[0]     # [nhq, Sq, Skv]
qg = qf.half().float()[0]      # [nhq, Sq, D]
P = {}
for a in range(2):
    for b in range(2):
        P[f"P{a}{b}"] = (dsg[a].T @ qg[b]).reshape(-1)
y = ours[1].float().permute(0, 2, 1, 3)[0, 0].reshape(-1).cpu()
A = torch.stack([P[k].cpu() for k in ["P00", "P01", "P10", "P11"]], dim=1)
coef = torch.linalg.lstsq(A, y.unsqueeze(1)).solution
fit = A @ coef
print("coef [P00,P01,P10,P11]:", [f"{c:.4f}" for c in coef.flatten().tolist()])
print("resid max:", (y - fit.flatten()).abs().max().item())
```

   输出 `coef=[0,0,1,1] resid≈1e-8` 即本卡。
3. 隔离手段：交换 A/B 的 GM 源、交换 L0A/L0B 缓冲、交换 L0C 平面、交换出口读出顺序——若误差逐位不变，排除"数据/缓冲/平面/读出"路径，指向 Mmad 的 A 在时间上读错。

## 解决配方

**before（延迟等待：Mmad 后只 SetFlag，下一轮 LoadData 前才 Wait）**

```cpp
                if (g > g0 || rb > 0) {
                    WaitFlag<HardEvent::M_S>(eMsK);   // 上轮末 Mmad 完成
                    WaitFlag<HardEvent::M_S>(eMsV);
                }
                LoadData(l0aA, l1ds, pA64);
```

```cpp
                    if (db > 0) {
                        // [fix4] B 块1 线性重舞台化到独立 L1 基址, 自对令牌
                        DataCopy(l1qn2, gmQN[... + T64 * T64], cpKzHalf);
                        SetFlag<HardEvent::MTE2_MTE1>(e21QN2);
                        WaitFlag<HardEvent::MTE2_MTE1>(e21QN2);
                        DataCopy(l1dn2, gmDN[... + T64 * T64], cpKzHalf);
                        SetFlag<HardEvent::MTE2_MTE1>(e21DN2);
                        WaitFlag<HardEvent::MTE2_MTE1>(e21DN2);
                        WaitFlag<HardEvent::M_S>(eMsK);
                        WaitFlag<HardEvent::M_S>(eMsV);
                    }
```

**after（逐 Mmad 自对：`SetFlag` 后立刻 `WaitFlag`，M 管串行化；同时删掉循环入口与出口的延迟等待）**

```cpp
                // [fix-race] 逐 Mmad 自对（k1 同式）: 前一次 Mmad 已在发出处
                // 排空, 无需跨迭代等待——旧延迟等待纪律在 plain-DMA 快装下暴露
                // 跨迭代 L0A 覆写竞态（g=0 的 dk Mmad 读到 g=1 的 A；
                // 偏积回归(agent_reported，未独立复测)指示 dk=P10+P11;
                // r1 靠 Nd2Nz 软件模拟的慢速串行遮掩该竞态）
                LoadData(l0aA, l1ds, pA64);
```

```cpp
                    LoadData(l0bQ, db == 0 ? l1qn : l1qn2, pB64T);
                    SetFlag<HardEvent::MTE1_M>(e1M);
                    WaitFlag<HardEvent::MTE1_M>(e1M);
                    mp.cmatrixInitVal = (g == 0 && rb == 0);
                    if (db == 0) {
                        Mmad(l0cKa, l0aA, l0bQ, mp);   // dk = dsT@q
                    } else {
                        Mmad(l0cKb, l0aA, l0bQ, mp);
                    }
                    SetFlag<HardEvent::M_S>(eMsK);
                    WaitFlag<HardEvent::M_S>(eMsK);   // [fix-race] 逐 Mmad 排空
                    LoadData(l0bD, db == 0 ? l1dn : l1dn2, pB64T);
                    SetFlag<HardEvent::MTE1_M>(e1M);
                    WaitFlag<HardEvent::MTE1_M>(e1M);
                    mp.cmatrixInitVal = (g == 0 && rb == 0);
                    if (db == 0) {
                        Mmad(l0cVa, l0aP, l0bD, mp);   // dv = pT@dy
                    } else {
                        Mmad(l0cVb, l0aP, l0bD, mp);
                    }
                    SetFlag<HardEvent::M_S>(eMsV);
                    WaitFlag<HardEvent::M_S>(eMsV);   // [fix-race] 逐 Mmad 排空
```

出口的两次 `WaitFlag<M_S>` 同时删掉（M 管已逐 Mmad 排空）：

```cpp
        // ---- epilogue: dk/dv 写出（f32, validRows 行, [B,nkv] 直落;
        //      M 管已逐 Mmad 排空）----
        SetFlag<HardEvent::MTE3_S>(e3M);
```

## 设计决策

- 选"逐 Mmad 自对"（把 M 管串行化）而不是"更早的 WaitFlag + L1 双缓冲"：前者与 k1 的 dq 累加链（逐 Mmad 自对、跨 cb 累加 L0C）完全同构且已被验证，改动最小；代价是失去 Mmad 之间的重叠。
- 保留被否决的候选：把 `WaitFlag(eMsK/eMsV)` 提到下一轮 DataCopy 之前 + L0A/L0B 乒乓双缓冲（可恢复重叠），但需要更多 L0A/L0B 与事件 id 资源，留作性能阶段。
- 当前方案属 recommended_fastpath 的"正确性优先"档，不是性能最优档。

## 系统信息

- 平台：Ascend 310P3（DAV_2002 / m200），CANN 9.1.0。
- 工程：`70_FlashAttentionBwd/kernel/op70_fabwd.cpp`，k2 函数 `op70_fabwd2_310p`。
- 探针：基线 `tests/probe_nan2.py`（逐输出 nan/absmax/err）、三分判别脚本（ours/ref/sim）、偏积基底回归脚本（见判别方法）。

## 验证信号

来源：op70 迁移会话，dk 回归定位与修复后的复测。

- 修复前（全量电池逐例输出）：case5 `err: (2.95e-05,3.59e-02,3.25e-04)/(2.95e-05,9.32e-05,3.25e-04) gate=1.000e-03 FAIL`，即 dk 单项超门、dq/dv 逐位贴参考；case3/case5 的 dk 误差同为 3.59e-2（来源平台：310p；证据等级：tool_observed）。
- 修复后（三分判别探针）：case3 `dk: |ours-sim| 3.725290298461914e-09 |sim-ref| 0.0 |ours-ref| 3.725290298461914e-09`，即与参考只差一个 f32 ulp 级（来源平台：310p；证据等级：tool_observed）。
- 该版本之后全量精度电池 50/50 PASS（来源平台：310p；证据等级：tool_observed）。

## 失效边界

- **根因只到"延迟 M_S 等待不足"这一层**：为什么 `WaitFlag<M_S>` 没能在 L0A 覆写前拦住 Mmad、M 管令牌在什么条件下被提前消费，没有被隔离证实（曾排除 A 源、A 缓冲、L0C 平面、B 源、出口顺序、双链共存等）。未决项（优先）：用最小双迭代 Mmad 样例 + 逐点事件计数，复现并追到 flag/token 机制层。
- 仅验证 64×64 tile、ND∈{1,2}、G=2 的形状；更大 G 或 db>0（D>64）路径的同类竞态未单独验证。
- 逐 Mmad 自对牺牲了 Mmad 间重叠；在算力受限的大例上会有性能代价（后续实现 L0A/L0B 双缓冲以恢复重叠，未在本 trace 完成）。
- 未验证场景：A2/A3 的 M 管 flag 时序；推断可能不存在该竞态，未验证。

## 坏实践

- 用"延迟等待"跨迭代保护会被覆写的 L0 缓冲，且依赖上一版慢速数据通路（Nd2Nz 软件模拟）的隐式串行：一旦把通路换成 plain DMA，保护就失效。
- 把"同构的另一条链（dv）正确"当成"同步纪律正确"的证明：两条链的 Mmad 在时间轴上的位置不同，暴露程度不同。
- 用大范围的 X 交换实验（A/B 源、L0 平面、B 源、出口顺序）去猜机制，却不先做"把输出分解到偏积基底"的定量回归——后者一步给出"A 用了哪一轮"。

## 误诊

- 偏积基底回归探针（`dk_ours = P10 + P11`，报告残差 1.1e-8）未落在归一化事件的 tool_result 里，仅会话消息叙述，按 agent_reported 记，不作为实测验证信号。
- 曾把 dk 单错归因到"cap 路径的 tanh/softcap 数值"，因为失败例都带 cap；T4（完整 cap 配置）通过后该假设被推翻（agent_reported）。
- 其后怀疑 `M_S id0` 的令牌被 k1 残留污染（跨 launch），但 k1 的所有 M_S 事件均成对，未能证实（agent_reported）。
