---
type: "Runbook"
title: 多 tile GEMM 写回漏 GM 行距：行号 3 倍错位指纹
description: 把 [64,64] 输出 tile 按 1D 连续 4096 元素写进宽于 64 的 GM 矩阵时行距丢失，相邻 tile 互相覆盖；补 DataCopyParams 的 2D stride=(Np-64)/每块元素数。
tags: [task.debugging, task.migration, topic.data_movement.data_copy, topic.tiling, topic.precision]
status: stable
sources:
  - resource: cann-docs-raw/asc-devkit/docs/zh/api/SIMD-API/basic_api/memory_vector_compute/data_move/DataCopy_GMAndUB_highdim_split.md
    role: primary
created_at: '2026-12-03T12:38:37Z'
updated_at: '2026-12-07T15:49:00Z'
platforms: ["310p"]
---

# 多 tile GEMM 写回漏 GM 行距：行号 3 倍错位指纹

## 现象

在把 AxialAttention 类算子（双轴自注意力，QKV 共享投影 + H/W 两轴 attention + 两轴输出相加）迁到 310P 纯 AscendC kernel 时，新写了一个通用 tiled Linear kernel `kernel/op76_linear_310p.cpp`：`C[M,N] = X[M,K] @ W[N,K]^T (+bias) (+add)`，M/N/K 全部按 64 对齐成 tile，矩阵乘全部走 Cube `Mmad`（fp16 操作数、fp32 累加器），host 只把 M/N/K pad 到 64 后 raw-launch。这个 kernel 一次产出 QKV 三份投影（N 方向拼成 `3*inner`）。

前置数值验证（改造 skill 要求的小规模先验，跑 `tests/test_op76.py --cases 4:5`）第一条就红：

```
.case  4 json_line=5 x=[1, 64, 13, 13] dim=64 heads=4 hd=16 inner=64 dtype=float16 err=2.1896e-01/2.3901e-04 gate=1.0000e-03 FAIL
==== 0/1 PASS; FAIL=1 ====
```

误差 2.19e-1 比参考侧自身误差 2.39e-4 高三个数量级，属于真实实现缺陷，不是容差问题。把 QKV 阶段的中间量 dump 出来与参考比对：

```
shape (192, 192) expected (169, 192) max 0.621337890625 mean 0.10709981620311737
ours tensor([-0.0025,  0.0213, ...])            # 前 16 个元素与 expected 完全一致
exp  tensor([-0.0025,  0.0213, ...])
ours row1 tensor([ 0.1639, -0.0486, -0.1923, ...])
exp  row1 tensor([ 0.0491,  0.0809, -0.0974, ...])   # 从第 1 行起就不同
```

继续做行级指纹（对每一条实际输出行，找与它逐位最接近的期望行）：

```
first row correct count 64 first 16 0.0
best rows [0, 21, 6, 9, 12, 15, 18, 21, 24, 27, 30, 33, 36, 39, 42, 45, 48, 51, 54, 57, 60, 63, ...]
row correct counts [(0, 64), (1, 0), (2, 0), ...]
0 self 0.0 3r 0.0 r+1 0.25408935546875
2 self 0.28448486328125 3r 0.0 r+1 0.3797607421875
3 self 0.3773193359375 3r 0.0 r+1 0.3797607421875
```

即：第 0 行 64 列全对；第 j 行的内容与期望第 3j 行逐位相同（`3r` 列距离恰为 0），其余行是旧值。这种"行号整体乘 3、且部分行逐位命中"的指纹说明数据被写到了错误的线性地址，而不是算错。改用单核（`OP76_LINEAR_BLOCK=1` / `blockDim=1` 对照）后同一指纹不变。

## 适用场景

- 工程形态：torch-extension raw-launch 纯 kernel（Kernel 直调；CMake + tikcpp `ascendc.cmake`，`SOC_VERSION=Ascend310P3`），host 只做 staging/pad/launch。
- API 路径：`DataCopy(GM, UB, DataCopyParams(blockCount, blockLen, srcStride, dstStride))` 的 2D 形态；上游是 Cube `Mmad` + Fixpipe/L0C 读出到 UB tile。
- 验证过的平台与 CANN 版本：Ascend310P3（DAV_2002 / dav-m200），CANN 9.1.0，上板实测。
- 适用粒度：`operator_family` —— 所有"tile 尺寸固定 64、但 GM 逻辑行宽大于 64"的 GEMM/写回（QKV 投影、out 投影、attention 的 PV 写回等）。
- 路线优先级：`recommended_fastpath`（补 2D stride 是唯一正确且零额外开销的写法）。
- 不适用/未验证：GM 行宽恰等于 tile 宽（此时连续写恰好正确，本缺陷不显现）；5HD/NZ 等非 ND 物理布局输出（未验证）；非 310P 平台（未验证，推断可迁移）。

