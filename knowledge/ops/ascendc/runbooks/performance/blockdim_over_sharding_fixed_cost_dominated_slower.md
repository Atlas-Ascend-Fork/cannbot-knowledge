---
type: Runbook
title: 清零主导算子 blockDim 扫描：越多核越慢
description: 当单次调用成本由一遍全量缓冲清零主导时，加 blockDim 不缩短时延反而变慢；用 blockDim 扫描定位并保持小 blockDim。
tags:
- task.optimization
- topic.data_movement
status: stable
sources: []
created_at: '2026-12-11T00:00:00Z'
updated_at: '2026-12-23T06:12:54Z'
platforms:
- 310b
---

# 清零主导算子 blockDim 扫描：越多核越慢

## 现象

EmbeddingWithInitialLayernormBackward 的 main kernel 按 H 维切块、每个 block 独立处理一段 H（`ELB_BLOCK_DIM` 环境变量覆盖，默认 4）。加了一个 blockDim 扫描测试（env 覆盖 1/2/4/8，先校验数值一致再测吞吐）。以 blockDim=1 为基准（同二进制、同 shape、同进程内交替计时的相对值）：

```
blockDim=1  1.00
blockDim=2  ≈ 1.00（持平）
blockDim=4  ≈ 1.09（+9%）
blockDim=8  ≈ 1.29（+29%）
coreinfo = [4,0,4,1,4,2,4,3]   # 4 个 block 报 (GetBlockNum, GetBlockIdx)
```

也就是说单次调用成本基本就是"那遍整块清零"（同批单独测得与 per-call 同量级），增加计算 block 数没有收益，还引入额外开销。

## 适用场景

- 工程形态：torch-extension raw-launch，单 kernel 内按 H 维切块，每块独立（无跨核同步）。
- 平台：310B（Ascend310B1，dav-m300），CANN 8.5.1。
- 粒度：tiling 几何选择；适用于"输出整块存在、只写部分行"且必须整块清零的算子（scatter/index_add/embedding 类），或任何固定成本远大于计算量的 kernel。
- 路线优先级：`recommended_fastpath` = 先量固定成本（清零）再定 blockDim，保持 1–2；`safety_fallback` = 用扫描脚本验证数值不变后再调；`banned` = 不看固定成本直接拉满 blockDim。
- 不适用：计算量随 token/分辨率增长的算子（例如 T 很大时每个 block 的 H 切片仍有大量向量工作），此时 blockDim 应随工作量增长。

## 根因

单次调用被一遍与输入无关的全量缓冲清零主导，而每个 main-kernel block 都会重复把整张 id/rstd/nxt/rep prologue 表从 GM 搬进 UB，所以 blockDim 越大，并行收益为 0、重复 prologue 与 per-block 启动开销线性增加。

推导：清零 kernel 固定 4 个 block、成本与输入无关（同批单独测得与 per-call 同量级），main kernel 每 block 的工作量 ≈ T×ch，ch 随 blockDim 反比缩小，总向量工作几乎不变；同时每个 block 的 `Process()` 都执行 `DataCopy(idsL, idsG_, tpad)`/`DataCopy(rstdL, ...)`/`DataCopy(nxtL, ...)`/`DataCopy(repL, ...)`，这部分随 blockDim 线性复制（8 个 block 就是 8 份）。实测随 blockDim 单调变慢与这两项一致。

## 解决配方

扫描测试（before/after 就是把一次性手测固化成可重复用例，并先断言数值一致）：

