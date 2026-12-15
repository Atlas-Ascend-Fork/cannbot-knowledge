---
type: "Runbook"
title: "k1 直写 NZ 未转置：dq 精确而 dk/dv 全错"
description: "把 p/ds tile 按原样做成 NZ 分形时，k2 的 A 操作数需要的是转置 tile 的 NZ；同一 NZ 自建 idiom 不能替代转置。"
tags: [task.debugging, topic.precision]
status: stable
sources:
  - resource: cann-docs-raw/asc-devkit/docs/zh/api/SIMD-API/basic_api/cube_compute_ISASI/mmad_compute/Mmad.md
    role: primary
  - resource: cann-docs-raw/asc-devkit/docs/zh/api/SIMD-API/basic_api/cube_compute_ISASI/cube_compute_fractal_intro/key_fractal_format_details.md
    role: supporting
created_at: '2026-12-03T12:38:37Z'
updated_at: '2026-12-11T07:14:16Z'
platforms: ["310p"]
---

# k1 直写 NZ 未转置：dq 精确而 dk/dv 全错

## 现象

在把 FlashAttentionBwd 反向算子从 host 复合实现迁移成纯 AscendC kernel（310P3 / dav-m200，CANN 9.1.0）时，k1 负责生成 p/ds 并做 dq 的 GEMM，k2 负责用 p/ds 做 dk/dv 的 GEMM。为了杀掉早期版本 host 侧两次 eager 转置和 k2 的 Nd2Nz 软件模拟，k1 改成"自己把 p/ds tile 生成为 NZ 分形后直接写 GM，k2 用 plain DMA 装 L1、LoadData3D 取 L0"。改完后跑 5 例小形状冒烟，用例 0（`q=[2,3,3,5] skv=4 causal=False wl=47 cap=0 float32`）的逐项误差是：

```
done 1 pass 0
0 False [0.00011856481432914734, 0.15965623408555984, 0.8200469017028809]
```

即 dq 误差 1.19e-4（在 1e-3 门内，正确），dk 误差 1.60e-1、dv 误差 8.20e-1（远超出 1e-3 门）。同一批冒烟里用例 1 还触发 aicore timeout（该挂死属于被整体替换掉的旧写段，见失效边界）。

## 适用场景

- 工程形态：kernel 直调（aclrtlaunch 裸 launch），kernel 内 MTE2/MTE3/MTE1/M 管协作为主。
- API 路径：UB→GM `DataCopy`、GM→L1 `DataCopy`、`LoadData3D`（pA64）、Mmad 双操作数 A/B 角色；host 侧 `torch::Tensor.view().permute().contiguous()`。
- 验证过的平台与 CANN 版本：Ascend 310P3（DAV_2002 / m200）+ CANN 9.1.0。
- 适用粒度：operator_family（多头注意力反向中"A 操作数来自哪个方向的 GEMM"这类算子族）。
- 路线优先级：recommended_fastpath（保留 k2 plain DMA，把转置前移到 host 的单趟 permute）。
- 明确不适用/未验证场景：未在 A2/A3（DAV_2201）上验证；不适用于 A、B 两个操作数都需要同一朝向 tile 的对称 GEMM（此时不需要转置一側）。

## 根因

NZ 分形的语义是 `nz[j][n][k] = T[n, j*16+k]`（j 为 16 列的 k-块号，n 为行号，k 为块内列）。用"每 16 列抽一块、按 64 行堆叠"的 UB→UB/NZ 自建 idiom 得到的是**原 tile T 自己**的 NZ。

- dq 的 GEMM 是 `dq = ds @ k`，A 操作数就是 ds，`m=r, k=c`，所以 A 的 NZ 应为 `nzA[j][r][k] = ds[r, j*16+k]` —— 这正是该 idiom 的产物，因此 dq 正确。
- dk 的 GEMM 是 `dk = dsT @ q`，A 操作数是 dsT，`m=c, k=r`，需要的 NZ 是 `nzT[j][c][k] = dsT[c, j*16+k] = ds[j*16+k, c]`。
- 实际写进 GM 的却是 `nz[j][n][k] = ds[n, j*16+k]`。两者把 r、c 的角色对调了：在 `nzT` 中第 j 个 k-块的 16 个元素是 ds 的**一列跨 16 行**，在实际写入的 `nz` 中却是 ds 的**一行内 16 列**。元素级转置没有被任何一步完成，k2 读到的 A 是 ds（未转置）而不是 dsT。

