---
type: Runbook
title: bf16 zeros 病态慢：empty+清零 kernel
description: 本栈上 bf16 torch.zeros/zero_ 初始化大输出缓冲比自定义向量清零 kernel 慢两个数量级，改为 at::empty
  + AscendC 清零 kernel。
tags:
- task.optimization
- topic.memory
- topic.data_movement
status: stable
sources: []
created_at: '2026-12-11T00:00:00Z'
updated_at: '2026-12-21T11:41:06Z'
platforms:
- 310b
---

# bf16 zeros 病态慢：empty+清零 kernel

## 现象

算子 EmbeddingWithInitialLayernormBackward（embedding + 初始 layernorm 的反向）迁移到 310B 后，host binding 用 `at::zeros` 初始化整个 `[V,H]` bf16 输出缓冲（与参考实现 `torch.zeros` 同角色，只写被索引到的行）。同算子 A/B（同 11 个 perf case、同一对二进制、310B + CANN 8.5.1）显示自研路线只有参考路线的 **~0.2×**；`msprof --quick` 的 case0 同口径也是 ~0.21×。

单独探针（`probe_zero.py`，min-of-3，全部是同一元素数量的大缓冲；参考路线 = 同一缓冲的 torch 内建清零/分配路径，平台 310B + CANN 8.5.1）的相对成本：

```
路线                                  相对 bf16 torch.zeros
torch.zeros(bf16)                     1.00
torch zero_()                         ≈ 1.0   （同慢）
torch fill_(0)  （bf16）               ≈ 1/5
torch.mul(x, 0) （bf16）               ≈ 1/105
torch.zeros(fp32)  （同元素数量）      ≈ 1/110
自定义 AscendC 清零 kernel             ≈ 1/210
at::empty                              ≈ 1/42000
```

即 bf16 `zeros` ≈ 自定义清零 kernel 的 **210×**、同 size fp32 `zeros` 的 **110×**；`zero_()` 与 `zeros` 同慢，`fill_(0)` 居中，`torch.mul(x,0)` 与 fp32 `fill` 相当，而 `at::empty` 本身几乎不花时间。慢点不在分配、也不在"写整块缓冲"，而在 bf16 零初始化的 host 路径。

代码状态（`torch_binding.cpp`，修复前）：

```cpp
at::Tensor out_embed = at::zeros({ELB_VOCAB, H}, grad_output.options());
auto stream = c10_npu::getCurrentNPUStream().stream();
uint32_t ret = aclrtlaunch_embed_ln_bwd_prep(1, stream, ...);
```

## 适用场景

- 工程形态：torch-extension raw-launch（`ascendc_library` 静态库 + `TORCH_LIBRARY_FRAGMENT`），MemBase（dav_m300 / DAV_3002）；kernel 里用 `TPipe`/`TBuf`/`Duplicate`/`DataCopy`。
- 平台：310B（Ascend310B1，dav-m300），CANN 8.5.1，编译机 = 设备机。
- 粒度：binding 分配处 + 一个独立 kernel；适用于任何"先整块清零、随后只写部分行"的算子（embedding/scatter-index/index_add 类），尤其是 bf16 大输出。
- 路线优先级：`recommended_fastpath` = `at::empty` + device 清零 kernel；`safety_fallback` = `at::zeros`（慢但正确）；`banned` = 指望 `zero_()`/`fill_(0)` 改善（同慢或仅小幅）。
- 不适用：缓冲只有几 MB 时清零 kernel 的 launch/同步开销占比会变大，直接用 `at::zeros`；算子本来就要写满整个输出时也无需清零。

## 根因

在本 CANN/torch_npu 栈上，bf16 的 `torch.zeros` 走了一条比设备向量写慢两个数量级的 host 初始化路径，而 `at::empty` 只做分配、把"写零"交给一个自研向量 kernel 后该成本消失。

