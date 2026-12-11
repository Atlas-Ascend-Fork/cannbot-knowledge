---
type: Guide
title: DataCopyPad 多行搬运的有效长度、padding 与物理行距
description: 分别推导 GM 与 UB 地址推进、显式 padding 和隐式补齐，检查参数范围、尾行及批量搬运的完整往返。
tags:
- task.implementation
- topic.data_movement.data_copy
- topic.alignment
status: draft
sources:
- resource: https://gitcode.com/cann/cannbot-skills/blob/502e3ed33f1440aa01bdc5a5bd396e4bf539c9ea/ops/ascendc-api-best-practices/references/api-datacopy.md
  role: primary
- resource: https://gitcode.com/qq_41667743/cannbot-knowledge/blob/a70025d581ae45da8a93b4938b5ba19da6fa6f92/knowledge/ops/ascendc/apis/simd_api/basic_api/memory_vector_compute/data_move/data_copy_pad_gm_to_ub.md
  role: supporting
- resource: https://gitcode.com/qq_41667743/cannbot-knowledge/blob/a70025d581ae45da8a93b4938b5ba19da6fa6f92/knowledge/ops/ascendc/apis/simd_api/basic_api/memory_vector_compute/data_move/data_copy_pad_ub_to_gm.md
  role: supporting
- resource: https://gitcode.com/cann/asc-devkit/blob/639b2b5c1031188107d23d785d52b935f1b4f13b/docs/zh/api/SIMD-API/basic_api/memory_vector_compute/data_move/DataCopyPad_GMToUB.md
  role: constraint
created_at: '2026-09-11T01:01:58Z'
updated_at: "2026-12-03T04:25:21Z"
platforms: []
---

# DataCopyPad 多行搬运的有效长度、padding 与物理行距

多行搬运应同时维护三个量：每行有效元素数 `n`、有效字节数 `L=n*sizeof(T)`、内存中相邻行起点的字节跨度 `P`。API 的 `blockLen`、计算的 `count`、UB 分配大小和行偏移不是同一个量。对 Normal padding 的普通 GM↔UB 路径，UB 行按该接口要求补齐；Compact 等模式必须按对应重载重新推导。

## 地址和参数单位

在来源所述扩展 GM↔UB 重载中，`blockLen` 是有效字节数，GM 侧 stride 是字节间隙，UB 侧 stride 是 32 字节 dataBlock 间隙。设 UB 一行经本次搬运自身的 padding/对齐后已占 `U` 字节，期望物理行距为 `P_ub`，则额外间隙是 `P_ub-U`，对应参数为 `(P_ub-U)/32`，前提是差值非负且能整除。不能不加区分地写 `(P_ub-L)/32`，也不能把完整行距写成额外间隙。

GM 侧在连续有效块之间的额外间隙为 `P_gm-L`。GM 与 UB 两端分别推导，不能交换参数单位。FP32 每行有效 13 元素时 `L=52B`，Normal 模式的基础 UB 行距可为 64B；若实际 UB 行距就是 64B，额外 UB stride 为零，第二行从第 16 个 FP32 元素开始。若选择 96B 行距，额外 stride 才是 `(96-64)/32=1`。

`GlobalTensor<T>[i]` 与 `LocalTensor<T>[i]` 的下标按元素解释；把字节 offset 直接填成该下标会再次乘 `sizeof(T)`。UB 切片起点还须满足对应接口的地址对齐。窄行结果可先放到合法行距的 staging 区，再批量写回；staging 的元素行距是字节行距除以元素字节数，不应对所有 dtype 都固定写成 32 个元素。

## padding 与计算范围

GM→UB 的显式左/右 padding 和隐式对齐 dummy 要分开核算。`isPad=false` 不保证所有被计算读取的补齐元素都是零；填充值、自动填充规则与参数组合依赖具体重载。需要把补齐区纳入归约时，应显式设置该运算的中性值，或在计算中屏蔽无效元素：求和可用零，最大值归约一般不能用零代替任意负数输入的无效项。

