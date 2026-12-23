---
type: "Runbook"
title: "dav-m200 raw-launch 裸写 cube 陷阱"
description: "dav-m200 raw-launch 下自写 LoadData→L0B+Mmad 必报 aicore 0x26（banned）；用 LocalTensor(pos,0,size) 替代 TPipe InitBuffer+TBuf 构造 cube 缓冲会让 GEMM 输出全错；给出判别与回退。"
tags: [task.debugging, topic.programming_model.execution_unit.cube, topic.implementation.synchronization, topic.memory]
status: stable
sources: []
created_at: '2026-12-02T01:35:00Z'
updated_at: '2026-12-22T12:45:04Z'
platforms: ["310p"]
---

# dav-m200 raw-launch 裸写 cube 陷阱

## 现象

在 Ascend310P3（dav-m200，arch 2002）上为 conv1d 写第二版 kernel（K2，裸 cube GEMM，raw launch `extern "C" __global__ __aicore__` 入口 + `ACLRT_LAUNCH_KERNEL`）：操作数经 strided `DataCopy` GM→L1（A 为 `[K/16][M/16][16][16]` 分形，B 为 tap×l-block 分形），每 K-chunk 用 `LoadData` + `LoadData2DParams` 装 L0A/L0B，再一次 `Mmad`（首 chunk `init=1` 清 L0C，后续累加），`PipeBarrier<PIPE_M>()`，L0C→UB 读出加 bias 后 CAST 写 GM。片上 buffer 用 `TPipe::InitBuffer` 分配（初版 L0A 4 KB / L0B 16 KB / L0C 4 KB，后改到与 gemm_m200 相同的 8 KB / 64 KB / 32 KB）。

首次冒烟（c4/c0/c8，对 CPU fp64 golden）即 aicore 异常：

（下面引用的 CANN 报错行在原始输出中带一个行尾空格，为满足仓库正文规范已去除，其余逐字。）

```
RuntimeError: npuSynchronizeDevice:../torch_npu/csrc/core/npu/NPUStream.cpp:576 NPU function error: AclrtSynchronizeDeviceWithTimeout, error code is 507015
[Error]: The aicore execution is abnormal.
        Rectify the fault based on the error information in the ascend log.
EZ9999: Inner Error!
EZ9999[PID: 72826] 2026-12-01-19:30:56.012.861 (EZ9999):  Kernel task happen error, retCode=0x26, [aicore exception].[FUNC:PreCheckTaskErr][FILE:davinci_kernel_task.cc][LINE:1729]
       [DFX_INFO]Aicore kernel execute failed, device_id=3, stream_id=3, report_stream_id=3, task_id=3, flip_num=0, fault kernel_name=conv3dv2_v8_gemm_7, ...
```

连续 4 次冒烟（smoke1–4）同样 0x26。先后修掉两处 DMA stride 错误（A 的 `srcStride` 多乘了 16；快路径 B 的 lb 块在 Xp 中连续、`srcStride` 应为 0）和一处同步错误（`WaitFlag<MTE2_V>(evM2V_)` 每个任务都执行、对应 Set 只在 co-tile 变化时发；读出后误用第二个 `M_V` token），故障不变。随后用 K2 内 `dbg` 掩码二分（经单独注册的 op，不改生产 schema）：

| dbg 掩码 | 含义 | 结果（c4） |
|---|---|---|
| 9 / 5 | 操作数 DMA + epilogue，无 cube 操作 | `OK (no fault)`，输出 = 纯 bias（0.823） |
| 3 / 7 / 11 | 跳过 epilogue | `aicore execution times out`（二分伪影，见坏实践） |
| 16 / 48 / 17 | DMA + LoadData A/B，不做 Mmad | `OK (no fault)` |
| 32 | 只做 Mmad，不装 L0B（L0B 为空） | `OK (no fault)` |
| 2 / 64 / 128 / 256 | 任何写入 L0B 的 LoadData + Mmad（含 B 改 stride-1、B 分形改从 A 的 L1 buffer 取） | `retCode=0x26` aicore 异常 |

