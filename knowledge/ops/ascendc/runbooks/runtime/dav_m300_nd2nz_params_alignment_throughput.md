---
type: "Runbook"
title: "dav-m300 DMA 参数边界：Nd2Nz 与 rightPadding"
description: "dav-m300 GM→L1 硬件 Nd2Nz 的行距 32B 对齐/K≤65535/不补零与吞吐实测；以及 DataCopyPad rightPadding 安全上界 ≤8 个元素（pad=12 失败、pad=8 通过），给出参数构造、判别与守门代码。"
tags: [task.implementation, task.debugging, topic.data_movement, topic.data_movement.layout_transform, topic.alignment, topic.programming_model.execution_unit.cube]
status: stable
sources: []
created_at: '2026-12-22T04:06:26Z'
updated_at: '2026-12-22T12:45:04Z'
platforms: ["310b"]
---

# dav-m300 DMA 参数边界：Nd2Nz 与 rightPadding

## 现象

在 Ascend310B1（dav-m300 / DAV_3002，CANN 8.5.1，单 AI 核 raw-launch）上适配 fp32 GEMM 类算子时，早期探针曾记录「板上 Nd2Nz 数据搬运不可用（输出全零或排布不对）」，于是第一版路线把每个操作数先经 UB 暂存、再用 32 B 条带拷贝写 L1；实测画像里 mac 只占 13.8%，mte2 33.8% + mte3 52.6%，三段几乎串行。协调者随后用独立探针 `cube_probe/nd2nz` 重新测量 `DataCopy(L1, GM, Nd2NzParams)`：

- 探针 `ndz_kernel.h` 有 mode 0（Nd2Nz 直通流水）、mode 1（v31 的 staged 路线对照）、mode 15/16（只搬一个操作数的循环）、mode 2/10/13（解码/单次搬运检查）。13 种 tile 形状下 mode 0 与 golden 的 matched 均为 1.000000。
- 当 B 的 N=8（行距 8×2 B=16 B）时，aicore 直接异常 `retCode=0x26`；当 M=8（nValue 不是 16 的倍数）时，pad 行 `rows>=M zero 0.00`，既不是零也不是未写，说明硬件不会补零而是读到了后面的数据。
- 同一步骤（128×128×256）里 Nd2Nz 直通耗时约为 staged 路线的 0.29 倍；M=8、N=128 时约为 0.26 倍（约 3.88× 快）。

### 补充案例：rightPadding 安全上界 ≤8 — MTE 非法配置

在 Ascend310B1（dav-m300）上给环形路线的宽 N 分支新增「tile mode」：按 64 行一块用跨步 `DataCopyPad` 把 fp32 B 的列片读进 UB（行距 `N`，行内 `na` 列，右补零到 128 列）再做向量拆分。前 8 个 N%16==0 的宽度形状（N=640/512/384 及 K 尾）全过；第 9 个形状 `off:88,512,264,11`（N=264，`%16=8`，尾 tile `na=8`）在首遍/次遍都报：

```
The extend info: errcode:(0, 0x10000000000000, 0) errorStr: The instruction configuration of MTE is illegal. fixp_error0 info: 0x3f8be, fixp_error1 info: 0xe3, ...
Kernel task happen error, retCode=0x26, [aicore exception]
fault kernel_name=gmm_v7_f32_15
RuntimeError: ACL stream synchronize failed, error code:507015
```

（日志节选；RuntimeError 行为该次运行的 stream 同步报错原文。）

其中 dump 的 `mte error info: 0xe30003f8be`（另一例 `0xe30003f8cf`）。触发点对应尾 tile 的 `DataCopyPad` 右补零参数 `pad = 128 - na = 120` 个 float。

## 适用场景

- 工程形态：kernel 直调（torch-extension raw launch，单核 `blockDim=1`），手动计算 L1/L0 布局的裸 cube 管线。
- API 路径：`DataCopy(L1Tensor, GMTensor, Nd2NzParams)`（GM→L1 硬件 ND→NZ，CANN 8.5.1 dav-m300 头文件 `impl/basic_api/dav_m300/kernel_operator_data_copy_impl.h` 的 `copy_gm_to_cbuf_multi_nd2nz_b16`）。参数：`Nd2NzParams(ndNum=1, nValue=行数, dValue=列数, srcNdMatrixStride=0, srcDValue=GM 行距(元素), dstNzC0Stride=Ceil16(行数), dstNzNStride=1, dstNzMatrixStride=0)`，产出 L1 `[列/16][行数][16]`。
- 验证过的平台与 CANN 版本：`310b`（Ascend310B1 / dav-m300 / DAV_3002）+ CANN 8.5.1。
- 适用粒度：`operator_family`（dav-m300 裸 cube 算子的 GM→L1 搬运路径）。
- 路线优先级：`recommended_fastpath`（对齐形状直接走硬件 Nd2Nz；不对齐形状保留 UB 暂存/打包回退）。
- 明确不适用 / 未验证场景：行距不是 32 B 整数倍的形状（A 要 K%16==0，B 要 N%16==0）；K>65535；行数不是 16 倍数且调用方会写回 pad 行；dav-m200（310P 上该 API 是软件模拟，本次开发未验证，不可直接迁移）。

### 补充案例：rightPadding 安全上界 ≤8 — MTE 非法配置

- 工程形态：torch raw-launch AscendC kernel 直调；单 AI 核（`blockDim=1`）；`dav-m300` / CANN 8.5.1。
- API 路径：`DataCopyPad(LocalTensor<T> dst, GlobalTensor<T> src, DataCopyExtParams{blockCount, blockLen, srcStride, dstStride, ...}, DataCopyPadExtParams<T>{isPad, leftPadding, rightPadding, paddingValue})`，GM→UB 方向。
- 验证过的平台与 CANN 版本：Ascend310B1 / dav-m300 + CANN 8.5.1。
- 适用粒度：`platform_wide`（所有在该核上用 `DataCopyPadExtParams::rightPadding` 做非 32 B 对齐右补零的搬运）。
- 路线优先级：`recommended_fastpath`（配合宽度 guard 的 `DataCopyPad` 路径；不满足 guard 的形状回退到其它路线，属于安全边界）。
- 不适用/未验证场景：UB→GM 方向的 `DataCopyPad` 右补零未测试；half 类型下 `rightPadding` 的单位是元素（与 float 相同声明为 `uint8_t`），本卡只在 float 输入上实测；其它 CANN 版本的上限未验证。