## 判别方法（根因）

判别式：**单 tile（M≤64 且 N≤64）全对 + 一旦 M 或 N 超过 64 就整片错**，且错误表现为"某些行与期望的整数倍行号逐位相同"，优先怀疑**写回 stride**，而不是 Mmad 参数、多核切分或搬运流水。

本算子就是这个形状：`inner=64`、`heads=4`、`hd=16`，QKV 拼在 N 方向后 `Np = round64(3*inner) = 192`。每个任务只算 `[64,64]` 输出 tile，但它的逻辑目标行宽是 192。

根因：写回时把 `[64,64]` tile 当成 **连续 4096 个元素**写出——

```cpp
DataCopy(gmOutH[outBase], oH, DataCopyParams(T64, 4, 0, 0));
```

`DataCopyParams(blockCount=64, blockLen=4, srcStride=0, dstStride=0)` 的含义是"64 行、每行 4 个 32B 块、行间无间隔"，即 64×64 个 f16 紧密排列。但 GM 里这一 tile 的每行真正间隔是 `Np=192` 个元素：目标偏移应为 `row*Np + nb*64 + c`，而实际写出的是 `row*64 + ...`，二者只在 `row == 0` 时相等（`0*Np = 0*64 = 0`）——这解释了"第 0 行全对"。

错位行号为什么是 3 倍：写 tile `nb=0` 的第 r 行 64 个元素落在 GM 线性偏移 `r*64` 起；把 GM 按 `[M,192]` 读回时，这 64 个元素落在输出第 `r*64/192 = r/3` 行的头部。反过来读：输出第 j 行的前 64 列来自 tile 0 的第 `3j` 行——正是观测到的 `best rows` 呈 `3i`、`3r` 距离为 0。`3` 这个倍数不是常数：它等于 `Np/64 = 192/64`，换个 N 就是别的倍数，所以灵异程度取决于 `Np/T64`。

stride 的换算（关键，容易写错单位）：`DataCopyParams` 的 stride 单位是 **32B 块**，不是元素。

- f16：32B = 16 个元素，行间空出的元素数 `Np - 64` → `srcStride/dstStride = (Np - 64) / 16`；
- f32：32B = 8 个元素 → `(Np - 64) / 8`。

同一个 kernel 里带 `+add` epilogue 的 **读入**也犯了同一错误的连续假设（`addIn` 也是 `[M,Np]` 布局），必须一并修；否则输出对了、epilogue 又读错。

## 解决配方

修复点共 4 处（两处 addIn 读、两处输出写），f16 与 f32 各一套 stride。修复后独立探针 `[192,64]×[64,192]` 的最大误差从 50.57 降到 9.54e-6，端到端 case4 从 2.19e-1 降到 8.59e-2（残余误差属于另一个根因：H 轴空间布局缺 permute）。

**before（`kernel/op76_linear_310p.cpp`，addIn 读 + 输出写四行都假设紧凑连续）**

```cpp
        if (hasAdd) {
            const int64_t outBase = static_cast<int64_t>(mb) * T64 * Np +
                                    static_cast<int64_t>(nb) * T64;
            if (outF16) {
                DataCopy(aH, gmAddH[outBase], DataCopyParams(T64, 4, 0, 0));
                SetFlag<HardEvent::MTE2_V>(ev2V);
                WaitFlag<HardEvent::MTE2_V>(ev2V);
                Cast<float, half>(aF, aH, RoundMode::CAST_NONE, T64 * T64);
            } else {
                DataCopy(aF, gmAddF[outBase], DataCopyParams(T64, 8, 0, 0));
                SetFlag<HardEvent::MTE2_V>(ev2V);
                WaitFlag<HardEvent::MTE2_V>(ev2V);
            }
            Add(oF, oF, aF, VCH);
        }

        const int64_t outBase = static_cast<int64_t>(mb) * T64 * Np +
                                static_cast<int64_t>(nb) * T64;
        if (outF16) {
            Cast<half, float>(oH, oF, RoundMode::CAST_NONE, VCH);
            SetFlag<HardEvent::V_MTE3>(evZa);
            WaitFlag<HardEvent::V_MTE3>(evZa);
            DataCopy(gmOutH[outBase], oH, DataCopyParams(T64, 4, 0, 0));
        } else {
            SetFlag<HardEvent::V_MTE3>(evZa);
            WaitFlag<HardEvent::V_MTE3>(evZa);
            DataCopy(gmOutF[outBase], oF, DataCopyParams(T64, 8, 0, 0));
        }
```

