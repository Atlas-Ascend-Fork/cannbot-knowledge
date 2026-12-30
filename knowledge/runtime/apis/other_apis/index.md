# 其他接口

日志输出、数据类型查询、版本查询、平台信息查询、Stream 扩展及 Host 函数回调等辅助接口。

- [acl_data_type_size.md](acl_data_type_size.md)：获取数据类型大小
- [aclFloat16ToFloat](acl_float16_to_float.md)：将 aclFloat16 类型转换为 float32 类型。NaN/Inf 不保留语义。
- [aclFloatToFloat16](acl_float_to_float16.md)：将 float32 转换为 aclFloat16。NaN 和无穷大按符号位转换为 65504 或 −65504。
- [aclrt_get_version.md](aclrt_get_version.md)：查询 ACL 接口版本号。CANN 9.2.0 起已废弃，请使用 aclsysGetVersionNum 或 aclsysGetVersionStr。
- [aclsys_get_cann_version.md](aclsys_get_cann_version.md)：查询 CANN 版本号（已废弃）
- [aclsysGetVersionNum](aclsys_get_version_num.md)：根据软件包名称查询数值类型版本号。
- [aclsysGetVersionStr](aclsys_get_version_str.md)：根据软件包名称查询字符串类型版本号。
- [aclplatformGetInstructionInfo](aclplatform_get_instruction_info.md)：根据核类型查询指定指令的相关属性信息。