## 根因

Nd2Nz 在 dav-m300 上是硬件 intrinsic，不是软件模拟；它的参数与数据几何有以下硬约束，全部来自板上探针与头文件对照：

1. **行距必须 32 字节对齐**：`srcDValue`（GM 行距，元素）乘元素字节数必须是 32 的整数倍，源地址也要 32 B 对齐。对 half 操作数：A 的 K 决定行距，故 A 要 `K % 16 == 0`（K×2 B % 32 B == 0）；B 的 N 决定行距，故 B 要 `N % 16 == 0`。N=8 时行距 8×2=16 B，不满足 32 B，硬件报 aicore 0x26（ADDR_MISALIGN）。
2. **`srcDValue` 是 uint16**：CANN 8.5.1 结构体里该字段为 uint16，所以 A 的整行 pitch 最多 65535 个元素（K≤65535）；超过时必须走打包布局（打包后行距变成 KC/NB，与原始 K/N 无关）或 staged 路线。
3. **不补零**：`nValue`（行数）不是 16 的倍数时，硬件按 tile 的 16 行粒度搬运，行 `>=nValue` 的 pad 区是垃圾/后续内存数据，不是零。因此要么在 UB 里把行补零到 `Ceil16(ma)` 后再搬，要么保证 Fixpipe 只写回真实行数（`mSize=ma`、`srcStride=Ceil16(ma)`）。
4. **目标布局**：`nValue=rows, dValue=cols, dstNzC0Stride=Ceil16(rows)` 得到 L1 `[cols/16][rows][16]`，与手工条带布局（A `[K/16][MB][16]`、B 条带 `[N/16][KC][16]`）一致，可直接接 `LoadData`。
5. **带宽取决于 tile 在内存里是否连续**：64 KB 连续 tile 约 37–42 GB/s；按行跨步读（128 行×512 B、行距 18 KB）只有约 14 GB/s；行距 1–2 KB 时约 25–26 GB/s。所以 fp32 高位/低位平面应按 tile 打包，让每个 tile 连续。

### 补充案例：rightPadding 安全上界 ≤8 — MTE 非法配置

`DataCopyPadExtParams<T>` 的 `rightPadding` 字段类型是 `uint8_t`，单位是**元素**（`kernel_struct_data_copy.h` 中声明为 `uint8_t rightPadding = 0;`；搬运指令 `copy_gm_to_ubuf_align` 接收该值）。硬件对 `rightPadding` 有上限：在本机实测

- `rightPadding = 120` 个 float（480 B）→ `MTE is illegal`；
- 把 tile 宽度改成 `Wt = Ceil16(na)` 后，最大 pad 变为 15 个 float（60 B），多数尾 tile 通过，但 `pad = 12`（N=164：按宽 128 分片后尾片 `na=36`，`Wt=Ceil16(36)=48`，`pad=12`；等价于单 tile `Ceil16(164)-164=12`）仍报 `MTE is illegal`（`mte error info: 0xe30003f8cf`）；
- `pad ≤ 8` 的尾 tile（N=264/328/336 等 `N % 8 == 0` 的形状，pad 只会是 0 或 8）全部通过。

即该核上 `DataCopyPad` 的 `rightPadding` 安全上界是 **≤8 个元素**（对 `float` 即 ≤32 B；实测 pad=12 失败、pad=8 通过，精确门限在 (8,12] 内，9–11 未测），而不是 `uint8_t` 字段能表达的 255。

## 判别方法

### 补充案例：rightPadding 安全上界 ≤8 — MTE 非法配置

1. 从 dump 取 `errorStr`：`The instruction configuration of MTE is illegal`（`mte error info` 形如 `0xe30003f8be`）⇒ 优先查 `DataCopyPad` 参数是否超出硬件字段位宽/上限，而不是地址越界或同步问题。
2. 按尾 tile 算会被传入的 `rightPadding`：`pad = W - na`（W 为 UB 侧行宽）。若 `pad` 大于 8（float 元素），就是候选。
3. 做边界探针：把 `pad` 按 `na` 调整（如 N=264→pad=120、N=164→pad=12），观察 `0x3f8be`→`0x3f8cf` 仍失败，而 `pad ∈ {0,8}` 通过 ⇒ 取 ≤8 为安全上界（9–11 未测）；再按此收紧形状 guard 验证全通过。

## 解决配方

1. **判定形状能否走 Nd2Nz**：
   - A 可直通：`K % 16 == 0` 且 `K <= 65535` 且行数 `ma % 16 == 0`（或先在 UB 补零到 Ceil16）。
   - B 可直通：`N % 16 == 0`（打包后行距为打包宽度 KC/NB，不受原始 N 限制）。
   - 任一侧不满足：该操作数走 UB 暂存 + 条带写 L1，或先打包成连续平面（`srcDValue = 打包宽度`）。
2. **配置参数**（与探针同构，见完整代码）：A：`Nd2NzParams(1, ma, kw, 0, K, MB, 1, 0)`（plain 平面行距 K；打包平面行距 KC 或 MB）；B：`Nd2NzParams(1, kw, ng*16, 0, NB, kw, 1, 0)`（打包平面行距 NB，按 `ng` 列组）。
3. **同步**：MTE2 负责 Nd2Nz，落地后用 `MTE2_MTE1` 给 `LoadData`（MTE1）；L1 双缓冲槽用 `MTE1_MTE2` 归还。Nd2Nz 与 L0/L0C 计算走令牌而非 `PIPE_ALL`。
4. **行尾/pad 处理**：先在 UB 把 A 的行补零到 `Ceil16(ma)` 再搬，或让 Fixpipe 的 `mOut=ma` 丢弃 pad 行；B 的列尾由打包时的零填充或 `ng*16` 列保证。

