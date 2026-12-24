---
type: Runbook
title: bf16 ConcatD（310B）报 E40021/500002，改用切片拼接
description: 310B（dav-m300 / CANN 8.5.1）TBE 编译器拒绝 bf16 ConcatD（E40021/500002），参考链含
  bf16 torch.cat 时需改用 empty_like 加 narrow 切片赋值
tags:
- task.debugging
- topic.compilation
status: stable
sources: []
created_at: '2026-12-11T00:00:00Z'
updated_at: '2026-12-23T06:12:54Z'
platforms:
- 310b
---

# bf16 ConcatD（310B）报 E40021/500002，改用切片拼接

## 现象

在 Ascend310B1（dav-m300 / DAV_3002，CANN 8.5.1）上把参考实现整条链搬上 NPU 跑时，进程在 `model.py` 的 forward 内直接崩溃。日志先给出 GE 侧错误：

```
subgraph 0 optimize failed
build graph failed, graph id:19, ret:4294967295
[Build][SingleOpModel]call ge interface generator.BuildSingleOpModel failed. ge result = 4294967295
[Build][Op]Fail to build op model
build op model failed, result = 500002
```

随后 TBE 编译栈把真正失败的单算子点出来：

```
RuntimeError: The Inner error is reported as above. The process exits for this inner error,
and the current working operator name is ConcatD.
Compilation_Error(E40021): Failed to compile Op ConcatD20. oppath is Compile
/usr/local/Ascend/cann-8.5.1/opp/built-in/op_impl/ai_core/tbe/impl/ops_legacy/dynamic/concat_d.py
failed with errormsg/stack: ...
TVMError: [EB4000] unsupported data type for this op!
Compile op[ConcatD20] failed, optype[ConcatD], taskID[32].
```

崩溃点在参考实现的 `rotate_half`：`torch.cat([-x2, x1], dim=-1)`，两个输入都是 bf16，沿最后一维拼接。整条参考链在 CPU 上正常，只有下沉到 NPU 才触发。注意同一文件里还有一处 fp32 的 `torch.cat([freqs, freqs], -1)`，它不是失败点（fp32 ConcatD 可用）。

## 适用场景

- 工程形态：任何在 310B 上用 NPU 执行含 bf16 `torch.cat` 的参考链 / 基线 / golden 链，或自定义算子内部隐式产生 bf16 ConcatD 的场景。
- API 路径：TBE 内置 legacy `concat_d.py` 在 dav-m300 上编译 bf16 输入时报 `unsupported data type for this op`。
- 验证平台：Ascend310B1 / dav-m300 / DAV_3002，CANN 8.5.1（钉版）。
- 粒度：参考链 / 基线改写；不影响 kernel 内手写 DataCopy。
- 路线优先级：`recommended_fastpath`（用 `empty_like` + 窄切片赋值替换 bf16 cat，值域逐位一致）；`banned`（把 bf16 cat 直接下沉到 NPU 或试图靠换 dtype 绕过 golden）。

## 根因

310B 的 TBE `ConcatD` 实现不接受 bf16 输入（`unsupported data type for this op`），单算子模型构建失败并上抛为 GE `500002`，因此任何在 NPU 上带 bf16 `torch.cat` 的链路都跑不起来。拼接与“预分配输出 + 逐段写出”在数值上是同一个拷贝操作，把拼接改成两次窄切片赋值即可绕开 ConcatD，且不改变任何一个元素的 bf16 值。

## 解决配方

改前（`rotate_half`，bf16 输入，触发 ConcatD）：

```python
def rotate_half(x):
    x1 = x[..., :head_dim // 2]
    x2 = x[..., head_dim // 2:]
    return torch.cat([-x2, x1], dim=-1)
```

改后（`ref_rewritten.py`，`empty_like` + 两段窄切片赋值，不产生 ConcatD）：

```python
def rotate_half(x):
    h = head_dim // 2
    x1 = x[..., :h]
    x2 = x[..., h:]
    out = torch.empty_like(x)
    out[..., :h] = -x2
    out[..., h:] = x1
    return out
```

`-x2` 与 `x1` 仍按 bf16 逐元素产生，只有“拼接”被替换成“拷贝”，因此改写前后逐位一致。`emb = torch.cat([freqs, freqs], dim=-1)` 保留（fp32，ConcatD 可用）。精度 golden 仍用**原始**参考实现（在 CPU 上跑，CPU 的 bf16 cat 正常），改写版只作为 NPU 侧基线 / perf 基线。

## 设计决策

- 按本项目的数值等价改写约定处理（参考算子报错/跑不动时允许做数值等价改写，改写点必须写入报告），而不是删用例或放宽阈值。
- golden 不换成改写版：golden 保持在 CPU 上跑原参考，避免“用改写版当裁判”的自证问题。
- 没有用 `torch.roll` / `pad` 之类花式等价写法，而是最直白的 `empty_like` + 两段赋值，语义最容易被审阅。

## 系统信息

- SoC：Ascend310B1（dav-m300 / DAV_3002）
- CANN：8.5.1（钉版），TBE legacy `ops_legacy/dynamic/concat_d.py`
- 形态：torch 2.9.0（CPU 侧）/ torch_npu 2.9.0，远程单卡设备
- 失败单算子：ConcatD（bf16）

## 验证信号

> 来源：2026-12-10~11 于 Ascend310B1（DAV_3002 / CANN 8.5.1）进行的算子跨代下移植开发会话的轨迹快照（证据等级沿用下文各条）；以下为本次会话中实测到的信号。

- 构建单算子模型失败时内核日志出现 `build op model failed, result = 500002` 且同时点名 `current working operator name is ConcatD` —— 来源平台：310b；证据等级：tool_observed。
- 同一日志出现 `Compilation_Error(E40021) ... TVMError: [EB4000] unsupported data type for this op!` —— 来源平台：310b；证据等级：tool_observed。
- 改写后设备侧参考链 probe 正常跑出每用例耗时（`case0 ref: first=... second=...`，不再出现 500002）—— 来源平台：310b；证据等级：tool_observed。
- 全量精度在 golden=原始参考（CPU）下 `PRECISION_TOTAL=255 PASS=255 FAIL=0`（58/58 JSON 用例 + 补充用例）—— 来源平台：310b；证据等级：tool_observed。

## 失效边界

- 仅验证了 bf16 触发；fp32 `torch.cat` 在本平台可用，未验证其它低精度 dtype（如 fp8/int4）是否同样触发。
- 改写依赖“窄切片赋值在 310B 上可执行”这一事实；若某版本把切片赋值 lower 成同样不支持的算子，需要再换等效写法。
- 未决项：本 trace 未逐位比对“改写版在 NPU”与“原版在 CPU”的中间张量，只通过最终 golden 比对间接证明等价。

## 坏实践

- 把报错当成精度问题去调阈值：失败发生在图构建阶段（500002/E40021），与数值容差无关。
- 试图用 `torch.cat` 的其它 dtype 变体或 `.float()` 强转来“绕过”而改变 golden 的 dtype 语义——会改变 golden 基准。

