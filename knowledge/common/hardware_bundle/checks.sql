-- ----------------------------------------------------------------------------------------------------------
-- Copyright (c) 2026 Huawei Technologies Co., Ltd.
-- This program is free software, you can redistribute it and/or modify it under the terms and conditions of
-- CANN Open Software License Agreement Version 2.0 (the "License").
-- Please refer to the License for details. You may not use this file except in compliance with the License.
-- THIS SOFTWARE IS PROVIDED ON AN "AS IS" BASIS, WITHOUT WARRANTIES OF ANY KIND, EITHER EXPRESS OR IMPLIED,
-- INCLUDING BUT NOT LIMITED TO NON-INFRINGEMENT, MERCHANTABILITY, OR FITNESS FOR A PARTICULAR PURPOSE.
-- See LICENSE in the root of the software repository for the full text of the License.
-- ----------------------------------------------------------------------------------------------------------

-- ============================================================================
-- 昇腾 NPU 硬件模型 · 数据校验
-- ============================================================================
-- 每一段以 “-- check: 名称” 开头，后面是一条必须返回 0 行的 SELECT。
-- 任何一行输出都表示校验没有通过：第一列是校验名称，第二列是出问题的记录。
--
--   sqlite3 hardware.sqlite3 < checks.sql       没有输出即全部通过
--   python3 query.py check                       逐项列出结果
--
-- 这里的校验补充 schema.sql 的约束：外键、CHECK 与触发器在写入时就已强制执行，
-- 这里查的是它们管不到的跨表关系、口径一致性与核内边界护栏。
-- ============================================================================

-- check: 组件规格引用的组件必须与规格同架构
SELECT 'spec-component-arch' AS check_name, s.spec_key AS detail
  FROM component_spec s JOIN component c ON c.component_id = s.component_id
 WHERE c.npu_arch_id <> s.npu_arch_id;

-- check: 芯片型号规格引用的型号必须与规格同架构
SELECT 'spec-product-arch' AS check_name, s.spec_key AS detail
  FROM product_spec s JOIN product p ON p.product_id = s.product_id
  JOIN product_series ps ON ps.series_id = p.series_id
 WHERE ps.npu_arch_id <> s.npu_arch_id;

-- check: SKU 规格引用的规格型号与组件必须与规格同架构
SELECT 'spec-sku-arch' AS check_name, s.spec_key AS detail
  FROM sku_spec s JOIN sku k ON k.sku_id = s.sku_id
  JOIN product p ON p.product_id = k.product_id
  JOIN product_series ps ON ps.series_id = p.series_id
  LEFT JOIN component c ON c.component_id = s.component_id
 WHERE ps.npu_arch_id <> s.npu_arch_id
    OR (c.component_id IS NOT NULL AND c.npu_arch_id <> s.npu_arch_id);

-- check: 规格分档规格引用的分档必须与规格同架构
SELECT 'spec-binning-arch' AS check_name, s.spec_key AS detail
  FROM binning_spec s JOIN binning b ON b.binning_id = s.binning_id
  JOIN product_series ps ON ps.series_id = b.series_id
 WHERE ps.npu_arch_id <> s.npu_arch_id;

-- check: 四张规格表的 spec_key 必须全局唯一
SELECT 'spec-key-global-unique' AS check_name, spec_key AS detail
  FROM (
    SELECT spec_key FROM component_spec
    UNION ALL SELECT spec_key FROM product_spec
    UNION ALL SELECT spec_key FROM binning_spec
    UNION ALL SELECT spec_key FROM sku_spec
  )
 GROUP BY spec_key
HAVING COUNT(*) > 1;

-- check: 规格分档必须登记了规格、归属它的规格型号或指向它的编号规则位段
SELECT 'binning-unused' AS check_name, b.code AS detail
  FROM binning b
 WHERE NOT EXISTS (SELECT 1 FROM binning_spec v WHERE v.binning_id = b.binning_id)
   AND NOT EXISTS (SELECT 1 FROM sku_binning x WHERE x.binning_id = b.binning_id)
   AND NOT EXISTS (SELECT 1 FROM sku_code_rule_segment g WHERE g.binning_id = b.binning_id);