推导：交付契约要求 `[V,H]` bf16 输出整块存在且未映射行为 0。参考实现用 `zeros` 建该缓冲；本栈该路径实测在秒级，而同元素 fp32 zeros 的成本远低于该路径、`at::empty` 只做分配，所以时延几乎全部来自 bf16 zeros 这条 host 初始化路径（A/B 0.20× 与之吻合）。把写零改成一个"4 个 block，每块 `Duplicate(int16 0)` 到 UB 再连续 `DataCopy` 到 GM"的 kernel 后，变成纯带宽操作，降到几十毫秒量级。

## 解决配方

修复前（`torch_binding.cpp`）：

```cpp
at::Tensor scratch = at::empty({3 * tpad}, int32_opts);
at::Tensor out_embed = at::zeros({ELB_VOCAB, H}, grad_output.options());
at::Tensor out_norm = at::empty({H}, grad_output.options());

auto stream = c10_npu::getCurrentNPUStream().stream();
uint32_t ret = aclrtlaunch_embed_ln_bwd_prep(1, stream, ...);
```

修复后：

```cpp
at::Tensor out_embed = at::empty({ELB_VOCAB, H}, grad_output.options());
at::Tensor out_norm = at::empty({H}, grad_output.options());

auto stream = c10_npu::getCurrentNPUStream().stream();
// device-side buffer clear (at::zeros on large bf16 measured pathological here)
LaunchClear(gm(out_embed),
            static_cast<uint64_t>(ELB_VOCAB) * static_cast<uint64_t>(H), stream);
uint32_t ret = aclrtlaunch_embed_ln_bwd_prep(1, stream, ...);
```

```cpp
void LaunchClear(void* out, uint64_t total, void* stream)
{
    constexpr uint32_t clear_bd = 4;
    constexpr uint32_t chunk = 16384;   // bf16 elems per DataCopy (32KB)
    uint32_t ret = aclrtlaunch_embed_ln_bwd_clear(clear_bd, stream, out,
                                                  static_cast<uint32_t>(total), chunk);
    TORCH_CHECK(ret == 0, "embed_ln_bwd clear kernel launch failed: ", ret);
}
```

```cpp
constexpr uint32_t ELB_CLR_CHUNK = 16384;   // 32KB per DataCopy

extern "C" __global__ __aicore__ void embed_ln_bwd_clear(
    GM_ADDR out, uint32_t total, uint32_t chunk)
{
    uint32_t blocks = GetBlockNum();
    uint32_t blk = GetBlockIdx();
    uint64_t n = total;
    uint64_t per = (n + blocks - 1) / blocks;
    per = (per + chunk - 1) / chunk * chunk;
    uint64_t start = static_cast<uint64_t>(blk) * per;
    if (start >= n) { return; }
    uint64_t end = start + per;
    if (end > n) { end = n; }
    TPipe pipe;
    TBuf<TPosition::VECCALC> b;
    pipe.InitBuffer(b, chunk * static_cast<uint32_t>(sizeof(bfloat16_t)));
    GlobalTensor<bfloat16_t> g;
    g.SetGlobalBuffer(reinterpret_cast<__gm__ bfloat16_t*>(out), n);
    LocalTensor<bfloat16_t> z = b.Get<bfloat16_t>();
    Duplicate(z.ReinterpretCast<int16_t>(), static_cast<int16_t>(0), static_cast<int32_t>(chunk));
    SetFlag<HardEvent::V_MTE3>(0);
    WaitFlag<HardEvent::V_MTE3>(0);
    for (uint64_t off = start; off < end; off += chunk) {
        uint32_t cur = static_cast<uint32_t>((end - off < chunk) ? (end - off) : chunk);
        DataCopy(g[off], z, cur);
    }
}
```

## 设计决策