误差指纹因此非常确定：**dq 精确、dk/dv 大幅错**（dv 走 pT 的同类错位，且 p 与 ds 数值量级不同，所以 dv 误差 8.2e-1 比 dk 的 1.6e-1 更大）。"NZ 重新分形"不等于"转置"。

## 判别方法

1. 看误差指纹：三输出里只有 dk/dv 错、dq 在门内 → 先把怀疑收敛到 k2 的 A 侧（dk/dv 共用 dsT/pT 面），而不是 k2 数学或 B 侧（B 侧 q/dy 同时被 dq 验证）。
2. 对每个 tile 写出"消费者需要的 NZ 元素公式"与"生产者写出的 NZ 元素公式"，逐元素对比 index 顺序；只要出现 `T[n, j*16+k]` 与 `T[j*16+k, n]` 这种行列互换，就是本卡。
3. 若想进一步排除"GM 写坏/读偏"：把同一 NZ 面同时喂给 dq 的 L1 装载与 k2 的 A 装载，dq 对说明面内容本身写对了，错在朝向。

## 解决配方

**before（k1 把未转置 tile 的 NZ 直接写 GM；host 用 [B,nh,C,R,4096] 的 NZ 中间面）**

```cpp
            // ---- p/ds → NZ tile 直写（anz 复用; 杀 host tT/行主序中转）----
            // NZ 自建（r1 实证 idiom）: anz[j*1024 + r*16 + k] = t[r, j*16+k]
            // = Nd2Nz 的 L1 镜像布局; tile 槽 ((wh*C+cb)*R+rb)*4096 与 k2
            // 的 plain DMA 装载严格对应。pad 行/列已在 UB 清零 ⇒ 全 tile 写。
            Cast<half, float>(p16h, pT, RoundMode::CAST_NONE, T64 * T64);
            Cast<half, float>(ds16h, dsT, RoundMode::CAST_NONE, T64 * T64);
            for (int32_t c = 0; c < 4; ++c) {
                DataCopy(anz[c * 1024], ds16h[c * 16],
                         DataCopyParams(T64, 1, 3, 0));
            }
            SetFlag<HardEvent::V_MTE3>(eV3b);
            WaitFlag<HardEvent::V_MTE3>(eV3b);
            const int64_t tOff =
                ((static_cast<int64_t>(wh) * C + cb) * R + rb) * T64 * T64;
            DataCopy(gmDS[tOff], anz, cpT8k);       // ds NZ tile → GM
            DataCopy(l1ads, anz, cpT8k);            // 同面 → L1（dq A 侧）
            SetFlag<HardEvent::MTE3_MTE1>(e3M1);
            SetFlag<HardEvent::MTE3_V>(e3V);        // anz 双读排空才可重建
            WaitFlag<HardEvent::MTE3_V>(e3V);
            for (int32_t c = 0; c < 4; ++c) {
                DataCopy(anz[c * 1024], p16h[c * 16],
                         DataCopyParams(T64, 1, 3, 0));
            }
            SetFlag<HardEvent::V_MTE3>(eV3a);
            WaitFlag<HardEvent::V_MTE3>(eV3a);
            DataCopy(gmP[tOff], anz, cpT8k);        // p NZ tile → GM
            SetFlag<HardEvent::MTE3_V>(e3V);        // 下 cb anz 重建护栏
            WaitFlag<HardEvent::MTE3_V>(e3V);
            WaitFlag<HardEvent::MTE3_MTE1>(e3M1);   // l1ads 就绪
```

**after（k1 恢复行主序全 64 行写；host 单趟 view/permute 直接产出"转置 tile 的 NZ"；k2 仍 plain DMA 8KB tile）**

