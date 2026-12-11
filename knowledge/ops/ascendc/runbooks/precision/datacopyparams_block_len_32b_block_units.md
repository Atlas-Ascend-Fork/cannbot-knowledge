---
type: "Runbook"
title: DataCopy blockLen 以 32B 块计非字节
description: DataCopyParams.blockLen 以 32 字节块为单位而非字节，直接填 count*sizeof(T) 会使 GM↔UB 搬运长度按 32 倍失真；改为 ceil(byteCount/32) 并把 InitBuffer 尺寸 32B 对齐。
tags: [task.debugging, topic.data_movement, topic.alignment]
status: stable
sources: []
created_at: '2026-09-16T11:20:30Z'
updated_at: '2026-12-07T03:06:41Z'
platforms: ["950", "310p"]
---

# DataCopy blockLen 以 32B 块计非字节

## 现象

在 Ascend950（CANN 9.0.0-beta.2）上为 bessel_i1e Branch-0（FP32）kernel 编写 GM↔UB 搬运：`CopyIn`/`CopyOut` 用 `AscendC::DataCopyParams` 构造 DMA 参数，`blockLen` 一栏直接填了元素数×元素大小（字节数）。白盒 ST 12/14 精度失败（该宏观故障的主因是同文件内的 Chebyshev 系数错误）；在修复会话按 CANN 头文件核查搬运语义时发现：`DataCopyParams.blockLen` 的单位是 **32 字节块（ONE_BLK_SIZE）而不是字节**。直接传字节数意味着实际搬运 `blockLen×32` 字节——例如 1024 个 fp32 元素填 `blockLen=4096`，DMA 会搬运 4096 个 32B 块 = 128KB，从 GM 读入并写穿 UB 中后续相邻 buffer（scratch TBuf 等），属于被系数故障现象掩盖的独立搬运缺陷。修复会话将其与系数一并改正，并用"恒等搬运探针 + 多块大 shape 全量回归"确认修正后的搬运语义正确。

## 适用场景

- 工程形态：AscendC kernel 直调开发（`DataCopy(LocalTensor, GlobalTensor, DataCopyParams)` 形态的 GM↔UB 搬运）。
- API 路径：`AscendC::DataCopyParams{blockCount, blockLen, srcGap, dstGap}` + `pipe.InitBuffer`。
- 验证过的平台与 CANN 版本：Ascend950（AIV/VectorCore），CANN 9.0.0-beta.2（与 frontmatter `platforms` 一致）。
- 适用粒度：platform_wide——所有用 `DataCopyParams` 整块搬运且按"元素数×dtype 大小"思考长度的 AscendC kernel。
- 路线优先级：recommended_fastpath。
- 明确不适用 / 未验证场景：`DataCopyPad` 搭配 `DataCopyParams` 的调用形态——同日另一轨迹（arch35/CANN 9.1.0）实测该组合下 blockLen 按字节解释（见失效边界）；`DataCopyExtParams`（blockLen 为字节数的另一族接口）；非 32B 块对齐约束的架构（其他 arch 的块大小常量不同，须按头文件核对）。
- 增量触发面（batch3）：同一 `DataCopyParams` 用于 fp32 源和 half 目的端；目的端 `blockLen` 必须按目的 dtype 的 `sizeof` 计算，源/目的各建一组 params（见「增量实例」节）。

## 根因

`AscendC::DataCopyParams.blockLen` 按 32 字节块（`ONE_BLK_SIZE=32`，见 `asc/include/basic_api/kernel_struct_data_copy.h` 与 `kernel_utils_constants.h`）计数，而代码把字节数 `count * sizeof(T)` 直接塞进 `blockLen`，导致每次搬运的实际长度是预期的 32 倍，读写越过预期跨度。

## 解决配方

修复前（`op_kernel/bessel_i1e_kernel.cpp`，`blockLen` 直接传字节数；`Init` 中 buffer 尺寸也未做 32B 对齐）：

```cpp
    __aicore__ inline void CopyIn(int64_t offset, int64_t count)
    {
        auto xLocal = queIn.template AllocTensor<T>();
        AscendC::DataCopyParams cp{
            static_cast<uint16_t>(1),
            static_cast<uint16_t>(count * sizeof(T)), 0, 0
        };
        AscendC::DataCopy(xLocal, xGm[offset], cp);
        queIn.EnQue(xLocal);
    }

    __aicore__ inline void CopyOut(int64_t offset, int64_t count)
    {
        auto yLocal = queOut.template DeQue<T>();
        AscendC::DataCopyParams cp{
            static_cast<uint16_t>(1),
            static_cast<uint16_t>(count * sizeof(T)), 0, 0
        };
        AscendC::DataCopy(yGm[offset], yLocal, cp);
        queOut.FreeTensor(yLocal);
    }
```

