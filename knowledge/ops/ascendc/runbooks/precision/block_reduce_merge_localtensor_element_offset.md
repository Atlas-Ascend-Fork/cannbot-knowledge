---
type: "Runbook"
title: 分块树跨块合并把元素下标当行下标，漏 7/8 部分和
description: 在 [128 行][64 列] 积平面上按 16 行分块折树后，跨块合并误写 P1[b*16]（元素偏移）而非 P1[(b*16)*T64]（行首），块 1..7 的部分和被静默丢弃。
tags: [task.debugging, topic.compute.indexing, topic.precision]
status: stable
sources:
  - resource: cann-docs-raw/asc-devkit/docs/zh/api/SIMD-API/basic_api/data_structures/LocalTensor/operator.md
    role: primary
created_at: '2026-12-03T12:38:37Z'
updated_at: '2026-12-07T15:49:00Z'
platforms: ["310p"]
---

# 分块树跨块合并把元素下标当行下标，漏 7/8 部分和

## 现象

在一个分块递推 算子的核内 `einsum3`（成对积 × 衰减因子，沿 K 维收缩成 `[64,64]` 的 `Aqk`/`L` 平面）里，把原来的“整平面二分树”换成“对齐 16 块内折树 + 8 块部分和从块 0 顺序累加”（为了复刻 vendor 点积树）。替换后构建通过、能跑，但

- `case13` 的 `final_state` `matched_ratio` 只有 0.98607（门 ≥0.99）；
- 端到端数值量级不对：用调试 dump 读 `L` 平面第 1 行第 0 列得 `-0.100`，而同位置 ref 的 Σ 约为 `-0.058`；
- 同一个 kernel 的 `case0`（K=32，尾列大量零填充）仍然逐位一致，掩盖了问题。

`L` 平面的调试 dump 当时是逐行打印的（`KDBG=110`），行 0 全零是预期（严格下三角），行 1 只有一个非零元素，正是那个 `-0.100`。dump 的取址方式（`o[0,0,0,:96]` 暴露 96 个 token）也踩了坑：dump 平面行 2 之后的列被截掉（`r2=[]`），所以只能靠行 1 的那一个数定位。

## 适用场景

- 工程形态：kernel 直调（AscendC 向量 API），在 UB 上做“分块归约 + 跨块合并”的二维平面折叠。
- API 路径：`Add(dst, src0, src1, count)`（`count` 以元素计，目的/源用 `LocalTensor + 元素偏移` 表达）。
- 验证过的平台与 CANN 版本：Ascend 310P3（DAV_2002/m200）+ CANN 9.1.0。
- 适用粒度：`operator_family`（任何在 UB 平面上按行分块折树、再把块部分和合并的 kernel）。
- 路线优先级：`recommended_fastpath`（这类分块树合并本身是推荐做法，本卡是它的索引纪律）。
- 不适用：一维（单行）平面折叠不受此影响；用 `LocalTensor` 的二维切片 API（若存在）时风险不同。

## 判别方法

1. **看量级而不是看结论**：`matched_ratio` 只掉到 0.986（不是 0）说明“大部分元素对、少数错”；逐行 dump 收敛到“某些 j 列被污染”。
2. **对拍同位置的值**：dump 出的 `L[1][0]=-0.100` 与 ref 的 `-0.058` 同号同量级，说明不是整块丢失的灾难性错误，而是“加错了东西”。
3. **把平面几何写清楚**：折树后每个块的部分和落在该块的第 0 行（行 `b*16`），跨块合并要按**行**寻址；`P1[b*16]` 是元素偏移，等价于“行 0 的第 16b 列起”，于是：

   - 块 1..7 的部分和从未被加进去（只用了块 0 的行 0）；
   - 同时还把行 0 的 `[16b, 16b+64)` 这 64 个列值加进了行 0 的 `[0,64)`。

   两件事叠加，正好解释“同量级但错”。

## 根因