若计算只覆盖有效 `n` 个元素，未读的 dummy 值不应影响结果；但仍须检查后续广播、向量化或归约是否实际扩大了读取范围。FP32 的 13→16 元素补齐例中，逐行归约 count 可以是 13，而行起点和缓冲容量按 16 计算。不能因 CopyIn 支持非对齐就认为 CopyOut 的普通 DataCopy 也能按相同 count 正确写出。

UB→GM 的非对齐写回丢弃的是接口规定的 dummy，而不是任意自定义的逻辑元素。GM→UB 带填充参数的重载不能机械套到 UB→GM；普通 DataCopy 与 DataCopyPad 的参数单位也不能因结构体字段同名而互换。

## 参数范围与批量成本

Host 应在窄化转换之前检查 `blockCount`、`blockLen`、stride、padding 字段与完整地址计算的范围。来源参数表记录了 4095 个 block、普通参数 65535 和扩展 blockLen 2097151 等上限；这些必须对应到实际 SDK、接口和平台核对，不能由 C++ 字段是 uint16/uint32 推断全部位模式都有效。超范围时按行或列拆批，并重新推导每一批的两端起点；padding 的 uint8 字段也不能一概解释为 255 字节。

普通前向多行搬运使用非负间隙（gap）。对源和目的分别按以下顺序计算。

1. 以字节计算物理行距 `P` 和本重载推进前已经占用的字节数 `E`。例如普通 GM 端为有效长度 `L`，Normal UB 端为含本次 padding 或对齐的占用 `U`。先检查乘积和两侧操作数范围，再转到能表示差值的类型做 `P-E`。若 `P<E`，先纠正布局、补齐或拆分搬运。比如 2B 元素的 UB 尾行有效 2B，Normal 占 32B，布置成 16B 行距会得到 −16B。若在 `uint32_t` 中相减再除以 32，会错误得到 134217727。
2. 在 GM 用字节，在 UB 用 32B dataBlock，把非负间隙按相应单位精确整除。检查商是否落在该重载和平台的参数范围内，并核对两端起点对齐。
3. 以非空批次、正向行距核对两端各自的最后一个访问字节 `base + (blockCount - 1) * P + accessBytes - 1`，乘加都用受检查的宽类型。这里 `accessBytes` 是该端每行实际读写范围，GM 写回按有效字节核对，UB 端按本重载的读写和 padding 范围核对。地址必须落在各自分配内，最后才写入参数字段。

