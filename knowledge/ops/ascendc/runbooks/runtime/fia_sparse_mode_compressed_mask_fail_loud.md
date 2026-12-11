---
type: "Runbook"
title: "FIA sparse_mode 2-4 非全1 mask 会 fail-loud"
description: "perf jsonl 对 sparse_mode=2/3/4 用例合成随机 bool mask，触发 host 的压缩 mask 语义 fail-loud TORCH_CHECK，在 msprof 下表现为 asc 侧 app 崩溃；这是语义边界而非 kernel bug，有效性能集应取 sm0+sm1。"
tags: [task.debugging, topic.attention]
status: stable
sources: []
created_at: '2026-12-07T02:18:50Z'
updated_at: '2026-12-07T02:18:50Z'
platforms: [310p]
---

# FIA sparse_mode 2-4 非全1 mask 会 fail-loud

## 现象

在一次 310P（Ascend310P3）的 FusedInferAttentionScore（FIA）性能门测量里（`op_host/fia.cpp`），用 12 例样本跑 `msprof_profile_run.sh --quick`。参考侧（golden 拼接）对所有用例都能采到数据，但候选侧在若干用例上报：

```text
Case  Shape  dtype   Ref(us)  Asc(us)  Speedup
...   ...    ...     <有值>    N/A      N/A  (ref_err=None, asc_err=profiled app crashed: app raised an exception during profiling (app log: .../app_output.log))
```

打开 app log 只看到：

```text
[INFO] Start profiling....
[WARNING] An exception has occurred in process App, return code: Operation not permitted.
```

msprof 把 Python 异常吞掉了，日志里没有完整堆栈。崩溃的用例有一个整齐的规律：**全部是 sparse_mode=2/3/4 的用例**（2、3、4、7、8、9 等），而 sparse_mode=0/1 的用例正常。进一步看 perf jsonl：这些用例的 `atten_mask` 只记录了 dtype/shape，值由 harness 的 `_serialize_jsonl_inputs` **随机生成 bool**；而冻结基准的真实 `get_input_groups` 里这些 mask 是 all-ones/因果形状。host 代码里有一条针对该边界的主动 fail-loud：

```cpp
    const bool useUniform = hasMask && maskAllOne;
    if (useUniform) {
        at::Tensor out = UniformMeanV(value, dm, inputLayout, dtype);
        return {out, at::empty({0}, query.options().dtype(at::kFloat))};
    }

    // sparse_mode>=2 的压缩 mask：v1 仅支持 all-ones（已走 uniform）；其余 fail-loud
    TORCH_CHECK(!(hasMask && sparseMode >= 2),
                "sparse_mode=%ld with non-all-ones atten_mask uses compressed-mask semantics; v1 supports only "
                "all-ones masks (got numel=%ld)", sparseMode, hasMask ? attenMaskOpt->numel() : 0);
```

因此：随机 bool mask + sparse_mode≥2 → `TORCH_CHECK` 失败 → 进程异常退出 → msprof 把该 case 的 asc 侧标成 N/A。参考侧不受影响，因为它能处理任意 mask。这不是 kernel 崩溃，也不是形状/越界问题，而是**规格边界**：v1 只支持 all-ones 的压缩 mask 语义。修订期主 agent 用同一 `ModelNew` 在 310P（device 1）上单跑也看到了该异常：随机 bool mask + `sparse_mode=2` 抛出 `RuntimeError: sparse_mode=%ld with non-all-ones atten_mask ...`，全 1 mask 则正常返回 `(1,64,128)`（见下方探针；该复核未归一化进本卡 bound trace，仅作定位线索）。

## 适用场景

- 工程形态：Ascend C 算子（FIA）的 host 语义校验 + 性能门测量（perf jsonl 驱动的 msprof quick）。
- API 路径：`msprof_profile_run.sh --quick`、`_serialize_jsonl_inputs` 的随机 tensor 合成、host `MaskProps`/`maskAllOne`/`UniformMeanV`/`TORCH_CHECK`。
- 验证过的平台与 CANN 版本：Ascend310P3（dav-2002）+ CANN 9.0.0；`platforms: [310p]`。
- 适用粒度：`exact_task`（FIA 的 perf 门有效集口径；mask 语义边界是该算子特有的）。
- 路线优先级：`safety_fallback`（fail-loud 而不是静默错值；正确性优先）。
- 明确不适用/未验证：如果实际基准的 sparse_mode≥2 mask 不是 all-ones（而是真实因果压缩 mask），那么这条 fail-loud 会掩盖一个真实的语义缺口；本 trace 未验证基准 mask 的真实值。