### 补充案例：rightPadding 安全上界 ≤8 — MTE 非法配置

三步修复（均在 `gmm_kernel_v5.h` 与 `torch_binding.cpp`）：

1. `TilePackTok` 把 tile 宽度参数化：`Run(..., int32_t na, int32_t W, int32_t klen, ...)`，`pad = W - na` 不再固定用 128；打包写回 `plane` 偏移也按 `tileWtM` 计算（`PackTile` / `ZeroHaloTile` 同步）。
2. 调用侧每个尾 tile 取 `W = BMM::BMMCeil16(na)`（`tileWtM = BMM::BMMCeil16(tileNaM)`），使 `rightPadding ∈ [0, 15]`，且尾 tile 的槽宽度相应缩小。
3. 形状 guard 的宽 N 分支加 `N % 8 == 0`（生产契约宽 N 形状的尾 tile pad 只会是 0 或 8）：

```cpp
    const bool ringOK = (s.mode == 0 && !skinny &&
                         ((s.N <= 128 && s.N % 16 == 0) ||
                          (s.N > 128 && s.N <= 1664 && static_cast<int64_t>(s.rows) <= 32LL * s.G)) &&
                         s.K >= 256 && static_cast<int64_t>(s.rows) * s.N > 1024);
```

```cpp
    const bool ringOK = (s.mode == 0 && !skinny &&
                         ((s.N <= 128 && s.N % 16 == 0) ||
                          (s.N > 128 && s.N <= 1664 && s.N % 8 == 0 &&
                           static_cast<int64_t>(s.rows) <= 32LL * s.G)) &&
                         s.K >= 256 && static_cast<int64_t>(s.rows) * s.N > 1024);
```

## 设计决策

- **为什么用 Nd2Nz 而不是继续 UB 暂存**：staged 路线每字节要 GM→UB→L1 两遍搬运且串行（staged 步骤耗时是 Nd2Nz 的约 3.8 倍），而 Nd2Nz 一步直通；本次开发的 v4/v5/p64/p64d/tiny 全部以 Nd2Nz 为主路径。
- **为什么允许 K/N 不对齐回退**：不满足 32 B 对齐时硬件直接 0x26，不补零；回退到 UB 暂存或打包是唯一安全选项，不是性能取舍。
- **为什么打包平面**：把跨步的 fp32 高/低位平面按 tile 打成连续布局，Nd2Nz 的 DRAM 读速从约 14 GB/s 提升到约 37 GB/s（2.6×），代价是打包 pass 本身的读写。
- **被放弃的做法**：早期探针的「Nd2Nz 不可用」结论被证伪（见误诊）；在 UB→L1 上找硬件 ND→NZ 也不成立——官方 `CopyND2NZ(L1, UB)` 在非 5102 芯片上只是 32 B 条带拷贝的封装。

### 补充案例：rightPadding 安全上界 ≤8 — MTE 非法配置

- 用 `W = Ceil16(na)` 把每 tile 宽度收紧到 16 的倍数：既让 `rightPadding` 降到 ≤15，也让尾 tile 的环槽宽度/拆分量变小，不浪费带宽；环槽容量仍按最大 `2·KC·128 halves` 分配，布局不变。
- 保留 `N % 8 == 0` guard 而不是继续压低 `W`：要把 pad 降到 ≤8，对 `N % 8 == 4` 这类形状需把 `W` 变成 8 的倍数（`Ceil8(na)`），但这会破坏 16 行的 Nd2Nz/C0 分形布局；代价大于收益，且合同的宽 N 形状全部 `N % 8 == 0`。
- 备选路线（被否决）：不用 `DataCopyPad` rightPadding，改为先按 `na` 读、再用向量 `Duplicate` 在 UB 补零——会多一次向量 pass 和同步，且对尾 tile 收益低。

## 系统信息

- 平台：Ascend310B1 / dav-m300 / DAV_3002，CANN 8.5.1，板 90，单 AI 核，raw launch。
- 探针目录：`cube_probe/nd2nz/`：`kernel/ndz_kernel.h`（mode 0/1/2/10/13/15/16）、`ndz_test.py`（multi/copies/walks 驱动，`cyc` 用 `GetSystemCycle`，47.7 ticks 标定）。
- 被后续算子引用的实现：`2_GroupedMatmul/kernel/gmm_kernel_v4.h`、`gmm_kernel_v5.h`、`2_GroupedMatmul_e/kernel/gmm_kernel_p64.h` 等。

### 补充案例：rightPadding 安全上界 ≤8 — MTE 非法配置

- 平台：Ascend310B1 / dav-m300，CANN 8.5.1，1 AI 核；UB 253,952 B。
- 相关文件：`kernel/gmm_kernel_v5.h`（`TilePackTok`、`PackTile`、`ZeroHaloTile`）、`torch_binding.cpp`（`ringOK` guard）、`dev_check.py`。
- 相关头文件：CANN `asc/include/basic_api/kernel_struct_data_copy.h`（`DataCopyPadParams::rightPadding` 为 `uint8_t`）、`asc/impl/basic_api/utils/kernel_check_data_copy_overflow.h`（`paddingSize = (leftPadding + rightPadding) * sizeof(T)`）。
- 复现/验证工具：`probe_s6e.py`、`run_grid2_s6g.sh`（26 例形状网格，一例两遍比对）、`probe_wall.py`。

## 完整代码

探针侧的参数构造（verbatim，`cube_probe/nd2nz/kernel/ndz_kernel.h`）：

```cpp
struct NzP {
    int32_t n = 0;    // nValue: rows of the ND matrix
    int32_t d = 0;    // dValue: columns of the ND matrix
    int32_t sd = 0;   // srcDValue: GM row pitch in elements
    int32_t c0 = 0;   // dstNzC0Stride
    int32_t ns = 0;   // dstNzNStride
};

__aicore__ inline Nd2NzParams MkNz(const NzP& p)
{
    Nd2NzParams q;
    q.ndNum = 1;
    q.nValue = static_cast<uint16_t>(p.n);
    q.dValue = static_cast<uint16_t>(p.d);
    q.srcNdMatrixStride = 0;
    q.srcDValue = static_cast<uint16_t>(p.sd);
    q.dstNzC0Stride = static_cast<uint16_t>(p.c0);
    q.dstNzNStride = static_cast<uint16_t>(p.ns);
    q.dstNzMatrixStride = 0;
    return q;
}
```

