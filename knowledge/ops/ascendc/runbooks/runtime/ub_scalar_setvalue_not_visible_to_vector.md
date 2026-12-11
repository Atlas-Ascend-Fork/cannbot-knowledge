---
type: "Runbook"
title: PSA softmax：SetValue 向量的未定因偏差
description: 56_PSA 的 softmax 用 SetValue 逐 lane 构造 UB 向量再 Exp，输出稳定偏 3%（行和仍为 1），加 PipeBarrier 无效；改用连续行 DataCopy 载入后误差降到 2.7e-8。根因未定，按本算子语境的 workaround 处理，不作平台级结论。
tags: [task.debugging, topic.implementation.synchronization, topic.compute.elementwise.math_function, topic.precision]
status: stable
sources: []
created_at: '2026-12-07T03:05:31Z'
updated_at: '2026-12-07T03:05:31Z'
platforms: [310p]
---

# PSA softmax：SetValue 向量的未定因偏差

## 现象

整改 `56_PSA` 时，S 组的 softmax 只有 S≤8 个值（每个 `(channel, batch)` 一行），kernel 用标量逐个写 UB：

```cpp
for (int64_t s = 0; s < 64; ++s) {
    v_.SetValue(s, (s < S_) ? sGM_.GetValue((s * ci_ + co) * b_ + bb) : -3.0e38f);
}
t_.SetValue(...);
ReduceMax(r_, v_, work_, 64);
const float mx = r_.GetValue(0);
...
Exp(t_, t_, 64);
ReduceSum(r_, t_, work_, 64);
const float inv = 1.0f / r_.GetValue(0);
outv_[s] = t_[s] * inv;
```

精度对拍显示 softmax 权重系统性偏移：给定同一组 SE 值 `[0.49799, 0.49977, 0.49273, 0.50773, 0.50444, 0.49951, 0.50693, 0.49807]`，精确 softmax 在 s=3 是 `0.12586`，kernel 给 `0.12169`；整行最大差 `0.00416`、相对 `3.3%`，但**权重和仍然精确等于 1.0**。这排除了“归一化没做”，说明 exp 向量的相对分布错了。

在 `ReduceMax/ReduceSum` 之后补 `PipeBarrier<PIPE_ALL>`、并把 pad 值从 `-3e38` 改成 `-100` 后，结果**逐位不变**（maxdiff 仍是 `0.004161523316780685`）。后续把整个 softmax 换成另一种实现（不依赖 Reduce），结果仍然逐位相同，直到把“SetValue 构造向量”改成“连续行 DataCopy 载入”。

## 适用场景

- 工程形态：kernel 直调；在 UB 上用标量逐 lane 构造一个小向量，再交给向量指令（Exp/Reduce/Select）处理。
- API 路径：`LocalTensor::SetValue/GetValue`、`DataCopy`、`Exp`、`ReduceMax/ReduceSum`、`PipeBarrier`。
- 验证过的平台与 CANN 版本：Ascend310P3（dav-m200），CANN 9.0.0。
- 适用粒度：exact_task（56_PSA 的 S 组 softmax 语境）。
- 路线优先级：safety_fallback（连续行 + DataCopy 的 workaround）；SetValue 逐 lane 构造在本算子语境下暂不使用（根因未定，不作平台级 banned）。
- 明确不适用/未验证场景：SetValue 写标量后只做标量读、或写 GM 后由 host 读的场景未发现此问题；其他平台未验证。

## 根因

根因未定。观察到的偏差与“SetValue 逐 lane 构造的向量被后续 Exp 读取”相关，但以下可能性均未排除：标量/向量同步、UB 缓冲复用/旧值、编译器重排。`PipeBarrier<PIPE_ALL>` 无效；`HardEvent::S_V` 未尝试（本机 CANN 9.0.0 的 dav-m200 头文件支持它）。注意：本卡 after 代码里仍有标量写 UB 后由 MTE3 正常读出的路径，因此不能把它简单归为“标量写对向量永远不可见”。

证据链：
1. 同一组 SE 输入，`softmax kernel vs exact-from-SE` maxdiff `0.00416`、rel `3.3%`，但权重和精确为 1.0——归一化对，exp 分布错。
2. 加 `PipeBarrier<PIPE_ALL>` 后 maxdiff **逐位相同**，说明屏障不是缺的那一环。
3. 用另一种 softmax 实现（不依赖 ReduceMax/ReduceSum）仍逐位相同，说明不是 Reduce 的问题。
4. 把 SE 在 host 侧改成 `[ci, b, sp]` 连续布局、kernel 用一次对齐 `DataCopy` 载入 8 个 float 后，probe maxdiff 降到 `2.66e-8`，与精确 softmax 一致。