-- check: 同一系列的同一条规格轴上，两个档位在同一指标上的取值不能相同
SELECT 'binning-duplicate-value' AS check_name, group_concat(DISTINCT b.code) AS detail
  FROM binning b JOIN binning_spec v ON v.binning_id = b.binning_id
 GROUP BY b.series_id, b.axis, v.metric_id, v.value_numeric
HAVING COUNT(DISTINCT b.binning_id) > 1;

-- check: 每个规格型号至少归属一个规格分档
SELECT 'sku-without-binning' AS check_name, k.code AS detail
  FROM sku k
 WHERE NOT EXISTS (SELECT 1 FROM sku_binning x WHERE x.sku_id = k.sku_id);

-- check: 规格型号归属、规格分档、编号规则及其位段的来源行号必须是正整数
SELECT 'identity-source-line' AS check_name, detail FROM (
  SELECT 'sku_binning ' || k.code || ' -> ' || b.code AS detail, x.source_line AS line
    FROM sku_binning x JOIN sku k ON k.sku_id = x.sku_id JOIN binning b ON b.binning_id = x.binning_id
  UNION ALL
  SELECT 'binning ' || b.code, b.source_line FROM binning b
  UNION ALL
  SELECT 'sku_code_rule ' || r.code, r.source_line FROM sku_code_rule r
  UNION ALL
  SELECT 'sku_code_rule_segment ' || r.code || ' ' || g.segment || '=' || g.value, g.source_line
    FROM sku_code_rule_segment g JOIN sku_code_rule r ON r.rule_id = g.rule_id
) WHERE line IS NULL OR line < 1;

-- check: 数值型指标必须有数值
SELECT 'spec-numeric-value' AS check_name, s.spec_key AS detail
  FROM v_spec s JOIN metric m ON m.code = s.metric_code
 WHERE m.value_type = 'numeric' AND s.value_numeric IS NULL;

-- check: 文本型指标必须有文本
SELECT 'spec-text-value' AS check_name, s.spec_key AS detail
  FROM v_spec s JOIN metric m ON m.code = s.metric_code
 WHERE m.value_type = 'text' AND (s.value_text IS NULL OR s.value_text = '');

-- check: 数值型规格的单位必须与指标同量纲，且是规范单位或无法换算的计数单位
SELECT 'spec-canonical-unit' AS check_name, s.spec_key AS detail
  FROM v_spec s JOIN metric m ON m.code = s.metric_code
  LEFT JOIN unit u ON u.code = s.unit_code
 WHERE m.value_type = 'numeric'
   AND (s.unit_code IS NULL OR u.unit_dimension_id <> m.unit_dimension_id
        OR (u.is_base <> 1 AND u.scale_to_base IS NOT NULL));

-- check: 同一对象、同一指标、同一组条件下只能有一条规格
SELECT 'spec-duplicate-signature' AS check_name, group_concat(spec_key) AS detail
  FROM v_spec
 GROUP BY arch_code, subject_kind, subject, COALESCE(sku_code, ''), COALESCE(binning_code, ''), metric_code, COALESCE(conditions, '')
HAVING COUNT(*) > 1;

-- check: 采信程度为 verified 的规格必须带原文摘录
SELECT 'spec-quote-required' AS check_name, s.spec_key AS detail
  FROM v_spec s
 WHERE s.evidence = 'verified' AND (s.source_quote IS NULL OR trim(s.source_quote) = '');

-- check: 规格的来源行号必须是正整数
SELECT 'spec-source-line' AS check_name, s.spec_key AS detail
  FROM v_spec s
 WHERE s.source_line IS NULL OR s.source_line < 1;

-- check: 组件的 node_key 必须是父节点 node_key 的下一级
SELECT 'component-node-key-path' AS check_name, c.node_key AS detail
  FROM component c JOIN component p ON p.component_id = c.parent_id
 WHERE p.parent_id IS NOT NULL AND substr(c.node_key, 1, length(p.node_key) + 1) <> p.node_key || '/';

-- check: 每个架构有且只有一个根节点
SELECT 'component-root-single' AS check_name, a.code AS detail
  FROM npu_arch a LEFT JOIN component c ON c.npu_arch_id = a.npu_arch_id AND c.parent_id IS NULL
 GROUP BY a.npu_arch_id
HAVING COUNT(c.component_id) <> 1;

