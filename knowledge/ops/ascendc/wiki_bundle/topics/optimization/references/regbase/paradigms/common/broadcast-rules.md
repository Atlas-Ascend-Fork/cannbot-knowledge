# Broadcast 规则

## 0. 路线总纲

**术语**：**B 轴** = 广播轴（即 `inShape=1 && outShape>1` 的轴）；**A 轴** = 非广播轴（两端等长）；**尾轴 B** = B 轴位于最内维。

按需要 broadcast「数据所在位置」与「是否有可融合的后续计算」选路线：

| 场景 | 路线 |
|------|------|
| 数据在 GM（算子原始输入），需要广播形态 | **路线 1：NDDMA 搬运随路 broadcast** |
| 数据在 UB（中间计算结果），需要广播形态 | **路线 2：UB 内向量 broadcast**（若紧随的计算可与其合并在同一 VF，用 2.3 融合特例：广播结果不写入 UB，直接在寄存器内参与计算） |

**判定约束**：确定 broadcast 源的位置时，cast 视为透明——如 `broadcast(cast(y))`：源认定为 GM 上的 y，走路线 1（cast 在广播之后按 broadcast 后的 shape 做）。broadcast 前的操作是其他计算算子（add、mul、reduce、transpose、matmul、concat…）时，视为数据在 UB。

---

## 1. 路线 1：NDDMA 随路 broadcast（数据在 GM）

**结论**：broadcast 在 GM→UB 搬运阶段由 NDDMA 完成，零向量指令，不区分尾轴 / 非尾轴 B 轴，统一用「每轴 stride 描述」表达（B 轴 `srcStride=0` 原地重读）。搬入后 UB 内即广播展开形态，后续计算直接消费，无需额外 UB buffer。

**NDDMA 指令参考**：各维 loop size 与 stride、`asc_ndim_copy_dci` 缓存一致性、维度上限与实际形状、随路 broadcast 填法、硬件约束汇总，分别见 [nddma-rules.md](nddma-rules.md) §2.2 / §3.1 / §3.2-3.3 / §4.1 / §5。接口为 `asc_set_ndim_loop0_stride` 至 `asc_set_ndim_loop4_stride` 配合 `asc_ndim_copy_gm2ub`，stride 单位为元素，目的 stride 在前、源 stride 在后；缓存失效操作仅在所述一致性场景需要。

---

## 2. 路线 2：UB 内向量 broadcast（数据在 UB）

**结论**：broadcast 只能在 UB 内完成时，全部用**寄存器级（Reg）向量指令手写**，不调用高阶 Broadcast API。按最内轴是否为 B 轴二选一：**尾轴 B——读一个、写一串**；**非尾轴 B——读一串、重复写**。

**通用原则**（任意轴型 AB / BA / ABA / ABAB…，由 shape 在 kernel 内直接推导）：

- 源与目标（下称 src / dst）同维数：**B 轴** src 长 1、dst 长 n；**A 轴**两端等长；
- 遍历：外层各轴每轴一层循环，地址 = 各轴下标 × 该轴 stride，逐项相加（src 的 B 轴长度为 1，下标恒为 0，即源不前进、被重复读取）；最内一或二维套 2.1 / 2.2 之一（最内轴是 B 轴 → 2.1，否则 → 2.2），代码只写最内二维，超过 4 维时最外面的轴套循环包住；dst 一整块连续铺开，顺序往后写；
- 标量源（`srcSize == 1`）：已有标量值时用 `asc_duplicate_scalar(reg, scalar, mask)` 填寄存器；值仍在 UB 时用 `asc_loadalign_brc_elem(reg, src)`，然后按 2.1 的写法重复落 UB。

### 2.1 尾轴 B（AB）：读一个、写一串

场景：src `[size0, 1]` → dst `[size0, size1]`（size1 = B 轴长）。