## 判别方法（诊断规则）

### 触发

- 性能门运行中，候选侧在**部分**用例上报 `app raised an exception during profiling` / `Operation not permitted`，参考侧正常。
- 崩溃用例的 sparse_mode 属于 2/3/4；sparse_mode=0/1 正常。
- 单跑这些用例（不经 msprof）时，若能看到 `TORCH_CHECK` 的异常文本，即可直接确认。

### 探针（修订期实测；非 bound trace）

```bash
# 1) 列出用例的 sparse_mode 与 mask 输入类型
python3 - <<'EOF'
import json
p = "310P/L4/12_FusedInferAttentionScore/perf/gate_compose/12_FusedInferAttentionScore_perf_cases.jsonl"
for i, line in enumerate(open(p)):
    c = json.loads(line)
    attrs = {x["name"]: x.get("value") for x in c["inputs"] if x.get("type") == "attr"}
    masks = [x for x in c["inputs"] if x.get("name") == "atten_mask"]
    print(i, "sparse_mode", attrs.get("sparse_mode", 0), "mask entries", len(masks),
          "mask values stored:", any("value" in x for x in masks))
EOF

# 2) 直接构造随机 bool mask + sparse_mode=2，单跑 ModelNew（不经过 msprof）
cd 310P/L4/12_FusedInferAttentionScore/perf/gate_compose
ASCEND_RT_VISIBLE_DEVICES=1 python3 - <<'PY' 2>&1 | tail -8
import sys, torch, torch_npu
sys.path.insert(0, ".")
from model_new_ascendc import ModelNew

S, N, NKV, D = 64, 2, 2, 64
q = torch.randn(1, S, N * D, dtype=torch.float16).npu()
k = torch.randn(1, S, NKV * D, dtype=torch.float16).npu()
v = torch.randn(1, S, NKV * D, dtype=torch.float16).npu()
model = ModelNew()

for name, mask in [
    ("random_bool", torch.randint(0, 2, (S, S), dtype=torch.bool).npu()),
    ("all_ones", torch.ones(S, S, dtype=torch.bool).npu()),
]:
    try:
        out, lse = model(q, k, v, atten_mask=mask, num_heads=N, scale=1.0/(D ** 0.5),
                         input_layout="BSH", num_key_value_heads=NKV, sparse_mode=2)
        torch.npu.synchronize()
        print(f"{name}: NO_TORCH_CHECK out={tuple(out.shape)}")
    except Exception as e:
        print(f"{name}: EXCEPTION {type(e).__name__}: {str(e)[:400]}")
PY

# 实测输出（310P / device 1）：
# random_bool: EXCEPTION RuntimeError: sparse_mode=%ld with non-all-ones atten_mask uses
#   compressed-mask semantics; v1 supports only all-ones masks (got numel=%ld)24096
# all_ones: NO_TORCH_CHECK out=(1, 64, 128)
```

### 原始观测

- 12 例运行中，sparse_mode=2/3 的两例在候选侧 `asc_err=profiled app crashed`，参考侧有值；同一轮里 sparse_mode=0/1 的用例候选侧正常。
- app log 中只有 `An exception has occurred in process App, return code: Operation not permitted.`，无 Python traceback。
- host 代码的 `TORCH_CHECK(!(hasMask && sparseMode >= 2), ...)` 正好覆盖“有 mask 且 sparse_mode≥2”的组合。

### 解释

- perf jsonl 只序列化了 mask 的 dtype/shape，值由 harness 随机生成 bool；冻结基准的真实 mask 在 golden 里是 all-ones/因果形状。
- host 对 all-ones mask 走 `UniformMeanV`（精确的 uniform 路径）；其余 mask 在 sparse_mode≥2 时主动 fail-loud，避免把压缩 mask 语义静默算错。
- 因此这些用例在“perf jsonl 随机 mask”这个输入构造下属于**语义外 N/A**，不是 kernel bug，也不是候选侧性能问题。

