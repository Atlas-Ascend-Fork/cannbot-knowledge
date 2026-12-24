---
type: Runbook
title: 小 shape 算子用 env 探 blockDim（单算子单轮实测 4 核相对最优）
description: 对 launch 开销主导的小 shape kernel，用 binding 的 IROPE_BLOCKDIM 环境变量做 1/2/4/8/12/16
  墙钟扫描；本算子（interleave_rope）单轮实测在 310B 上 4 核相对最优，仅限该算子、不外推。
tags:
- task.optimization
- topic.implementation
status: stable
sources: []
created_at: '2026-12-11T00:00:00Z'
updated_at: '2026-12-23T06:12:54Z'
platforms:
- 310b
---

# 小 shape 算子用 env 探 blockDim（单算子单轮实测 4 核相对最优）

## 现象

小 shape 的 elementwise 类算子（总元素量很小、单次 launch 开销主导）在 310B 上无法从单次 profiler 采样判断 blockDim 该取多少；核数取多会出现「每核不足一行」的空转，取少则并行度不足。需要一次低成本的相对扫描来决定 binding 里的 blockDim 默认值。

## 适用场景

- 工程形态：torch-extension raw-launch，`ACLRT_LAUNCH_KERNEL(...)(block_dim, stream, ...)` 由 host binding 传入 blockDim。
- 实现方式：binding 读环境变量 `IROPE_BLOCKDIM` 覆盖默认值；探针脚本在同一进程里改环境变量后连续调用。
- 已验证平台：310B（dav-m300）+ CANN 8.5.1；路线优先级：recommended_fastpath。
- 不适用：大 shape/带宽主导的 kernel（应按 profile 的流水占比定，而不是 wall clock 均值）。

## 根因

该 kernel 的每核工作量按行静态切分：blockDim 增大到超过「并行可分的行数/tile 行数」后，部分核分不到行，只承担 launch 与同步开销；blockDim 过小则单核 tile 数增加、MTE/V 串行变长。因此存在一个与 shape 相关的相对最优点，必须实测而不是按核数上限取值。

## 解决配方

binding 侧（可被环境变量覆盖，保证探针不改代码）：

```cpp
const char* env_bd = std::getenv("IROPE_BLOCKDIM");
int64_t block_dim = 4;
if (env_bd != nullptr) {
    block_dim = std::atol(env_bd);
    if (block_dim < 1 || block_dim > 64) block_dim = 4;
}
```

探针侧（同进程扫 1/2/4/8/12/16，每次 10 次预热 + 300 次计时 + `torch.npu.synchronize()`）：

```python
for bd in (1, 2, 4, 8, 12, 16):
    os.environ["IROPE_BLOCKDIM"] = str(bd)
    # binding 在每次调用时读环境变量 -> 同一进程内切换生效
    ...
    t0 = time.perf_counter()
    for _ in range(N):
        torch.ops.npu.interleave_rope_m300(x, c, s)
    torch.npu.synchronize()
    total += (time.perf_counter() - t0) / N * 1e6
```

结果按相对排序取最优值写回 binding 默认值（本算子取 4）。

## 设计决策

- 用环境变量而不是重编译：一次构建内完成 6 点扫描，避免 6 次远程编译。
- 用「host 计时 + 整批 synchronize」而不是单 kernel profiler：小 shape 下单 kernel 时间被 host launch 掩盖，墙钟能反映端到端相对差异；结论只用于 blockDim 选择，不用于性能验收。
- 结论与同族算子（同批迁移的 GELU）先例一致，减少一次独立探索。

## 系统信息

- 平台：310B（Ascend310B1 / dav-m300 / DAV_3002）
- 软件栈：torch_npu 2.9.0 + CANN 8.5.1；设备与另一算子任务共享（锁 + 时段竞争）
- 采样：3 个代表 shape 的均值，含 host launch；单轮测量，未重复

## 验证信号

> 来源：2026-12-10~11 于 Ascend310B1（DAV_3002 / CANN 8.5.1）进行的算子跨代下移植开发会话的轨迹快照（证据等级沿用下文各条）；以下为本次会话中实测到的信号。

- 6 点扫描相对排序：blockDim=4 最快，1 与 8/16 明显更慢，2 与 12 居中（相对关系，非绝对值）；最优值与 binding 默认值一致。来源平台：310b；证据等级：tool_observed
- 该默认值下 kernel 精度未受影响（67/67 通过）。来源平台：310b；证据等级：tool_observed

## 失效边界

- 未决项：只做了单轮扫描且设备与其它任务共享，8/16 比 1 还慢的排序含噪声；未做重复测量与置信区间，也未验证其它 shape 组合下最优值是否仍为 4。
- 墙钟含 host launch，不能当作 kernel 时间；不能用它做性能达标判定。
- 若行数少于 blockDim 或出现新的 tile 切分方式，最优点会移动。

## 坏实践

- 把一次共享设备上的单轮相对扫描直接当作结论写进默认值，没做重复测量；虽然与先例一致，但证据强度有限。
- 探针脚本放在 op 目录 `evidence/` 下并依赖 binding 的环境变量钩子，这个钩子只为探针而存在，交付前应确认它不会影响正式路径（默认值即最优值）。

