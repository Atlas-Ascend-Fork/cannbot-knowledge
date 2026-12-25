---
title: errcode 264 标量访问 GM 无效：workspace 标量通路与尾清零块两类成因
summary: 标量读写 GM 报 errcode 264（The address for scalar to access GM is invalid）在 950 上有两类实测成因：对 GM workspace 的标量访问通路不可用，六种规避全部失败，回退 UB 单块方案；读钳制触发的 PIPE_ALL 加标量 SetValue 尾清零块一执行就楔死设备，靠加宽源缓冲消除钳制。
use_when:
  - gtest 只报 507035，开 ASCEND_SLOG_PRINT_TO_STDOUT=1 才见到 task exception 与 errcode 264
  - 唯独写 wsKeys_ 这类 workspace 区域崩，x/y 输入输出与 DataCopyPad 搬运都正常
  - 50 个 case 固定 7 个崩，集中在 hw 大且尾 tile 落在正向 tap 区的形状
  - ifdef 二分跳过清零块全过、只留清零块必崩，只在 L 非 16 对齐的形状发生
platforms: [950]
exec_model: [simd]
scope: [kernel, host]
tags: [domain/workspace, symptom/device-error, symptom/hang, mechanism/address-space, mechanism/async-fault-surfacing, technique/probe, technique/read-plog, api/SetValue, api/SetGlobalBuffer, api/ReinterpretCast, api/PipeBarrier, error/264]
status: stable
sources:
  - cannbot-knowledge@c3d47762cd9482933faf6f1787569cc8cd8891c2:ops/ascendc/runbooks/compilation/errcode_264_workspace_scalar_gm_access.md
  - cannbot-knowledge@c3d47762cd9482933faf6f1787569cc8cd8891c2:ops/ascendc/runbooks/compilation/v351_datacopypad_clamp_lrnd_zeroing_trap_001.md
---

# errcode 264 标量访问 GM 无效：workspace 标量通路与尾清零块两类成因

## 适用条件

- 设备侧报 errcode 264（`The address for scalar to access GM is invalid`），外层表现为 507035、aiv task exception 或设备楔死，场景是 kernel 里有标量读写。两类成因都在 Ascend 950 上实测：workspace 标量通路在 Ascend950PR、CANN 9.1.0；尾清零块楔死在 Ascend950DT、CANN 9.2.0。
- errcode 264 的字面义是"标量访问 GM 地址无效"，但两类成因都不是地址算错：一类是 workspace 指针的标量访问通路本身，一类是钳制路径上 PIPE_ALL 屏障与标量写的组合，后者的微机制尚未定性。
- 不覆盖 workspace 声明大小缺失引发的 errcode 95（MTE 越界，另一张卡），不覆盖 x/y 输入输出 GM 上的标量访问（实测正常）。

## 要点

**先拿真实错误串再分流。** 测试侧的普通输出看不到 aiv 异常，用日志环境变量取证：

```bash
ASCEND_SLOG_PRINT_TO_STDOUT=1 ./test_aclnn_<op> 2>&1 | rg "errorStr|Task run failed"
```

命中 `errcode:(264) ... The address for scalar to access GM is invalid subErrType: 0x4` 即本卡范围。归因前先在每个 launch 后检查 `aclrtSynchronizeStream` 返回值：不检查时 507035 会落到后面的 aclnn 算子上，有一次 Slice 背了多时黑锅。

**按标量访问的对象分流。**

| 场景 | 判别 | 处理 |
| --- | --- | --- |
| 标量读写 GM workspace | 最小对照：只留 x/y 的 GetValue/SetValue 通过，单独加一行 workspace 标量写即复现 | 按当前证据此通路不可用，回退 UB 单块方案 |
| 钳制触发的尾清零块 | 形状选择性强：只在读钳制（L 非 16 对齐）触发时执行；kernel 体内 ifdef 二分（跳读/跳写/跳清零块）可钉死 | 加宽源缓冲让钳制永不触发，清零块死代码化 |

**workspace 标量通路：不要重复尝试这六种规避。** 在 Ascend950PR、CANN 9.1.0 上，`SetGlobalBuffer(workspace + offset)` 绑定后的 SetValue、`ReinterpretCast<int32_t>()` 后的写、以及绕过 GlobalTensor 的原始 `__gm__ int32_t*` 指针写，全部触发 264。以下尝试逐一实测无效：