- 清零与"写映射行"分成两件事：清零对所有行是同一操作，用连续 1D `DataCopy` 写（310B 上 2D 跨步 `blockCount>=2` 有已知风险），避免 2D 写；rep 表只用于挑行写。
- 清零 kernel 固定 4 个 block：整块写是带宽受限，块数再多只增加 per-block 启动与重复 prologue（与 blockDim 扫描结论一致）。
- 零值用 `ReinterpretCast<int16_t>` 的 `Duplicate`：bf16 的 +0.0 位型是全 0。dav-m300 的 CANN 8.5.1 实现头未特化 `Duplicate<bfloat16_t>`（count 版本落到通用模板的运行时 `ASCENDC_ASSERT(false)`），见 [PB-108 的 310B 补充实证](../compilation/pb_108_duplicate_uint8_t_is_rejected_on_dav_m200_sdk_dt.md)；官方文档的类型表已含 `bfloat16_t`（[Duplicate API 卡](../../apis/simd_api/basic_api/memory_vector_compute/data_padding/duplicate.md)），以实装头为准。
- 该清零属于"缓冲初始化"而不是计算委托：index_add 的分组、fp32 累加、bf16 降转都在自研 kernel 内完成，报告中明确写了边界理由。

## 系统信息

- 平台 310B / Ascend310B1 / dav-m300（DAV_3002）；CANN 8.5.1（`/usr/local/Ascend/cann-8.5.1/set_env.sh`）。
- 构建：cmake + `ascendc_library`，`SOC_VERSION=Ascend310B1`，`TMPDIR` 指到大盘，`cmake --build -j4`。
- 运行：设备锁 `with_devlock.sh` 独占；探针单进程、每个测量取 3 次最小值。

## 验证信号

> 来源：2026-12-10~11 于 Ascend310B1（DAV_3002 / CANN 8.5.1）进行的算子跨代下移植开发会话的轨迹快照（证据等级沿用下文各条）；以下为本次会话中实测到的信号。

- probe 同缓冲三方（min-of-3，来源平台：310b；证据等级：tool_observed）：bf16 zeros ≈ 210× 自定义清零 kernel；同元素 fp32 zeros ≈ bf16 zeros / 110；`at::empty` ≈ 清零 kernel / 200；`zero_()` 与 zeros 同级、`fill_(0)` 居中。
- 修后清零 kernel 结果全零校验 True（`clear_kernel_check_zero`）。来源平台：310b；证据等级：tool_observed
- 同算子 A/B（同 11 case、同一对二进制、310b/CANN 8.5.1）设备墙钟比值由 ~0.2× 升到 ~50×；msprof `Task_Duration` 11 case 几何平均与 A/B 同数量级。来源平台：310b；证据等级：tool_observed
- 修后 11/11 perf case 全部有效采集，精度回归 75/75 PASS。来源平台：310b；证据等级：tool_observed

## 失效边界

- 未决项：**先复现并把 bf16 zeros 慢两个数量级追到 CANN/torch_npu 实现层**（选了哪个 fill kernel、是否涉及 host 侧同步/拷贝）。本卡只闭环到"路径慢、换路线有效"。
- 清零正确性依赖 bf16 的 +0.0 位型为全 0；只写 0，不涉及 -0.0/NaN 语义。
- 若输出 dtype 改 fp32，`at::zeros` 自身额外开销只剩约 1/100，本配方收益大幅缩小。
- 清零是额外一遍整块写；若算子能保证写满整个输出（没有未映射行），应直接去掉清零。

## 坏实践

- 一开始把 512MB bf16 的初始化塞在每次调用里，且没有单独度量该路径，导致 A/B 只有 0.2× 时先怀疑 kernel 分区/索引逻辑，浪费了诊断时间。
- 中途把"perf 未达标"归因为共享主机争用；直到三方探针给出同缓冲不同路线的数字才定位到固定成本。

## 误诊

- 曾怀疑参考实现的 fp32 `zeros`（1GB）是主成本；实测 fp32 zeros 的成本远低于 bf16 路径，成本在 bf16 路径。