**after（同一段，四处补 2D stride；f16 用 `/16`，f32 用 `/8`）**

```cpp
        if (hasAdd) {
            const int64_t outBase = static_cast<int64_t>(mb) * T64 * Np +
                                    static_cast<int64_t>(nb) * T64;
            if (outF16) {
                DataCopy(aH, gmAddH[outBase],
                         DataCopyParams(T64, 4,
                                        static_cast<uint16_t>((Np - T64) / 16), 0));
                SetFlag<HardEvent::MTE2_V>(ev2V);
                WaitFlag<HardEvent::MTE2_V>(ev2V);
                Cast<float, half>(aF, aH, RoundMode::CAST_NONE, T64 * T64);
            } else {
                DataCopy(aF, gmAddF[outBase],
                         DataCopyParams(T64, 8,
                                        static_cast<uint16_t>((Np - T64) / 8), 0));
                SetFlag<HardEvent::MTE2_V>(ev2V);
                WaitFlag<HardEvent::MTE2_V>(ev2V);
            }
            Add(oF, oF, aF, VCH);
        }

        const int64_t outBase = static_cast<int64_t>(mb) * T64 * Np +
                                static_cast<int64_t>(nb) * T64;
        if (outF16) {
            Cast<half, float>(oH, oF, RoundMode::CAST_NONE, VCH);
            SetFlag<HardEvent::V_MTE3>(evZa);
            WaitFlag<HardEvent::V_MTE3>(evZa);
            DataCopy(gmOutH[outBase], oH,
                     DataCopyParams(T64, 4, 0,
                                    static_cast<uint16_t>((Np - T64) / 16)));
        } else {
            SetFlag<HardEvent::V_MTE3>(evZa);
            WaitFlag<HardEvent::V_MTE3>(evZa);
            DataCopy(gmOutF[outBase], oF,
                     DataCopyParams(T64, 8, 0,
                                    static_cast<uint16_t>((Np - T64) / 8)));
        }
```

（`outBase` 本身没变：`mb*T64*Np + nb*T64` 已经按 `Np` 行长算；错的只是"一块 64 宽"内部的 2D 形态。）

## 设计决策

- 为什么补 stride 而不是把输出改紧凑布局：host 只允许 staging/pad/launch，下游 attention kernel 与最终输出都按 `[M, Np]` 消费；把输出写成紧凑 `[M,64]` 反而要在 host 侧做一次大搬运与重排，违背纯 kernel 约束。
- 为什么 N 保持 pad 到 64（乃至后来 128）：Mmad 要求 N 维 tile 对齐；`Np` 只是布局宽度，不改变数学。
- 为什么 N-tile 后来从 64 放大到 128 时这四处 stride 全部跟着改成 `(Np - TN)`：先例证明 stride 与 tile 宽是绑定的，换 tile 必须同步换。
- 放弃的候选：在 UB 里先把 64 行重排成"行距正确"的大缓冲再一次性 1D 写出（需要 `64*Np` 的 UB，Np 大时不可行）；也考虑过让 kernel 直接按 `Np` 行宽做 2D `DataCopy` 的 tile 内部 loop（会增加 64 次拷贝、流水碎片化）。

## 系统信息

- 平台/工具链：Ascend310P3（DAV_2002 / dav-m200），CANN 9.1.0，torch 2.10.0+cpu、torch_npu 2.10.0.post3，`build.sh` + CMake（`ascendc_library` + raw-launch）。
- 相关文件：`kernel/op76_linear_310p.cpp`（tiled Linear，唯一改动点）、`host/op76_host.cpp`（pad 到 64 并对齐 `Np`、launch）、`tests/test_op76.py`（cases 级精度批）、一个同 extension 内的独立 debug op（见「判别方法」里的探针）。
- 精度口径：主门 `max|ours-gold| <= max(2*max|ref-gold|, 1e-3)`。

## 验证信号

以下均为迁移过程的上板实测（来源平台：310p；证据等级：tool_observed）。