只搬一个操作数的循环（verbatim，探针 mode 15/16）：

```cpp
    if (mode == 15 || mode == 16) {
        // ---- copy-only loop: Nd2Nz of A (15) or of B (16) into the alternating L1 buffer ----
        const NzP p = (mode == 15) ? pa : pb;
        const int32_t strideElems = (mode == 15) ? MB * KC : NB * KC;
        PipeBarrier<PIPE_ALL>();
        cyc0 = GetSystemCycle();
        for (int32_t it = 0; it < iters; ++it) {
            if (it >= 1) {
                WaitFlag<HardEvent::MTE1_MTE2>(evFree[0]);   // the previous copy was consumed
            }
            if (mode == 15) {
                DataCopy(aL1s[(it & 1) * strideElems], aGm, MkNz(p));
            } else {
                DataCopy(bL1s[(it & 1) * strideElems], bGm, MkNz(p));
            }
            SetFlag<HardEvent::MTE2_MTE1>(evM21[0]);
            WaitFlag<HardEvent::MTE2_MTE1>(evM21[0]);
            SetFlag<HardEvent::MTE1_MTE2>(evFree[0]);
        }
        WaitFlag<HardEvent::MTE1_MTE2>(evFree[0]);   // drain the last token
        PipeBarrier<PIPE_ALL>();
        cycGm.SetValue(0, static_cast<uint32_t>(cyc0));
        cycGm.SetValue(1, static_cast<uint32_t>(GetSystemCycle()));
        return;
    }
```

真实算子里的调用形态示例（取自已交付 `2_GroupedMatmul_e/kernel/gmm_kernel_p64.h` 的 A 环读回；非本卡角色锚点的机制 artifact）：

```cpp
                DataCopy(aHiL1, ringGm[hiOff],
                         Nd2NzParams(1, static_cast<uint16_t>(mg), static_cast<uint16_t>(K), 0,
                                     static_cast<uint16_t>(K), static_cast<uint16_t>(MB), 1, 0));
                DataCopy(aLoL1, ringGm[loOff],
                         Nd2NzParams(1, static_cast<uint16_t>(mg), static_cast<uint16_t>(K), 0,
                                     static_cast<uint16_t>(K), static_cast<uint16_t>(MB), 1, 0));
```

### 补充案例：rightPadding 安全上界 ≤8 — MTE 非法配置

`TilePackTok` 完整类。修复前（verbatim，固定 `W = 128`，尾 tile `pad = 128 - na` 可达 120）：

```cpp
// Tile packer for the wide-N tile mode: reads a [klen rows x na cols] column slice of fp32 B with row
// pitch rowPitch (rows strided), zero-pads each row to W=128 columns, splits with VecSplitFused and
// writes contiguous [klen][128] hi/lo planes (row-major, row pitch 128 halves = 256 B = 32 B aligned).
// Row chunks of R=64 rows (8192 elements per chunk, same footprint/UB as SplitF32Tok); the same double
// buffer token chain (MTE2_V / V_MTE2 / V_MTE3 / MTE3_V). Caller handles the K%16 halo rows.
class TilePackTok {
public:
    static constexpr int32_t R = 64;
    static constexpr int32_t W = 128;

    __aicore__ inline void Init(TPipe& pipe,
                                TBuf<TPosition::VECCALC>& bx0, TBuf<TPosition::VECCALC>& bx1,
                                TBuf<TPosition::VECCALC>& bh0, TBuf<TPosition::VECCALC>& bh1,
                                TBuf<TPosition::VECCALC>& bl0, TBuf<TPosition::VECCALC>& bl1)
    {
        x_[0] = bx0.Get<float>();
        x_[1] = bx1.Get<float>();
        h_[0] = bh0.Get<half>();
        h_[1] = bh1.Get<half>();
        l_[0] = bl0.Get<half>();
        l_[1] = bl1.Get<half>();
        rd_[0] = pipe.AllocEventID<HardEvent::MTE2_V>();
        rd_[1] = pipe.AllocEventID<HardEvent::MTE2_V>();
        xf_[0] = pipe.AllocEventID<HardEvent::V_MTE2>();
        xf_[1] = pipe.AllocEventID<HardEvent::V_MTE2>();
        vw_[0] = pipe.AllocEventID<HardEvent::V_MTE3>();
        vw_[1] = pipe.AllocEventID<HardEvent::V_MTE3>();
        wd_[0] = pipe.AllocEventID<HardEvent::MTE3_V>();
        wd_[1] = pipe.AllocEventID<HardEvent::MTE3_V>();
        xUsed_[0] = xUsed_[1] = false;
        hlUsed_[0] = hlUsed_[1] = false;
        seq_ = 0;
    }

    __aicore__ inline void Run(GM_ADDR srcBase, int32_t rowPitch, int32_t col0, int32_t na,
                               int32_t klen, GM_ADDR hi, GM_ADDR lo,
                               bool waitSlotFree, TEventID evSlotFree,
                               bool setDone, TEventID evDone)
    {
        GlobalTensor<float> xGm;
        xGm.SetGlobalBuffer(reinterpret_cast<__gm__ float*>(srcBase));
        GlobalTensor<half> hiGm, loGm;
        hiGm.SetGlobalBuffer(reinterpret_cast<__gm__ half*>(hi));
        loGm.SetGlobalBuffer(reinterpret_cast<__gm__ half*>(lo));
        const int32_t pad = W - na;
        bool first = true;
        for (int32_t r0 = 0; r0 < klen; r0 += R) {
            const int32_t nr = BMM::BMMin(R, klen - r0);
            const int32_t q = seq_ & 1;
            ++seq_;
            if (xUsed_[q]) {
                WaitFlag<HardEvent::V_MTE2>(xf_[q]);
            }
            const int64_t srcOff = static_cast<int64_t>(r0) * rowPitch + col0;
            DataCopyPad(x_[q], xGm[srcOff],
                        DataCopyExtParams{static_cast<uint16_t>(nr),
                                          static_cast<uint32_t>(na * 4),
                                          static_cast<uint32_t>((rowPitch - na) * 4),
                                          0, 0},
                        DataCopyPadExtParams<float>{pad > 0, 0, static_cast<uint8_t>(pad), 0.0f});
            SetFlag<HardEvent::MTE2_V>(rd_[q]);
            WaitFlag<HardEvent::MTE2_V>(rd_[q]);
            if (hlUsed_[q]) {
                WaitFlag<HardEvent::MTE3_V>(wd_[q]);
            }
            SplitF32Tok::VecSplitFused(x_[q], h_[q], l_[q], nr * W);
            SetFlag<HardEvent::V_MTE2>(xf_[q]);
            xUsed_[q] = true;
            SetFlag<HardEvent::V_MTE3>(vw_[q]);
            WaitFlag<HardEvent::V_MTE3>(vw_[q]);
            if (first && waitSlotFree) {
                WaitFlag<HardEvent::MTE2_MTE3>(evSlotFree);
            }
            first = false;
            const int64_t dstOff = static_cast<int64_t>(r0) * W;
            DataCopyPad(hiGm[dstOff], h_[q], DataCopyExtParams{1, static_cast<uint32_t>(nr * W * 2), 0, 0, 0});
            DataCopyPad(loGm[dstOff], l_[q], DataCopyExtParams{1, static_cast<uint32_t>(nr * W * 2), 0, 0, 0});
            SetFlag<HardEvent::MTE3_V>(wd_[q]);
            hlUsed_[q] = true;
        }
        if (setDone) {
            SetFlag<HardEvent::MTE3_MTE2>(evDone);
        }
    }

    __aicore__ inline void Drain()
    {
        if (xUsed_[0]) { WaitFlag<HardEvent::V_MTE2>(xf_[0]); xUsed_[0] = false; }
        if (xUsed_[1]) { WaitFlag<HardEvent::V_MTE2>(xf_[1]); xUsed_[1] = false; }
        if (hlUsed_[0]) { WaitFlag<HardEvent::MTE3_V>(wd_[0]); hlUsed_[0] = false; }
        if (hlUsed_[1]) { WaitFlag<HardEvent::MTE3_V>(wd_[1]); hlUsed_[1] = false; }
    }

private:
    LocalTensor<float> x_[2];
    LocalTensor<half> h_[2], l_[2];
    TEventID rd_[2], xf_[2], vw_[2], wd_[2];
    bool xUsed_[2] = {false, false};
    bool hlUsed_[2] = {false, false};
    int32_t seq_ = 0;
};
```

