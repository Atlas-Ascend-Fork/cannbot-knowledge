---
title: 上板精度失败的二分流程：部署核对、恒等搬运、单算子、离线复现
summary: kernel 能跑但数值错时按固定顺序二分：先注入常数核对部署新鲜，恒等搬运一次上板把 DMA 与计算对半切开，单算子与硬编码子结果逐段缩小，再把递推类算法搬到 python 离线复现，host 上修到误差达标后上板全量回归。
use_when:
  - 白盒 ST 大面积精度失败，输出比期望小 4 到 5 个数量级，符号与分段结构正确
  - 比对报 Mismatch at [0]，got 1.08e-05 而 expected 0.187 一类
  - 改过 tiling 接线、尾块合并等多个方向仍未定位，想系统化收敛
  - 多项式、递推、查表类数值算法在上板环境反复试系数
platforms: [950]
exec_model: [simd]
scope: [kernel, host]
tags: [domain/compute-vector, symptom/precision-mismatch, symptom/wrong-result, mechanism/stale-artifact, technique/bisect, technique/probe, api/Adds, api/Duplicate, api/Muls]
status: stable
sources:
  - cannbot-knowledge@c3d47762cd9482933faf6f1787569cc8cd8891c2:ops/ascendc/runbooks/runtime/precision_bisection_identity_copy_offline_repro.md
---

# 上板精度失败的二分流程：部署核对、恒等搬运、单算子、离线复现

## 适用条件

- 编译通过、能跑、数值错的 kernel，需要把"部署是否新鲜、DMA 搬运是否正确、单条向量指令是否正确、子函数调用链是否正确、数值算法是否正确"逐层分离时使用。
- 在 Ascend950（AIV）与 CANN 9.0.0-beta.2 上按该流程完整闭环（FP32 kernel，14 条白盒 ST 从 12 条失败修到全过），各步判据均实测。其他平台未实测，流程只依赖通用向量 API 与上板探针，按机制推断可迁移。
- 不覆盖编译期错误、性能问题（走 profiling）和依赖时序并发的间歇性故障（探针本身会改变时序）。

## 要点

**先核对部署新鲜度，再动手。** sha256 比对装机 `.o` 与 kernel json 内嵌哈希只能证明安装一致，证明不了源码改动已进构建；向输出注入常数一次上板即可证明端到端新鲜：

```cpp
// DIAGNOSTIC: add 100 to verify build picks up changes
AscendC::Adds(yLocal, yLocal, T(100.0f), c);
```

输出恰好加 100 则部署新鲜；否则先修构建与安装链路，在旧二进制上"修复"只会白费工夫。

**恒等搬运，一次上板把问题空间对半切。** 计算整体替换成把输入拷到输出：

```cpp
AscendC::Duplicate(yLocal, T(0.0f), c);
AscendC::Add(yLocal, yLocal, xLocal, c);
```

got 与输入一致，CopyIn/CopyOut/tiling/多核切分全链正常，故障在计算；不一致则先修搬运。实测恒等搬运 got 0.327972412 与输入一致。

**单算子探针，验证基本向量指令。** 用最短链核对指令语义，如 `Abs` 加 `Muls` 实现 y = |x| * 0.5，got 应为输入绝对值的一半（实测 0.163986206）。

**推进到疑似函数，再硬编码子结果区分两侧。** 部分链路探针把真实计算保留到疑似函数入口：实测经过 ChbevlA 后 got 1.61127889e-06 约等于 0，故障进入该函数。但这一步区分不了"调用方接线错"与"函数内部错"，把被调函数整体替换成返回常数：

```cpp
__aicore__ inline void ChbevlA(
    AscendC::LocalTensor<T>& r, AscendC::LocalTensor<T>& y, uint32_t cnt)
{
    AscendC::Duplicate(r, T(0.05f), cnt);  // Bypass: return a constant
}
```

got 0.0163986217 正好等于 0.328 乘 0.05，调用链正确、函数内部数值错。

**转离线复现，host 上高速迭代。** 递推、多项式、查表类算法可在 python 逐行复刻 kernel 的递推与自变量映射，分段求值。判据是离线复现值与上板 got 逐位一致：实测离线算得 chbevl(-0.25)=3.100409e-06、a*chbevl=1.085143e-05，与上板 `got 1.08514323e-05` 一致，FP32 与 FP64 双精度同值，排除精度模式问题，确认是系数错误。此后在 host 上把算法修到位数（实测拟合误差 7.6e-09），再上板。上板一轮重建加安装的代价远高于 python 一轮，一旦离线复现成功就不再需要上板来定位。

**收尾全量回归。** 每轮 `rm -rf build` 后全量重建运行，消除旧产物干扰，保证判据只反映本轮改动；实测最终 14/14 通过。

**流程顺序不能换。** 每步一个明确判据，任一步失败先在该层修复再继续：部署不新鲜时后续全部无效；搬运不通时计算探针没有意义；没有硬编码子结果时函数级探针会把接线错误判成算法错。数值算法上板前就应准备 host 侧可复现模型，并保持与 kernel 同步演进。

## 验证与边界

- 全部判据在 Ascend950、CANN 9.0.0-beta.2 的 bessel_i1e FP32 kernel 联调中实测：注入常数输出加 100、恒等搬运与输入一致、单算子减半、硬编码子结果得 0.328 倍、离线复现值与上板 got 逐位一致、修复后 14/14 通过。
- 探针依赖测试 checker 从首个失配元素起扫描（失败输出报 `Mismatch at [0]`）；只查单点的 checker 会削弱中间各步的判别力。
- 每次改写 Compute 或子函数会改变 UB 使用布局，对资源刚好够用的 kernel 可能引入或掩盖资源类故障（如 UB 超限的 507035），那类问题另行排查。
- 离线复现只适用于确定性的、可在 host 逐位复现的算法；含硬件相关舍入、tile 边界行为差异的算法只能部分复现。
- 早期未做隔离就把小 4 个量级的输出归因为"值拷贝精度异常、建议寄存器级实现"，被本流程证伪：按步骤走完确认是系数与约定不符。

## 来源与关联

- 来源：precision_bisection_identity_copy_offline_repro.md（`ops/ascendc/runbooks/runtime/`），支持八步二分流程、全部探针代码与实测判据。
- 局部污染层的探针变体见[输出垃圾值的分层探针](garbage-output-layered-probe-chain.md)。
- 部署新鲜度的构建侧成因见[增量构建沿用旧二进制](../../environment/build-and-package/stale-kernel-binary-after-rebuild.md)。
- 打印探针的时序副作用见 [kernel 打印与 dump 的纪律](kernel-printf-discipline.md)。
