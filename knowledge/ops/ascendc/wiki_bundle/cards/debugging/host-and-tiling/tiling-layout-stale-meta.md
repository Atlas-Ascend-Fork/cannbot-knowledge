---
title: TilingData 改布局后 kernel 按旧偏移读：重编 kernel 并清动态编译缓存
summary: TilingData 结构体加字段后只重编 host tiling 库，kernel 仍按旧字段偏移解释 tiling buffer，与改动无关的用例出现新的精度失败；重编 kernel 后不清动态编译缓存（kernel_meta）则全量失败，并出现单例 PASS、全量 FAIL 的分裂。修复链是 gen_ops_config 重编 kernel、整包重装、清 kernel_meta 三步。
use_when:
  - "原通过的 bf16 用例单元素超差（precision 99.9999523%），与本次数学改动毫无交集"
  - "触发 kernel 重编后失败面反而扩大到几乎全量，单独跑一个用例却 PASS"
  - "make install 报 file INSTALL cannot find .../ascendc_kernels/binary"
platforms: [950]
exec_model: []
scope: [host, toolchain]
tags: [domain/build, domain/tiling-data, symptom/wrong-result, symptom/test-false-pass, mechanism/stale-artifact, mechanism/tiling-data-layout, technique/rebuild-clean, tool/cmake, tool/opbuild]
status: stable
sources:
  - cannbot-knowledge@c3d47762cd9482933faf6f1787569cc8cd8891c2:ops/ascendc/runbooks/compilation/tilingdata_layout_change_rebuild_kernel_meta.md
---

# TilingData 改布局后 kernel 按旧偏移读：重编 kernel 并清动态编译缓存

## 适用条件

- TilingData（或任何 host 与 kernel 双侧包含的共享结构体，典型位置 `op_kernel/arch35/<op>_tiling_struct.h`）布局变更，叠加增量构建与测试框架的 kernel 动态编译（kernel_meta 缓存）。只改 host 侧纯函数、不动结构体时 kernel 无需重编；预编译二进制模式不经 kernel_meta，缓存问题不适用。
- 在 950（Ascend950PR）加 CANN 9.2.0 上完整闭环：AdamW 类算子向结构体插入两个 float 字段引发的三段现象与三步修复。host 与 kernel 双链路的构建在同构 CANN 版本上的迁移为推断。

## 要点

**判别：先怀疑构建态，再怀疑数学。** 三类信号指向本问题。其一，与本次改动在数学上无交集的用例新失败：结构体在中间插 8 字节后，其后字段偏移整体后移，host 按新布局写、未重编的 kernel 按旧布局读，标志字段读到的是新字段的尾字节。其二，触发 kernel 重编后失败面反而扩大。其三，同一份安装单例 PASS、全量 FAIL，因为单例触发该用例的新鲜编译绕过缓存，全量命中旧缓存条目。TilingUT 通过只说明 host 侧公式正确，恰好佐证问题在构建态。

**机制。** TilingData 是 host tiling 库与 device kernel 之间的共享二进制契约。host 侧是普通 C++ 目标，头文件依赖被 CMake 跟踪、秒级重编；kernel 走 ascendc 编译链，结构体头的变更不触发重编。动态编译缓存按编译输入键控，重编后的新 kernel 与缓存里的旧 kernel 并存，结果随执行方式漂移。

**修复三步。**

```bash
# 1) 重编 device kernel（该目标真正驱动 kernel .o 生成）
cmake --build . --target ascendc_kernels_ascendc_bin_ascend950_gen_ops_config
# 2) 整包构建并安装
bash operators/build.sh <Pkg>_package
# 3) 清 kernel 动态编译缓存目录（kernel_meta），强制按新结构体重编
rm -rf <cache_root>/kernel_meta/*
```

只跑 `cmake --build . --target install` 不够：kernel 二进制目录缺失时报 `file INSTALL cannot find ".../ascendc_kernels/binary/ascend950"`，必须先跑 gen_ops_config 目标；make 输出 Built target 不代表 kernel 已按新结构体重编。清缓存选择整个目录清空：条目按编译输入键控，手工判定哪些受结构体影响不可靠，代价只是下一轮全量重编的分钟级时间，换确定性。gen_ops_config 目标名含 SoC，换芯片对应替换。

**判断是否真的重编过。** kernel 二进制文件名里的哈希由算子名和配置派生，不随源码变化，不能用它判断；看时间戳或比对 md5。

**防御性写法只是缓解。** 新字段追加到结构体尾部可让旧 kernel 读前缀字段不错位，降低爆炸半径，但总长度不匹配仍会错，不作为推荐做法。把共享结构体变更当作破坏性变更对待：变更说明里显式标注需重编 kernel 加清缓存。

## 验证与边界

- 950 加 CANN 9.2.0 实测链条：结构体加字段仅重编 host 后 28 PASS、4 FAIL（bf16 用例 precision 99.9999523%，单元素超差）；重编 kernel 未清缓存 2 PASS、30 FAIL；清 kernel_meta 后恢复 29 PASS、3 FAIL 基线。残余 3 FAIL 属属性精度问题，与构建态无关，勿混同。
- 单例 PASS、全量 FAIL 的另一成因（多 vendor 符号冲突）见关联卡；两者可用 plog 是否出现他人工程路径区分。
- 其他评测框架的动态编译缓存（如 GE 侧 atc_data/kernel_cache）有同类陈旧风险，但键控方式不同，未验证。
- 构建系统为何未跟踪该结构体头对 kernel 目标的依赖未深挖；上游若补上依赖声明，手工三步可省。

## 来源与关联

- 来源：tilingdata_layout_change_rebuild_kernel_meta.md（`ops/ascendc/runbooks/compilation/`），支持判别信号、机制链与三步修复。
- kernel 头改动不触发重编的通用机制见 [改了 kernel 却测旧行为](../../environment/build-and-package/stale-kernel-binary-after-rebuild.md)。
- 单例 PASS、全量 FAIL 的符号冲突成因见 [多 vendor 同名 TilingFunc 符号互抢致 561002](err-561002-tilingfunc-collision.md)。