也就是说：问题不在 softmax 算法，而在“用 SetValue 逐 lane 拼一个向量，再让向量 Exp 读它”这条数据通路。

## 解决配方

before（SetValue 构造 + Exp，结果偏 3%）：

```cpp
for (int64_t s = 0; s < 64; ++s) {
    v_.SetValue(s, (s < S_) ? sGM_.GetValue((s * ci_ + co) * b_ + bb) : -3.0e38f);
}
ReduceMax(r_, v_, work_, 64);
const float mx = r_.GetValue(0);
for (int64_t s = 0; s < S_; ++s) {
    t_.SetValue(s, v_.GetValue(s) - mx);
}
Exp(t_, t_, 64);
```

after（连续行 DataCopy 载入 + Exp；SE 在 host 侧按 `[ci, b, sp]` 连续存放）：

```cpp
class PsaSoftmaxS {
public:
    __aicore__ inline void Init(GM_ADDR se, GM_ADDR w, int64_t S, int64_t ci, int64_t b, int64_t sp,
                                TPipe *pipe)
    {
        sGM_.SetGlobalBuffer(reinterpret_cast<__gm__ float *>(se));
        wGM_.SetGlobalBuffer(reinterpret_cast<__gm__ float *>(w));
        S_ = S; ci_ = ci; b_ = b; sp_ = sp;
        pipe_ = pipe;
        pipe->InitBuffer(bV_, 64 * sizeof(float));
        pipe->InitBuffer(bO_, 64 * sizeof(float));
        v_ = bV_.Get<float>(); outv_ = bO_.Get<float>();
    }
    __aicore__ inline void Process()
    {
        // SE rows are [ci, b, sp] with the S sigmoid outputs contiguous, so each
        // (channel, batch) softmax is one aligned 8-float load.  Sigmoid outputs
        // live in (0, 1) => exp cannot overflow => no max subtraction needed.
        const int64_t total = ci_ * b_;
        for (int64_t t0 = GetBlockIdx(); t0 < total; t0 += GetBlockNum()) {
            VToMte2();
            DataCopy(v_, sGM_[t0 * sp_], static_cast<int32_t>(sp_));
            Mte2ToV();
            Exp(v_, v_, static_cast<int32_t>(sp_));
            PipeBarrier<PIPE_ALL>;
            float sum = 0.0f;
            for (int64_t s = 0; s < S_; ++s) {
                sum += v_.GetValue(s);
            }
            const float inv = 1.0f / sum;                 // scalar divide: S <= 8
            for (int64_t s = 0; s < sp_; ++s) {
                outv_.SetValue(s, (s < S_) ? v_.GetValue(s) * inv : 0.0f);
            }
            PipeBarrier<PIPE_ALL>;
            VToMte3();
            DataCopy(wGM_[t0 * sp_], outv_, static_cast<int32_t>(sp_));
            Mte3ToV();
        }
    }
private:
    GlobalTensor<float> sGM_, wGM_;
    TBuf<TPosition::VECCALC> bV_, bO_;
    LocalTensor<float> v_, outv_;
    TPipe *pipe_{nullptr};
    int64_t S_{0}, ci_{0}, b_{0}, sp_{0};
};
```

host 侧把 SE 从 `[S, ci, b]` 改成 `[ci, b, sp]`（`sp = round8(S)`），每行连续 8 个 float：

```cpp
const int64_t sp = (S + 7) / 8 * 8;
at::Tensor SE = at::zeros({ci, b, sp}, kF32);   // [channel, batch, group] contiguous
...
SE.narrow(2, s, 1).copy_(z2s.narrow(0, 0, ci).narrow(1, 0, b).narrow(2, 0, 1));
```

规则：
1. 本算子语境下，需要做向量运算的小向量优先由连续 GM 行经 `DataCopy` 载入，或由另一条向量指令产生；
2. 本算子语境下，暂不用 `SetValue` 逐 lane 拼向量后直接交给 `Exp/Reduce/Select`（根因未定，不是平台级禁止）；
3. 如果数据本来就在 UB，必须经过一次向量 op（如 `Adds(dst, src, 0.0f, n)`）复制到新 buffer，再参与后续向量计算；
4. S≤8 这种小 softmax 可以省掉 max 减法（sigmoid 输出在 (0,1)，exp 不会溢出），用标量求和即可。

## 设计决策

