---
type: "Runbook"
title: PSA conv GEMM 单核 K 分块 — 264 launch
description: 310P PSA 的 conv GEMM 按 KC_CHUNK=512 分块且 M pad 到 64，blockDim=ceil(M/64)=1；case0 每 forward 264 次单核 GEMM launch，性能门 0.05×。
tags: [task.debugging, task.migration, topic.performance.analysis, topic.implementation.tiling, topic.programming_model.execution_unit.cube]
status: stable
sources: []
created_at: '2026-12-07T02:18:50Z'
updated_at: '2026-12-07T02:18:50Z'
platforms: [310p]
---
# PSA conv GEMM 单核 K 分块 — 264 launch
## 现象

在 Ascend 310P 上给 PSA（跨代迁移 2201→2002）跑性能门。新建“最快忠实拼接”参考后，case0 只有 0.018×（相对同一最快忠实拼接参考）；10 例代表集 geomean 0.05×（逐例 0.018–0.103）。这个差距不像 msprof 伪值：用 torch 直接跑 ref/asc、warmup 5 次后取 20 次 wall-clock 中位数，asc 侧同样远慢于 ref（wall 中位约 4.8× ref），确认当前二进制是真的慢。继续用 msprof `--keep-prof` 看 op_summary：case0 单次 forward 内 `psa_gemm` 被调用 264 次（4 次采集共 1056 行），`psa_add` 232 次；`psa_gemm` 与 `psa_im2col` 是最大的两块。读 host 代码 `psa_gemm_accum` 后确认：K 被按 `KC_CHUNK=512` 等宽分块，每块一次 `EXEC_KERNEL_CMD(psa_gemm, bd, ...)`；`bd = min(cores, ceil(M/mt))`，其中 `mt = min(M, 64) = 64`，而 GEMM 的 M 被 pad 到 64 的整数倍（小通道数时 `Mp=64`），所以 `ceil(64/64)=1`；kernel 的 `Process()` 只按 M 维 tile 循环，从不切 N。结果每个 K-chunk GEMM 只用 1 个 cube 核。

## 适用场景

- 工程形态：AscendC kernel 直调（conv im2col + GEMM 组合），跨代迁移性能诊断
- API 路径：`psa_gemm_accum`（host K 分块 + `EXEC_KERNEL_CMD(psa_gemm, ...)`）、`MatmulImpl`、`GetBlockIdx`、`Tiling`
- 验证过的平台与 CANN 版本：Ascend310P3（dav-m200）+ CANN 9.0.0
- 适用粒度：`same_operator`
- 路线优先级：`recommended_fastpath`（作为诊断路径；本卡不给已验证的修复路线）
- 明确不适用 / 未验证：其他算子/平台未验证；修复方案（N 切分、grouped 任务表）未实现、未验证

## 判别方法

1. 触发条件：性能门远低于 1（本例 0.05×），且 asc 侧读数在 msprof 与 wall-clock 两种口径下都成立。
2. 探针 1（排除 msprof 解析伪值）：直接用 torch 加载 ref/impl，warmup 5 次、计时 20 次、每次都 `torch.npu.synchronize()`，比较 wall 中位数。
3. 探针 2（kernel 级归因）：`msprof_perf_summary.py --quick --impl asc --keep-prof`，从 `op_summary_*.csv` 按 `Op Name` 聚合 `Task Duration(us)`、调用次数与 Block Num。
4. 探针 3（机制确认）：读 host 的 launch 循环与 `bd` 公式，读 kernel `Process()` 的 tile 循环维度，确认“并行度只来自 M tile、N 不切”。
5. 观测：`psa_gemm` 264 次/forward、`psa_add` 232 次/forward；`Mp=64` → `bd=1`；`KC_CHUNK=512`。
6. 解释：每次 K-chunk GEMM 的 M 只有 64 行、N（case0 的 npad）约 160、K=512；单核执行，264 次 launch 的固定开销与单核计算叠加，导致比参考慢约 20–55×。

## 探针代码

Wall-clock 交叉验证（ref vs asc）：

```bash
cd /home/<user>/ported_ops/310P/L4; ASCEND_RT_VISIBLE_DEVICES=1 timeout 600 python3 - <<'EOF' 2>&1 | tail -12
import importlib.util, sys, time, torch
import torch_npu
def load(p,n):
    s=importlib.util.spec_from_file_location(n,p); m=importlib.util.module_from_spec(s); sys.modules[n]=m; s.loader.exec_module(m); return m
g='56_PSA/perf/gate_compose'
ref=load(g+'/model.py','r'); impl=load(g+'/model_new_ascendc.py','i')
groups=ref.get_input_groups()
mi=impl.ModelNew().eval().npu(); mr=ref.Model().eval().npu()
for idx in [0,3]:
    grp=[t.npu() if torch.is_tensor(t) else t for t in groups[idx]]
    for name,m in [('ref',mr),('asc',mi)]:
        with torch.no_grad():
            for _ in range(5): m(*grp)
            torch.npu.synchronize()
            ts=[]
            for _ in range(20):
                t0=time.perf_counter(); m(*grp); torch.npu.synchronize(); ts.append((time.perf_counter()-t0)*1e6)
        ts.sort(); print(f"case {idx} {name}: wall median {ts[10]:.1f}us min {ts[0]:.1f}us")
EOF
```

Kernel 级归因（op_summary 聚合）：