修复后（verbatim，`W` 由调用侧按尾 tile `Ceil16(na)` 传入，`pad ∈ [0,15]`；末尾三个未改动字段按 before 补回，`48342` 输出止于成员声明）：

```cpp
// Tile packer for the wide-N tile mode: reads a [klen rows x na cols] column slice of fp32 B with row
// pitch rowPitch (rows strided), zero-pads each row to W=128 columns, splits with VecSplitFused and
// writes contiguous [klen][128] hi/lo planes (row-major, row pitch 128 halves = 256 B = 32 B aligned).
// Row chunks of R=64 rows (8192 elements per chunk, same footprint/UB as SplitF32Tok); the same double
// buffer token chain (MTE2_V / V_MTE2 / V_MTE3 / MTE3_V). Caller handles the K%16 halo rows.
class TilePackTok {
public:
    static constexpr int32_t R = 64;

    __aicore__ inline void Init(TPipe& pipe,
                                TBuf<TPosition::VECCALC>& bx0, TBuf<TPosition::VECCALC>& bx1,
                                TBuf<TPosition::VECCALC>& bh0, TBuf<TPosition::VECCALC>& bh1,
                                TBuf<TPosition::VECCALC>& bl0, TBuf<TPosition::VECCALC>& bl1)
    {
        x_[0] = bx0.Get<float>();
        x_[1] = bx1.Get<float>();
        h_[0] = bh0.Get<half>();
        h_[1] = bh1.Get<half>();
        l_[0] = bl0.Get<half>();
        l_[1] = bl1.Get<half>();
        rd_[0] = pipe.AllocEventID<HardEvent::MTE2_V>();
        rd_[1] = pipe.AllocEventID<HardEvent::MTE2_V>();
        xf_[0] = pipe.AllocEventID<HardEvent::V_MTE2>();
        xf_[1] = pipe.AllocEventID<HardEvent::V_MTE2>();
        vw_[0] = pipe.AllocEventID<HardEvent::V_MTE3>();
        vw_[1] = pipe.AllocEventID<HardEvent::V_MTE3>();
        wd_[0] = pipe.AllocEventID<HardEvent::MTE3_V>();
        wd_[1] = pipe.AllocEventID<HardEvent::MTE3_V>();
        xUsed_[0] = xUsed_[1] = false;
        hlUsed_[0] = hlUsed_[1] = false;
        seq_ = 0;
    }

    __aicore__ inline void Run(GM_ADDR srcBase, int32_t rowPitch, int32_t col0, int32_t na,
                               int32_t W, int32_t klen, GM_ADDR hi, GM_ADDR lo,
                               bool waitSlotFree, TEventID evSlotFree,
                               bool setDone, TEventID evDone)
    {
        GlobalTensor<float> xGm;
        xGm.SetGlobalBuffer(reinterpret_cast<__gm__ float*>(srcBase));
        GlobalTensor<half> hiGm, loGm;
        hiGm.SetGlobalBuffer(reinterpret_cast<__gm__ half*>(hi));
        loGm.SetGlobalBuffer(reinterpret_cast<__gm__ half*>(lo));
        const int32_t pad = W - na;   // 0..15 (W = Ceil16(na)), legal for DataCopyPad rightPadding
        bool first = true;
        for (int32_t r0 = 0; r0 < klen; r0 += R) {
            const int32_t nr = BMM::BMMin(R, klen - r0);
            const int32_t q = seq_ & 1;
            ++seq_;
            if (xUsed_[q]) {
                WaitFlag<HardEvent::V_MTE2>(xf_[q]);
            }
            const int64_t srcOff = static_cast<int64_t>(r0) * rowPitch + col0;
            DataCopyPad(x_[q], xGm[srcOff],
                        DataCopyExtParams{static_cast<uint16_t>(nr),
                                          static_cast<uint32_t>(na * 4),
                                          static_cast<uint32_t>((rowPitch - na) * 4),
                                          0, 0},
                        DataCopyPadExtParams<float>{pad > 0, 0, static_cast<uint8_t>(pad), 0.0f});
            SetFlag<HardEvent::MTE2_V>(rd_[q]);
            WaitFlag<HardEvent::MTE2_V>(rd_[q]);
            if (hlUsed_[q]) {
                WaitFlag<HardEvent::MTE3_V>(wd_[q]);
            }
            SplitF32Tok::VecSplitFused(x_[q], h_[q], l_[q], nr * W);
            SetFlag<HardEvent::V_MTE2>(xf_[q]);
            xUsed_[q] = true;
            SetFlag<HardEvent::V_MTE3>(vw_[q]);
            WaitFlag<HardEvent::V_MTE3>(vw_[q]);
            if (first && waitSlotFree) {
                WaitFlag<HardEvent::MTE2_MTE3>(evSlotFree);
            }
            first = false;
            const int64_t dstOff = static_cast<int64_t>(r0) * W;
            DataCopyPad(hiGm[dstOff], h_[q], DataCopyExtParams{1, static_cast<uint32_t>(nr * W * 2), 0, 0, 0});
            DataCopyPad(loGm[dstOff], l_[q], DataCopyExtParams{1, static_cast<uint32_t>(nr * W * 2), 0, 0, 0});
            SetFlag<HardEvent::MTE3_V>(wd_[q]);
            hlUsed_[q] = true;
        }
        if (setDone) {
            SetFlag<HardEvent::MTE3_MTE2>(evDone);
        }
    }

    __aicore__ inline void Drain()
    {
        if (xUsed_[0]) { WaitFlag<HardEvent::V_MTE2>(xf_[0]); xUsed_[0] = false; }
        if (xUsed_[1]) { WaitFlag<HardEvent::V_MTE2>(xf_[1]); xUsed_[1] = false; }
        if (hlUsed_[0]) { WaitFlag<HardEvent::MTE3_V>(wd_[0]); hlUsed_[0] = false; }
        if (hlUsed_[1]) { WaitFlag<HardEvent::MTE3_V>(wd_[1]); hlUsed_[1] = false; }
    }

private:
    LocalTensor<float> x_[2];
    LocalTensor<half> h_[2], l_[2];
    TEventID rd_[2], xf_[2], vw_[2], wd_[2];
    bool xUsed_[2] = {false, false};
    bool hlUsed_[2] = {false, false};
    int32_t seq_ = 0;
};
```

