# mask 极性与逐元素对应

## 1 真值分支

先按算子公式确定真/假分支，再生成 vector_bool；内存中的 bool/uint8 元素不是已打包好的寄存器谓词位。

| 算子 | 谓词为真 | 谓词为假 |
|------|----------|----------|
| masked_fill(x, mask, value) | value | x |
| where(mask, x, y) | x | y |

若契约为非零即真，2、255 等非零输入都必须进入真分支，不能只判断是否等于 1。若契约只接受 0/1，先按输入契约校验，不自行扩展语义。

## 2 C API 选择语义

DAV_3510 的 `asc_select(dst, src0, src1, predicate)` 在 predicate 为 1 时选 src0，为 0 时选 src1。因此 masked_fill 的两个数据操作数依次为 value、x；where 依次为 x、y。

来源：`asc-devkit: docs/zh/api/SIMD-API/c_api/reg_compute/reg_permute_sel/asc_select.md`。数据类型使用该原型的 supported_dtypes，不能因 mask 元素是 bool 就假定数据寄存器支持 bool 或 complex。

## 3 有效范围与广播

- 单个 mask 元素整体产生一个逻辑谓词，不能把其 8 个 bit 当作 8 个数据元素的条件。
- mask 与 data 位宽不同时，按同一逻辑元素索引装载、转换并生成谓词；不能直接复用不同粒度的位图。
- mask 可广播时，先按 [Broadcast 规则](../../common/broadcast-rules.md) 构造与 data 相同的逻辑坐标，再执行选择。
- 有效范围 mask 与算子条件 predicate 是两个概念：无效尾部不能因 predicate 为假而执行额外有效写回。store 使用当前数据位宽的有效范围 mask。
- load 的完整读取范围仍须位于已规划 UB 中，谓词不能防止整寄存器 load 越界。

掩码来源：`asc-devkit: docs/zh/api/SIMD-API/c_api/reg_compute/reg_mask/asc_update_mask.md`。

## 4 验收用例

分别测试全假、全真、真假交替、非零但不等于 1、标量广播、尾块及 mask/data 位宽不同的情形。对每个有效逻辑元素用标量公式比较，并检查无效尾部未写出；输入不允许非 0/1 时，非规范值用例应验证拒绝行为。