要点：
- 用 `asc_loadalign_brc_elem(reg, srcUb + i)` 将该行的一个元素广播到寄存器；实际源地址按 dtype 对齐。
- 非对齐目的行使用 `vector_store_unalign` 状态和 `asc_storeunalign(dst, state, reg, validCount)`；手动推进目的地址，连续写复用状态，最后用 `asc_storeunalign_post(base, state, endOffset)` 收尾，`base + endOffset` 必须等于本段结束地址。
- 若每次写出的起点均为 32B 对齐，可用 `asc_storealign(dst, reg, mask)`。8/16/32 位元素分别用 `asc_update_mask_b8/b16/b32(remaining)` 生成 mask；remaining 引用传入、内部递减，不再手动扣减。float 每寄存器 64 个元素，不能把 256B 的寄存器字节数当作元素步长。

### 2.2 非尾轴 B（BA）：读一串、重复写

场景：src `[1, size1]` → dst `[size0, size1]`（size0 = B 轴长即重复份数，size1 = 段长）。


要点：
- 以每寄存器可容纳的元素数切分 size1，逐块读入并向各目标行写出；`size1` 不超过一寄存器时只需读一块，整寄存器长度不能误判为零次访问。
- 非对齐源的每次独立读取，先 `asc_loadunalign_pre(loadState, src)`，再 `asc_loadunalign(reg, loadState, src)`，两次调用使用同一地址。后者不更新源指针，手动改变地址后必须重新 pre。
- 连续读取可选 `asc_loadunalign_postupdate(reg, loadState, srcPtr, count)`；它更新源指针与缓存状态，count 是元素步长，不是有效读取长度。仅沿自动更新后的地址继续读取时可复用 pre 状态，改变源行或跳转地址后重新 pre。
- 重复写不同目标行不属于连续写流：每行独立维护 store 状态并收尾；不能用一个未收尾的状态跨越目的地址间隙。

### 2.3 与计算融合的特例形态

**结论**：broadcast 的输出仅被紧随计算消费、且可合并在同一 VF 内时，广播结果不写入 UB，直接以寄存器内广播形态参与计算，体现为 **load 的分布模式** 或 **store 的重复次数**：`load → 计算 → store` 。

**通用流程**（以 `x - broadcast(y)` 类融合为例）：每轮按 dst 最内轴的一寄存器元素数处理（整轮 + 尾轮，同 2.1 / 2.2）——用 `asc_loadalign_brc_elem` 构造尾轴 B 的广播寄存器，或按非尾轴 B 读取一段 y → load 对应位置的 x → `asc_sub` → store。参与计算的 dtype 须同时满足各原型的类型约束。

**两种形态**（差异仅在 y 侧 load）：

1. **尾轴 B（AB）**：y 侧 load 随路广播（1 元素 → 全 lane），寄存器内即广播形态 → 计算 → store 一次写出 size1 个（超 VL 时 for 循环）。
2. **非尾轴 B（BA）**：y 侧按块读取并复用寄存器；每个目标行分别读取对应的 x、执行计算并写回。只有广播物化本身可重复写同一寄存器，不能把某行的 `x - y` 结果直接复制给其他行。

### 2.4 对齐选择原则

| 情形 | load | store |
|------|------|-------|
| 按 dtype 对齐，但不保证 32B 对齐 | `asc_loadunalign_pre` + `asc_loadunalign`；连续读取可用 `asc_loadunalign_postupdate` | `asc_storeunalign` + `asc_storeunalign_post` |
| 每次访问起点均为 32B 对齐 | `asc_loadalign` | `asc_storealign` + `asc_update_mask_b8/b16/b32` |