```cpp
            // ---- p/ds 落盘（f16 RN16 镜像 GEMM 内部舍入; 行主序全 64 行
            //      写出——pad 行 UB 已清零, host 面可 empty; k2 的转置 NZ
            //      由 host tT-NZ 单趟 permute 产出）----
            Cast<half, float>(p16h, pT, RoundMode::CAST_NONE, T64 * T64);
            Cast<half, float>(ds16h, dsT, RoundMode::CAST_NONE, T64 * T64);
            SetFlag<HardEvent::V_MTE3>(eV3a);
            WaitFlag<HardEvent::V_MTE3>(eV3a);
            DataCopy(gmP[(static_cast<int64_t>(wh) * SqP + rb * T64) * SkvP +
                         cb * T64],
                     p16h, DataCopyParams(T64, 4, 0,
                                          static_cast<uint8_t>((SkvP - T64) / 16)));
            DataCopy(gmDS[(static_cast<int64_t>(wh) * SqP + rb * T64) * SkvP +
                          cb * T64],
                     ds16h, DataCopyParams(T64, 4, 0,
                                           static_cast<uint8_t>((SkvP - T64) / 16)));
            SetFlag<HardEvent::MTE3_V>(e3V);
            WaitFlag<HardEvent::MTE3_V>(e3V);

            // ---- dq += ds@k (natural-role Z, KV 头寻址) ----
            for (int32_t c = 0; c < 4; ++c) {   // NZ 自建（dq A 侧）
                DataCopy(anz[c * 1024], ds16h[c * 16], DataCopyParams(T64, 1, 3, 0));
            }
            SetFlag<HardEvent::V_MTE3>(eV3b);
            WaitFlag<HardEvent::V_MTE3>(eV3b);
            DataCopy(l1ads, anz, DataCopyParams(256, 1, 0, 0));
            SetFlag<HardEvent::MTE3_MTE1>(e3M1);
            WaitFlag<HardEvent::MTE3_MTE1>(e3M1);
            DataCopy(l1kn, gmKN[(static_cast<int64_t>(kvh) * C + cb) * T64 * Dp],
                     cpKz);
            SetFlag<HardEvent::MTE2_MTE1>(e21KN);
            WaitFlag<HardEvent::MTE2_MTE1>(e21KN);
```

host：中间面回到行主序 `[B, nhq, SqP, SkvP]`，转置与 NZ 分形由一次 `view+permute+contiguous` 完成（`out[cb,rb,j,n,k] = t[rb*64+j*16+k, cb*64+n]`）：

```cpp
    // ---- 中间/输出缓冲（k1 全 64 行写出 ⇒ 行主序中间面可 empty）----
    auto p16 = torch::empty({B, nhq, SqP, SkvP}, f16);
    auto ds16 = torch::empty({B, nhq, SqP, SkvP}, f16);
    auto dqF = torch::empty({B, nhq, Sq, Dp}, f32);
    auto dkF = torch::empty({B, nkv, Skv, Dp}, f32);   // GQA 和 = k2 核内
    auto dvF = torch::empty({B, nkv, Skv, Dp}, f32);

    // ---- tT-NZ: 行主序 p/ds → 转置 tile 的 NZ 分形（k2 A 侧 plain DMA;
    //      单趟 view/permute = r1 tT 同成本档, 但产出即 L1 镜像, 杀 k2
    //      Nd2Nz 软件模拟）: out[cb,rb,j,n,k] = t[rb*64+j*16+k, cb*64+n] ----
    auto tTn = [&](const torch::Tensor& t) {
        return t.view({B, nhq, R, 4, 16, C, 64})
            .permute({0, 1, 5, 2, 3, 6, 4})
            .contiguous();
    };
    auto pTn = tTn(p16);
    auto dsTn = tTn(ds16);
```

launch 参数相应从 `p16nz/ds16nz` 改为 `pTn/dsTn`（k2 的第一个参数仍是 gmDS、第二个仍是 gmPT，槽位公式 `((whq*C+mb)*R+rb)*4096` 不变）。

## 设计决策