同设备上把 `Mmad(16, 64, K)`（K=16…384）喂给已验证的 `gemm_m200.h`（s2attention 工程 DSO 的 `torch.ops.npu.s2f_gemm`）全部正常；K-chunk 从 256 降到 128、L0A/L0B/L0C 扩到 gemm_m200 的大小都不消除故障。最终放弃该精简 K2，改用 `gemm_m200.h::GemmEntry` 实例（K2 切换后 c0/c6 立即无故障、fp32 bias 路径 `max_abs 3e-3, matched 1.0`）。

### 补充案例：裸 LocalTensor(pos,addr,size) 使 GEMM 全错

Ascend310P3（dav-m200）raw launch 的 conv1d 第二个 kernel（K2）是 `gemm_m200.h` 里裸 Mmad GEMM 的精简副本。为了把每次 launch 的 Init 开销（`TPipe::InitBuffer` ×6 + `AllocEventID` 若干）压下来，在 opt_iter_03 把 `Init()` 改成：不建 TBuf、不调 `InitBuffer`，直接在各存储空间地址 0 处构造裸张量，并把事件 ID 写成常量：

```cpp
        // raw tensors at address 0 of their memory space (sizes in elements; all 32-B aligned)
        aLT_  = LocalTensor<half>(TPosition::A1, 0, static_cast<uint32_t>(LA * MB * a.K));
        bLT_  = LocalTensor<half>(TPosition::B1, 0, static_cast<uint32_t>(B_D * LB * NB * kc_));
        aL0T_ = LocalTensor<half>(TPosition::A2, 0, static_cast<uint32_t>(2 * LS * MB * kc_));
        bL0T_ = LocalTensor<half>(TPosition::B2, 0, static_cast<uint32_t>(2 * LS * NB * kc_));
        cLT_  = LocalTensor<float>(TPosition::CO1, 0, static_cast<uint32_t>(CD * TILE));
        ubY_ = LocalTensor<half>(TPosition::VECCALC, 0, static_cast<uint32_t>(STG * MB * SL * YB / 2));
        // fixed HardEvent ids (one per hand-over direction per ring slot; distinct within each type, all < 8)
        evAM12_ = static_cast<event_t>(0);                 // MTE1_MTE2 id 0
```

构建通过（dev DSO d40562e7…），K1 校验 A/Bp 正确、无挂死，但 e2e（prep→gemm，对 fp64 golden）**全部错值**：

```
  E2E max_abs=7.5027e+01 matched_official=0.0000 first4=[41.75, 5.66, -0.521, -21.219] gold4=[-1.137, -6.502, 1.049, -0.932]
  E2E max_abs=9.5635e+01 matched_official=0.0005 first4=[46.719, -20.219, 16.391, -31.078] gold4=[-3.942, -0.996, 2.539, -0.557]
  E2E max_abs=1.3236e+03 matched_official=0.0001 first4=[1166.0, -77.5, -11.344, -83.0] gold4=[-1.453, -0.625, 2.617, -0.504]
```

二分 A（保留 `TPipe pipe;` 对象但张量仍是裸构造）→ 仍 `matched_official=0.0000`；二分 B（恢复 `TBuf` + `pipe->InitBuffer(...)` + `Get<T>()`，事件 ID 仍为常量）→ `matched_official=1.0000`。于是 K1 也回退为"单个 TBuf/InitBuffer 再切片 + 固定事件 ID"。

## 适用场景

- 工程形态：kernel 直调（raw launch），AscendC CANN 9.0.0，`__NPU_ARCH__ == 2002`，cube 路线。
- API 路径：`LoadData` / `LoadData2DParams`（512 B 分形单位）、`Mmad` / `MmadParams`、`TPipe::InitBuffer` 的 `TPosition::A1/B1/A2/B2/CO1` buffer、`PipeBarrier<PIPE_M>`。
- 验证过的平台与 CANN 版本：Ascend310P3（dav-m200）+ CANN 9.0.0。
- 适用粒度：`platform_wide`（dav-m200 本代 raw launch）。
- 路线优先级：`banned`——不要在 310P raw launch 下自写"LoadData2D → L0B → Mmad"精简 kernel；用已验证的 `gemm_m200.h` 形态。
- 明确不适用 / 未验证场景：高阶 `matmul::Matmul` 路线不在此卡范围；A5/A3 的自写 cube 不受本结论约束。

### 补充案例：裸 LocalTensor(pos,addr,size) 使 GEMM 全错

