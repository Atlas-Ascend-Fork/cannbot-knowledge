---
type: Runbook
title: quant_scale 契约 dtype 与生成器不一致
description: ref 生成器把 quant_scale 静默重写为 fp32，而原始用例 JSON 声明 fp16/bf16；用生成器 dtype 测会得到契约外的假失配。
tags:
- task.testing
- topic.precision
status: stable
sources: []
created_at: '2026-12-11T00:00:00Z'
updated_at: '2026-12-12T01:50:39Z'
platforms:
- 310b
---

# quant_scale 契约 dtype 与生成器不一致

## 现象

11_DequantSwigluQuant 的一个 `mode1` 用例在自建精度 harness 里始终卡在 `matched_ratio≈0.9856`（<0.99），失配全部是 ±1、`scale` 逐位一致，且失配集中在同一批列、每行都出现。按 kernel 逐层排查（归约、exp、除法、silu、缓冲竞态）都无法改变这个计数。

直到把原始用例 JSON 与 ref 生成器对照才发现：**该用例的 `quant_scale` 在 JSON 里声明为 `float16`，而 ref 的 `get_input_groups()` 内部有一行把它重写成 `torch.randn(..., dtype=torch.float32)`**。harness 用的是生成器的 fp32 结果，与判分契约的 dtype 不一致。

## 适用场景

- 工程形态：标定/迁移纯 PyTorch 参考算子，用例来自 `NN_Name.json`，输入构造却走 ref 的 `get_input_groups()`。
- API 路径：kernel 侧对 fp32/fp16/bf16 三种 `quant_scale` 分别做 DataCopy/Cast tiling；host 侧按 tensor 实际 dtype 传 `qsDtype`。
- 已验证平台：310B（Ascend310B1）+ CANN 8.5.1。
- 粒度：单用例的输入 dtype 契约。
- 路线优先级：recommended_fastpath（测试侧对齐声明 dtype，不改 kernel 算术）。

## 根因

失配不是 kernel 算术错，而是**测量输入与判分输入不是同一个契约**：

- 原始 JSON：该用例 `quant_scale` 为 `float16`（同批还有 bf16/fp32 用例）。
- 生成器：无条件把 `quant_scale` 覆盖成 fp32 随机数。

fp16 的量化参数在 1.0 附近 ulp≈9.8e-4（相对约 1e-4），它会把 `out*qs` 的值推向与 fp32 不同的 `.5` 侧，因此同一 kernel 在两种输入下的翻转集合不同。用 fp32（比契约更“细”）测，翻转更多，反而把“符合契约”的结果判成失败。这是一个“测试输入 dtype ≠ 契约 dtype”的分诊陷阱，不是精度天花板。

## 解决配方

修复前（harness 直接使用生成器输出）：

```python
torch.manual_seed(2024)
JSON_ARGS = ref_mod.get_input_groups()
assert len(JSON_ARGS) == 50, len(JSON_ARGS)
```

修复后（按原始 JSON 声明 dtype 归一化 `quant_scale`，并注明契约来源）：

```python
torch.manual_seed(2024)
JSON_ARGS = ref_mod.get_input_groups()
assert len(JSON_ARGS) == 50, len(JSON_ARGS)

# The ref generator silently rewrites quant_scale to fp32; the benchmark
# contract (raw JSON) keeps its declared fp16/bf16 dtype (owner clarification,
# 2026-12-11). Honour the JSON dtype so the measured contract match the grader.
_JSON_DTYPE = {"float32": torch.float32, "float16": torch.float16, "bfloat16": torch.bfloat16}
_RAW_CASES = [json.loads(l) for l in (ROOT / "11_DequantSwigluQuant.json").read_text().splitlines() if l.strip()]
assert len(_RAW_CASES) == len(JSON_ARGS)
for _g, _c in zip(JSON_ARGS, _RAW_CASES):
    _qsd = next(x.get("dtype") for x in _c["inputs"] if x["name"] == "quant_scale")
    if isinstance(_g[4], torch.Tensor) and _g[4].dtype != _JSON_DTYPE[_qsd]:
        _g[4] = _g[4].to(_JSON_DTYPE[_qsd])
```

## 设计决策

- 只对齐 `quant_scale` 的 dtype，不改随机数种子、不改其余输入、不改 kernel；这样同一组数值在两种 dtype 下可直接对照。
- 先按“原始 JSON 声明 dtype”做 50 例逐例扫描，再改 harness，避免用一次改动掩盖个别用例的其它问题。
- 判据仍保留 ±1 LSB 与 matched_ratio 的完整统计；没有删除任何用例。

## 系统信息

- 平台：310B / Ascend310B1（dav-m300 / DAV_3002）。
- CANN：8.5.1；bisheng，C++17。
- 参考实现：纯 PyTorch 原生链，CPU golden；torch 2.9.0+cpu。
- 用例：50 个 JSON 用例，`quant_scale` dtype 覆盖 fp32/fp16/bf16。

## 验证信号

> 来源：2026-12-10~11 于 Ascend310B1（DAV_3002 / CANN 8.5.1）进行的算子跨代下移植开发会话的轨迹快照（证据等级沿用下文各条）；以下为本次会话中实测到的信号。

- 同一用例、同一组随机数值：生成器 fp32 输入下失配 3640/252928、matched 0.985609；把 `quant_scale` 转成 JSON 声明的 fp16 后失配 2276/252928、matched 0.991001，max|Δ|=1。来源平台：310b；证据等级：tool_observed。
- 按 JSON 声明 dtype 对 50 例逐例扫描：50/50 满足 `matched≥0.99 且 |Δ|≤1`，最差 0.990045，全部 max|Δ|=1。来源平台：310b；证据等级：tool_observed。
- 对照确认：生成器返回的 `quant_scale` dtype 为 `torch.float32`，而同一用例原始 JSON 为 `float16`。来源平台：310b；证据等级：tool_observed。
- harness 修改后全量 69 例：69/69 通过，int8 聚合匹配率 0.997302、max|Δ|=1。来源平台：310b；证据等级：tool_observed。

## 失效边界

- 该结论成立的前提是**判分侧确实按原始 JSON 的 dtype 构造输入**（本 trace 由 owner 明确）。若判分侧也走 `get_input_groups()` 的 fp32 覆盖，则同一用例仍是 0.9856，不能据此宣称通过。
- `quant_scale` 的 fp16/bf16 化只改变量化参数的粒度，不改变 kernel 的算术路径；不能用它来掩盖 kernel 对 fp16/bf16 输入的处理缺陷（本 trace 另有 fp16/bf16 tiling 的 V→MTE2 修复）。
- 未决项：没有拿到判分 harness 源码，只依据原始 JSON 与 owner 说明；其它算子是否也存在“生成器覆盖声明 dtype”的同类差异未逐一扫描。

## 坏实践

- 把 `get_input_groups()` 的输出直接当作“契约输入”，不核对原始 JSON 的 dtype 声明。
- 在测试输入比契约更严格时，把由此产生的失配记成 kernel 缺陷，并继续在算术层“优化”。
- 为了让用例通过而只改测试输入、不保留原始失败记录；本卡保留了两种 dtype 下的完整计数对照。

## 误诊

- 曾沿着“fp16→fp32 Cast 差 1 ulp”的方向排查 kernel 的 cast 路径，直到确认生成器把 `quant_scale` 覆盖成 fp32，才转向契约 dtype；在此之前的所有 kernel 侧假设（除法、缓冲竞态）都被计数不变证伪。