- 同一 extension 内注册的独立探针 op（`axial_linear_debug(x, w)`，只调 Linear kernel、无 bias/add、输出 f32），64×64 恒等矩阵：`identity max 0.0`；64×64 随机矩阵：`random max 9.5367431640625e-06 mean 7.382441253867e-07` —— 单 tile 正确（来源平台：310p；证据等级：tool_observed）。
- 同一探针换 192×64（即 M 跨 3 个 tile）：补 stride 前 `192 random max 50.572235107421875 mean 7.230746746063232`，且 `blockDim=1` 对照仍 `max 50.572235107421875`（仅 row0 = 3.814697265625e-06、row1 = 38.31816482543945），说明与多核无关（来源平台：310p；证据等级：tool_observed）。
- 补 stride 后同一 192×64 探针：`192 random max 9.5367431640625e-06 mean 7.296799253708741e-07`（来源平台：310p；证据等级：tool_observed）。
- 端到端 case4：修复前 `err=2.1896e-01`（ref 2.3901e-04）→ 修复后 `err=8.5890e-02` 仍 FAIL，但该残余误差由另一独立根因（H 轴空间序缺 permute）造成，两处都修好后同 case `err=1.9306e-04` PASS（来源平台：310p；证据等级：tool_observed）。
- 最终全量：50/50 PASS、0 FAIL、0 REF_INVALID，且四个风险例双跑 bit-exact（来源平台：310p；证据等级：tool_observed）。

## 性能影响

补 stride 不增加搬运量（同样 4 条 DataCopy），只把 1D 连续换成 64 行 2D，代价是行间跳转的 DMA 描述符略增；本 trace 未对"连续写 vs 2D 写"单独计时，未量化。

## 预防

- 写任何"tile 尺寸固定、写出到更宽的矩阵"的 kernel 时，先问一句：**这个 tile 逻辑上占几行、每行多宽、两行之间隔多少**；GM 行宽 ≠ tile 宽就必须用 2D stride。
- 记住 `DataCopyParams` 的 stride 单位是 32B 块：f16 `/16`、f32 `/8`、bf16 `/16`。算完再写成表达式（`(Np - T64) / 16`）而不是硬编码。
- 读入侧（bias/add/residual）同样要按 `Np` 行长算 stride，读写两边对称检查。
- 自测矩阵盖住"单 tile"和"多 tile"两档：只用 64×64 恒等探针会给出假绿。

## 失效边界

- 未验证：N 维 tile 不是 64（例如 128）时同一公式的边界（后续把 N-tile 放到 128 时公式换成 `(Np-TN)/16`，本 trace 内已按此实现并通过，但未单独做 stride 级探针）。
- 未验证：输出为 NZ/5HD 等非 ND 物理布局时的正确写法（此处若继续套 2D stride 会二次错位）。
- 未验证，推断可迁移：其他 dav 平台（如 910B）上 `DataCopyParams` 语义相同，但 32B 块粒度的对齐要求可能不同。
- 未决项（优先项）：本 trace 未对"1D 连续写 vs 2D stride 写"做 msprof 级代价对比，若后续在极窄 N（Np=64）场景发现 2D 写有额外开销，需要补测后再决定是否按 `Np == T64` 分支回退成 1D。

## 坏实践

- 把 `[64,64]` tile 当"连续 4096 元素"写 GM，靠"大多时候 N 正好是 64"蒙对；一旦 N 跨 tile 就整片错。
- 修了输出、没修 `addIn` 的读入——同样漏 stride，输出对了 epilogue 又错位。
- 用 dump 出来的 `(192,192)` 直接和参考 `(169,192)` 相减（形状不同先窄化到 `[:M,:N]`），得到无意义的最大误差后去怀疑 Mmad。
- 单 tile 探针过就宣布 GEMM 正确。

## 误诊

迁移过程中先后三次单变量误诊（均被实测排除，属 agent_reported 推理 + tool_observed 排除）：

- "A/B 共用同一个 `Nd2NzParams` 违反了 310P 的 A/B 禁止共享律"：拆成独立 `ndA/ndB` 后误差不变（`qkv max mean 0.621337890625 0.10689664632081985`）。
- "L0B 只分配 8KB 太小"：把 L0B 扩到 16KB、L0C 读出槽扩到 32KB 后结果不变。
- "多核写出竞态"：`blockDim=1` 单核下仍 `qkv 0.6231689453125`、`row0 0.0 row1 0.38250732421875`。