- 选"host 单趟 permute 产出 NZ-of-transposed"，而不是"kernel 内做元素级转置"：单趟 permute 的成本与 r1 的 host tT 同档，但产出直接就是 k2 可以 plain DMA 消费的 L1 镜像，k2 热循环里的 Nd2Nz 软件模拟完全消失；而 in-kernel 元素级转置需要第二套 UB/L1 往返与额外同步，风险与收益不匹配。
- 被否决的候选：用 `LoadData2D` 的 transpose 语义在 L1→L0A 时转置（`ifTranspose`）。B 侧已有 `pB64T` 的成熟用法，但 A 侧（L0A）语义未在 m200 上验证，需要单独探针；当时优先选最小 delta 的 (a) 方案，A 侧转置留作后续。
- 当前方案属 recommended_fastpath：k2 保持 plain DMA，转置成本放在每次调用 2 个 eager permute 面上。

## 系统信息

- 平台：Ascend 310P3（DAV_2002 / dav-m200），CANN 9.1.0，torch 2.10 + torch_npu。
- 工程：`70_FlashAttentionBwd/`，`kernel/op70_fabwd.cpp`（k0/k1/k2 三个 `__global__ __aicore__`）、`host/op70_host.cpp`、`CMakeLists.txt`/`build.sh`、`tests/test_op70.py`。
- 相关文件清单与实际读写一致：上述 kernel/host 两个文件是改动对象；冒烟日志 `tests/smoke1.json`、`tests/smoke3.json` 提供误差与 NaN 判定。

## 验证信号

来源：op70 纯 kernel 迁移会话的 5 例小形状冒烟与随后的 NaN/全零探针；误差与通过计数均为设备实测。

- 修复前用例 0 的误差三元组 (dq, dk, dv) = (1.19e-4, 1.60e-1, 8.20e-1)，dk/dv 远超 1e-3 门（来源平台：310p；证据等级：tool_observed）。
- 修复（本卡的转置 + 后续 host 时序修复）之后，用例 0 三输出 `err_fin_max` 全部 0.00e+00，即与参考逐位一致（来源平台：310p；证据等级：tool_observed）。
- 全量精度电池 50/50 PASS（来源平台：310p；证据等级：tool_observed）。

## 失效边界

- 本卡验证的只是"host 侧 tT-NZ 单趟 permute + k2 plain DMA"路线；**修复后的独立验证被两个后续 host 时序缺陷掩盖过**（先出现 NaN、再出现 dk/dv 全零），直到那两个缺陷修掉才出现逐位一致，因此本卡不能单独归因于"三输出逐位精确"的全部功劳。
- 旧 k1 NZ 直写段在用例 1 上还会挂死（aicore timeout），该段被整体替换后挂死消失，但**死锁机制未隔离**（未决项）。
- 仅 310P 验证；A2/A3 上 NZ 分形与 LoadData3D 的语义未验证，推断可迁移但未验证。
- 未决项（优先）：复现旧 NZ 直写段的挂死并追到机制层（是双 `SetFlag(e3V)`/`WaitFlag(e3V)` 配对、UB→L1 模拟路径还是别的跨管事件残留），以免将来再次写出"看起来等价"的写段。
- 未决项：A 侧 L1→L0A 的 `LoadData2D ifTranspose` 是否能替代 host 转置，未探针。

## 坏实践

- 把"重新分形为 NZ"当成"转置"：`nz[j][n][k]=T[n,j*16+k]` 只改变元素排布，不交换 n/k 的角色；需要 `Tᵀ` 时必须真的取 `T[j*16+k, n]`。
- 用一个被其他消费者（dq）验证过的 NZ 面去推断"k2 也能吃"：dq 的 A 是未转置角色，它的正确恰恰说明面内容没写坏，反而掩盖了朝向错误。
- 在 k1 里同时改"写什么朝向"和"写多少行/怎么同步"，会把一个布局错误和一个潜在挂死揉进同一段不可二分代码（本例就是这样丢掉了挂死机制）。

## 误诊

- 定位时（agent_reported）曾把 dk/dv 错归因到"k2 的 GQA 折叠索引"和"qnat16/dynat16 B 侧 staging"，逐一枚举后又排除；实际根因是 A 侧朝向。该枚举过程可作为"先把 dq 当对照组"的反面教材。