**根因句：跨块合并的源地址用了元素下标 `P1[b * 16]`，而块部分和位于行首 `P1[(b * 16) * T64]`；UB 上 `LocalTensor` 的偏移是元素单位，缺了行跨度 `T64`。**

推导：积平面是 `[TT=128 行（k 维）][T64=64 列（j 维）]`，行主序存放。块内折树把行 `[b*16, b*16+16)` 沿 k 归约进本块第 0 行（即全局行 `b*16`），每个 j 列各得一个部分和。跨块合并 `Add(P1[0], P1[0], P1[b*16], cnt=64)` 想把“行 `b*16` 的 64 个部分和”加到“行 0 的 64 个 j 值”上——但源应写成 `P1[(b*16)*T64]`。差一个因子 `T64=64`，于是源实际指向行 0 的第 `16b` 列。

## 解决配方

before（`kernel/op29_fused_recurrent_kda.cpp`，`einsum3` 内 `aq`/`lf` 两处折叠，verbatim）：

```cpp
                Mul(P1, P1, P2, pl);           // 精确积平面（f16 值域 f32 无舍入）
                PipeBarrier<PIPE_ALL>();
                // 【te 点积树复刻（crafted 提取定案）】对齐 16 块内归约
                //   （块内精确/单舍入）→ 8 块部分和从块 0 顺序累加。
                for (int32_t b = 0; b < 8; ++b) {
                    const int32_t b0 = b * 16;
                    for (int32_t halfR = 8; halfR >= 1; halfR /= 2) {
                        for (int32_t r = 0; r < halfR; ++r) {
                            Add(P1[(b0 + r) * T64], P1[(b0 + r) * T64],
                                P1[(b0 + r + halfR) * T64], cnt);
                        }
                        PipeBarrier<PIPE_ALL>();
                    }
                }
                for (int32_t b = 1; b < 8; ++b) {
                    Add(P1[0], P1[0], P1[b * 16], cnt);   // 顺序合并
                    PipeBarrier<PIPE_ALL>();
                }
                Adds(aq[i * T64], P1, 0.0f, T64);   // 行 0 = Σ（V 管拷贝）
                PipeBarrier<PIPE_ALL>();
```

after（同一处，verbatim；`lf` 分支同步改）：

```cpp
                for (int32_t b = 1; b < 8; ++b) {
                    Add(P1[0], P1[0], P1[b * 16 * T64], cnt);   // 顺序合并
                    PipeBarrier<PIPE_ALL>();
                }
```

修复动作本身（trace 里用一次性脚本就地改两处并断言出现 2 次，verbatim）：

```bash
python3 - <<'EOF'
src = open('kernel/op29_fused_recurrent_kda.cpp').read()
old = """                for (int32_t b = 1; b < 8; ++b) {
                    Add(P1[0], P1[0], P1[b * 16], cnt);   // 顺序合并
                    PipeBarrier<PIPE_ALL>();
                }"""
new = """                for (int32_t b = 1; b < 8; ++b) {
                    Add(P1[0], P1[0], P1[b * 16 * T64], cnt);   // 顺序合并
                    PipeBarrier<PIPE_ALL>();
                }"""
assert src.count(old) == 2, f"expected 2 occurrences, got {src.count(old)}"
src = src.replace(old, new)
open('kernel/op29_fused_recurrent_kda.cpp','w').write(src)
print("fixed both folds")
EOF
```

## 设计决策

- 为什么用“同构两处一起改 + 断言 count==2”：`aq` 与 `lf` 的折叠代码是同形复制，只改一处会得到“一个输出对、另一个错”的更隐蔽症状；断言出现次数能在构建前拦住漏改。
- 为什么保留“块内折树 + 跨块顺序合并”而不退回整平面二分树：这是为了贴近 vendor 点积树的顺序（块内一次舍入、块间顺序累加），换树会改变数值轨迹；本卡只修索引，不动顺序。
- 路线档位：`recommended_fastpath`。

## 系统信息

