# Dump 配置

算子数据 Dump 的初始化、配置及回调注册接口。

- [aclmdl_init_dump.md](aclmdl_init_dump.md)：初始化 Dump，与 aclmdlSetDump 和 aclmdlFinalizeDump 配合使用，支持将算子数据写入文件或通过回调获取。
- [aclmdl_set_dump.md](aclmdl_set_dump.md)：设置 Dump 参数（JSON 配置文件）
- [aclmdl_finalize_dump.md](aclmdl_finalize_dump.md)：Dump 去初始化
- [acldump_reg_callback.md](acldump_reg_callback.md)：Dump 数据回调函数注册
- [acldump_unreg_callback.md](acldump_unreg_callback.md)：Dump 数据回调函数取消注册
- [acldumpGetPath](acldump_get_path.md)：获取 Dump 数据存储路径，方便用户将自定义维测数据保存到同一目录。
- [aclopStartDumpArgs](aclop_start_dump_args.md)：开启算子信息统计功能，与 aclopStopDumpArgs 配合输出算子信息文件。
- [aclopStopDumpArgs](aclop_stop_dump_args.md)：关闭算子信息统计功能，与 aclopStartDumpArgs 配对使用。
- [acldumpGetExceptionInfoPath](acldump_get_exception_info_path.md)：获取异常算子 Dump 数据存储路径，用于 AI Core Error 分析。
- [acldump_save_exception_info.md](acldump_save_exception_info.md)：保存自定义异常 Tensor 数据