-- check: 组件树不能有环（子节点的路径必须比父节点长，有环时必然有一条边不满足）
SELECT 'component-parent-cycle' AS check_name, c.node_key AS detail
  FROM component c JOIN component p ON p.component_id = c.parent_id
 WHERE p.parent_id IS NOT NULL AND length(p.node_key) >= length(c.node_key);

-- check: 组件的来源行号必须是正整数
SELECT 'component-source-line' AS check_name, c.node_key AS detail
  FROM component c WHERE c.source_line IS NULL OR c.source_line < 1;

-- check: 单元数据类型与 Cube Mmad 及相对算力表的组件必须与记录同架构
SELECT 'dtype-component-arch' AS check_name, detail FROM (
  SELECT 'unit_dtype:' || d.unit_dtype_id AS detail
    FROM unit_dtype d JOIN component c ON c.component_id = d.component_id
   WHERE c.npu_arch_id <> d.npu_arch_id
  UNION ALL
  SELECT 'unit_dtype_conversion:' || d.conversion_id
    FROM unit_dtype_conversion d JOIN component c ON c.component_id = d.component_id
   WHERE c.npu_arch_id <> d.npu_arch_id
  UNION ALL
  SELECT 'cube_mmad_spec:' || d.mmad_spec_id
    FROM cube_mmad_spec d JOIN component c ON c.component_id = d.component_id
   WHERE c.npu_arch_id <> d.npu_arch_id
  UNION ALL
  SELECT 'dtype_relative_perf:' || d.relative_perf_id
    FROM dtype_relative_perf d JOIN component c ON c.component_id = d.component_id
   WHERE c.npu_arch_id <> d.npu_arch_id
);

-- check: 采信程度为 verified 的数据类型支持记录必须带原文摘录
SELECT 'dtype-quote-required' AS check_name, detail FROM (
  SELECT 'arch_dtype:' || arch_dtype_id AS detail FROM arch_dtype
   WHERE evidence = 'verified' AND (source_quote IS NULL OR trim(source_quote) = '')
  UNION ALL
  SELECT 'unit_dtype:' || unit_dtype_id FROM unit_dtype
   WHERE evidence = 'verified' AND (source_quote IS NULL OR trim(source_quote) = '')
  UNION ALL
  SELECT 'unit_dtype_conversion:' || conversion_id FROM unit_dtype_conversion
   WHERE evidence = 'verified' AND (source_quote IS NULL OR trim(source_quote) = '')
  UNION ALL
  SELECT 'cube_mmad_spec:' || mmad_spec_id FROM cube_mmad_spec
   WHERE evidence = 'verified' AND (source_quote IS NULL OR trim(source_quote) = '')
  UNION ALL
  SELECT 'dtype_relative_perf:' || relative_perf_id FROM dtype_relative_perf
   WHERE evidence = 'verified' AND (source_quote IS NULL OR trim(source_quote) = '')
);

-- check: 核内指令吞吐表非空、组件同架构且来源行号有效
SELECT 'throughput-integrity' AS check_name, detail FROM (
  SELECT 'empty-table' AS detail WHERE (SELECT COUNT(*) FROM instruction_throughput) = 0
  UNION ALL
  SELECT t.throughput_key FROM instruction_throughput t JOIN component c ON c.component_id = t.component_id
   WHERE c.npu_arch_id <> t.npu_arch_id
  UNION ALL
  SELECT t.throughput_key FROM instruction_throughput t
   WHERE t.source_line IS NULL OR t.source_line < 1
);

-- check: 指令吞吐表仅收录核内每周期指标，禁止混入 GM/HBM/DDR/L2 外存带宽
SELECT 'throughput-forbids-external-memory-bw' AS check_name, t.throughput_key AS detail
  FROM instruction_throughput t
 WHERE lower(t.throughput_key) LIKE '%hbm%'
    OR lower(t.throughput_key) LIKE '%ddr%'
    OR lower(t.throughput_key) LIKE '%gm_band%'
    OR lower(t.op_name) LIKE '%hbm%'
    OR lower(t.op_name) LIKE '%ddr%'
    OR lower(t.op_name) LIKE '%gm_band%'
    OR lower(t.op_name) LIKE '%l2_read_band%'
    OR lower(t.op_name) LIKE '%l2_write_band%';