```python
def test_blockdim_sweep():
    import time
    go, ids, hid, rstd, nw = _rand_case(8, 256, "duplicate", 11)
    dev = torch.device("npu:0")
    args = [t.to(dev) for t in (go, ids, hid, rstd, nw)]
    times = {}
    # golden_compact / _check_pair / _nz_count 为测试模块内的 helper
    uniq, g_rows, g_norm = golden_compact(go, ids, hid, rstd, nw)
    idx = uniq.to(dev)
    g_dev = g_rows.to(dev)
    ok = True
    for bd in (1, 2, 4, 8):
        os.environ["ELB_BLOCK_DIM"] = str(bd)
        out = torch.ops.npu.embed_ln_bwd_m300(*args)
        rows = torch.index_select(out[0], 0, idx)
        m = _check_pair(rows, g_dev, "blockdim")          # 先保证数值一致
        ok = ok and m["pass"] and _nz_count(out[0]) == _nz_count(rows)
        torch.npu.synchronize()
        t0 = time.perf_counter()
        for _ in range(3):
            out = torch.ops.npu.embed_ln_bwd_m300(*args)
        torch.npu.synchronize()
        times[bd] = (time.perf_counter() - t0) / 3.0 * 1e3
    os.environ["ELB_BLOCK_DIM"] = "4"
    print(f"[blockdim] per-call ms {times} ...", flush=True)
    assert ok, "blockDim variant produced wrong values"
```

配套的 binding 侧开关（便于扫描而不改二进制）：

```cpp
uint32_t ResolveBlockDim()
{
    const char* env = std::getenv("ELB_BLOCK_DIM");
    if (env != nullptr) {
        long v = std::atol(env);
        if (v >= 1 && v <= 1024) return static_cast<uint32_t>(v);
    }
    return 4;
}
```

（本 trace 只闭环到"量出结论"，默认值仍保留 4，未把默认改成 1–2。）

## 设计决策

- 先用 env 覆盖做扫描而不是每档重编二进制：同一二进制、同一 schedule，避免编译/部署噪声进入比较。
- 扫描前先校验各档数值一致（H 切片边界在 `H % bd == 0` 与 `(H/bd) % 16 == 0` 时都成立），保证比较的是性能而非正确性差异。
- 默认 4 是沿用同平台其它算子的先例；本 trace 的测量表明清零主导时 1–2 更优，但未改默认（属未决优化项）。

## 系统信息

- 平台 310B / Ascend310B1 / dav-m300，CANN 8.5.1；`with_devlock.sh` 独占设备；共享主机（同机还有其它迁移任务）。
- 采集：pytest 内 `time.perf_counter` + `torch.npu.synchronize()`，每档 3 次求均值；同一进程内顺序执行。

## 验证信号

> 来源：2026-12-10~11 于 Ascend310B1（DAV_3002 / CANN 8.5.1）进行的算子跨代下移植开发会话的轨迹快照（证据等级沿用下文各条）；以下为本次会话中实测到的信号。

- 同一二进制、同一 shape，blockDim 1→8 单次调用时延约 **+29%**，4 档数值全部一致（扫描用例 PASSED）。来源平台：310b；证据等级：tool_observed
- 同批单独测得的清零 kernel 与 per-call 时延同量级（相对差在 1 倍以内），支持"固定成本主导"的解释。来源平台：310b；证据等级：tool_observed

## 失效边界

- 未决项：**把"每 block 重复 prologue"与"per-block 启动开销"各自占比量化**（需按块计时或改造成 block0-only prologue 后复测）。
- 该结论只在"整块清零主导"的形态成立；若输入 token 数或 H 使计算量上升，最优 blockDim 会随之上移，必须重扫。
- 共享主机 load 波动会影响绝对值，本卡只用同进程内相对比较。
- 扫描用例的 shape 只覆盖小输入（T=2048 级），更大 T 未验证。

## 坏实践

- 默认 blockDim 直接沿用别算子先例（4）而未在本算子形态上先量固定成本；若清零主导，默认 4 本来就不优。
- 早期用总时延判断"并行度不够"，没有把固定清零成本从 per-call 里剥离出来，容易误判。

## 误诊

- 曾把 0.2× 的 A/B 归因为 blockDim 太小/核利用不足；实际根因是 bf16 zeros 的固定成本（见另一张卡），blockDim 扫描只证明"加核无用"。