调用侧 `PackTile`（before/after，verbatim）：

修复前：

```cpp
        const int64_t so = static_cast<int64_t>(slot) * slotElemsM;
        const int64_t plane = static_cast<int64_t>(KC) * NB;
        const bool waitFree = slotUsed[slot];
        const int32_t kw = BMM::BMMCeil16(klen);
        const bool tailPad = kw > klen;
        tileTok_.Run(sa.bPtr + (bGmBaseM + static_cast<int64_t>(k0) * sa.N) * 4,
                     sa.N, tileN0M, tileNaM, klen,
                     sa.ringPtr + so * 2,
                     sa.ringPtr + (so + plane) * 2,
                     waitFree, evSlotFM[slot], !tailPad, evPkM[slot]);
```

修复后：

```cpp
        const int64_t so = static_cast<int64_t>(slot) * slotElemsM;
        const int64_t plane = static_cast<int64_t>(KC) * tileWtM;
        const bool waitFree = slotUsed[slot];
        const int32_t kw = BMM::BMMCeil16(klen);
        const bool tailPad = kw > klen;
        tileTok_.Run(sa.bPtr + (bGmBaseM + static_cast<int64_t>(k0) * sa.N) * 4,
                     sa.N, tileN0M, tileNaM, tileWtM, klen,
                     sa.ringPtr + so * 2,
                     sa.ringPtr + (so + plane) * 2,
                     waitFree, evSlotFM[slot], !tailPad, evPkM[slot]);
```

调用侧 `ZeroHaloTile`（before/after，verbatim）：

修复前：

```cpp
        if (tailPad) {
            ZeroHaloTile(so, klen, kw);
            SetFlag<HardEvent::MTE3_MTE2>(evPkM[slot]);
        }
        return so;
    }

    // Zero the halo rows [klen, kw) of a tile-mode tail slab (contiguous after klen*128 in each plane).
    __aicore__ inline void ZeroHaloTile(int64_t so, int32_t klen, int32_t kw)
    {
        const int32_t halo = (kw - klen) * NB;
        if (halo <= 0) {
            return;
        }
        PipeBarrier<PIPE_ALL>();
        LocalTensor<float> zf = ubT_.Get<float>();
        Duplicate(zf, 0.0f, 8192);
        PipeBarrier<PIPE_ALL>();
        LocalTensor<half> zh = ubT_.Get<half>();
        const int64_t plane = static_cast<int64_t>(KC) * NB;
        GlobalTensor<half> hiGm, loGm;
        hiGm.SetGlobalBuffer(reinterpret_cast<__gm__ half*>(sa.ringPtr + so * 2));
        loGm.SetGlobalBuffer(reinterpret_cast<__gm__ half*>(sa.ringPtr + (so + plane) * 2));
        const int64_t off = static_cast<int64_t>(klen) * NB;
```

修复后：

