# Group Reduce（跨核归约）

> 基础接口按 C API 与类型来源（`skill:asc-harness-query-find-kernel-apis`） 选择。DAV_2201 的 UB Vector C API 与 DAV_3510 的 VF Reg C API 不可混用；已删除无等价 C 接口的高阶/队列调用片段，保留分块算法。下文的索引、预算、调度辅助函数不是新增 C API。

## 3. Group Reduce（跨核归约）

**适用场景**: R 太大，单核无法遍历完；同时 A 轴太小不能充分利用多核

### 3.1 两阶段执行模型

```
Phase 1（各核独立）:
  ┌──────┐  ┌──────┐  ┌──────┐
  │Core 0│  │Core 1│  │Core 2│
  │R[0:K]│  │R[K:2K]│ │R[2K:N]│
  └──┬───┘  └──┬───┘  └──┬───┘
     │          │          │
     ↓          ↓          ↓
  workspace[0] workspace[1] workspace[2]
     ↓          ↓          ↓
  ┌────────────────────────────┐
  │        显式跨核阶段协议()           │
  └────────────────────────────┘
     ↓
Phase 2（合并核）:
  read workspace[0..coreNum]
  merge all partials → final output
```

### 3.2 Phase 1 实现模板


### 3.3 Phase 2 实现模板


### 3.4 Welford Group Reduce（统计归约专用）

对于 reduce_var，Phase 1 输出的是 (partial_mean, partial_M2, partial_count) 三元组，
Phase 2 用 Welford 合并公式合并：
