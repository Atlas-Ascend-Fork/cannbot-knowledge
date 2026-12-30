# 日志接口

模块日志记录、级别校验及设备 plog 日志回调注册接口。

- [alog_record.md](alog_record.md)：记录各模块产生的日志（该接口后续版本将废弃）。
- [alog_check_debug_level.md](alog_check_debug_level.md)：校验调测日志级别（该接口后续版本将废弃）。
- [acllogRecord](acllog_record.md)：记录用户模块日志。moduleId 范围为 0xff00 至 0xffff，运行日志不记录 DLOG_DEBUG 级别的消息。
- [acllog_va_list.md](acllog_va_list.md)：通过 va_list 记录日志
- [acllog_check_debug_level.md](acllog_check_debug_level.md)：校验用户模块日志级别
- [acllog_register_callback.md](acllog_register_callback.md)：注册设备 plog 回调
- [acllog_unregister_callback.md](acllog_unregister_callback.md)：注销设备 plog 日志回调。注销成功后新的分发不再选中该回调，已复制到分发列表的回调仍可能执行。
- [aclAppLog](acl_app_log.md)：将日志记录到日志文件中，提供 ACL_APP_LOG 宏封装。