- 工程形态：kernel 直调（raw launch），AscendC CANN 9.0.0，`__NPU_ARCH__ == 2002`，cube（Mmad/LoadData）与向量混合 kernel。
- API 路径：`LocalTensor<T>(TPosition, addr, size)` 三参构造 vs `TPipe::InitBuffer(TBuf<TPosition::X>, bytes)` + `TBuf::Get<T>()`；涉及 `TPosition::A1/B1/A2/B2/CO1/VECCALC`。
- 验证过的平台与 CANN 版本：Ascend310P3（dav-m200）+ CANN 9.0.0。
- 适用粒度：`platform_wide`。
- 路线优先级（两档）：`banned` = 用裸 `LocalTensor(pos, 0, size)` 替代 `InitBuffer/TBuf::Get` 建 A1/B1/A2/B2/CO1/VECCALC buffer；`recommended_fastpath` = `TBuf` + `InitBuffer` + `Get<T>()`（事件 ID 可用常量）。
- 明确不适用 / 未验证场景：只在 UB（VECCALC）上用裸 LocalTensor 做标量暂存的情形未单独验证；A5/A3 未验证。

## 根因

未追到硬件机制层：可排除的是 L1 来源与内容（B 分形改从已验证正确的 A 路径 L1 buffer 加载仍 0x26）、fractal stride（8 与 1 都挂）、repeat 数、K-chunk 长度（128/256）、Mmad 形状（`Mmad(16,64,K)` 在 gemm_m200 内全部正常）、片上 buffer 大小；剩下与 gemm_m200 的差异只在代码组织（事件 ID 获取方式、buffer 生命周期、LoadData/Mmad 的指令序列细节），bisection 只能把触发点钉在"**写入 L0B 的 LoadData 之后紧跟 Mmad**"这一步。

### 补充案例：裸 LocalTensor(pos,addr,size) 使 GEMM 全错

未追到机制层。按 SDK 头文件对账，`TBuf::Get<T>()` 最终也是 `bufferAddr = ptr->address + bufOffset`（池偏移从 0 起），与裸构造的地址 0 应相同，`dataLen` 单位也都是元素；但裸构造下 cube 输出全错、TBuf 下正确，二分排除了"事件 ID 常量"这一因子。差异只剩 `InitBuffer` 附带做的事（buffer 句柄注册、事件池/`freeBufEvtID` 记账、可能的地址对齐或属性标记）。

## 判别方法

1. 报错为 `507015` + `retCode=0x26, [aicore exception]`，fault kernel 是 cube kernel；
2. 先排除 [AIV 误跑 Cube API](../compilation/cube_retcode_0x26_aiv_cube_api.md)（MIX 编译派发到 AIV）——本例 kernel 与 gemm_m200 的入口形态相同，后者同设备正常，可排除派发问题；
3. 用 dbg 掩码把"DMA / LoadData / Mmad / epilogue"四段拆开：LoadData 单独 OK、Mmad 单独（L0B 未装）OK、合起来挂 → 命中本卡；
4. 把同形状 `Mmad(m, n, K)` 交给已验证的 gemm_m200 实例跑一次：正常则说明不是 Mmad 形状约束。

### 补充案例：裸 LocalTensor(pos,addr,size) 使 GEMM 全错

1. 症状：编译通过、不挂死、K1 输入校验正确，但 cube 输出**全部**错值（`matched_official≈0`，幅值到 1e2–1e3）；
2. 代码里有 `LocalTensor<T>(TPosition::A1|B1|A2|B2|CO1, …, …)` 直接构造，且对应 `TPipe` 没有 `InitBuffer`；
3. 二分：只恢复 `TBuf/InitBuffer/Get`（事件 ID 保持常量）→ 立即正确，即可定性。

## 解决配方

本卡为负结果，**无修复配方**。有效路线 = 复用已验证的 `gemm_m200.h::GemmEntry`（裸 Mmad、A 每 16 列块 strided DMA 驻留 L1、LoadData2D 双缓冲、L0C 环、定向 HardEvent）。被退役的尝试（verbatim，K2 `RunTask` 的 chunk 循环；L1 装载与 epilogue 略）：

