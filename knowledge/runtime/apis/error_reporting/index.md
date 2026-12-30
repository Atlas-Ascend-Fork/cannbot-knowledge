# 错误上报

预定义与自定义错误码注册和上报接口。

- [ReportInnerErrMsg](report_inner_err_msg.md)：上报 CANN 内部错误信息。格式化正文、调用位置后缀及末尾空字符合计不得超过 1024 字节。
- [ReportPredefinedErrMsg](report_predefined_err_msg.md)：上报 CANN 预定义用户错误。带参数时 key 和 value 须等长，返回 0 不能单独证明错误已记录。
- [ReportUserDefinedErrMsg](report_user_defined_err_msg.md)：开发者上报自定义错误码，推荐使用 U 码段（如 EU0001）。
- [register_format_error_message.md](register_format_error_message.md)：注册 JSON 格式错误码