```cpp
        if (tailPad) {
            ZeroHaloTile(so, klen, kw, tileWtM);
            SetFlag<HardEvent::MTE3_MTE2>(evPkM[slot]);
        }
        return so;
    }

    // Zero the halo rows [klen, kw) of a tile-mode tail slab (contiguous after klen*W in each plane).
    __aicore__ inline void ZeroHaloTile(int64_t so, int32_t klen, int32_t kw, int32_t W)
    {
        const int32_t halo = (kw - klen) * W;
        if (halo <= 0) {
            return;
        }
        PipeBarrier<PIPE_ALL>();
        LocalTensor<float> zf = ubAT_.Get<float>();
        Duplicate(zf, 0.0f, 8192);
        PipeBarrier<PIPE_ALL>();
        LocalTensor<half> zh = ubAT_.Get<half>();
        const int64_t plane = static_cast<int64_t>(KC) * W;
        GlobalTensor<half> hiGm, loGm;
        hiGm.SetGlobalBuffer(reinterpret_cast<__gm__ half*>(sa.ringPtr + so * 2));
        loGm.SetGlobalBuffer(reinterpret_cast<__gm__ half*>(sa.ringPtr + (so + plane) * 2));
        const int64_t off = static_cast<int64_t>(klen) * W;
```

调用侧 `tileWtM` 初始化与 lo 平面偏移（before/after，verbatim）：

修复前：

```cpp
                        tileNaM = BMM::BMMin(NB, SNv - tn0);
                        int32_t slotCur = NextSlot();
                        int64_t hiCur = PackTile(0, slotCur);
                        int64_t loCur = hiCur + static_cast<int64_t>(KC) * NB;
```

```cpp
                                hiNext = PackTile(kc + 1, slotNext);
                                loNext = hiNext + static_cast<int64_t>(KC) * NB;
```

修复后：

```cpp
                        tileNaM = BMM::BMMin(NB, SNv - tn0);
                        tileWtM = BMM::BMMCeil16(tileNaM);
                        int32_t slotCur = NextSlot();
                        int64_t hiCur = PackTile(0, slotCur);
                        int64_t loCur = hiCur + static_cast<int64_t>(KC) * tileWtM;
```

```cpp
                                hiNext = PackTile(kc + 1, slotNext);
                                loNext = hiNext + static_cast<int64_t>(KC) * tileWtM;
```

成员 `tileWtM`（before/after，verbatim）：

修复前：

```cpp
    int32_t tileM0M = 0, tileN0M = 0, tileNaM = 0;
```

```cpp
        tileM0M = 0;
        tileN0M = 0;
        tileNaM = 0;
```

修复后：

```cpp
    int32_t tileM0M = 0, tileN0M = 0, tileNaM = 0, tileWtM = 0;
```

```cpp
        tileM0M = 0;
        tileN0M = 0;
        tileNaM = 0;
        tileWtM = 0;
```

## 性能影响

同一算子里两条搬运路线的成对对比（均为板 90 实测，来源平台 310b）：

- Nd2Nz 直通步 vs v31 staged 步：128×128×256 时约 0.29×；M=8×N=128 时约 0.26×（约 3.88× 快；参照路线：v31 staged 路线）。
- 探针带宽观测量（`GetSystemCycle` 计时）：内存中连续的打包 tile 约 37.5 GB/s（128×128×256）与 42.5 GB/s（128×256×512）；按行跨步（128 行×512 B、行距 18 KB）约 14.3 GB/s；行距 1–2 KB 约 24–26 GB/s。
- L2 命中时单次 64 KB 搬运约 140–176 GB/s（见 [L2 环工作区卡](../performance/ring_engine_pack_first_tilekcfast_fast_path.md)）；L2 冷读约 43–48 GB/s。

### 补充案例：rightPadding 安全上界 ≤8 — MTE 非法配置

宽 N tile mode 在 N%8==0 的宽 N 形状上对比旧 plain/packed 路线有大幅收益（同一轮 `probe_wall` 配对：N=1640 约 0.34x、N=512 约 0.35–0.36x、N=264 约 0.38x、N=336 约 0.35–0.41x、N=1280 约 0.51x；正式抽样 asc_ratio：N=512 约 0.35–0.36x、N=336 约 0.35–0.41x、N=1280 约 0.49x；参照：gmm_v4 路线，同会话同板；来源平台：310b）；本卡的 guard 只把非 8 倍数 N 的形状留在旧路线上，不改变这些形状的行为。

## 预防

- 用 Nd2Nz 前先检查 `K % 16`（A 侧）、`N % 16`（B 侧，或用打包宽度）、`K <= 65535`、源偏移 32 B 对齐。
- 不要假设硬件对 `nValue` 的 pad 行补零；行数非 16 倍数时在 UB 补零或只写回真实行。
- 平面布局决定带宽：尽量让每个 tile 在内存里连续（按 tile 打包），跨步布局的读速只有一半以下。
- 用 `Nd2NzParams` 而不是手工条带；用 `MTE2_MTE1` 令牌而不是 `PIPE_ALL` 串行。

### 补充案例：rightPadding 安全上界 ≤8 — MTE 非法配置

- 写 `DataCopyPad` 前先按 `pad = W - na` 核算，`rightPadding` 不要超过 8 个元素（float）；不要把 `uint8_t` 的类型宽度误当成合法范围。
- 对非 16/非 32 B 对齐的尾块，优先把 UB 侧宽度对齐到 `Ceil16`，并在 host 侧 guard 里显式约束尾块 pad 的取值集合。
- 覆盖尾 tile `na` 取 1/8/12 等边界值的形状网格，不要只测 `na` 为 128 的整块。

## 验证信号

以下信号来自 310B 裸 cube 迁移会话中重新测量 dav-m300 Nd2Nz 的探针运行与后续算子开发。

- 13 种 tile 形状下 Nd2Nz 直通输出与 golden 的 matched 均为 1.000000（max_rel 1.5e-5–4.9e-4）。（来源平台：310b；证据等级：tool_observed）
- 128×128×256 一步：Nd2Nz 直通相对 staged 路线耗时比约 0.29×；M=8、N=128 时约 0.26×（约 3.88× 快；参照路线：v31 staged 路线）。（来源平台：310b；证据等级：tool_observed）
- B 操作为 N=8（行距 16 B）时 launch 触发 aicore 异常 `retCode=0x26`；M=8（nValue 非 16 倍数）时 pad 行非零（`rows>=M zero 0.00`）。（来源平台：310b；证据等级：tool_observed）
- 探针带宽观测量：连续打包 tile 的拷贝吞吐 37.5 GB/s（128×256）与 42.5 GB/s（128×512），跨步读 14.3 GB/s（行距 18 KB）；L2-resident 64 KB 拷贝 140–176 GB/s（另一次 2048×16 特例仅 6.1 GB/s）。（来源平台：310b；证据等级：tool_observed）