-- check: 已删除的数据通路不再登记带宽
SELECT 'path-removed-bandwidth' AS check_name, d.path_key AS detail
  FROM data_path d WHERE d.status = 'removed' AND d.bandwidth IS NOT NULL;

-- check: 数据通路的源和目的不能是同一个组件
SELECT 'path-src-equals-dst' AS check_name, d.path_key AS detail
  FROM data_path d WHERE d.src_component_id = d.dst_component_id;

-- check: 每条约束至少落到一个组件、接口、数据通路、规格或特性上
SELECT 'constraint-anchor' AS check_name, h.code AS detail
  FROM hardware_constraint h
 WHERE NOT EXISTS (SELECT 1 FROM constraint_component r WHERE r.constraint_id = h.constraint_id)
   AND NOT EXISTS (SELECT 1 FROM constraint_api a WHERE a.constraint_id = h.constraint_id)
   AND h.data_path_id IS NULL AND h.related_spec_id IS NULL AND h.feature_code IS NULL;

-- check: 约束涉及的组件必须与约束同架构
SELECT 'constraint-component-arch' AS check_name, h.code AS detail
  FROM hardware_constraint h
  JOIN constraint_component r ON r.constraint_id = h.constraint_id
  JOIN component c ON c.component_id = r.component_id
 WHERE c.npu_arch_id <> h.npu_arch_id;

-- check: 采信程度为 verified 的约束必须带原文摘录
SELECT 'constraint-quote-required' AS check_name, h.code AS detail
  FROM hardware_constraint h
 WHERE h.evidence = 'verified' AND (h.source_quote IS NULL OR trim(h.source_quote) = '');

-- check: 数据通路两端必须是同一架构的组件
SELECT 'path-component-arch' AS check_name, d.path_key AS detail
  FROM data_path d
  JOIN component s ON s.component_id = d.src_component_id
  JOIN component t ON t.component_id = d.dst_component_id
 WHERE s.npu_arch_id <> d.npu_arch_id OR t.npu_arch_id <> d.npu_arch_id
    OR EXISTS (SELECT 1 FROM component v WHERE v.component_id = d.via_component_id AND v.npu_arch_id <> d.npu_arch_id);

-- check: 采信程度为 verified 的数据通路必须带原文摘录
SELECT 'path-quote-required' AS check_name, d.path_key AS detail
  FROM data_path d
 WHERE d.evidence = 'verified' AND (d.source_quote IS NULL OR trim(d.source_quote) = '');

-- check: 区间型条件的下界不能大于上界
SELECT 'condition-range' AS check_name, cn.code AS detail
  FROM condition cn
 WHERE (cn.min_value IS NULL) <> (cn.max_value IS NULL)
    OR (cn.min_value IS NOT NULL AND cn.min_value > cn.max_value);

-- check: 每个量纲有且只有一个规范单位
SELECT 'unit-base-single' AS check_name, d.code AS detail
  FROM unit_dimension d LEFT JOIN unit u ON u.unit_dimension_id = d.unit_dimension_id AND u.is_base = 1
 GROUP BY d.unit_dimension_id
HAVING COUNT(u.unit_id) <> 1;

-- check: 指令队列的核与执行单元必须属于同一架构
SELECT 'queue-component-arch' AS check_name, q.queue_id AS detail
  FROM instruction_queue q
  JOIN component c ON c.component_id = q.core_component_id
  JOIN component u ON u.component_id = q.component_id
 WHERE c.npu_arch_id <> q.npu_arch_id OR u.npu_arch_id <> q.npu_arch_id;

-- check: 数据字典必须覆盖全部表与字段
SELECT 'dictionary-coverage' AS check_name, m.name AS detail
  FROM sqlite_master m
 WHERE m.type = 'table' AND m.name NOT LIKE 'sqlite_%' AND m.name <> 'schema_meta'
   AND NOT EXISTS (SELECT 1 FROM data_dictionary d WHERE d.table_name = m.name AND d.column_name = '');

-- check: 每份登记的来源至少支撑一条事实
SELECT 'source-unused' AS check_name, s.source_key AS detail
  FROM source_document s
 WHERE NOT EXISTS (SELECT 1 FROM v_source v WHERE v.source_key = s.source_key AND v.fact_count > 0);