```cpp
        uint32_t bufBytes = static_cast<uint32_t>(this->ubFormer * sizeof(T));
        pipe.InitBuffer(queIn, 1, bufBytes);
```

修复后（`blockLen` 改为字节数向上取整到 32B 块；`Init` 中 buffer 尺寸同样 32B 对齐；终版文件读回核对）：

```cpp
    __aicore__ inline void CopyIn(int64_t offset, int64_t count)
    {
        auto xLocal = queIn.template AllocTensor<T>();
        // blockLen is in units of ONE_BLK_SIZE (32 bytes), NOT bytes
        // Use ceiling division to handle non-aligned counts
        uint32_t byteCount = static_cast<uint32_t>(count * sizeof(T));
        uint16_t blockLen = static_cast<uint16_t>((byteCount + 31) / 32);
        AscendC::DataCopyParams cp{static_cast<uint16_t>(1), blockLen, 0, 0};
        AscendC::DataCopy(xLocal, xGm[offset], cp);
        queIn.EnQue(xLocal);
    }

    __aicore__ inline void CopyOut(int64_t offset, int64_t count)
    {
        auto yLocal = queOut.template DeQue<T>();
        // blockLen is in units of ONE_BLK_SIZE (32 bytes), NOT bytes
        uint32_t byteCount = static_cast<uint32_t>(count * sizeof(T));
        uint16_t blockLen = static_cast<uint16_t>((byteCount + 31) / 32);
        AscendC::DataCopyParams cp{static_cast<uint16_t>(1), blockLen, 0, 0};
        AscendC::DataCopy(yGm[offset], yLocal, cp);
        queOut.FreeTensor(yLocal);
    }
```

```cpp
        // Align buffer size to ONE_BLK_SIZE=32 for DataCopy DMA alignment
        constexpr uint32_t ONE_BLK_SIZE = 32;
        uint32_t rawBytes = static_cast<uint32_t>(this->ubFormer * sizeof(T));
        uint32_t bufBytes = (rawBytes + ONE_BLK_SIZE - 1) / ONE_BLK_SIZE * ONE_BLK_SIZE;
        pipe.InitBuffer(queIn, 1, bufBytes);
        pipe.InitBuffer(queOut, 1, bufBytes);
```

## 设计决策

- **为什么用向上取整（ceil）而不是向下**：不足一个 32B 块的尾数也必须搬完；向下取整会丢尾块数据。
- **为什么 `InitBuffer` 尺寸也做 32B 对齐**：DMA 按 32B 块搬运，UB buffer 尺寸含非整块尾数时对齐后可保证块级读写不出界。
- **语义依据**：`kernel_struct_data_copy.h` 中 `blockLen` 为 `uint16_t`（块数上限 65535），配合 `kernel_utils_constants.h` 的 `ONE_BLK_SIZE=32`、`DEFAULT_DATA_COPY_NBURST=1`；单位结论另由修复后行为反证支撑（见验证信号）——若 `blockLen` 是字节语义，`ceil(bytes/32)` 只会搬运 1/32 的数据，多块大 shape 用例必然失败，而全量通过。
- **当前方案路线档位**：recommended_fastpath。

## 预防

- 写 `DataCopyParams` 时先在头文件确认所用接口族 `blockLen` 的单位（`DataCopy` 走 `DataCopyParams` 时为 32B 块；`DataCopyExtParams` 为字节；`DataCopyPad` 搭配 `DataCopyParams` 时按字节），不要凭"长度=字节数"的直觉填参。
- 对 `blockLen` 做上限核算：`uint16_t` 块数上限 65535（×32B ≈ 2MB/次调用），超限要分块搬运。
- 搬运正确性用恒等搬运探针一次性验证：Compute 旁路为 `y=x`，上板输出与输入一致即数据通路（含 `blockLen`）正确。

## 验证信号

以下信号来自 bessel_i1e Branch-0 kernel 的一次修复会话（`blockLen` 修正与系数修正同会话完成，搬运语义由下述信号单独锚定）：