```cpp
        SetFlag<HardEvent::MTE2_MTE1>(evM2M1_);
        WaitFlag<HardEvent::MTE2_MTE1>(evM2M1_);
        // ---- chunks of kc1_ k1-fractals: LoadData A/B, Mmad (init on the first chunk), PIPE_M barrier (small tile) ----
        for (int32_t ch = 0; ch < nChunks_; ++ch) {
            const int32_t k1a = ch * kc1_, k1c = MinI(kc1_, k1n_ - k1a);
            LoadData(a2_, a1_[k1a * 256], LoadData2DParams(0, static_cast<uint8_t>(k1c), 1, 0, 0, false, 0));
            for (int32_t j = 0; j < k1c; ++j) {
                const int32_t k1 = k1a + j, tp = k1 / c1n_, c1 = k1 - tp * c1n_;
                const int32_t l1off = (bFast_ != 0) ? (tp * nb_ * c1n_ + c1) * 256 : (tp * c1n_ + c1) * nb_ * 256;
                const uint16_t bStride = (bFast_ != 0) ? static_cast<uint16_t>(c1n_) : 1;
                LoadData(b2_[j * nb_ * 256], b1_[l1off], LoadData2DParams(0, static_cast<uint8_t>(nb_), bStride, 0, 0, false, 0));
            }
            SetFlag<HardEvent::MTE1_M>(evM1M_);
            WaitFlag<HardEvent::MTE1_M>(evM1M_);
            MmadParams mp(static_cast<uint16_t>(V8_MB), static_cast<uint16_t>(V8_NB), static_cast<uint16_t>(k1c * 16), 0, 0, ch == 0);
            Mmad(c0_, a2_, b2_, mp);
            PipeBarrier<PIPE_M>();                                       // small tile: cross-Mmad accumulation on one L0C tile (gemm_m200 rule)
        }
```

替换路线的 K2 入口（`conv3dv2_v8_gemm.cpp` 调用已验证实例，最终形态 verbatim；`dbg` 为 K2 分阶段计时掩码、生产传 0——该行来自后续迭代的实现事件，不在本二分锚点记录范围内）：

```cpp
G200::GemmEntry(a, a, bp, bp, y, y, cfg, M, K, Np, ldX, ldY, mBlocks, nTiles, tilesPerSplit, units, 0, dbg, batch, bStrB, bStrY);   // conv1d-v8 opt_iter_03: dbg = K2 stage-timing masks (0 in production)
```

### 补充案例：裸 LocalTensor(pos,addr,size) 使 GEMM 全错

修后（恢复 `TBuf` + `InitBuffer`，事件 ID 仍为常量；verbatim）：

```cpp
        // BISECT-B: TBuf/InitBuffer tensors (original allocation) + fixed event ids
        TBuf<TPosition::A1> aL1_; TBuf<TPosition::B1> bL1_; TBuf<TPosition::A2> aL0_; TBuf<TPosition::B2> bL0_; TBuf<TPosition::CO1> cL0_; TBuf<TPosition::VECCALC> ubYb_;
        pipe->InitBuffer(aL1_, LA * MB * a.K * 2);
        pipe->InitBuffer(bL1_, B_D * LB * NB * kc_ * 2);
        pipe->InitBuffer(aL0_, 2 * LS * MB * kc_ * 2);
        pipe->InitBuffer(bL0_, 2 * LS * NB * kc_ * 2);
        pipe->InitBuffer(cL0_, CD * TILE * 4);
        pipe->InitBuffer(ubYb_, STG * MB * SL * YB);
        aLT_ = aL1_.Get<half>(); bLT_ = bL1_.Get<half>(); aL0T_ = aL0_.Get<half>(); bL0T_ = bL0_.Get<half>(); cLT_ = cL0_.Get<float>(); ubY_ = ubYb_.Get<half>();
```

K1 侧同类回退（单个 VECCALC TBuf 再按字节偏移切片；verbatim）：

```cpp
        // opt_iter_03: raw LocalTensor(pos, addr, size) constructions broke the GEMM (bisect 2026-12-02: TBuf::Get + fixed event ids
        // are correct, raw tensors are not on this arch), so K1 keeps ONE TBuf/InitBuffer and carves it; event ids are constants.
        pipe->InitBuffer(uBuf_, static_cast<uint32_t>((tabOff_ + tabE_) * 4 + 64));
        ub_ = uBuf_.Get<half>();
        xUb_ = ub_; s_ = ub_[xHalf_]; t2_ = ub_[xHalf_ + sHalf_]; cst_ = ub_[xHalf_ + sHalf_ + t2Half_];
```

