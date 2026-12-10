---
type: Guide
title: kernel.warmup：只编译不执行的预热用法
description: Triton kernel.warmup 的正确用法与边界：dtype 占位免分配设备内存、未对齐指针必须传真实张量、Autotune 下逐候选配置编译与 FutureKernel 处理、warmup 不做 benchmark 不选优、缓存命中验证方法。
tags: [task.testing, topic.compilation]
status: stable
sources:
- resource: https://github.com/triton-lang/triton-ascend/blob/ae07d3d13917a53300bb74127604242f7bf02f2e/docs/zh/debug_guide/warmup_guide.md
  role: primary
- resource: https://github.com/triton-lang/triton-ascend/blob/ae07d3d13917a53300bb74127604242f7bf02f2e/README_zh.md
  role: supporting
created_at: '2026-11-06T08:33:39Z'
updated_at: '2026-11-06T08:33:39Z'
platforms: [a2, a3, '950']
---


# kernel.warmup：只编译不执行的预热用法
触发条件：希望在服务启动或 CI 阶段提前承担 Triton kernel 的编译开销，或只验证 kernel 能否编译
而不实际执行。
## 1. 机制与适用场景
`kernel.warmup(*args, grid=...)` 只编译 kernel，不执行；编译产物写入 Triton 缓存，后续真实
launch 直接命中。适用场景：
- **降低首次推理时延**：真实请求不再等待编译，冷启动无卡顿；
- **提前暴露编译错误**：编译问题在启动或 CI 阶段即可发现，避免推迟到运行时；
- **只验证编译、不执行**：可不分配输出、不实际运行，仅确认 kernel 能否编译。
## 2. 普通 JIT kernel
`warmup()` 只依赖参数类型和指针属性，不读取张量内容，因此可以用 dtype 占位、不分配设备内存
（设备内存紧张或启动脚本尚未准备输入数据时尤其方便）：
```python
compiled = add_kernel.warmup(
    torch.float32, torch.float32, torch.float32, n,
    BLOCK_SIZE=256, grid=grid,
)
print(compiled.metadata)
```
两个要点：
- `grid` 必须显式传入；
- 返回值是 `CompiledKernel`，可以读取 `metadata`、`asm` 等编译结果。
**什么时候必须传真实张量**：dtype 占位符按“指针 16 字节对齐”的普通张量处理；如果真实输入是
切片、偏移视图等可能未对齐的指针，应传真实张量，否则编译特化可能不同：
```python
x = torch.randn(n, device="npu", dtype=torch.float32)
y = torch.randn(n, device="npu", dtype=torch.float32)
out = torch.empty_like(x)
compiled = add_kernel.warmup(x, y, out, n, BLOCK_SIZE=256, grid=grid)
```
## 3. Autotune kernel
带 `@triton.autotune` 的 kernel，warmup 会编译**每个候选配置**：
```python
handles = add_kernel_autotune.warmup(
    torch.float32, torch.float32, torch.float32, n, grid=grid,
)
kernels = [h.result() if hasattr(h, "result") else h for h in handles]
```
与普通 kernel 的三点不同：
- 返回值是列表，每个候选配置一项；Ascend 后端默认并行编译，元素可能是 `FutureKernel`，
  用 `.result()` 取到 `CompiledKernel` 后统一处理；
- `configs=[]` 的自动 Tiling 同样支持；并行编译的异常会在 `warmup()` 返回前抛出；
- warmup **不做 benchmark、不选最优配置**——选优仍发生在第一次真实 launch，不要把 warmup
  当作“选优预热”。
## 4. 注意事项（失效边界）
- warmup 不会读写输入输出，也**不会**发现越界、数值错误、UB 溢出等运行时问题；这些仍要靠
  真实执行与精度对比来发现。
- warmup 的收益依赖缓存命中：真实 launch 应与 warmup 使用相同的 Triton 缓存目录
  （`TRITON_CACHE_DIR`）和编译选项。
- 验证是否命中：开启 `TRITON_DEBUG=1`，真实 launch 命中缓存后不会再出现该 kernel 的编译日志。
- 来源 host 说明：本卡来源页只存在于 `github.com/triton-lang/triton-ascend`（固定 commit），gitcode 镜像停留在旧版本，故未重钉。

## 参考

- [warmup_guide.md](https://github.com/triton-lang/triton-ascend/blob/ae07d3d13917a53300bb74127604242f7bf02f2e/docs/zh/debug_guide/warmup_guide.md)（primary）
- [README_zh.md](https://github.com/triton-lang/triton-ascend/blob/ae07d3d13917a53300bb74127604242f7bf02f2e/README_zh.md)（supporting）