```bash
cd /home/<user>/ported_ops/310P/L4; DEV=$(python3 tools/pick_free_device.py); echo dev=$DEV; PYTHON_BIN=python3 timeout 600 python3 /home/<user>/cannbot-skills_official/ops/ops-profiling/scripts/msprof_perf_summary.py --quick --output-dir=56_PSA/perf/gate_compose --warmup 3 --cases 0 --impl asc --device $DEV --keep-prof --prof-tag psa0 2>&1 | grep -E "^[0-9]+ "; f=$(find /tmp/msprof_quick_asc_gate_compose_c0_psa0 -name "op_summary_*.csv" | head -1); python3 - "$f" <<'EOF'
import csv,sys,collections
rows=list(csv.DictReader(open(sys.argv[1])))
tot=collections.Counter(); cnt=collections.Counter(); bd=collections.Counter()
for r in rows:
    n=r.get('Op Name','?')
    try: d=float(r.get('Task Duration(us)','0') or 0)
    except: d=0
    tot[n]+=d; cnt[n]+=1; bd[n]=r.get('Block Num','?')
for n,t in tot.most_common(15): print(f"{n:<22} n={cnt[n]:<4} tot={t:9.1f} bd={bd[n]}")
EOF
```

## 观测与解释

- case0 的 wall 中位耗时：asc 约为 ref 的 4.8×（两个 case 同趋势），排除“只有 msprof 读数异常”的可能。
- op_summary（4 次采集）：`psa_gemm` n=1056（264 次/forward），`psa_im2col` n=128（32 次/forward），`psa_add` n=928（232 次/forward）；`psa_gemm` 与 `psa_im2col` 是前两大 kernel。
- host `psa_gemm_accum`：`TORCH_CHECK(K % KC_CHUNK == 0)`；每个 chunk 用 `mt = min(M,64)`、`bd = min(cores, ceil(M/mt))`；`get_tiling(ref, mt, N, kc)` 按 chunk 形状建 tiling。
- kernel `psa_gemm::Process()`：`tiles = ceil(M_/mt_)`，`for (task = GetBlockIdx(); task < tiles; task += GetBlockNum())`，只对 M 切 tile，N 不切。
- 单次 forward 的 `psa_gemm` 次数 = Σ_{scale,batch} ceil(Kp/512)，其中 K = ci·ks²、Kp 是 K pad 到 512 倍数后的值；该 case 合计 264 次。`psa_add` = 264 − (scale 数 × batch 数) = 264 − 32 = 232 次（首个 chunk 直接写 y，后续 chunk 加回）。
- `Mp=64` 且 `mt=64` → 1 个 M tile → `bd=1`；每个 chunk GEMM 只用 1 个核。

## 根因

K 分块（`KC_CHUNK=512`）+ M pad 到 64 使 `blockDim = ceil(Mp/64) = 1`，且 GEMM kernel 不切 N——每个 K-chunk GEMM 只用 1 个 cube 核；case0 每 forward 264 次单核 GEMM launch + 232 次 add launch，这是相对参考慢约 20–55× 的主因。

## 验证信号

来源：2026-11-30 在 Ascend310P3 上给 PSA 跑性能门时的 msprof profile 与 wall-clock 交叉验证。

- 性能门：case0 0.018×（相对同一最快忠实拼接参考 compose），10 例代表集 geomean 0.05×、逐例 0.018–0.103、10/10 有效（来源平台：310P；证据等级：tool_observed）。
- wall-clock 交叉验证：asc 的 wall 中位耗时约为 ref 的 4.8×（来源平台：310P；证据等级：tool_observed）。
- op_summary：`psa_gemm` 264 次/forward、`psa_add` 232 次/forward、`psa_im2col` 32 次/forward（来源平台：310P；证据等级：tool_observed）。
- 机制确认：host `bd = min(cores, ceil(M/mt))`、`mt=64`、`Mp=64` → `bd=1`；kernel 只切 M tile（来源平台：310P；证据等级：tool_observed，读取自当前源码）。

## 性能影响

- 同一算子内相对代价：case0 为 0.018×、10 例代表集 geomean 0.05×（相对同一最快忠实拼接参考 compose，310P）；wall 中位耗时约为 ref 的 4.8×。
- 该代价来自“正确性修复（等宽 K 分块）”与“M pad 到 64 后单核”叠加；修复前旧性能数字不可比。

## 失效边界

- 本卡只做诊断，没有修复；修复路线（N 维 tile 切分、把 (s,bb,kchunk) 任务合成一个 launch 的 grouped GEMM）在本会话只做了方案评估，未实现、未验证。
- 当前 K 等宽分块是为了规避 dav-m200 上非确定触发的 `psa_gemm` load3d 越界（507015，报错串 “The write address of the mte load3d instruction is out of range”）；任何修复都必须保留 `K % KC_CHUNK == 0` 的等宽约束并重复验证 507015 稳定性。
- 数值/规模随构建与 shape 变化；修复后需重测。
- 未决项（优先）：实现 N 维切分或任务表批量化，先做 507015 稳定性重复测试（多轮、多 shape），再跑精度 50/50 与 10 例性能门复测。

## 坏实践

- 把“正确性修复”（等宽 K 分块规避 507015）直接当成可交付状态，没有重测性能：当前构建每 forward 264 次单核 GEMM，比修复前的旧测量慢数十倍；旧性能数字来自修复前的二进制，不可比。
- 只按 `ceil(M/64)` 决定 blockDim，而 M 被 pad 到 64：等于永久单核，N 维再大也不用。
- 看到 asc 读数异常先归因于设备争用；本例 wall-clock 与 msprof 同趋势，证明是真实慢。

## 预防

- 正确性修复落地后必须重跑性能门；每次重建后旧性能数字作废。
- 对 conv/im2col+GEMM 类算子，host 的 K 分块数要与 kernel 并行度一起核算：`launch 数 × 单核时间` 是隐藏成本。
- 用 wall-clock 与 msprof 双口径交叉验证，避免把解析伪值或设备争用当成唯一解释。