## 设计决策

- 选"换到已验证形态"而不是继续二分：按防压力纪律（P5/P6），在 DMA stride、同步、K-chunk、buffer 大小、B 加载形式五个维度都试过且 gemm_m200 同形状正常后，不再把时间盒花在未知硬件机制上；代价是 K2 的 Init 开销比精简版高（后续在 opt_iter_03 以 TBuf + 固定事件 ID 精简到同等水平，见本卡〈设计决策〉补充案例「裸 LocalTensor(pos,addr,size) 使 GEMM 全错」）。
- 放弃的候选：继续掩码二分 Mmad 指令序列 / 用 plog 读 fault PC（plog 文本日志中不含 fault detail）。

### 补充案例：裸 LocalTensor(pos,addr,size) 使 GEMM 全错

- 目标是省 Init：原版 `TPipe::InitBuffer` ×6 + `AllocEventID` 使 K2 的 launch+Init 约 1.56–1.80 us；保留 TBuf 但把事件 ID 改为常量、删掉未用的 bias pattern/limb/fp32 分支后，Init 已降到约 0.65–0.85 us，"裸张量"这一步的额外收益（约 0.2 us）不值得冒正确性风险，被放弃。
- 被否路线属 `banned`（裸 LocalTensor），采用路线属 `recommended_fastpath`（TBuf + 常量事件 ID）——两档并存，不是同一方案。

## 预防

- 310P raw launch 下写 cube kernel，先复制已验证的 `gemm_m200.h` 实例跑通，再做形状/批维适配；不要从零手写 LoadData/Mmad 链。
- 任何 cube kernel 改动都要先过"dbg 掩码分段"冒烟：DMA-only / +LoadData / +Mmad / +epilogue 四段各自上板一次，再合并。

### 补充案例：裸 LocalTensor(pos,addr,size) 使 GEMM 全错

- 把"cube/向量 buffer 一律经 `TPipe::InitBuffer` 分配"当作硬规则；需要多块小 buffer 时用一个 TBuf 再切片，不要裸构造。
- 任何以"省 Init"为目标的改动，上线前必须过 e2e 对拍（不只是 K1 校验）——本例 K1 校验全对、只有 e2e 暴露。

## 验证信号

来源：同一次 conv1d（Ascend310P3）Stage 6 会话中精简 K2 的冒烟、掩码二分（bisect1–5，smoke1–7）与替换路线验证，数字取自上板工具输出。

- 冒烟 1–4 全部 `retCode=0x26, [aicore exception]`，error code 507015，fault kernel `conv3dv2_v8_gemm_7`（来源平台：Ascend310P3，CANN 9.0.0；证据等级：tool_observed）
- 掩码二分：dbg 9/5（DMA+epilogue）`OK (no fault)`，输出恒为 bias 值 0.823；dbg 16/48/17（含 LoadData A/B，无 Mmad）`OK`；dbg 32（仅 Mmad，L0B 未装）`OK`；dbg 2/64/128/256（任何写 L0B 的 LoadData + Mmad）`retCode=0x26`（来源平台：Ascend310P3；证据等级：tool_observed）
- 对照：已验证 gemm_m200 实例接受 `Mmad(16, 64, K)`，K = 16…384 全部正常；K-chunk 128、L0A/L0B/L0C 扩至 8/64/32 KB 均不消除 0x26（来源平台：Ascend310P3；证据等级：tool_observed）
- 替换路线（K2 = gemm_m200 实例，dev DSO 65410…）：首次运行无故障，每前向恰 2 个自研 kernel，c0/c6 fp32-bias 路径 `max_abs 3e-3, matched 1.0`；后续 10 例冒烟 9/10 正确、精度两套 32/32（来源平台：Ascend310P3；证据等级：tool_observed）

### 补充案例：裸 LocalTensor(pos,addr,size) 使 GEMM 全错

来源：同一次 conv1d（Ascend310P3）opt_iter_03 K2 精简的裸张量版本与二分 A/B。