### 补充案例：rightPadding 安全上界 ≤8 — MTE 非法配置

以下读数来自 310B 开发板（dav-m300，CANN 8.5.1，1 AI 核）上 `probe_s6e.py` / `run_grid2_s6g.sh` / `probe_wall.py` 的实测输出。

- 修复前：`off:88,512,264,11`（尾 tile `na=8`，`pad=120`）首遍/次遍均报 `The instruction configuration of MTE is illegal`，`mte error info: 0xe30003f8be`，`retCode=0x26`，`fault kernel_name=gmm_v7_f32_15`（来源平台：310b；证据等级：tool_observed）。
- 首修（`Wt=Ceil16(na)`）后：网格前 13 例通过（含 N=264/328/336），第 14 例 `off:88,768,164,11`（尾 tile `pad=12`）仍报 MTE illegal（`mte error info: 0xe30003f8cf`）→ 取 ≤8 为安全上界（pad=12 失败、pad=8 通过，9–11 未测）（来源平台：310b；证据等级：tool_observed）。
- 加 `N % 8 == 0` guard 后：`run_grid2_s6g.sh` 26 例两遍各 27 行 PASS（`PROBE_ALL_PASS`，两遍逐行逐位相同）；生产入口 `ct17 PASS mr=0.999930`、`ct38 PASS mr=1.000000`、`off:75,512,2056,5 PASS mr=0.999994`（来源平台：310b；证据等级：tool_observed）。
- 宽 N 墙钟（同会话配对，`probe_wall` 与正式抽样合并）：N=512 类形状新路线相对旧 `gmm_v4` 约 0.35–0.36x；N=1640 约 0.34x；N=264 约 0.38x；N=336 约 0.35–0.41x；N=1280 约 0.49–0.51x（参照：同一例的 `gmm_v4` 路线；来源平台：310b；证据等级：tool_observed）。

## 失效边界

- **行距不 32B 对齐**（K%16≠0 或 N%16≠0）：Nd2Nz 直接 aicore 0x26，必须走打包或 UB 暂存。
- **K>65535**：`srcDValue` 为 uint16 放不下，必须打包布局或暂存。
- **行数非 16 倍数**：pad 行不补零，写回时必须丢弃或先在 UB 补零。
- **跨步布局**：读速掉到约 14 GB/s，大形状会明显拖慢；优先打包。
- **dav-m200（310P）**：该 API 是软件模拟，未在本次开发中验证，推断不可迁移；需要另测。
- 未决项：跨步读在不同行距下的带宽模型只测了两三档（18 KB、1–2 KB、2 KB），没有连续参数化曲线；真实核里与其他流并发时的有效带宽未单独建模。
- 未决项：`nValue` 非 16 倍数时 pad 区读到的具体内存范围（越界或相邻行）未做内存级定位，只知道不保证零且可能 OOB 读。

### 补充案例：rightPadding 安全上界 ≤8 — MTE 非法配置

- 只实测了 `float` + GM→UB 方向；`half`/`bf16` 或 UB→GM 方向的 `rightPadding` 上限未单独验证（推断按字节 ≤32 B 换算，需实测）。
- 安全上界 8 取自板 90 上 CANN 8.5.1 的实测（pad=8 通过、pad=12 失败，9–11 未测）；不同 CANN 版本/其它芯片可能不同（未验证）。
- guard `N % 8 == 0` 让 `N % 8 == 4` 等形状走回旧路线（回退分发，不改测试规格），未做性能优化；`K` 方向尾块走 staged A 的 `DataCopyPad` 右补零（`pad ≤ 15` 为 half，见 [K 尾块卡](../precision/chunksm_division_drops_k_tail_chunk.md)）在本卡之外。
- 未决项：pad=9/10/11 未测，合法上限在 (8,12] 内；当前按 ≤8 作为安全上界做 guard。

## 坏实践

- 沿用早期「板上 Nd2Nz 不可用」的记录而不再验证：原结论来自不可靠的 dump 探针，未定位根因；重测后 13 个形状 matched 全 1.0。
- 用 N=8 的跨步直接调 Nd2Nz：行距 16 B 不足 32 B，硬件直接异常。
- 认为硬件会自动补零 pad 行：实际读到的是后续数据/垃圾。
- 每步用 `PIPE_ALL` 串行搬运：会挡住标量线程，流水线退化为 staged 式串行。

### 补充案例：rightPadding 安全上界 ≤8 — MTE 非法配置

- 把 `rightPadding` 当成“uint8 能装多就传多大”，给尾 tile 传 120 个元素，直到触发 MTE 非法配置。
- 把 `DataCopyPadExtParams` 里其它字段的字节/元素单位与 `rightPadding` 混淆（GM→UB 的 blockLen/srcStride 是字节，`rightPadding` 是元素）。

## 误诊

- 早期把「输出全零/排布不对」归因于「dav-m300 上没有 Nd2Nz」，实际是当时的 `p_ndscan` dump 探针不可靠且未追根因；直接调用硬件 intrinsic 后输出正确、排布与手工条带布局一致。该旧结论曾在任务书里传播，后被更正并记入公共任务书。
- 把 UB→L1 的官方 `CopyND2NZ` 当作硬件转换：在非 5102 芯片上它只是 32 B 条带拷贝的封装，真正的硬件转换只在 GM→L1 路径。

### 补充案例：rightPadding 安全上界 ≤8 — MTE 非法配置

- 初始怀疑是 `M` 小于 tile 时的负数步长回绕或同步问题；dump 的 `errorStr: The instruction configuration of MTE is illegal` 与 `mte error info` 指向参数配置，按 `pad` 大小二分后定位到 rightPadding 上限（`agent_reported` 的“尾部布局/同步”猜测被排除）。