- 修正后恒等搬运探针（Compute 旁路 `y=x`）：`got 0.327972412`，与该用例输入完全一致（该输入下期望输出 i1e(0.328)≈0.1197，旁路探针只验证搬运）（来源平台：950；证据等级：tool_observed）。
- 修正后全量白盒 ST：14/14 PASS，含 `01_f32_normal_128x256`（32768 元素、多 UB 块搬运）与 `0-D_f32_single_element`（单元素 4 字节，blockLen=1 块）——若 `blockLen` 为字节语义，`ceil(bytes/32)` 只搬 1/32 数据，多块用例必失败（来源平台：950；证据等级：tool_observed）。
- 独立验收复跑：14/14 PASS 且 `EXIT_CODE=0`（来源平台：950；证据等级：tool_observed）。
- 头文件常量：`ONE_BLK_SIZE=32`、`DEFAULT_DATA_COPY_NBURST=1`、`blockLen` 为 `uint16_t`（来源平台：950（宿主机 CANN 头文件阅读）；证据等级：tool_observed）。

增量（310P 混合 dtype 实例）：
- 混合 dtype before：`kH maxdiff 1.375`、`kH written rows per head [69, 70] of 272`；`qsH maxdiff 0.625`、`qsH written rows per head [79, 78, 79, 78] of 112`；S 列呈 2 有值/2 零的交替（来源平台：310p；证据等级：tool_observed）。
- 混合 dtype after：`kH maxdiff 0.0`、`kH written rows per head [257, 257] of 272`；`qsH maxdiff 0.0`、`qsH written rows per head [97, 97, 97, 97] of 112`；`fp16-input max diff vs ref 0.0`，`S[0,:20]` 与 `Sref[0,:20]` 完全一致（来源平台：310p；证据等级：tool_observed）。

## 失效边界

- 向上取整使尾块实际搬运补齐到 32B，最多多写 31 字节；本开发会话的 GM 张量分配可容纳（全部用例通过），对紧凑分配/内存越界敏感的场景应改用 `DataCopyPad`（未在本开发会话验证）。
- 本卡证据采集时 tiling 侧 `ubFormer` 被限制 ≤1024 元素（单次搬运 ≤4096B、blockLen ≤128 块）；更大的 `blockLen`（如 `ubFormer=24576` 对应 3072 块）仍在 `uint16_t` 范围内，但该量级因随后另一根因（UB 超额 507035）未单独上板验证。
- `ONE_BLK_SIZE=32` 为本 CANN 版本/架构常量；其他架构或后续版本的块大小须按头文件重新核对。
- 单位结论绑定 `DataCopy` + `DataCopyParams` 组合；同日另一独立轨迹（arch35/CANN 9.1.0）实测 `DataCopyPad` 搭配同一 `DataCopyParams` 结构时 blockLen 按**字节**解释（2M~4M 元素 tile bit-exact 通过）——两族接口对同一结构体的单位语义不同，混用族接口时必须分别核对。

- 混合 dtype 实例的 D 取 32/64/128（均对齐）；若 D 不是 8 的倍数（fp32）或 16 的倍数（half），`blockLen` 还会遇到 32B 对齐问题，本 trace 未验证非对齐 D（未验证，推断需按目的 dtype 对齐到 32B 块）。
- bf16 目的端未验证（m200 无 bf16 硬件，按 fp16 承载）。

**未决项**：

- 字节语义的反事实实验（故意传字节数跑恒等探针观察越界冲刷表现）未在 trace 中执行；32 倍失真的具体越界表现（是否必然 507035 或静默污染）未观测。
## 坏实践

- `DataCopyParams.blockLen` 直接填 `count * sizeof(T)`（把块数当字节数，搬运长度放大 32 倍，冲刷 UB 相邻 buffer）。
- 只改 `CopyIn` 不改 `CopyOut`（两个方向同一语义）。
- `InitBuffer` 尺寸保留非 32B 对齐的尾数。

## 误诊

- 修复初期曾怀疑"构建未生效、上板跑的是旧二进制"，为此比对了装机 `.o` 的 sha256 与 kernel json 内嵌哈希（一致）并注入 +100 常数探针（got 100）——排除了部署问题，才把注意力放回代码语义；`blockLen` 单位错误正是在这之后的头文件核查中发现。

## 增量：两族结构体字段宽度/单位全景与"统一 Ext 组"配方（独立 trace，RoPE 类算子调试，arch35 + CANN 9.1.0 头文件实读）

单位结论的机制源头与结构体全景（`kernel_struct_data_copy.h` / `kernel_utils_base.h` / dav_3510 impl 头文件直读）：

