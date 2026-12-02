# compilation

- [CANNBot-DSL 中逻辑等价的 constexpr 条件为何仍报 FE201，如何修复并保持内层循环的成本边界？](dsl_constexpr_guard_definite_assignment.md)：constexpr 逻辑等价仍可能触发确定赋值失败；核对定义与消费的实际静态条件，不修改生成 ASC 掩盖源码问题。
- [CANNBot-DSL 如何把已有编译元数据传到私有 Vector 的 const_expr，按完整编译族选择优化或原算法回退，同时保持公开导出 ABI？](dsl_private_constexpr_family_routing.md)：私有 constexpr 家族路由须共用 producer/consumer 条件并核对公开 ABI、完整生成物；CPU 编译不等于 NPU 验收。
- [把调优实现拆到私有模块后，怎样保证 Native/AOT 路径仍可使用？](dsl_private_kernel_native_packaging.md)：私有 kernel Native 打包需核对导出、注册、编译键与实际加载库存；Python 路由成功不能代替部署验证。
