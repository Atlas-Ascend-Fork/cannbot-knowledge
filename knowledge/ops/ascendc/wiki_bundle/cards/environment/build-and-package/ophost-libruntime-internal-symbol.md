---
title: op_host tiling 直连 libruntime 内部符号：构建能过、安装拒装 undefined symbol
summary: 在 tiling 代码里用 extern C 声明并调用 libruntime 的 rtSetDevice、rtMemcpy，构建可以通过，算子包安装时校验 libcust_opsproto_rt2.0.so 报 undefined symbol 并拒装。op_host 产物不链接 libruntime；改用框架机制（HostInputs 注册）让数据到 host，不再手工搬。
use_when:
  - 安装器报 Shared library validation failed，提示只有 --force 能跳过
  - tiling 代码为了读设备侧数据，直接调用 libruntime 的 rt 系列 C 接口
  - nm -D libruntime.so 里有 T 定义，公开头文件却 grep 不到声明
platforms: [950]
exec_model: []
scope: [host]
tags: [domain/build, symptom/install-failure, symptom/link-error, mechanism/namespace-lookup, api/rtSetDevice, api/rtMemcpy, api/dlsym, tool/opbuild, tool/ld]
status: stable
sources:
  - cannbot-knowledge@c3d47762cd9482933faf6f1787569cc8cd8891c2:ops/ascendc/runbooks/compilation/op_host_extern_c_libruntime_undefined_symbol.md
---

# op_host tiling 直连 libruntime 内部符号：构建能过、安装拒装 undefined symbol

## 适用条件

- 自定义算子的 op_host（tiling、op_proto）代码想直接调用 Runtime 内部 C 接口（rtMemcpy、rtSetDevice、rtGetDevice 等），典型动机是在 tiling 里做一次 Device 到 Host 的拷贝。
- 实测在 Ascend 950 系列加 CANN 9.1.0 完成：extern 直连被拒装，改框架机制后安装与 tiling 执行正常。
- 不覆盖 op_kernel（设备侧）代码；libascendcl.so 的公开 ACL 接口（如 aclrtMemcpy）在算子包之外的可执行程序里正常可用，不受本卡约束。

## 要点

**报错形态：构建成功、安装校验拒装。** tiling 文件里 extern C 声明并调用：

```cpp
extern "C" int32_t rtSetDevice(int32_t deviceId);
extern "C" int32_t rtMemcpy(void* dst, size_t destMax, const void* src, size_t count, int32_t kind);
```

构建通过，因为 extern C 声明在编译期不产生链接依赖。安装 custom_opp_ubuntu_x86_64.run 时报：

```text
[ops_custom] [ERROR] Failed to load libcust_opsproto_rt2.0.so wish env ASCEND_HOME_PATH(<CANN 安装根>),error message is libcust_opsproto_rt2.0.so: undefined symbol: rtSetDevice.
[ops_custom] [ERROR] Shared library validation failed. To skip this validation and continue installation, run this package again with --force.
```

包被拒装。机制：op_proto 与 op_host 的产物 .so 在安装时做动态加载校验，这些库不链接 libruntime.so，对 rtSetDevice、rtMemcpy 这类内部符号的未定义引用在校验时直接判失败。ldd 可见 tiling .so 依赖 libruntime 不代表自定义库会对这些符号做静态解析，安装校验才是关卡。

**核对符号属性。** `nm -D $ASCEND_HOME_PATH/lib64/libruntime.so | grep -E "rtMemcpy|rtSetDevice"` 能看到 T 定义，但公开头文件里 grep 不到任何声明：符号存在、无 ABI 承诺、不可静态链接。

**处理：改用框架机制，不在 tiling 里手工搬数据。** 已验证的出路是把输入注册为 HostInputs，由框架完成 Device 到 Host 的数据搬运；移除 extern 直连后包正常安装，tiling 正常执行。不要用 --force 跳过校验强装：运行期加载 tiling .so 时同样会因未定义符号崩溃，且掩盖问题。dlsym(RTLD_DEFAULT, "rtMemcpy") 运行时解析理论上不产生静态未定义引用，但同场景实测 tiling 内 dlsym("aclrtMemcpy") 的 D2H 调用会挂起（60 秒无输出，机制未定位），不能当作已验证的替代路线。

## 验证与边界

- 实测：extern 直连三个符号的构建成功与安装拒装；nm -D 确认符号导出；改 HostInputs 后安装与 tiling 执行恢复。平台为 Ascend 950 加 CANN 9.1.0。
- dlsym 兜底路线未受验证且有挂起反例，评估前需先最小化复现挂起。
- 内部符号无 ABI 承诺，跨 CANN 版本易碎；本卡的符号集合（rtSetDevice 等）随版本变化时先重新核对 nm -D 输出。

## 来源与关联

- 来源：op_host_extern_c_libruntime_undefined_symbol.md（ops/ascendc/runbooks/compilation/），支持报错形态、符号核对命令与 HostInputs 出路。
- 符号可见性与前缀规则见 [全局符号加 ascendc 前缀](../../debugging/compile-errors/ascendc-prefix-global-symbols.md)；算子包安装布局见 [自定义算子包 vendors 目录布局](vendor-install-layout.md)。