- `DataCopyParams`（`kernel_struct_data_copy.h:48`）：`blockCount/blockLen/srcStride/dstStride` **全部 `uint16_t`**；`GetGMLen` 的 `uint16_t burstLenUnit = 32; if (isMovAlignIntri) { burstLenUnit = 1; }`——非 Pad 搬运路径 `blockLen` 单位是 **32B 块**，stride 同。
- `DataCopyExtParams`（同文件 :188，arch 3510/5102 分支）：`blockCount` uint16、`blockLen` **uint32（字节）**、`srcStride/dstStride` **int64（字节）**、多一个 `rsv`。
- `DataCopyPad` 内部 `CopyGmToUbufAlignV2` 的 `unitOfBytes = (isDataCopyPad) ? 1 : BYTE_32_ALIGN`——**Pad 路径 blockLen 按字节解释**；即同一 `DataCopyParams` 结构体，`DataCopy`（非 Pad）按块、`DataCopyPad` 按字节，两族接口对同一结构体的单位语义不同。
- `DataCopyPad` 有两组互斥重载，copy/pad 参数必须**成组配对**：旧组 `(DataCopyParams, DataCopyPadParams)`、新组 `(DataCopyExtParams, DataCopyPadExtParams<T>)`；花括号 `{false, 0, 0, 0}` 可隐式转换为 `DataCopyPadParams`，混搭"旧组 copy + 显式类型 `DataCopyPadExtParams<D_T_X>` 变量"落在两组之间编译报 no matching function（该配对约束的编译失败形态与 ld.lld 掩盖症状另见[DataCopyPad 第4参类名 CTAD 失配卡](../compilation/datacopypad_4th_param_ctad_bare_braces.md)）。

推荐路线：**统一使用新组（字节语义）**，消除 32 倍换算这一整类错误（verbatim）：

```cpp
    // 构建 DataCopyExtParams（连续搬运 elementCount 个元素，blockLen 以字节为单位）
    __aicore__ inline DataCopyExtParams MakeLoadParams(uint32_t elementCount) const
    {
        DataCopyExtParams params;
        params.blockCount = 1;
        params.blockLen = elementCount * sizeof(INPUT_T);
        params.srcStride = 0;
        params.dstStride = 0;
        return params;
    }
```

调用点成对使用 `DataCopyExtParams` + `DataCopyPadExtParams<T>`（GM→UB）与三参数版（UB→GM）：

```cpp
    auto copyParams = MakeLoadParams(halfD_);
    DataCopyPadExtParams<INPUT_T> padParams{false, 0, 0, 0};
    DataCopyPad(cosInLocal, cosGm_[cosOffset], copyParams, padParams);      // GM→UB
    ...
    DataCopyPad(gmOut[rowOffset], yOutDeq, MakeStoreParams(D_));            // UB→GM（3 参数）
```

若坚持旧组（块语义），`blockLen` 必须填 `CeilDivision(bytes, 32)` 的块数——但新组字节语义与"元素数 × sizeof(T)"的心智模型一致，推荐统一新组。该开发会话的机制判别属 API 语义核对（507035 主因是独立的 Gather 越界读与向量对齐，仅修单位不足以消除当时全部 507035）。

增量验证信号：

- `kernel_struct_data_copy.h:48` `DataCopyParams.blockLen` 为 `uint16_t`；`:188-215` `DataCopyExtParams.blockLen` 为 `uint32_t`、arch3510 分支 stride 为 `int64_t`（来源平台：950；证据等级：tool_observed）。
- `kernel_utils_base.h` `GetGMLen` 双重载：`burstLenUnit = 32; if (isMovAlignIntri) { burstLenUnit = 1; }`——按路径切换单位（来源平台：950；证据等级：tool_observed）。
- `DataCopyPad`（dav_3510 impl）存在两组重载：`(LocalTensor, GlobalTensor, DataCopyParams, DataCopyPadParams)` 与 `(LocalTensor, GlobalTensor, DataCopyExtParams, DataCopyPadExtParams<T>)`（来源平台：950；证据等级：tool_observed）。
- 该开发会话后续所有 kernel 版本均沿用统一 Ext 组写法（来源平台：950；证据等级：tool_observed）。

## 增量实例：fp32 源 + half 目的端共用 DataCopyParams（batch3）

### 现象

整改 `100_BlockSparseAttnBwd` 时，`BsaPrep` kernel 要把 q/k/v 的 fp32 行转置/缩放后写成 half 的 `qsH/kH/vH` 工作缓冲。kernel 里只有一组 `DataCopyParams dp`，源是 fp32、目的是 half，`blockLen` 统一按 fp32 算：

```cpp
DataCopyParams dp;
dp.blockCount = 1;
dp.blockLen = static_cast<uint16_t>(dim_ * sizeof(float) / 32);
dp.srcStride = 0;
dp.dstStride = 0;
...
DataCopy(x_, src_[job][(r * heads_[job] + hh) * dim_], dp);   // fp32 源，正确
Cast(h_, x_, RoundMode::CAST_NONE, dim_);
...
DataCopy(dst_[job][(hh * outp_[job] + r) * dim_], h_, dp);    // half 目的端，错误
```

