---
type: Runbook
title: 310B 融合算子 aclnn 161001 与改写路径
description: torch_npu 融合算子在 310B + CANN 8.5.1 上调用 aclnn 返回 161001，全例失败；写 kernel 前用
  ref 设备冒烟即可识别，命中后改写为数值等价小算子链并以改写后 ref 为基线。
tags:
- task.migration
- topic.architecture
status: stable
sources: []
created_at: '2026-12-11T00:00:00Z'
updated_at: '2026-12-14T07:04:05Z'
platforms:
- 310b
---

# 310B 融合算子 aclnn 161001 与改写路径

## 现象

迁移前的 ref 设备冒烟（在 310B 上按原路径跑 ref 的 `Model.forward`）显示：调用 `torch_npu.npu_interleave_rope` 的算子 0/12 全失败，报 `RuntimeError: ... NPU function error: call aclnnInterleaveRope failed, error code is 161001`；调用 `torch_npu.npu_kv_rmsnorm_rope_cache` 的算子同样 0/12，报 `aclnnKvRmsNormRopeCache failed, error code is 161001`；而同批纯 PyTorch 原生链算子 12/12 通过。失败发生在 ref 侧，不是新写的 kernel。

## 适用场景

- 工程形态：ref 调用 torch_npu 高层融合算子的跨架构迁移（A2/A3 → 310B）。
- API 路径：torch_npu 融合算子 → aclnn 下发。
- 验证平台：310b / Ascend310B1 / CANN 8.5.1 / torch_npu 2.9.0（实测）。
- 粒度：Stage-1/2 之前的路由判定。
- 路由优先级：recommended_fastpath（先冒烟、后写码）。
- 不适用：ref 本身是纯 PyTorch 原生小算子链（无融合算子可失败）。

## 根因

该 torch_npu 版本的融合算子在 310B + CANN 8.5.1 上不可执行，aclnn 下发直接返回 161001。161001 在 CANN 头文件里的官方含义是 `ACLNN_ERR_PARAM_NULLPTR`（参数空指针）；本 trace 未解析子码，故不下“dispatch 目标不支持”的机制结论——可能是算子注册/内核配置缺失，也可能是参数域（可选输入/输出）不符，需按既有 161001 卡排查（如 [可选输入/必选输出空指针卡](../compilation/optional_input_null_required_output_161001.md)、[CheckNotNull 占位 nullptr 卡](../compilation/checknotnull_nullptr_placeholder_161001.md)）。可观测事实只是 ref 的融合算子在目标设备上不可执行；若直接以原 ref 为性能基线，采集无从开始，精度对比也失去 golden。

## 解决配方

Before：直接按原 ref 写 AscendC kernel，到精度/性能阶段才发现 ref 跑不动。

After：写 kernel 前先做 ref 设备冒烟，逐 case 捕获异常；命中 161001 的算子走“改写为数值等价小算子链”路径（owner 已授权），kernel 基线 = 改写后 ref，改写点写入报告；未命中的算子保持原 ref。

```python
# run_smoke.py（节选）：逐 op 逐 case 在 npu:0 跑 ref，捕获首个异常文本
import importlib.util, traceback, torch, torch_npu
def load_mod(num):
    py = glob.glob(f'<refs>/{num}_*.py')[0]
    spec = importlib.util.spec_from_file_location(os.path.basename(py)[:-3], py)
    m = importlib.util.module_from_spec(spec); spec.loader.exec_module(m); return m
for num in sorted(CAPS):
    mod = load_mod(num); groups = mod.get_input_groups()
    ok = 0; errs = []
    sel = selected_indices(groups, CAPS[num])
    for ci in sel:
        try:
            m = mod.Model()
            with torch.no_grad(): m(*[a.to('npu:0') if torch.is_tensor(a) else a for a in groups[ci]])
            torch.npu.synchronize(); ok += 1
        except Exception as e:
            errs.append((ci, f"{type(e).__name__}: {str(e)[:200]}"))
    print(f"[SMOKE] op {num}: {ok}/{len(sel)} ok (of {len(groups)} total)")
    for ci, msg in errs[:3]: print(f"    case {ci}: {msg}")
```

判读：`aclnnXxx failed, error code is 161001` 且同一 ref 在 CPU 可跑 → 走改写；若只是个别 case 失败，先看是否 shape/dtype 超契约，不要整体改写。

## 设计决策

- 冒烟放在最前、覆盖全部算子：一次脚本即可分出“必须改写”和“原生链可用”，并用原生算子作负对照，避免误判为设备故障。
- 改写必须数值等价并留对拍证据（例如与 docstring native 实现逐位对拍、或与 fp64 参考路对比）；改写后 ref 同时作为精度 golden 与性能基线。
- 不把 aclnn 161001 当 kernel 精度/编译问题排查——它发生在 ref 侧，先于 kernel 存在。
- 改写点在报告中必须声明，不能让改写后的宽松/宽松等价实现悄悄替换原契约。

## 系统信息

- 平台 310b / Ascend310B1 / dav-m300 / DAV_3002。
- CANN 8.5.1（pinned），编译机 = 设备机。
- torch 2.9.0+cpu / torch_npu 2.9.0，`/usr/bin/python3`。
- 冒烟在 `npu:0` 上执行，`torch.npu.synchronize()` 后计 ok；需 `export TMPDIR=<remote work dir>/tmp`。

## 验证信号

> 来源：2026-12-10~11 于 Ascend310B1（DAV_3002 / CANN 8.5.1）进行的算子跨代下移植开发会话的轨迹快照（证据等级沿用下文各条）；以下为本次会话中实测到的信号。

- 一个算子的冒烟 0/12，case 0/4/9/13 均为 `aclnnInterleaveRope failed, error code is 161001`——来源平台：310b；证据等级：tool_observed。
- 另一个算子的冒烟 0/12，为 `aclnnKvRmsNormRopeCache failed, error code is 161001`——来源平台：310b；证据等级：tool_observed。
- 同批纯原生链算子 12/12 通过（负对照，排除设备/环境整体不可用）——来源平台：310b；证据等级：tool_observed。
- 批次报告中两个算子标注“融合算子不可用 → 改写为小算子链”，并保留改写对拍证据路径——来源平台：310b；证据等级：artifact_verified。

## 失效边界

- 只验证了 310B + CANN 8.5.1 + torch_npu 2.9.0 组合；其他版本或其他融合算子是否同样 161001 未验证。
- 161001 的子码含义未深入解析，仅归类为“融合算子在该设备/版本不可用”。
- 冒烟按 CAPS 抽样（每算子 6–50 例），未覆盖全部 JSON 用例；命中率可能被低估。
- 改写路径的逐位对拍证据在各算子目录/子 agent 轨迹中，本卡只记录决策与冒烟证据；未决项 1：把改写对拍证据回链到本卡。

## 坏实践

- 跳过 ref 冒烟，直接进 kernel 实现与性能优化，最后才发现 ref 在目标设备上不可执行。
- 把 ref 侧 161001 当成 kernel 的 aclnn 调用错误去改 binding。

## 误诊

- 把 161001 当成 kernel 侧精度/编译问题排查（实际是 ref 的融合算子不可执行）。
- 把“同批有算子冒烟超时/无输出”直接归因为设备坏了，而不是先补更长的单算子超时与负对照。

