# Runtime API Hook 接口

CANN Runtime API Hook 接口：支持性能分析工具通过注入 Hook 函数的方式拦截 Runtime 接口调用，用于 Profiling 等场景。

- [aclrtApiInjectionSetFunc](aclrt_api_injection_set_func.md)：将指定名称的Runtime接口指向对应的Hook函数实现。设置后，调用该Runtime接口时将跳转到Hook函数执行。
- [aclrtApiInjectionGetFunc](aclrt_api_injection_get_func.md)：获取指定名称的Runtime接口的原始实现函数指针和当前实现函数指针。
