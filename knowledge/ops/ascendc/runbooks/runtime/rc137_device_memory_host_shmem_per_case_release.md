---
type: Runbook
title: rc=137 宿主OOM：设备内存=shmem 需逐例释放
description: 本机 Ascend 设备内存由 host shmem 承载；单进程连跑多例大输出会把 shmem 累积到数 GB 被 OOM killer
  杀（rc=137），需逐例释放并限制每进程用例数。
tags:
- task.testing
- topic.memory
status: stable
sources: []
created_at: '2026-12-11T00:00:00Z'
updated_at: '2026-12-23T06:12:54Z'
platforms:
- 310b
---

# rc=137 宿主OOM：设备内存=shmem 需逐例释放

## 现象

算子 EmbeddingWithInitialLayernormBackward 的全量精度回归（57 个 JSON 例 + 补充例）在共享 310B 主机上反复失败：

- 一次 `pytest` 进程在 `test_json_cases` 里直接消失，脚本里 `echo PYTEST_EXIT=$?` 打印 **137**（128+9 = SIGKILL），pytest 没有写出 summary。
- 另一份分段脚本 `run_chunks.sh` 的 `chunk 0-20` 跑了约一小时，日志只有

```
=== chunk 0-20 start ... ===
=== chunk 0-20 rc=137 ... ===
```

无任何 pytest 结果；后续段仍在设备锁队列里。

`dmesg` 给出真实原因：

```
oom-kill:constraint=CONSTRAINT_NONE,...,global_oom,task_memcg=/user.slice/user-0.slice/session-4472.scope,task=python3,pid=497480,uid=0
Out of memory: Killed process 497480 (python3) total-vm:16132112kB, anon-rss:501632kB, file-rss:0kB, shmem-rss:7497596kB, UID:0 ...
oom_reaper: reaped process 497480 (python3), now anon-rss:0kB, file-rss:0kB, shmem-rss:6738100kB
```

即被杀进程的匿名内存只有几百 MB，但 **shmem-rss 有数 GB**。

## 适用场景

- 工程形态：AscendC 算子的 Python 精度/性能回归（pytest），被测算子每次调用分配数百 MB 级设备输出；同样的机制也适用于任何在 310B 上长时间驻留大设备张量的脚本。
- 平台：310B（Ascend310B1，dav-m300），CANN 8.5.1；本机设备内存由 host shmem 承载（容器/驱动形态），与宿主 RAM 共用预算。
- 粒度：测试驱动层（用例生命周期/进程切分），不是 kernel 计算逻辑。
- 路线优先级：`recommended_fastpath` = 每例 `del`+`gc.collect()`+`torch.npu.empty_cache()`，且每进程 ≤6 例；`safety_fallback` = 每例一个子进程；`banned` = 单进程连跑几十例后指望系统自己回收。
- 不适用：设备内存来自独立 HBM 的形态（此时上限是设备显存，不是宿主 shmem），但"逐例释放"仍然是好习惯。

## 根因

本机 Ascend 设备内存由宿主共享内存（shmem）承载，而 NPU caching allocator 会把每个用例数百 MB 的输出块留在缓存里直到 `empty_cache`，于是单进程连跑多例时 shmem 累积到数 GB，触发宿主 global OOM killer 把 python 进程 SIGKILL（rc=137）。

推导：dmesg 中被杀进程 anon-rss 仅数百 MB、shmem-rss 数 GB，说明占用不是 Python 对象而是共享内存映射；57 例串行、每例一块大输出、块被 allocator 缓存 → 累积量与用例数近似线性，跑十几到二十例就撞上宿主上限。因此修复必须同时做两件事：每例显式 `empty_cache`（把块还给 shmem），以及限制单进程用例数（把线性累积截断成 ≤6 的小段）。

## 解决配方

修复前（用例结束只做 del + gc，块仍被 allocator 缓存；且整包一次跑完 57 例）：

```python
def run_case(...):
    ...
    del go, ids, hid, rstd, nw, out_e, out_n, rows_npu, g_rows_dev, uniq, g_rows, g_norm
    gc.collect()
    return ok
```

修复后（每例显式归还设备缓存；报告按段落盘）：