- load 的完整寄存器读取不受 store mask 或 validCount 保护。非对齐 load 还会访问向下 32B 对齐的前置块；必须为实际读取范围预留有效 UB 存储，不仅检查逻辑元素数。store 的实际访问和收尾范围也必须位于已规划 UB 内。
- `asc_storeunalign` 的 count 为本次有效元素数，不超过一寄存器容量；它不更新 dst。`asc_storeunalign_post` 的 int32_t offset 为相对 base 的结束元素偏移，不是字节数，也不是固定填 0。
- 若使用 `asc_storeunalign_postupdate` 的立即数偏移搬出模式，须按该模式配套 `asc_storeunalign_post_postupdate` 收尾；不能与普通 store 的指针更新、收尾规则混用。
- 上述 Reg 接口用于 DAV_3510 的 AIV VF。来源：`asc-devkit: docs/zh/api/SIMD-API/c_api/reg_compute/load/asc_loadunalign_pre.md`、`asc-devkit: docs/zh/api/SIMD-API/c_api/reg_compute/load/asc_loadunalign.md`、`asc-devkit: docs/zh/api/SIMD-API/c_api/reg_compute/load/asc_loadunalign_postupdate.md`、`asc-devkit: docs/zh/api/SIMD-API/c_api/reg_compute/store/asc_storeunalign.md`、`asc-devkit: docs/zh/api/SIMD-API/c_api/reg_compute/store/asc_storeunalign_post.md`、`asc-devkit: docs/zh/api/SIMD-API/c_api/reg_compute/store/asc_storeunalign_postupdate.md`、`asc-devkit: docs/zh/api/SIMD-API/c_api/reg_compute/store/asc_storeunalign_post_postupdate.md`。

| 原型组 | supported_dtypes |
|--------|------------------|
| 上述非对齐 load / store 的矢量数据寄存器搬运原型 | `int4b_t`, `int8_t`, `uint8_t`, `fp4x2_e2m1_t`, `fp4x2_e1m2_t`, `hifloat8_t`, `fp8_e8m0_t`, `fp8_e5m2_t`, `fp8_e4m3fn_t`, `int16_t`, `uint16_t`, `half`, `bfloat16_t`, `int32_t`, `uint32_t`, `float`, `int64_t` |
| `asc_loadalign_brc_elem` | `int4b_t`, `int8_t`, `uint8_t`, `fp4x2_e2m1_t`, `fp4x2_e1m2_t`, `hifloat8_t`, `fp8_e8m0_t`, `fp8_e5m2_t`, `fp8_e4m3fn_t`, `int16_t`, `uint16_t`, `half`, `bfloat16_t`, `int32_t`, `uint32_t`, `float` |

`int4b_t` 对应 `vector_int4x2_t`；packed 4 位类型的计数按其原型核实，不直接套用普通 8/16/32 位元素的掩码规则。非对齐搬运支持 `int64_t` 不代表单元素广播或后续算术也支持；表中不含 complex、double、uint64_t。广播与掩码来源：`asc-devkit: docs/zh/api/SIMD-API/c_api/reg_compute/load/asc_loadalign_brc_elem.md`、`asc-devkit: docs/zh/api/SIMD-API/c_api/reg_compute/reg_broadcast/asc_duplicate_scalar.md`、`asc-devkit: docs/zh/api/SIMD-API/c_api/reg_compute/reg_mask/asc_update_mask.md`。声明见 `asc-devkit: include/c_api/reg_compute/load/loadunalign.h`、`asc-devkit: include/c_api/reg_compute/store/storeunalign.h`。

---

## 3. 指令速查

| 指令 / 手段 | 用途 | 所属路线 |
|-------------|------|----------|
| `asc_set_ndim_loop0_stride` 至 loop4 + `asc_ndim_copy_gm2ub`，B 轴源 stride=0 | 搬运随路广播 | 1 |
| `asc_duplicate_scalar(reg, scalar, mask)` | 标量广播填充（V 通路） | 2 |
| `asc_loadalign_brc_elem(reg, src)` | 读 1 元素 → 全 lane（尾轴 B 广播形态构造） | 2 |
| `asc_loadalign` / `asc_loadunalign_pre` + `asc_loadunalign` | 常规读（对齐 / 非对齐） | 2 |
| `asc_loadunalign_postupdate` | 连续读取并更新源指针与非对齐状态 | 2 |
| `asc_update_mask_b8/b16/b32` | 生成 mask（uint32_t 元素计数引用传入，内部递减） | 2 |
| `asc_storealign(dst, reg, mask)` | 对齐写 | 2 |
| `asc_storeunalign(dst, state, reg, count)` + `asc_storeunalign_post(base, state, endOffset)` | 非对齐流式连续写（末尾收尾） | 2 |