- toolchain：CANN 9.1.0，`SOC_VERSION=Ascend310P3`，`bash build.sh` 产出 `build/libascendc_op29.so`。
- 文件：`kernel/op29_fused_recurrent_kda.cpp`（`einsum3` 段）；验证脚本为会话内临时脚本（未随卡入库，三例 NEG2 + case0/4 平价）。
- 平面几何：`P1/P2` 为 `[128,64]` f32 积平面（`pl = 2*T64*T64`），`cnt=64`。

## 完整代码

`aq` 分支修复后的完整折叠段（verbatim，含后续屏障纪律版本）：

```cpp
                Mul(P1, P1, P2, pl);           // 精确积平面（f16 值域 f32 无舍入）
                PipeBarrier<PIPE_ALL>();
                for (int32_t halfR = 8; halfR >= 1; halfR /= 2) {
                    for (int32_t b = 0; b < 8; ++b) {
                        const int32_t b0 = b * 16;
                        for (int32_t r = 0; r < halfR; ++r) {
                            Add(P1[(b0 + r) * T64], P1[(b0 + r) * T64],
                                P1[(b0 + r + halfR) * T64], cnt);
                        }
                    }
                    PipeBarrier<PIPE_ALL>();       // 层间依赖: 每层一屏障
                }
                // 跨块顺序合并（依赖链: 逐加屏障）
                for (int32_t b = 1; b < 8; ++b) {
                    Add(P1[0], P1[0], P1[b * 16 * T64], cnt);
                    PipeBarrier<PIPE_ALL>();
                }
                Adds(aq[i * T64], P1, 0.0f, T64);   // 行 0 = Σ（V 管拷贝）
                PipeBarrier<PIPE_ALL>();
```

## 验证信号

修复后同一构建的三例 NEG2 与平价案例实测（310P3，会话内临时脚本（未随卡入库），ref = 同目录 `perf/msprof/model.py`）：

- `case13` `final_state` `matched_ratio` 由 0.98607 升到 0.99071（越过 0.99 门），`max_abs=1.666e-4`（来源平台：310p；证据等级：tool_observed）。
- `case7` `0.98568`（不变）、`case22` `0.88306`（略升），两例未达门，需另行处理（不在本条配方范围；来源平台：310p；证据等级：tool_observed）。
- `case4` 与 `case0` 仍逐位一致（`maxabs=0.000e+00`），回归面未扩大（来源平台：310p；证据等级：tool_observed）。
- 构建：`BUILD_OK: build/libascendc_op29.so`（来源平台：310p；证据等级：tool_observed）。

## 失效边界

- 只适用于“块部分和落在块首行、且以行主序存放的二维平面”。若折叠方向是列（或在 ND/NZ 混合布局上），行跨度不是 `T64`，需按实际 stride 计算。
- `count` 必须 ≤ 一行元素数；本例 `cnt=64` 正好一行，跨行时 `Add` 的连续 64 元素会越界到下一行（本卡 bug 的“副作用”正是这种跨行假加）。
- 未验证：在 `[64,128]` 列主序布局或 `float16` 平面上同样修法是否成立（未验证，推断可迁移，但 stride 常量须替换）。
- 未决项：没有对“块内交织舍入”继续逆向（见同族负结果卡）；本修法只保证索引正确，不保证与 vendor 逐位一致。

## 坏实践

- 用 `LocalTensor[off]` 时把“第几行”当偏移：UB 上 `operator[]` 的单位是元素，不是行；在行主序平面上任何“行号 × 行宽”的换算都不能省。
- 凭 `matched_ratio` 只掉 0.01 就认为“几乎是精度噪声”：本例是实打实的索引 bug，靠 dump 同位置数值才定性。
- 只改一处同形代码（`aq` 或 `lf`）：会产生“一个输出过、另一个不过”的假象，误导后续排查。

## 误诊

- 在修索引之前，先把它当成了“vendor 树形没复刻对”，准备继续枚举树形变体（agent_reported 方向）；实际是自身索引 bug，先看 dump 的绝对数值（`-0.100` vs `-0.058`）能立刻分开“树不对”和“加错了行”。