## 设计决策

- **为什么 fail-loud 而不是回退到 general path**：sparse_mode≥2 的压缩 mask 语义与普通 bool mask 的 -inf 掩码不同；用 general path 硬算会给出“看起来像对、其实语义错”的结果，比崩溃更危险。
- **为什么有效集取 sm0+sm1**：这两类语义在 v1 内可精确处理（sm0 无 mask；sm1 的 all-ones 语义走 uniform 或 general），且 20 例覆盖 fp16/bf16、BSH/BSND/BNSD、GQA。
- **路线档位**：`safety_fallback`（fail-loud）；如果后续要支持 sparse_mode≥2 的真实压缩 mask，需要实现压缩 mask 的展开/索引语义，属于功能扩展，不是本卡范围。

## 系统信息

- 平台：Ascend310P3（dav-2002），CANN 9.0.0。
- 文件：`310P/L4/12_FusedInferAttentionScore/op_host/fia.cpp`（mask 校验与 uniform 路径）、`perf/gate_compose/12_FusedInferAttentionScore_perf_cases.jsonl`、`ops-profiling/scripts/msprof_profile_run.sh`。
- 相关 host 函数：`MaskProps`、`UniformMeanV`、`LaunchMaskSoftmax`。

## 验证信号

本卡来自一次 310P（Ascend310P3，CANN 9.0.0）的 FIA 性能门测量：perf jsonl 随机 mask 导致 sparse_mode≥2 用例候选侧崩溃，最终有效集限定为 sm0+sm1。

- 12 例运行：sparse_mode=2/3 用例候选侧 `profiled app crashed`（app log：`return code: Operation not permitted`），参考侧有值；sparse_mode=0/1 正常（来源平台：310p；证据等级：tool_observed）。
- host 代码存在 `TORCH_CHECK(!(hasMask && sparseMode >= 2), ...)` 的 fail-loud 分支（来源平台：310p；证据等级：tool_observed，来自源码读取）。
- 最终有效性能集为 sm0+sm1 共 20 例；性能门仍低于 1.0×（参照路线=golden 拼接；来源平台：310p；证据等级：tool_observed）。

## 失效边界

- **关键未验证**：冻结基准的 sparse_mode=2/3/4 真实 mask 是否确实为 all-ones；本 trace 只看到 perf jsonl 的随机合成 mask 与 host 的注释。如果真实 mask 是因果压缩 mask，本实现会 fail-loud 而不是正确计算，性能门也会缺这一类用例。
- msprof 日志没有捕获 `TORCH_CHECK` 的完整异常文本；本卡 bound trace 内因果链仍是“崩溃用例分布 + host 代码 + jsonl 生成方式”的推断。修订期主 agent 用同一 `ModelNew` 单跑（device 1）看到 TORCH_CHECK 文本，但该复核未归一化进本 trace，不作为 `tool_observed` 验证信号。
- 只在 Ascend310P3 + CANN 9.0.0 上验证。
- **未决项（优先）**：把单跑复现归一化进 trace/ledger（或由主 agent 记录为 revision-time 复核），并用基准的 `get_input_groups` 打印 sparse_mode≥2 用例的 mask 真实值（全 1？因果三角？）。

## 坏实践

- 看到 msprof 的 `app crashed` 就认定是 kernel 崩溃，去查 device 错误/越界；实际可能是 host 的语义 fail-loud。
- 用 perf jsonl 的随机 mask 结果评估 mask 语义类算子的正确性；jsonl 只存 shape/dtype，值不是基准语义。
- 为了让用例“能跑”而删掉 fail-loud 检查或改成静默报错；这会把语义错误藏进性能数据。

## 误诊

最初怀疑是候选侧 kernel 在特定 sparse_mode 下崩溃（形状/越界），准备查 device log；读了 app log 发现只有 `Operation not permitted` 没有 traceback，再去对照 host 的 mask 校验，才确认是主动 `TORCH_CHECK` 的语义边界。