下游 S GEMM 出现规律性缺列：

```text
S[0,:20] [0.7683067321777344, 1.5237727165222168, 0.0, 0.0,
          -1.9406347274780273, -0.5384560823440552, 0.0, 0.0, ...]
Sref[0,:20] [0.7683067321777344, 1.5237727165222168, -0.8847911357879639, -1.1660490036010742, ...]
```

`kH written rows per head [69, 70] of 272`、`qsH written rows per head [79, 78, 79, 78] of 112`——每 4 行只写了约 2 行，S 的列呈“2 列有值、2 列全 0”的交替模式。S 的错位不是 GEMM 的 N 对齐问题（N=272/112 都是 16 的倍数），而是 prep 的输出本身缺行。

### 根因

`DataCopyParams::blockLen` 的单位是 32 字节 block，不是元素个数。同一个 `blockLen` 对 fp32 源和 half 目的端代表的元素数不同：

- 源 fp32：`dim_ * 4 / 32 = dim_/8` 个 block，正好 `dim_` 个 float；
- 目的 half：若仍用 `dim_ * 4 / 32`，就是 `dim_/8` 个 block = `dim_/8 * 16 = 2*dim_` 个 half，是预期 `dim_` 的两倍。

于是每次写 half 目的端会覆盖 2 行的量：第 r 行写入 `h_[0..dim-1]` 的正确值，紧接着的 `h_[dim..2dim-1]`（UB 里 `h_` 后半段的旧值/0）覆盖第 r+1 行。读回时第 r 行正确、第 r+1 行是旧值/0，形成“写 1 行、跳 1 行”的交替模式；`kH` 的 272 行里只有 69–70 行有值，`qsH` 的 112 行里只有 79 行有值，与覆盖粒度一致。

### 解决配方

before（一组 dp 同时用于 fp32 源和 half 目的端）：

```cpp
DataCopyParams dp;
dp.blockCount = 1;
dp.blockLen = static_cast<uint16_t>(dim_ * sizeof(float) / 32);
dp.srcStride = 0;
dp.dstStride = 0;
...
DataCopy(x_, src_[job][(r * heads_[job] + hh) * dim_], dp);   // fp32
...
DataCopy(dst_[job][(hh * outp_[job] + r) * dim_], h_, dp);    // half：错
```

after（源/目的各建一组，目的端用 `sizeof(half)`）：

```cpp
DataCopyParams dp;   // fp32 source
dp.blockCount = 1;
dp.blockLen = static_cast<uint16_t>(dim_ * sizeof(float) / 32);
dp.srcStride = 0;
dp.dstStride = 0;
DataCopyParams dph;  // fp16 destination (blockLen unit is 32B, not elements!)
dph.blockCount = 1;
dph.blockLen = static_cast<uint16_t>(dim_ * sizeof(half) / 32);
dph.srcStride = 0;
dph.dstStride = 0;
...
DataCopy(x_, src_[job][(r * heads_[job] + hh) * dim_], dp);
...
DataCopy(dst_[job][(hh * outp_[job] + r) * dim_], h_, dph);   // 正确
```

规则：

1. `blockLen` 永远按“字节数 / 32”计算，且要用**目的端元素类型**的 size；
2. 一次 DataCopy 的源和目的 dtype 不同时，不要复用同一个 `DataCopyParams`；
3. 写完怀疑缺行时，优先检查“目的端 blockLen 是否按源 dtype 算的”。

### 设计决策

- 选择拆成 `dp`/`dph` 两组参数，而不是在写完后再补一行：补写会引入额外的分支和地址计算，且无法修复已经被覆盖的下一行。
- 没有把目的端也改成 fp32 再在 host 侧 cast：kernel 内 cast 是必须的（下游 GEMM 要 half），而且多一次 GM 往返更慢。
- 没有用 `DataCopyPad`：m200 的 ExtParams 重载是 no-op（见 [PB-105](../compilation/pb_105_datacopypad_datacopyextparams_are_not_supported.md)）。

### 预防

- 写任何 `DataCopyParams` 时，先问“blockLen 的单位是什么、目的端元素多大”。
- 同一 kernel 里有 dtype 转换时，源/目的各建一组 params，命名为 `dp_src`/`dp_dst`，避免误用。
- 调试“输出缺行/缺列”时，先打印实际写入的行数/列数；如果与预期呈 1/2 或 1/4 关系，优先怀疑 blockLen 单位。