1. workspace buffer 增大到 32 字节最小粒度；
2. 改用 `(__gm__ char*)workspace + offset` 基指针；
3. 跳过 offset 0、从 offset 32 开始访问；
4. `ReinterpretCast<int32_t>` 替代窄类型的 SetValue；
5. 添加 V 到 MTE2、MTE3 到 MTE2 流水线同步；
6. 原始 `__gm__` 指针直接写（`wsRaw[0] = 42` 同样崩）。

对照通路正常：同一 kernel 的 `inputGMX_.GetValue(0)` 与 `outputGMY_.SetValue(0, val)` 正常，对 workspace 的 DataCopyPad 批量搬运也正常。还有一处不稳定观测：`wsSortedKeys_` 曾在个别 offset 上通过而 `wsKeys_` 同地址失败，机制未解释，不能依赖。

**出路是让算法不碰 workspace 标量通路。** 已验证的回退：单块处理，元素一次搬入 UB，排序、去重、输出全在 UB 与输出 GM y 上完成。上线后 16/16 通过。跨阶段小状态优先放输出 GM 的保留位或 UB 内；确实要用 workspace 时，先用最小 kernel（一行 SetValue）单独验证通路，再铺开业务逻辑。

**尾清零块：消除钳制，不要保留路径。** im2col、滑窗类 kernel 用"零前缀 + deltaMax 偏移"读窗时，若源缓冲只按 `RoundUp64(mS + deltaMax)` 分配，正向 tap 的读窗上界是 `mS + 2*deltaMax`，缓冲窄了一个 deltaMax，尾 tile 就触发读钳制（L 非 16 对齐），进入这段楔死代码：

```cpp
int32_t lRnd = (L + 15) & ~15;
if (lRnd > L) { PipeBarrier<PIPE_ALL>();
    for (int32_t c = L; c < lRnd && c < act; ++c) ub.SetValue(..., 0); }
```

只跳这块全过、只留这块必崩。已实测的修复是把源缓冲加宽到 `RoundUp64(mS + 2*deltaMax)`，钳制条件 provably 消失，清零块成为死代码，正向 tap 读到前缀零，语义与钳制加清零等价。注意与"扩 16 个元素微调无效"的另一条结论不矛盾：微调被 RoundUp64 吞掉，这里需要的是结构性加宽一个 deltaMax。

## 验证与边界

- workspace 通路：Ascend950PR、CANN 9.1.0。workspace 标量写版本 16/16 FAIL，原始指针版本同样 16/16 同错误串；回退单块后 16/16 PASS，14 个 TilingKey 变体编译通过。曾以 507035 形态复现过同一问题（更早的迭代），移除该路径后消失。
- 单块回退的功能边界：只对 `totalNum <= ubFactor` 正确，超限输入被截断为前 ubFactor 个元素，输出错误（同一实验 10 个大 shape 用例因此失败）。ubFactor 按 dtype 组为 fp16 类 10464、int32 类 7840、int64 类 5216。
- 尾清零块：Ascend950DT、CANN 9.2.0，7 个崩溃 case 跨 fp16/bf16/fp32，形状触发条件是 hw 大且尾 tile 落在正向 tap 区；加宽缓冲后 7 崩溃 case 加 5 回归 case 共 12/12 通过。
- 清零块 trap 264 的微机制（PIPE_ALL 加标量 UB 写的组合为何报"标量访问 GM 无效"）未定性，修复路线是消除触发条件而非理解 trap 本身。
- a2、a3 等其他 SoC 未实测，推断需上板复现 264 才能确认同样的不可用性。若后续 CANN 版本修复 workspace 标量访问，本卡的回退方案即过期。

## 来源与关联

- 来源：errcode_264_workspace_scalar_gm_access.md（`ops/ascendc/runbooks/compilation/`），支持 workspace 标量通路不可用、六种规避失败与单块回退的全部结论。
- 来源：v351_datacopypad_clamp_lrnd_zeroing_trap_001.md（`ops/ascendc/runbooks/compilation/`），支持尾清零块楔死、钳制触发条件与加宽缓冲的修复。
- workspace 声明大小与保留区引发的 errcode 95 见 [写 workspace 就报 507035](../host-and-tiling/err-507035-workspace-reserved.md)。
- 507035 的整体排查与 plog 读取见 [507035 向量核异常排查](err-507035-plog-triage.md)。
- host 侧证据纪律与错误码分流见 [host 运行时证据与错误分流](../diagnosis-methods/host-runtime-evidence-routing.md)。