```python
    del go, ids, hid, rstd, nw, out_e, out_n, rows_npu, g_rows_dev, uniq, g_rows, g_norm
    gc.collect()
    try:
        torch.npu.empty_cache()   # Ascend device memory is host shmem on this box
    except Exception:
        pass
    return ok

    suffix = os.environ.get("ELB_REPORT_SUFFIX", "")
    out = ROOT / "evidence" / f"precision_results{suffix}.json"
```

分段驱动（每进程 ≤6 例，逐段回显 rc，最后合并报告）：

```bash
for r in 0:6 6:12 12:18 18:24 24:30 30:36 36:42 42:48 48:54 54:57; do
  f=${r%%:*}; t=${r##*:}
  ELB_JSON_FROM=$f ELB_JSON_TO=$t ELB_REPORT_SUFFIX=_c$f \
    python3 -m pytest test_precision.py -q --tb=line -p no:cacheprovider -k json_cases > chunk_$f.log 2>&1
  echo "chunk $f-$t rc=$?"
done
python3 -m pytest test_precision.py -q --tb=line -p no:cacheprovider -k "not json_cases" > chunk_extra.log 2>&1
echo "extra rc=$?"
```

## 设计决策

- 断言"是 host OOM 还是 device OOM"先于修复：`dmesg` 的 `shmem-rss` 字段直接区分了二者，避免盲目减 batch。
- 用例惰性物化（逐例生成输入，峰值只保留一个用例）配合 `empty_cache`；只做前者不够，因为输出块由 allocator 持有。
- 分段脚本放在一次设备锁持有期间跑完所有段，避免共享主机上每段重新排队。
- 不删例、不改判据：分段只是执行方式，判定标准不变。

## 系统信息

- 平台 310B / Ascend310B1 / dav-m300，CANN 8.5.1；宿主 11GB 级 RAM，多 agent 共享。
- 远程执行：`with_devlock.sh` 包住每个设备进程；`PYTHONPATH=/home/<user>/l2/pylibs:$PYTHONPATH` 追加（覆盖会丢 tbe，初始化报 500001）。
- kernel 每次调用分配数百 MB 级 bf16 输出（契约要求整块输出）。

## 验证信号

> 来源：2026-12-10~11 于 Ascend310B1（DAV_3002 / CANN 8.5.1）进行的算子跨代下移植开发会话的轨迹快照（证据等级沿用下文各条）；以下为本次会话中实测到的信号。

- 修复前：chunk 0-20 以 rc=137 结束、无 pytest 结果；dmesg 明确 OOM kill，shmem-rss 达数 GB。来源平台：310b；证据等级：tool_observed
- 修复后：10 个分段 + 1 个补充段全部 rc=0，合并报告 75/75 PASS（57 JSON + 18 补充）。来源平台：310b；证据等级：tool_observed
- 同一主机上 `free -m` 在分段期间保持可用，未再出现 SIGKILL。来源平台：310b；证据等级：tool_observed

## 失效边界

- 未决项：**量化"每例 empty_cache 后 shmem 回落幅度"与"单进程最多能跑几例"的边界**（本卡取 ≤6 例的经验值，未做逐例 shmem 采样）。
- 该结论依赖本机"设备内存 = host shmem"的部署形态；若换到独立显存的机器，上限判定标准要改。
- 宿主被其它进程占用时，同样的分段仍可能被 OOM；此时应排队等安静窗口而不是继续减用例。
- 若单例输出继续增大，≤6 例仍可能不够，需要按实测下调或改为每例一个子进程。

## 坏实践

- 第一次排查把 rc=137 当作"设备 OOM/设备锁问题"，没有先看 `dmesg` 的 `shmem-rss`；浪费了一次重跑。
- 早前把整包 57 例放在一个 pytest 进程里跑，且用例结束只 `del`+`gc`，未 `empty_cache`，等于把失败概率交给用例数。
- 曾把"pytest 被杀"记成"环境问题"写进报告就跳过；实际上它有明确的机制和修法。

## 误诊

- 起初认为 pytest 进程只占 1–2GB（torch + golden），不足以 OOM；忽略了设备块以 shmem 计入本进程。