- 裸张量 + 常量事件 ID（dev DSO d40562e7…）：c0/c4/c6/c9 e2e `matched_official=0.0000/0.0005/0.0001/0.0000`，`max_abs` 7.5e1–1.3e3；同构建 e2e 挂死探针 c0/c4/dirty 均 `OK`（不挂）（来源平台：Ascend310P3，CANN 9.0.0；证据等级：tool_observed）
- 二分 A（裸张量 + 保留 `TPipe` 对象）：c0/c4 e2e 仍 `matched_official=0.0000`（来源平台：Ascend310P3；证据等级：tool_observed）
- 二分 B（TBuf/InitBuffer + 常量事件 ID）：c0/c4 e2e `matched_official=1.0000`，`max_abs 3.06e-3 / 3.90e-3`（来源平台：Ascend310P3；证据等级：tool_observed）
- 回退后的组合构建（K1 单 TBuf + 固定事件 ID，K2 精简版 B）：K1 校验 A/Bp ok、冒烟 10/10 两 bias 契约 `off=1.0000`、3 次逐位一致；官方 opt_iter_03 精度两套判定 32/32（来源平台：Ascend310P3；证据等级：tool_observed）

## 失效边界

- 本结论只覆盖"dav-m200 + raw launch + 自写 LoadData2D→L0B→Mmad"这一形态；`gemm_m200.h` 同设备同形状可用，是明确边界。
- 未决项：
  1. **优先项**：复现并追根因到机制层——用 plog 的 fault PC / 异常类型字段或逐指令对照 gemm_m200 与精简版的 LoadData/Mmad 指令序列（事件 ID 分配方式、`InitBuffer` 的 buffer 生命周期、`MmadParams` 字段）定位差异；当前只有行为级排除。
  2. 验证"事件 ID 用常量而非 `AllocEventID`"是否是触发因素之一（后续 opt_iter_03 用常量 ID + TBuf 的精简版正常，提示不是）。

### 补充案例：裸 LocalTensor(pos,addr,size) 使 GEMM 全错

- 只验证了 dav-m200（310P3）+ CANN 9.0.0；其它代际未验证，推断可迁移需谨慎（arch35 的 TPipe 实现不同）。
- 未决项：
  1. **优先项**：复现并追根因到机制层——对照 `InitBuffer` 对 buffer 句柄/事件池的登记项，逐项补回裸构造路径（例如只登记句柄不分配、或只改地址基）看哪一项恢复正确；当前只有二分排除。
  2. 验证仅 UB（VECCALC）裸构造是否也出错（本次 K1 的裸构造随 GEMM 一起回退，未单独隔离）。

## 坏实践

- 二分掩码"跳过 epilogue"（dbg 3/7/11）会留下未消费的 bias 切片 `MTE2_V` token，末尾 `PIPE_ALL` 直接挂死（`aicore execution times out`）——这是二分伪影，不是计算段的故障；拆段时每段都要保持事件 token 平衡。
- 把"输出恒为 bias 值"误判为"输入垃圾导致 Mmad 崩"：K1 输出经独立校验器证实 bit-exact 后，Mmad 仍在 L0B 装载真实数据时崩。

### 补充案例：裸 LocalTensor(pos,addr,size) 使 GEMM 全错

- 为省约 0.2 us 的 Init 开销同时改"张量构造方式 + 事件 ID 分配方式"两个因子，首测全错后无法直接归因，多做了一轮二分。

## 误诊

- 一度怀疑 K1 产出的 L1 内容/stride 错、Mmad 形状 `Mmad(16,64,256)` 不合法、L0A/L0B/L0C 过小溢出、K-chunk 256 过大——分别被"gemm_m200 同形状正常""扩 buffer 不变""K=128 仍挂"否定。
- 与 [Cube 直调 retCode=0x26：AIV 误跑 Cube API 越界](../compilation/cube_retcode_0x26_aiv_cube_api.md) 的区别：那张卡是编译派发问题（kernel 落到 AIV 核跑 Cube API），本卡 kernel 与可用的 gemm_m200 入口形态一致、LoadData 单独可跑，派发无问题。

### 补充案例：裸 LocalTensor(pos,addr,size) 使 GEMM 全错

- 首测全错时先怀疑 K1 的 A/Bp 写错或事件 ID 常量映射错（`AllocEventID` 返回顺序与假设不同）——K1 校验 bit-exact 排除前者，二分 B 排除后者。