支持负间隙的专门重载要按其实际范围和地址序列检查。例如文档给 Atlas 350 INT64 的 GM 源 stride 单独规定范围。CO1 的 Fixpipe 先按 NZ 或 ND 输出格式核对 `mSize`、`nSize` 以及两端的 pitch，再按实际结构体解释 stride 和访问范围。相关单位见 [Fixpipe L0C→GM](../../apis/simd_api/basic_api/cube_compute_isasi/cube_compute_store/fixpipe_l0_c_to_gm.md) 和 [Fixpipe 参数迁移](../cross_gen_migration_guide/3510_arch_migration/2201_to_3510_guide/basic_api_migration.md#fixpipe-params-migration)。

### UB 源行距的修前修后

Ascend950DT／CANN 9.1.0 的 `DataCopyPad(GlobalTensor, LocalTensor, DataCopyExtParams)` 默认 Normal 重载。合法样本先检查 `P_ub >= U` 和间隙单位，再将额外间隙写入 `srcStride`。下面的 `ubPitch` 是 BF16 元素数，`rounded` 是本批本次每行取整后的占用字节数。

```diff
- params.srcStride = ubPitch * sizeof(bfloat16_t) / 32U;
+ params.srcStride = (ubPitch * sizeof(bfloat16_t) - rounded) / 32U;
```

固定 64 字节的物理行距和 32 字节的对齐占用，误把物理行距传为间隙时，源行起点从 `0/64/128` 变成 `0/96/192` 字节。正常、注入、实际修复的 GM 读回中，3×13 行错值 `0→26→0`，2×16 行 `0→16→0`，1×1 行始终为 0。目的守卫始终保持。注入和修复均完成读回后外层退出 137。

Host 侧同样检查窄化前的差值。ARM64 的 `P=16B,U=32B` 对照中，旧 `uint32_t(P-U)/32` 得 `134217727`，改为宽有符号差值后在提交前拒绝。`P=32B,U=32B` 及 `P=64B,U=32B` 仍分别得到 0、1。负间隙只验证 Host 计算。Fixpipe 与其他重载按各自合同验证。

### Fixpipe 目的行距的修前修后

在 Ascend950DT、CANN 9.1.0 上，FP16 单位矩阵乘带行列标签的矩阵，`FixpipeParamsV220` 将 FP32 结果从 L0C 写成 ND。`nSize` 取有效列数，`mSize` 取有效行数。两行起点之间的距离按目的 FP32 元素计。下面是独立暂存区中 16 元素紧凑布局改回实际 32 元素物理布局的设备对照。

```diff
- t.rowPitchC=16;
+ t.rowPitchC=32;
```

两版都将该值直接传给 `params.dstStride`。3×13、2×16、1×1 三例以正确布局读回，正常、错误、修复的错值数分别为 0→26→0、0→16→0、0→0→0。3×13 的最后一个写入字节相对目标基址从 307 变为 179，再回到 307，32 个外侧守卫全部保持。上述 UB→GM 搬运在同样的有效形状上使用各自的分配和追加间隙单位。

固定版本官方 GM→UB `DataCopyPad` 文档的 `DataCopyPadExtParams<T>` 表5规定：`leftPadding`、`rightPadding` 的单位均为元素个数，每一侧占用的字节数均不能超过32B。对该普通重载，需分别检查 `leftPadding*sizeof(T)<=32` 与 `rightPadding*sizeof(T)<=32`；FP32 每侧最多8元素，FP16/BF16每侧最多16元素。能转换为字段类型不能代替这项范围检查，也不能用一个很大的 `rightPadding` 一次初始化整个目标槽。仍需同时核对UB容量、实际目的地址及计算的有效范围。

这一范围来自固定官方参数合同；没有恢复本地旧会话的硬件失败探针，因此不把它表述为旧会话的实测结论。官方同页对 Ascend 950PR/950DT 的 `PaddingMode::Compact` 另有约束：`dstStride`、`leftPadding`、`rightPadding` 无效；不能把普通模式的逐侧字段检查机械套作该模式的配置方法。

将合法多行合成一次搬运可能减少下发和事件开销；扩大行距到 64B 等值则是需要测量的候选，会增加 UB 占用，可能挤压主 tile。不能为了对齐而向上移动真实 GM 数据起点，也不能把逐行搬运一律禁用：复杂 stride、接口限制或诊断阶段可能需要显式逐行地址。

来源提到 strided 搬运约 29–32 行后出现周期性零值，但没有闭合的原始轨迹和版本证据；这不构成通用硬件上限。对此应比较 1D 与 2D 的相同逻辑地址、字段截断、实际 UB 行距、同步和分配范围，而不是直接把所有 batch 钳到 32 行。

验证可先做不带计算的 CopyIn→CopyOut 往返，再加入逐行计算；输入编码行号和列号，分别检查第一行、第二行、满批末行、尾批及有效区外哨兵。批量事件只可覆盖已经证明存在相同生产消费关系的数据；API 调用数量本身不能证明硬件指令数或性能收益。

基本接口见 [GM→UB](../../apis/simd_api/basic_api/memory_vector_compute/data_move/data_copy_pad_gm_to_ub.md) 与 [UB→GM](../../apis/simd_api/basic_api/memory_vector_compute/data_move/data_copy_pad_ub_to_gm.md)；跨块写回的语义见[按目标布局搬运](../layouts/strided_placement_and_batched_writeback.md)。
