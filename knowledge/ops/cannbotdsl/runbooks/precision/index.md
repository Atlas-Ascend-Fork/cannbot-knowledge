# precision

- [用一个实现的分块 golden 评判另一个实现时，怎样区分数值路径差异与数学错误？](attention_rounding_aware_comparison.md)：BF16 与 FP64 golden 差异应区分算法错误与数值树舍入；诊断比较不替代原 checker，也不把竞品当 golden。
- [相同 attention 输出是否意味着 LSE 也能直接对拍？](attention_sink_lse_contract.md)：sink 与 LSE 处理位置可能导致同名 attention 输出不等；先固定 logaddexp、空行、缩放和原精度标准。
- [量化 Sparse MLA 的任意页大小怎样使用精确整数向量寻址，并计入完整预处理成本？](quantized_arbitrary_page_integer_addressing.md)：任意页大小的整数寻址需验证商余校正、宽偏移与页表；受限形状通过不能外推全部运行时 page size。
- [不同KV打包格式能否直接比较attention？](quantized_decode_layout_contract.md)：量化 Decode 比较先核对 FP8/FP4 打包、scale、页表与有效索引；逻辑 dtype 相同不代表字节布局兼容。
- [量化 attention 的地址预处理从32位扩展到64位，怎样确认测试覆盖了高位进位？](quantized_wide_offset_validation.md)：宽地址验证需实际超过 4 GiB 的访问；最终转宽不修复早期 32 位偏移溢出，静态类型检查不能代替边界输入。