- 选择“host 侧重排 SE 为 `[ci,b,sp]` + 一次 DataCopy”而不是“kernel 内 SetValue 后加更多屏障”：屏障已验证无效；重排让 kernel 的数据通路变成纯 MTE2→Vector，绕开标量写。
- 选择标量求和而不是 ReduceSum：S≤8，标量循环 8 次，且避免 Reduce 的 tail 语义（m200 的 Reduce 非 64 倍数宽度有已知不可靠）。
- 保留 `SetValue` 只用于**输出** `outv_`（向量算完后标量写），因为输出不参与后续向量读；如果后续还要读 outv_，同样需要改成向量写。

## 预防

- 本算子中，`SetValue` 后紧跟 `Exp/Reduce/Mul` 的同一 LocalTensor 视为高风险模式；改成连续行 DataCopy 或向量复制（workaround，根因见未决项）。
- 小向量 softmax 的对拍要打印每个 lane 的值和行和；如果行和=1 但每个 lane 偏 3%，优先怀疑 exp 输入向量。
- 不要用 `PipeBarrier<PIPE_ALL>` 作为本现象的修复；本 trace 中加屏障后结果逐位不变。

## 验证信号

来源：在 310P 上对 `56_PSA` 的 S 组 softmax 做隔离 probe（同一组 SE，比较 kernel 输出与 `torch.softmax(SE, dim=0)`）。

- before：`softmax kernel vs exact-from-SE: maxdiff 0.004161523316780685 rel 0.03255043968920066`；给定 SE 行，s=3 处 ours `0.12169` vs exact `0.12586`（来源平台：310p；证据等级：tool_observed）。
- 加 `PipeBarrier` 与改 pad 值后：maxdiff 仍为 `0.004161523316780685`（逐位相同）（来源平台：310p；证据等级：tool_observed）。
- 隔离 probe（S=4, ci=3, b=2）：before `smprobe maxdiff 0.07887829652254263`；改成连续行 DataCopy 后 `smprobe maxdiff 2.662972176104006e-08`，`got [0.2754, 0.2745, 0.2173, 0.2329]` 与 `ref` 相同（来源平台：310p；证据等级：tool_observed）。
- 整条 pipeline 的 softmax 与“our SE 的精确 softmax”对比：`maxdiff 2.584947986217223e-08 rel 2.021884466820079e-07`（来源平台：310p；证据等级：tool_observed）。

## 失效边界

- 本卡只覆盖“标量写 UB 后向量读”的可见性问题；如果 SetValue 写的是 GM、且后续由 host 或其他核读，行为未验证（本 trace 中 GM SetValue 另有丢值问题，见 runtime-07）。
- 连续行方案要求 SE 在 host 侧按 `[ci,b,sp]` 连续存放且 `sp` 是 8 的倍数；任意 stride 的行仍需先重排。
- 未验证其他平台/其他 CANN 版本是否同样存在该现象；本卡不作为“310P 固定语义”的证据。同库 [标量 GetValue 读不到 MTE3 写 UB 卡](../precision/scalar_read_cannot_see_mte3_ub_write.md) 的最小探针不可复现，进一步说明这类现象目前只能按“本算子语境未定因”处理。

### 未决项

1. 用最小 kernel 复现“SetValue 后 Exp 读旧值”，分别隔离标量/向量同步（含 `HardEvent::S_V`）、UB 复用与编译器重排；在此之前不下平台级结论。
2. 验证 `SetValue` 后执行一次向量 `Adds(dst, src, 0.0f, n)` 是否足以让后续向量读看到新值（如果能，可作为更轻量的修复）。
3. 检查其他算子（尤其 100 的 delta、49 的 cmul）是否有同型的“标量写 UB 后向量读”。

## 坏实践

- 在本算子语境下，用 `SetValue` 逐 lane 构造向量后直接 `Exp`/`Reduce`（危险模式；根因未定，已用 workaround 规避）。
- 认为加 `PipeBarrier<PIPE_ALL>` 就能解决所有标量/向量可见性问题。
- 用 `-3e38` 作为 pad lane 的 exp 输入（即使可见性正常，也容易产生 Inf/NaN 的边界问题；小 softmax 用 `-100` 或直接不参与求和更稳）。

## 误诊

- 误诊为“softmax 算法错/ReduceMax 返回值不对”：行和精确为 1，且换算法仍逐位相同。
- 误诊为“`SetValue` 的 pad 值 -3e38 导致 exp 溢出”：改成 -100 后结果逐位不变。
- 误诊为“`.so` 没更新/加载了旧库”：检查了唯一 `.so` 的 mtime 和大小，确认是新构建，但结果仍与旧实现逐位相同——这正是“数据通路没变”的信号。
- 把本卡的观察直接外推为“310P 上标量写对向量永远不可见”的平台级结论——本卡在最小探针中不可复现，根因未定。
