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
-- 昇腾 NPU 硬件模型 · 数据库模式（Schema v1：规范化窄表 + 核内指令吞吐统一库）
-- ============================================================================
-- 本文件是硬件模型唯一的结构定义，同时就是数据字典：每张表上方有表级注释，每个字段
-- 行尾有字段注释。build_db.py 按本文件建库，并把两类注释原样抄录进 data_dictionary
-- 表，人和 Agent 都能直接查到“这张表、这个字段是什么意思”。
--
-- 阅读约定
--   主键      除 feature、schema_meta 两张小表以业务编码为主键外，其余主键都是名为
--             <表名>_id 的整数。对外稳定、可读的标识是各表的 code、node_key、
--             spec_key、path_key、throughput_key 等字段；data/ 下的 CSV 只写稳定标识，
--             加载时由 build_db.py 解析成主键。
--   证据      每张事实表都有 evidence、source_id、source_line 三列。evidence 表示模型
--             对这一行事实的采信程度，不是来源本身的等级：
--               verified    官方文档或厂商规格明确记载，并已按行号核对原文；
--               partial     有来源，但属于二手整理、实测数据、口径不全或无法逐字复核；
--               unverified  来源之间相互矛盾，或没有可复核的出处。
--   口径      数值一律换算成规范单位（字节、字节/拍、字节/秒、赫兹、次/秒、次操作/拍、个），
--             value_text、source_quote 保留原文写法。
--   条件      *_condition 关联表是多对多关系，多枚条件之间是“且”；没有挂条件的行
--             表示无条件成立，或在默认配置下成立（见 notes）。
--   缺失≠零   某架构没有某组件时不写 0 值规格，而是不建该组件，或把通路记为
--             removed、把特性记为 unsupported。查不到表示“来源未记载”。
--   核内边界  instruction_throughput 仅收录核内每周期指令理论吞吐与单核发射微基准，
--             禁止混入受场景波动的片外内存（GM/HBM/DDR/L2）实测带宽。
--   外键      全部延迟到事务提交时检查（DEFERRABLE INITIALLY DEFERRED），加载时
--             不必按依赖顺序写入，但提交时必须全部成立。
--
-- 表的分组（括号内是数据文件所在目录）
--   provenance  source_document                                           (provenance)
--   identity    npu_arch, product_series, product, sku, binning,
--               sku_binning, sku_code_rule, sku_code_rule_segment      (identity)
--   topology    component_type, component, component_relation             (topology)
--   vocabulary  unit_dimension, unit, metric, data_type, pipeline,
--               condition                                                 (vocabulary)
--   spec        component_spec, component_spec_condition, product_spec,
--               product_spec_condition, binning_spec,
--               binning_spec_condition, sku_spec, sku_spec_condition,
--               instruction_queue, instruction_throughput, arch_dtype,
--               unit_dtype, unit_dtype_conversion, cube_mmad_spec,
--               dtype_relative_perf                                       (spec)
--   path        data_path, data_path_condition                            (path)
--   constraint  constraint_category, hardware_constraint,
--               constraint_component, constraint_condition,
--               constraint_api                                            (constraint)
--   feature     feature, arch_feature                                     (feature)
--   change      arch_change, arch_change_api                              (change)
--   caveat      doc_conflict                                              (caveat)
--   meta        schema_meta, data_dictionary                              (构建时生成)
--
-- 视图的分组
--   identity    v_arch, v_product_binning, v_product, v_sku, v_binning, v_sku_code_rule
--   topology    v_component
--   spec        v_spec, v_queue_depth, v_instruction_throughput, v_arch_dtype,
--               v_unit_dtype, v_unit_dtype_conversion, v_cube_mmad_spec,
--               v_dtype_relative_perf, v_dtype_support
--   path        v_data_path
--   constraint  v_constraint, v_component_constraint
--   feature     v_feature
--   change      v_change
--   caveat      v_conflict
--   provenance  v_source
--   meta        v_coverage
-- ============================================================================

-- ----------------------------------------------------------------------------
-- 来源登记。事实表的 source_id 都指向这里。核对一条事实时，先按 repo + commit_hash +
-- path（或 sha256）取到同一版文件，再按 source_line 找到原文。
-- ----------------------------------------------------------------------------
CREATE TABLE source_document (
  source_id     INTEGER PRIMARY KEY,                                   -- 主键
  source_key    TEXT NOT NULL UNIQUE,                                  -- 稳定短标识，如 devkit-arch-3510；数据文件用它引用来源
  title         TEXT NOT NULL,                                         -- 文档标题
  publisher     TEXT NOT NULL,                                         -- 发布方，如 Huawei、cann 社区
  tier          TEXT NOT NULL CHECK (tier IN ('official-doc', 'vendor-spec', 'community-derived', 'knowledge-card')), -- 来源等级：official-doc 官方文档 / vendor-spec 厂商规格（白皮书）/ community-derived 社区按芯片配置或微基准整理 / knowledge-card 社区知识卡
  doc_kind      TEXT NOT NULL CHECK (doc_kind IN ('arch-spec', 'hardware-constraints', 'architecture-overview', 'migration-guide', 'api-reference', 'perf-appendix', 'facts-json', 'arch-guide', 'platform-config', 'whitepaper', 'knowledge-card', 'compiler-target-table', 'opensource-doc', 'microbench')), -- 文档类型：arch-spec 架构说明 / hardware-constraints 硬件约束 / architecture-overview 基本架构 / migration-guide 迁移指南 / api-reference API 参考 / perf-appendix 性能附录 / facts-json 架构事实表 / arch-guide 架构指南 / platform-config 芯片配置汇总 / whitepaper 白皮书 / knowledge-card 知识卡 / compiler-target-table 编译器目标规格表 / opensource-doc 官方开源仓文档 / microbench 核内微基准实测
  repo          TEXT,                                                  -- 托管仓库名，如 asc-devkit；非仓库来源为空
  path          TEXT,                                                  -- 仓库内路径或文件名
  url           TEXT,                                                  -- 固定到提交号的在线地址
  commit_hash   TEXT,                                                  -- 取数时固定的仓库提交号（40 位）
  sha256        TEXT,                                                  -- 取数文件的 SHA-256，用于确认本地副本与登记版本一致
  npu_arch_id   INTEGER REFERENCES npu_arch(npu_arch_id) DEFERRABLE INITIALLY DEFERRED, -- 文档主体描述的架构；跨架构文档为空
  product_scope TEXT,                                                  -- 原文声明适用的产品范围
  retrieved_at  TEXT NOT NULL,                                         -- 取数日期，格式 YYYY-MM-DD
  notes         TEXT                                                   -- 版本说明、注意事项
);

-- ----------------------------------------------------------------------------
-- identity 域 · NPU 架构。
-- 一个架构版本对应一套 AI Core 微结构（指令集、存储层次、数据通路）。产品、组件、
-- 规格、约束都以它为根归类。
-- ----------------------------------------------------------------------------
CREATE TABLE npu_arch (
  npu_arch_id  INTEGER PRIMARY KEY,                                    -- 主键
  code         TEXT NOT NULL UNIQUE,                                   -- 架构版本号，即编译宏 __NPU_ARCH__ 的取值：1001 / 2002 / 2201 / 3002 / 3510
  name         TEXT NOT NULL,                                          -- 文档中的正式名称，如 NPU架构版本3510
  dav_code     TEXT,                                                   -- 编译标识前缀，如 dav-c310
  enum_name    TEXT,                                                   -- 架构枚举名，写作 DAV_<架构号>，如 DAV_2201
  core_mode    TEXT NOT NULL CHECK (core_mode IN ('coupled', 'separated')), -- 核形态：coupled 耦合（Cube、Vector 同核部署，共用一个 Scalar）/ separated 分离（Cube Core 与 Vector Core 分核部署）
  vector_arch  TEXT,                                                   -- Vector 侧的编程架构，如 Membase、Regbase+SIMT
  description  TEXT,                                                   -- 一段话概括该架构
  evidence     TEXT NOT NULL CHECK (evidence IN ('verified', 'partial', 'unverified')), -- 采信程度，取值见文件头
  source_id    INTEGER NOT NULL REFERENCES source_document(source_id) DEFERRABLE INITIALLY DEFERRED, -- 来源
  source_line  INTEGER,                                                -- 来源中的行号（PDF 为页码）
  notes        TEXT                                                    -- 备注
);

-- ----------------------------------------------------------------------------
-- identity 域 · 产品系列。
-- 一个系列共用同一个 SocVersion 字符串，对外有统一的定位（如 Atlas A2 训练/推理）。
-- ----------------------------------------------------------------------------
CREATE TABLE product_series (
  series_id    INTEGER PRIMARY KEY,                                    -- 主键
  code         TEXT NOT NULL UNIQUE,                                   -- 稳定短标识，如 atlas-a2
  name         TEXT NOT NULL,                                          -- 文档中的系列名，如 Atlas A2训练/推理
  npu_arch_id  INTEGER NOT NULL REFERENCES npu_arch(npu_arch_id) DEFERRABLE INITIALLY DEFERRED, -- 所属架构
  soc_version  TEXT,                                                   -- 该系列芯片共用的 SocVersion 字符串，如 ASCEND910B
  doc_label    TEXT,                                                   -- API 文档“产品支持情况”中使用的标签，如 950、A3、910b，用于检索文档
  workload     TEXT,                                                   -- 负载定位，如 训练、推理
  positioning  TEXT,                                                   -- 厂商对该系列的定位描述
  evidence     TEXT NOT NULL CHECK (evidence IN ('verified', 'partial', 'unverified')), -- 采信程度
  source_id    INTEGER NOT NULL REFERENCES source_document(source_id) DEFERRABLE INITIALLY DEFERRED, -- 来源
  source_line  INTEGER,                                                -- 来源中的行号（PDF 为页码）
  notes        TEXT                                                    -- 备注
);

-- ----------------------------------------------------------------------------
-- identity 域 · 芯片型号。
-- 产品名是人读的机型名（Ascend910B1、Ascend950PR）。同一系列内的多个型号共用架构；
-- 型号下面是规格分档（见 binning）和规格型号（见 sku）。
-- ----------------------------------------------------------------------------
CREATE TABLE product (
  product_id        INTEGER PRIMARY KEY,                               -- 主键
  code              TEXT NOT NULL UNIQUE,                              -- 芯片型号，如 Ascend950PR
  series_id         INTEGER NOT NULL REFERENCES product_series(series_id) DEFERRABLE INITIALLY DEFERRED, -- 所属产品系列
  unified_call_name TEXT,                                              -- 统一芯片调用名（小写），脚本与测试优先用它指代芯片
  enum_name         TEXT,                                              -- SocVersion 枚举名，如 ASCEND910B1、ASCEND950PR_9599
  positioning       TEXT,                                              -- 厂商对该型号的定位描述
  evidence          TEXT NOT NULL CHECK (evidence IN ('verified', 'partial', 'unverified')), -- 采信程度
  source_id         INTEGER NOT NULL REFERENCES source_document(source_id) DEFERRABLE INITIALLY DEFERRED, -- 来源
  source_line       INTEGER,                                           -- 来源中的行号（PDF 为页码）
  notes             TEXT                                               -- 备注
);

-- ----------------------------------------------------------------------------
-- identity 域 · 规格型号（SKU）。
-- 对应运行环境 data/platform_config/<code>.ini 里登记的具体规格，也是 npu-smi info -t
-- soc_version、GetSocName() 报出来的名字，编译和查 platform_config 都按它。一个 SKU
-- 在每条规格轴上归属一个规格分档（见 binning、sku_binning）。只在这个 SKU 上得到的
-- 读数（实测值、该 SKU 配置文件的读数）记在 sku_spec 上；档位固有的规格记在 binning_spec 上。
-- ----------------------------------------------------------------------------
CREATE TABLE sku (
  sku_id              INTEGER PRIMARY KEY,                             -- 主键
  code                TEXT NOT NULL UNIQUE,                            -- 完整 SoC 版本号，即 platform_config 文件名，如 Ascend950PR_9589
  product_id          INTEGER NOT NULL REFERENCES product(product_id) DEFERRABLE INITIALLY DEFERRED, -- 所属芯片型号
  form                TEXT,                                            -- 产品形态，如 Server、PCIE
  platform_config_sha TEXT,                                            -- 该 SKU 的 platform_config 文件 SHA-256
  evidence            TEXT NOT NULL CHECK (evidence IN ('verified', 'partial', 'unverified')), -- 采信程度
  source_id           INTEGER NOT NULL REFERENCES source_document(source_id) DEFERRABLE INITIALLY DEFERRED, -- 来源
  source_line         INTEGER,                                         -- 来源中的行号（PDF 为页码）
  notes               TEXT                                              -- 备注
);

-- ----------------------------------------------------------------------------
-- identity 域 · 规格分档（Binning）。
-- 一颗芯片按完整规格设计，量产后经冗余设计衍生出多个规格版本；同一系列里，某条规格轴
-- 上取值相同的一类叫一个档位。档位按规格轴分别建立（核数、内存容量、频率等），一个
-- SKU 在每条轴上归属一个档位，一个档位下可以有多个 SKU。档位固有的规格记在
-- binning_spec 里；厂商只公布到档位、没有对应到具体 SKU 的参数也记在档位上。
-- 编码写成“系列简写-轴取值”，如 950pr-cube28、950pr-mem112、a2-cube24。
-- ----------------------------------------------------------------------------
CREATE TABLE binning (
  binning_id  INTEGER PRIMARY KEY,                             -- 主键
  code        TEXT NOT NULL UNIQUE,                            -- 稳定标识，全局不重复，如 950pr-cube28
  series_id   INTEGER NOT NULL REFERENCES product_series(series_id) DEFERRABLE INITIALLY DEFERRED, -- 所属产品系列
  axis        TEXT NOT NULL CHECK (axis IN ('ai_core', 'memory', 'clock', 'cpu', 'dvpp')), -- 分档依据的规格轴：ai_core 核数 / memory 片上内存容量 / clock 主频 / cpu AI CPU 配置 / dvpp 媒体预处理配置
  name        TEXT NOT NULL,                                   -- 显示名，如 28 个 Cube Core 档
  description TEXT,                                            -- 含义，包括相对完整规格少了什么
  evidence    TEXT NOT NULL CHECK (evidence IN ('verified', 'partial', 'unverified')), -- 采信程度，取值见文件头
  source_id   INTEGER NOT NULL REFERENCES source_document(source_id) DEFERRABLE INITIALLY DEFERRED, -- 来源
  source_line INTEGER,                                         -- 来源中的行号（PDF 为页码）
  notes       TEXT                                             -- 备注
);

-- ----------------------------------------------------------------------------
-- identity 域 · 规格型号归属的规格分档。
-- SKU 与档位必须属于同一系列，一个 SKU 在同一条轴上只能归属一个档位。归属关系是事实，
-- 带来源与采信程度；按编号规则推断出来的归属不写在这里，由查询时解析（见 sku_code_rule）。
-- ----------------------------------------------------------------------------
CREATE TABLE sku_binning (
  sku_id      INTEGER NOT NULL REFERENCES sku(sku_id) DEFERRABLE INITIALLY DEFERRED, -- 规格型号
  binning_id  INTEGER NOT NULL REFERENCES binning(binning_id) DEFERRABLE INITIALLY DEFERRED, -- 归属的规格分档
  evidence    TEXT NOT NULL CHECK (evidence IN ('verified', 'partial', 'unverified')), -- 采信程度，取值见文件头
  source_id   INTEGER NOT NULL REFERENCES source_document(source_id) DEFERRABLE INITIALLY DEFERRED, -- 来源
  source_line INTEGER,                                         -- 来源中的行号（PDF 为页码）
  notes       TEXT,                                            -- 备注
  PRIMARY KEY (sku_id, binning_id)
);

-- ----------------------------------------------------------------------------
-- identity 域 · 规格型号编号规则。
-- 厂商没有公开 SoC 版本号的编码说明。这里登记从官方编译器目标表归纳出来的位段含义，
-- 用来解析没有登记的 SKU 名字。pattern 是整串匹配的正则表达式（Python re 语法），用
-- 命名分组标出有含义的位段；位段取值对应的档位写在 sku_code_rule_segment。按规则解析
-- 出来的归属是推断，回答里要说明并提示用 npu-smi 核实。
-- ----------------------------------------------------------------------------
CREATE TABLE sku_code_rule (
  rule_id     INTEGER PRIMARY KEY,                             -- 主键
  code        TEXT NOT NULL UNIQUE,                            -- 稳定标识，如 950pr-suffix
  series_id   INTEGER NOT NULL REFERENCES product_series(series_id) DEFERRABLE INITIALLY DEFERRED, -- 规则适用的产品系列
  pattern     TEXT NOT NULL,                                   -- 整串匹配 SoC 版本号的正则表达式，命名分组即位段
  evidence    TEXT NOT NULL CHECK (evidence IN ('verified', 'partial', 'unverified')), -- 采信程度，取值见文件头
  source_id   INTEGER NOT NULL REFERENCES source_document(source_id) DEFERRABLE INITIALLY DEFERRED, -- 来源
  source_line INTEGER,                                         -- 来源中的行号（PDF 为页码）
  notes       TEXT                                             -- 备注
);

-- ----------------------------------------------------------------------------
-- identity 域 · 编号规则的位段取值。
-- 一个位段的一个取值对应一个档位；为空表示取值合法，但不指向任何档位。
-- ----------------------------------------------------------------------------
CREATE TABLE sku_code_rule_segment (
  rule_id    INTEGER NOT NULL REFERENCES sku_code_rule(rule_id) DEFERRABLE INITIALLY DEFERRED, -- 所属规则
  segment    TEXT NOT NULL,                                    -- 位段名，即正则里命名分组的名字，如 core
  value      TEXT NOT NULL,                                    -- 位段取值，区分大小写逐字比较
  binning_id INTEGER REFERENCES binning(binning_id) DEFERRABLE INITIALLY DEFERRED, -- 该取值对应的规格分档；为空表示没有对应的档位
  evidence   TEXT NOT NULL CHECK (evidence IN ('verified', 'partial', 'unverified')), -- 采信程度，取值见文件头
  source_id  INTEGER NOT NULL REFERENCES source_document(source_id) DEFERRABLE INITIALLY DEFERRED, -- 来源
  source_line INTEGER,                                         -- 来源中的行号（PDF 为页码）
  notes      TEXT,                                             -- 备注
  PRIMARY KEY (rule_id, segment, value)
);

-- ----------------------------------------------------------------------------
-- topology 域 · 组件类型词表。
-- component 表里每个节点的类型。描述写给不熟悉硬件的读者：这个单元是做什么的。
-- ----------------------------------------------------------------------------
CREATE TABLE component_type (
  component_type_id INTEGER PRIMARY KEY,                               -- 主键
  code              TEXT NOT NULL UNIQUE,                              -- 类型编码，与架构文档中的单元名一致，如 CUBE、L0C、MTE1
  name              TEXT NOT NULL,                                     -- 显示名
  category          TEXT NOT NULL CHECK (category IN ('system', 'core', 'compute', 'memory', 'cache', 'pipeline', 'register_file', 'register', 'scheduler', 'cpu')), -- 类别：system 整芯片 / core 核 / compute 计算单元 / memory 片上缓冲 / cache 缓存 / pipeline 搬运流水 / register_file 寄存器堆 / register 寄存器 / scheduler 调度器 / cpu 通用处理器
  description       TEXT NOT NULL                                      -- 这个单元的作用
);

-- ----------------------------------------------------------------------------
-- topology 域 · 组件实例。
-- 每个架构一棵树：父节点由 parent_id 指向，node_key 是从架构根写下来的路径。
-- 查某个存储单元时用 node_key 的最后一段过滤即可，例如 'L0C' 同时匹配
-- AI_CORE/AIC/L0C 与 AI_CORE/L0C。
-- ----------------------------------------------------------------------------
CREATE TABLE component (
  component_id       INTEGER PRIMARY KEY,                              -- 主键
  npu_arch_id        INTEGER NOT NULL REFERENCES npu_arch(npu_arch_id) DEFERRABLE INITIALLY DEFERRED, -- 所属架构
  component_type_id  INTEGER NOT NULL REFERENCES component_type(component_type_id) DEFERRABLE INITIALLY DEFERRED, -- 组件类型
  parent_id          INTEGER REFERENCES component(component_id) DEFERRABLE INITIALLY DEFERRED, -- 父节点；架构根为空
  node_key           TEXT NOT NULL,                                    -- 从架构根节点 SYSTEM 的下一级开始的路径，用 / 分隔，如 AI_CORE/AIV/UB；根节点自身写作 SYSTEM
  name               TEXT NOT NULL,                                    -- 显示名，沿用架构文档的叫法
  instance_count     INTEGER CHECK (instance_count > 0),               -- 相对父节点的实例数，如分离模式下 AI_CORE 下有 2 个 AIV；整芯片核数见规格表的 cube_core_count 等指标
  is_logical         INTEGER NOT NULL DEFAULT 0 CHECK (is_logical IN (0, 1)), -- 1 表示文档为说明归属而划分的逻辑节点，不是独立的物理单元
  evidence           TEXT NOT NULL CHECK (evidence IN ('verified', 'partial', 'unverified')), -- 采信程度
  source_id          INTEGER NOT NULL REFERENCES source_document(source_id) DEFERRABLE INITIALLY DEFERRED, -- 来源
  source_line        INTEGER,                                          -- 来源中的行号（PDF 为页码）
  notes              TEXT,                                             -- 备注
  UNIQUE (npu_arch_id, node_key)
);

-- ----------------------------------------------------------------------------
-- topology 域 · 组件之间的关系。
-- 记录“谁用谁”这类静态关系，例如 Cube 计算单元访问 L0A/L0B/L0C。数据在单元之间的
-- 流动方向不在这里，见 data_path。
-- ----------------------------------------------------------------------------
CREATE TABLE component_relation (
  relation_id      INTEGER PRIMARY KEY,                                -- 主键
  npu_arch_id      INTEGER NOT NULL REFERENCES npu_arch(npu_arch_id) DEFERRABLE INITIALLY DEFERRED, -- 所属架构
  src_component_id INTEGER NOT NULL REFERENCES component(component_id) DEFERRABLE INITIALLY DEFERRED, -- 关系主体，如 Cube 计算单元
  relation_type    TEXT NOT NULL CHECK (relation_type IN ('shares_scalar', 'accesses', 'reads_from')), -- 关系类型：shares_scalar 共用同一个 Scalar 调度单元 / accesses 读写对方的存储 / reads_from 从对方取操作数
  dst_component_id INTEGER NOT NULL REFERENCES component(component_id) DEFERRABLE INITIALLY DEFERRED, -- 关系客体
  evidence         TEXT NOT NULL CHECK (evidence IN ('verified', 'partial', 'unverified')), -- 采信程度
  source_id        INTEGER NOT NULL REFERENCES source_document(source_id) DEFERRABLE INITIALLY DEFERRED, -- 来源
  source_line      INTEGER,                                            -- 来源中的行号（PDF 为页码）
  notes            TEXT,                                               -- 备注
  UNIQUE (npu_arch_id, src_component_id, relation_type, dst_component_id)
);

-- ----------------------------------------------------------------------------
-- vocabulary 域 · 量纲。每个指标属于一个量纲，量纲决定它能用哪些单位。
-- ----------------------------------------------------------------------------
CREATE TABLE unit_dimension (
  unit_dimension_id INTEGER PRIMARY KEY,                               -- 主键
  code              TEXT NOT NULL UNIQUE,                              -- 量纲编码
  name              TEXT NOT NULL,                                     -- 显示名
  description       TEXT NOT NULL                                      -- 含义
);

-- ----------------------------------------------------------------------------
-- vocabulary 域 · 单位。
-- 每个量纲有且只有一个 is_base = 1 的规范单位，规格表里存储的数值一律使用规范单位；
-- 其余单位只用于显示和换算。存储容量按二进制换算（1 KB = 1024 B）。
-- ----------------------------------------------------------------------------
CREATE TABLE unit (
  unit_id          INTEGER PRIMARY KEY,                                -- 主键
  code             TEXT NOT NULL UNIQUE,                               -- 单位符号，如 B、B/cycle、Hz、ops/cycle
  name             TEXT NOT NULL,                                      -- 显示名
  unit_dimension_id INTEGER NOT NULL REFERENCES unit_dimension(unit_dimension_id) DEFERRABLE INITIALLY DEFERRED, -- 所属量纲
  scale_to_base    REAL CHECK (scale_to_base > 0),                     -- 换算成规范单位的倍数；不可换算的为空
  is_base          INTEGER NOT NULL DEFAULT 0 CHECK (is_base IN (0, 1)), -- 1 表示该量纲的规范单位
  aliases          TEXT                                                -- 其他写法，如 KiB、KB
);

-- ----------------------------------------------------------------------------
-- vocabulary 域 · 指标词表。
-- 四张主体规格表（component_spec / product_spec / binning_spec / sku_spec）共同引用的
-- “度量的是什么”。回答运行时怎么取值时看 runtime_query。
-- ----------------------------------------------------------------------------
CREATE TABLE metric (
  metric_id         INTEGER PRIMARY KEY,                               -- 主键
  code              TEXT NOT NULL UNIQUE,                              -- 指标编码
  name              TEXT NOT NULL,                                     -- 显示名
  unit_dimension_id INTEGER REFERENCES unit_dimension(unit_dimension_id) DEFERRABLE INITIALLY DEFERRED, -- 取值的量纲；文本型指标为空
  description       TEXT NOT NULL,                                     -- 含义与口径说明
  runtime_query     TEXT,                                              -- 运行时取值的接口，如 GetCoreMemSize(CoreMemType::UB)；无法运行时获取的为空
  value_type        TEXT NOT NULL CHECK (value_type IN ('numeric', 'text')), -- 取值类型：numeric 数值 / text 文本
  CHECK ((value_type = 'numeric') = (unit_dimension_id IS NOT NULL))
);

-- ----------------------------------------------------------------------------
-- vocabulary 域 · 数据类型。
-- Ascend C 内置数据类型的静态属性。各层级类型支持拆分在 arch_dtype、unit_dtype、
-- unit_dtype_conversion、cube_mmad_spec、dtype_relative_perf 五张窄表中。
-- ----------------------------------------------------------------------------
CREATE TABLE data_type (
  data_type_id  INTEGER PRIMARY KEY,                                   -- 主键
  code           TEXT NOT NULL UNIQUE,                                 -- Ascend C 类型名，如 half、bfloat16_t、int8_t
  name           TEXT NOT NULL,                                        -- 通用叫法，如 FP16、BF16
  category       TEXT NOT NULL CHECK (category IN ('float', 'integer', 'bool', 'complex')), -- 类别
  bit_width      INTEGER,                                              -- 存储位宽；打包类型为整个存储单元的位宽
  element_bytes  INTEGER,                                              -- 单个存储单元占用的字节数
  lanes          INTEGER,                                              -- 一个存储单元打包了多少个值；非打包类型为空
  exponent_bits  INTEGER,                                              -- 浮点类型的阶码位数
  mantissa_bits  INTEGER,                                              -- 浮点类型的尾数位数
  shorthand      TEXT,                                                 -- 文档里的简写，如 S8、FP16
  description    TEXT                                                  -- 说明
);

-- ----------------------------------------------------------------------------
-- vocabulary 域 · 流水线。
-- 指令队列和数据通路都用它标识由哪条流水负责搬运或计算。
-- ----------------------------------------------------------------------------
CREATE TABLE pipeline (
  pipeline_id INTEGER PRIMARY KEY,                                     -- 主键
  code        TEXT NOT NULL UNIQUE,                                    -- 流水线名，与 Ascend C 枚举一致，如 PIPE_MTE1
  name        TEXT NOT NULL,                                           -- 显示名
  description TEXT NOT NULL                                            -- 负责什么
);

-- ----------------------------------------------------------------------------
-- vocabulary 域 · 条件词表。
-- 规格和约束在什么前提下成立。多枚条件之间是“且”。
-- ----------------------------------------------------------------------------
CREATE TABLE condition (
  condition_id   INTEGER PRIMARY KEY,                                  -- 主键
  code           TEXT NOT NULL UNIQUE,                                 -- 条件编码
  name           TEXT NOT NULL,                                        -- 显示名
  condition_type TEXT NOT NULL CHECK (condition_type IN ('scope', 'programming_mode', 'compile_option', 'kernel_config', 'scenario', 'instruction', 'sync_mode', 'resource_range', 'access_pattern', 'data_format')), -- 条件类型：scope 统计口径（每核还是整芯片）/ programming_mode 编程模式 / compile_option 编译选项 / kernel_config 核函数内的开关 / scenario 使用场景（含预留用途）/ instruction 具体指令 / sync_mode 核间同步模式 / resource_range 资源数量区间 / access_pattern 访存方式 / data_format 数据格式（算力按格式分别给出时）
  description    TEXT NOT NULL,                                        -- 含义
  min_value      REAL,                                                 -- 区间型条件的下界（含）
  max_value      REAL,                                                 -- 区间型条件的上界（含）
  unit_id        INTEGER REFERENCES unit(unit_id) DEFERRABLE INITIALLY DEFERRED, -- 区间边界使用的单位
  data_type_id   INTEGER REFERENCES data_type(data_type_id) DEFERRABLE INITIALLY DEFERRED -- 条件涉及的数据类型
);

-- ----------------------------------------------------------------------------
-- spec 域 · 组件规格（架构级）。
-- 记录某架构下某个硬件组件的属性与核内端口/发射能力，例如 3510 UB 容量、对齐粒度、
-- subbank 宽度、每拍寄存器写端口数。约束与文档分歧通过外键直接关联本表。
-- ----------------------------------------------------------------------------
CREATE TABLE component_spec (
  spec_id       INTEGER PRIMARY KEY,                                   -- 主键
  spec_key      TEXT NOT NULL UNIQUE,                                  -- 稳定标识，建议写成 <架构>-<组件>-<指标>[-<条件后缀>]
  npu_arch_id   INTEGER NOT NULL REFERENCES npu_arch(npu_arch_id) DEFERRABLE INITIALLY DEFERRED, -- 所属架构
  component_id  INTEGER NOT NULL REFERENCES component(component_id) DEFERRABLE INITIALLY DEFERRED, -- 目标组件
  metric_id     INTEGER NOT NULL REFERENCES metric(metric_id) DEFERRABLE INITIALLY DEFERRED, -- 度量的指标
  value_numeric REAL,                                                  -- 数值型取值，已换算成规范单位
  value_text    TEXT,                                                  -- 文本型取值，或原文写法
  value_kind    TEXT NOT NULL CHECK (value_kind IN ('declared', 'measured', 'derived')), -- 取值来源方式：declared 文档直接给出 / measured 设备上实测 / derived 由其他取值推导
  bound         TEXT CHECK (bound IN ('exact', 'max', 'min', 'typical')), -- 取值性质：exact 恰好等于 / max 上限 / min 下限 / typical 典型值或标称值
  unit_id       INTEGER REFERENCES unit(unit_id) DEFERRABLE INITIALLY DEFERRED, -- 数值单位（规范单位或不可换算计数单位）
  symbol        TEXT,                                                  -- 源码或编译选项中的符号名，如 ASC_UB_SIZE
  symbol_expr   TEXT,                                                  -- 符号的取值表达式
  derivation    TEXT,                                                  -- 推导型取值的算式
  evidence      TEXT NOT NULL CHECK (evidence IN ('verified', 'partial', 'unverified')), -- 采信程度
  source_id     INTEGER NOT NULL REFERENCES source_document(source_id) DEFERRABLE INITIALLY DEFERRED, -- 来源
  source_line   INTEGER,                                               -- 来源中的行号（PDF 为页码）
  source_table  TEXT,                                                  -- 来源中的表名或章节名
  source_quote  TEXT,                                                  -- 原文摘录，用于逐条复核
  notes         TEXT,                                                  -- 备注
  CHECK (value_numeric IS NOT NULL OR value_text IS NOT NULL)
);

-- ----------------------------------------------------------------------------
-- spec 域 · 组件规格的生效条件。
-- ----------------------------------------------------------------------------
CREATE TABLE component_spec_condition (
  spec_id      INTEGER NOT NULL REFERENCES component_spec(spec_id) DEFERRABLE INITIALLY DEFERRED, -- 组件规格
  condition_id INTEGER NOT NULL REFERENCES condition(condition_id) DEFERRABLE INITIALLY DEFERRED, -- 生效条件
  PRIMARY KEY (spec_id, condition_id)
);

-- ----------------------------------------------------------------------------
-- spec 域 · 芯片型号规格。
-- 记录对某芯片型号下所有规格分档均成立的整芯片参数，例如合封内存模块数、AI Die 数、
-- 逻辑设备范围（package / die）。
-- ----------------------------------------------------------------------------
CREATE TABLE product_spec (
  spec_id       INTEGER PRIMARY KEY,                                   -- 主键
  spec_key      TEXT NOT NULL UNIQUE,                                  -- 稳定标识
  npu_arch_id   INTEGER NOT NULL REFERENCES npu_arch(npu_arch_id) DEFERRABLE INITIALLY DEFERRED, -- 所属架构
  product_id    INTEGER NOT NULL REFERENCES product(product_id) DEFERRABLE INITIALLY DEFERRED, -- 目标芯片型号
  metric_id     INTEGER NOT NULL REFERENCES metric(metric_id) DEFERRABLE INITIALLY DEFERRED, -- 度量的指标
  value_numeric REAL,                                                  -- 数值型取值，已换算成规范单位
  value_text    TEXT,                                                  -- 文本型取值，或原文写法
  value_kind    TEXT NOT NULL CHECK (value_kind IN ('declared', 'measured', 'derived')), -- 取值来源方式
  bound         TEXT CHECK (bound IN ('exact', 'max', 'min', 'typical')), -- 取值性质
  unit_id       INTEGER REFERENCES unit(unit_id) DEFERRABLE INITIALLY DEFERRED, -- 数值单位
  derivation    TEXT,                                                  -- 推导型取值的算式
  evidence      TEXT NOT NULL CHECK (evidence IN ('verified', 'partial', 'unverified')), -- 采信程度
  source_id     INTEGER NOT NULL REFERENCES source_document(source_id) DEFERRABLE INITIALLY DEFERRED, -- 来源
  source_line   INTEGER,                                               -- 来源中的行号（PDF 为页码）
  source_table  TEXT,                                                  -- 来源中的表名或章节名
  source_quote  TEXT,                                                  -- 原文摘录，用于逐条复核
  notes         TEXT,                                                  -- 备注
  CHECK (value_numeric IS NOT NULL OR value_text IS NOT NULL)
);

-- ----------------------------------------------------------------------------
-- spec 域 · 芯片型号规格的生效条件。
-- ----------------------------------------------------------------------------
CREATE TABLE product_spec_condition (
  spec_id      INTEGER NOT NULL REFERENCES product_spec(spec_id) DEFERRABLE INITIALLY DEFERRED, -- 型号规格
  condition_id INTEGER NOT NULL REFERENCES condition(condition_id) DEFERRABLE INITIALLY DEFERRED, -- 生效条件
  PRIMARY KEY (spec_id, condition_id)
);

-- ----------------------------------------------------------------------------
-- spec 域 · 规格分档（Binning）规格。
-- 记录某个规格分档固有的整芯片参数（核数、内存容量、标称带宽、L2、算力），适用于归属该档位的全部 SKU。
-- ----------------------------------------------------------------------------
CREATE TABLE binning_spec (
  spec_id       INTEGER PRIMARY KEY,                                   -- 主键
  spec_key      TEXT NOT NULL UNIQUE,                                  -- 稳定标识
  npu_arch_id   INTEGER NOT NULL REFERENCES npu_arch(npu_arch_id) DEFERRABLE INITIALLY DEFERRED, -- 所属架构
  binning_id    INTEGER NOT NULL REFERENCES binning(binning_id) DEFERRABLE INITIALLY DEFERRED, -- 目标规格分档
  metric_id     INTEGER NOT NULL REFERENCES metric(metric_id) DEFERRABLE INITIALLY DEFERRED, -- 度量的指标
  value_numeric REAL,                                                  -- 数值型取值，已换算成规范单位
  value_text    TEXT,                                                  -- 文本型取值，或原文写法
  value_kind    TEXT NOT NULL CHECK (value_kind IN ('declared', 'measured', 'derived')), -- 取值来源方式
  bound         TEXT CHECK (bound IN ('exact', 'max', 'min', 'typical')), -- 取值性质
  unit_id       INTEGER REFERENCES unit(unit_id) DEFERRABLE INITIALLY DEFERRED, -- 数值单位
  derivation    TEXT,                                                  -- 推导型取值的算式
  evidence      TEXT NOT NULL CHECK (evidence IN ('verified', 'partial', 'unverified')), -- 采信程度
  source_id     INTEGER NOT NULL REFERENCES source_document(source_id) DEFERRABLE INITIALLY DEFERRED, -- 来源
  source_line   INTEGER,                                               -- 来源中的行号（PDF 为页码）
  source_table  TEXT,                                                  -- 来源中的表名或章节名
  source_quote  TEXT,                                                  -- 原文摘录，用于逐条复核
  notes         TEXT,                                                  -- 备注
  CHECK (value_numeric IS NOT NULL OR value_text IS NOT NULL)
);

-- ----------------------------------------------------------------------------
-- spec 域 · 规格分档规格的生效条件。
-- ----------------------------------------------------------------------------
CREATE TABLE binning_spec_condition (
  spec_id      INTEGER NOT NULL REFERENCES binning_spec(spec_id) DEFERRABLE INITIALLY DEFERRED, -- 分档规格
  condition_id INTEGER NOT NULL REFERENCES condition(condition_id) DEFERRABLE INITIALLY DEFERRED, -- 生效条件
  PRIMARY KEY (spec_id, condition_id)
);

-- ----------------------------------------------------------------------------
-- spec 域 · 规格型号（SKU）规格与实机回读值。
-- 记录仅在该 SKU 上得到的配置/实测读数（如主频、L2 覆写）。当 component_id 非空时，表示在该 SKU
-- 实机上观测到的组件读数（如 PlatformAscendC::GetCoreMemSize(UB)）。
-- ----------------------------------------------------------------------------
CREATE TABLE sku_spec (
  spec_id       INTEGER PRIMARY KEY,                                   -- 主键
  spec_key      TEXT NOT NULL UNIQUE,                                  -- 稳定标识
  npu_arch_id   INTEGER NOT NULL REFERENCES npu_arch(npu_arch_id) DEFERRABLE INITIALLY DEFERRED, -- 所属架构
  sku_id        INTEGER NOT NULL REFERENCES sku(sku_id) DEFERRABLE INITIALLY DEFERRED, -- 目标规格型号
  component_id  INTEGER REFERENCES component(component_id) DEFERRABLE INITIALLY DEFERRED, -- 可选：在该 SKU 上观测到的具体组件（为空表示整芯片读数）
  metric_id     INTEGER NOT NULL REFERENCES metric(metric_id) DEFERRABLE INITIALLY DEFERRED, -- 度量的指标
  value_numeric REAL,                                                  -- 数值型取值，已换算成规范单位
  value_text    TEXT,                                                  -- 文本型取值，或原文写法
  value_kind    TEXT NOT NULL CHECK (value_kind IN ('declared', 'measured', 'derived')), -- 取值来源方式
  bound         TEXT CHECK (bound IN ('exact', 'max', 'min', 'typical')), -- 取值性质
  unit_id       INTEGER REFERENCES unit(unit_id) DEFERRABLE INITIALLY DEFERRED, -- 数值单位
  derivation    TEXT,                                                  -- 推导型取值的算式
  evidence      TEXT NOT NULL CHECK (evidence IN ('verified', 'partial', 'unverified')), -- 采信程度
  source_id     INTEGER NOT NULL REFERENCES source_document(source_id) DEFERRABLE INITIALLY DEFERRED, -- 来源
  source_line   INTEGER,                                               -- 来源中的行号（PDF 为页码）
  source_table  TEXT,                                                  -- 来源中的表名或章节名
  source_quote  TEXT,                                                  -- 原文摘录，用于逐条复核
  notes         TEXT,                                                  -- 备注
  CHECK (value_numeric IS NOT NULL OR value_text IS NOT NULL)
);

-- ----------------------------------------------------------------------------
-- spec 域 · SKU 规格的生效条件。
-- ----------------------------------------------------------------------------
CREATE TABLE sku_spec_condition (
  spec_id      INTEGER NOT NULL REFERENCES sku_spec(spec_id) DEFERRABLE INITIALLY DEFERRED, -- SKU 规格
  condition_id INTEGER NOT NULL REFERENCES condition(condition_id) DEFERRABLE INITIALLY DEFERRED, -- 生效条件
  PRIMARY KEY (spec_id, condition_id)
);

-- ----------------------------------------------------------------------------
-- spec 域 · 指令队列深度。
-- Scalar 向各流水发射的指令先进各自的指令队列排队。深度表示最多可缓存多少条待
-- 执行指令，队列满时 Scalar 会被阻塞。depth 为空表示该核上没有这条指令队列。
-- ----------------------------------------------------------------------------
CREATE TABLE instruction_queue (
  queue_id          INTEGER PRIMARY KEY,                               -- 主键
  npu_arch_id       INTEGER NOT NULL REFERENCES npu_arch(npu_arch_id) DEFERRABLE INITIALLY DEFERRED, -- 所属架构
  core_component_id INTEGER NOT NULL REFERENCES component(component_id) DEFERRABLE INITIALLY DEFERRED, -- 指令队列所在的核，如 AIC、AIV、AI_CORE
  component_id      INTEGER NOT NULL REFERENCES component(component_id) DEFERRABLE INITIALLY DEFERRED, -- 执行这些指令的单元，如 Vector 计算单元、MTE1
  pipeline_id       INTEGER NOT NULL REFERENCES pipeline(pipeline_id) DEFERRABLE INITIALLY DEFERRED, -- 对应的流水线
  depth             INTEGER CHECK (depth >= 0),                        -- 队列深度（可缓存的指令条数）；为空表示该核上没有这条指令队列
  evidence          TEXT NOT NULL CHECK (evidence IN ('verified', 'partial', 'unverified')), -- 采信程度
  source_id         INTEGER NOT NULL REFERENCES source_document(source_id) DEFERRABLE INITIALLY DEFERRED, -- 来源
  source_line       INTEGER,                                           -- 来源中的行号（PDF 为页码）
  notes             TEXT,                                              -- 备注
  UNIQUE (npu_arch_id, core_component_id, component_id)
);

-- ----------------------------------------------------------------------------
-- spec 域 · 核内指令理论吞吐与单核发射微基准。
-- 收录各执行模型（SIMD RegBase / C API、SIMT、Cube/Fixpipe）的每周期指令吞吐与单双发槽位，
-- 以及少量单核指令微基准实测（value_kind = measured）。严格限定为核内每周期口径，
-- 禁止收录随负载波动的 GM/HBM/DDR/L2 片外内存带宽。
-- ----------------------------------------------------------------------------
CREATE TABLE instruction_throughput (
  throughput_id   INTEGER PRIMARY KEY,                                 -- 主键
  throughput_key  TEXT NOT NULL UNIQUE,                                -- 稳定标识，如 3510-c_api-asc_abs-int8
  npu_arch_id     INTEGER NOT NULL REFERENCES npu_arch(npu_arch_id) DEFERRABLE INITIALLY DEFERRED, -- 所属架构
  component_id    INTEGER NOT NULL REFERENCES component(component_id) DEFERRABLE INITIALLY DEFERRED, -- 执行单元组件，如 AI_CORE/AIV/VECTOR、AI_CORE/AIC/CUBE
  exec_model      TEXT NOT NULL CHECK (exec_model IN ('simd', 'simt', 'cube')), -- 执行模型：simd / simt / cube
  api_layer       TEXT NOT NULL CHECK (api_layer IN ('c_api', 'reg_api', 'simt_api', 'cube_mmad', 'cube_load', 'cube_fixpipe')), -- 接口层：c_api / reg_api / simt_api / cube_mmad / cube_load / cube_fixpipe
  op_name         TEXT NOT NULL,                                       -- 逻辑操作名，如 exp、abs、mmad
  api_name        TEXT NOT NULL,                                       -- 接口或指令表名称，如 asc_exp、Exp、__expf
  src_dtype       TEXT NOT NULL,                                       -- 输入数据类型写法（保留性能附录原样，含复合/打包写法）
  dst_dtype       TEXT NOT NULL,                                       -- 输出数据类型写法
  sub_pipeline    TEXT NOT NULL,                                       -- 子流水线分类，如 vector_alu、vector_sfu、cube_mmad、pipe_fix
  hw_instruction  TEXT,                                                -- 对应硬件指令助记符，如 VEXP、MMAD；未公布为空
  throughput      REAL NOT NULL CHECK (throughput > 0),                -- 每时钟周期吞吐数值（单位见 rate_unit）
  rate_unit       TEXT NOT NULL CHECK (rate_unit IN ('elements/cycle', 'B/cycle', 'macs/cycle', 'issue/cycle')), -- 吞吐单位（仅限核内每周期口径）
  issue_slots     INTEGER NOT NULL CHECK (issue_slots IN (0, 1, 2)),   -- 单/双发射槽位：1 单发 / 2 双发 / 0 不适用（如非 RegBase 发射模型）
  issue_cycles    REAL NOT NULL CHECK (issue_cycles > 0),              -- 单次发射周期数
  value_kind      TEXT NOT NULL CHECK (value_kind IN ('declared', 'measured')), -- 来源方式：declared 官方理论性能附录 / measured 单核指令微基准实测
  evidence        TEXT NOT NULL CHECK (evidence IN ('verified', 'partial', 'unverified')), -- 采信程度
  source_id       INTEGER NOT NULL REFERENCES source_document(source_id) DEFERRABLE INITIALLY DEFERRED, -- 来源文档
  source_line     INTEGER,                                             -- 来源中的行号
  notes           TEXT                                                 -- 备注（接口分类、格式或步长口径）
);

-- ----------------------------------------------------------------------------
-- spec 域 · 架构语言级数据类型支持。
-- 回答“某个架构的 Ascend C 算子代码里能不能使用某种内置数据类型”。
-- ----------------------------------------------------------------------------
CREATE TABLE arch_dtype (
  arch_dtype_id INTEGER PRIMARY KEY,                                   -- 主键
  npu_arch_id   INTEGER NOT NULL REFERENCES npu_arch(npu_arch_id) DEFERRABLE INITIALLY DEFERRED, -- 所属架构
  data_type_id  INTEGER NOT NULL REFERENCES data_type(data_type_id) DEFERRABLE INITIALLY DEFERRED, -- 数据类型
  support       TEXT NOT NULL CHECK (support IN ('supported', 'unsupported', 'emulated')), -- 支持情况：supported 支持 / unsupported 不支持 / emulated 软件仿真
  evidence      TEXT NOT NULL CHECK (evidence IN ('verified', 'partial', 'unverified')), -- 采信程度
  source_id     INTEGER NOT NULL REFERENCES source_document(source_id) DEFERRABLE INITIALLY DEFERRED, -- 来源
  source_line   INTEGER,                                               -- 来源中的行号
  source_quote  TEXT,                                                  -- 原文摘录
  notes         TEXT,                                                  -- 备注
  UNIQUE (npu_arch_id, data_type_id)
);

-- ----------------------------------------------------------------------------
-- spec 域 · 执行单元数据类型能力（单操作数）。
-- 记录 Vector / Scalar / Cube / Fixpipe 对单种类型的 compute、load、store、
-- channel_merge、channel_split 能力；Cube 矩阵乘双操作数形状见 cube_mmad_spec，
-- Fixpipe 随路量化对见 unit_dtype_conversion。
-- ----------------------------------------------------------------------------
CREATE TABLE unit_dtype (
  unit_dtype_id INTEGER PRIMARY KEY,                                   -- 主键
  npu_arch_id   INTEGER NOT NULL REFERENCES npu_arch(npu_arch_id) DEFERRABLE INITIALLY DEFERRED, -- 所属架构
  component_id  INTEGER NOT NULL REFERENCES component(component_id) DEFERRABLE INITIALLY DEFERRED, -- 执行单元组件
  data_type_id  INTEGER NOT NULL REFERENCES data_type(data_type_id) DEFERRABLE INITIALLY DEFERRED, -- 数据类型
  capability    TEXT NOT NULL CHECK (capability IN ('compute', 'load', 'store', 'channel_merge', 'channel_split')), -- 单元能力：compute 计算 / load 搬入 / store 搬出 / channel_merge 通道合并 / channel_split 通道拆分
  support       TEXT NOT NULL CHECK (support IN ('supported', 'unsupported', 'emulated')), -- 支持情况
  evidence      TEXT NOT NULL CHECK (evidence IN ('verified', 'partial', 'unverified')), -- 采信程度
  source_id     INTEGER NOT NULL REFERENCES source_document(source_id) DEFERRABLE INITIALLY DEFERRED, -- 来源
  source_line   INTEGER,                                               -- 来源中的行号
  source_quote  TEXT,                                                  -- 原文摘录
  notes         TEXT,                                                  -- 备注
  UNIQUE (npu_arch_id, component_id, data_type_id, capability)
);

-- ----------------------------------------------------------------------------
-- spec 域 · 单元随路类型转换与量化/反量化支持。
-- 记录 Fixpipe 等单元支持的“源类型 → 目标类型”量化（quantize）与反量化（dequantize）组合。
-- ----------------------------------------------------------------------------
CREATE TABLE unit_dtype_conversion (
  conversion_id    INTEGER PRIMARY KEY,                                -- 主键
  npu_arch_id      INTEGER NOT NULL REFERENCES npu_arch(npu_arch_id) DEFERRABLE INITIALLY DEFERRED, -- 所属架构
  component_id     INTEGER NOT NULL REFERENCES component(component_id) DEFERRABLE INITIALLY DEFERRED, -- 执行单元组件，如 AI_CORE/AIC/FIXPIPE
  src_data_type_id INTEGER NOT NULL REFERENCES data_type(data_type_id) DEFERRABLE INITIALLY DEFERRED, -- 输入（源）数据类型
  dst_data_type_id INTEGER NOT NULL REFERENCES data_type(data_type_id) DEFERRABLE INITIALLY DEFERRED, -- 输出（目的）数据类型
  conversion_kind  TEXT NOT NULL CHECK (conversion_kind IN ('quantize', 'dequantize')), -- 转换类型：quantize 随路量化 / dequantize 随路反量化
  support          TEXT NOT NULL CHECK (support IN ('supported', 'unsupported', 'emulated')), -- 支持情况
  evidence         TEXT NOT NULL CHECK (evidence IN ('verified', 'partial', 'unverified')), -- 采信程度
  source_id        INTEGER NOT NULL REFERENCES source_document(source_id) DEFERRABLE INITIALLY DEFERRED, -- 来源
  source_line      INTEGER,                                            -- 来源中的行号
  source_quote     TEXT,                                               -- 原文摘录
  notes            TEXT,                                               -- 备注
  UNIQUE (npu_arch_id, component_id, src_data_type_id, dst_data_type_id, conversion_kind)
);

-- ----------------------------------------------------------------------------
-- spec 域 · Cube 矩阵乘（Mmad / MmadMx）操作数与分形并行度规格。
-- 记录 Cube 每拍矩阵乘的左右操作数类型、计算模式（standard / hf32 / mx）以及
-- matrix_m、matrix_k、matrix_n 与 L0 K 方向最小分形粒度 k0。
-- ----------------------------------------------------------------------------
CREATE TABLE cube_mmad_spec (
  mmad_spec_id       INTEGER PRIMARY KEY,                              -- 主键
  npu_arch_id        INTEGER NOT NULL REFERENCES npu_arch(npu_arch_id) DEFERRABLE INITIALLY DEFERRED, -- 所属架构
  component_id       INTEGER NOT NULL REFERENCES component(component_id) DEFERRABLE INITIALLY DEFERRED, -- Cube 计算单元组件
  left_data_type_id  INTEGER NOT NULL REFERENCES data_type(data_type_id) DEFERRABLE INITIALLY DEFERRED, -- 左矩阵操作数数据类型（开启 HF32 时记为 hf32）
  right_data_type_id INTEGER NOT NULL REFERENCES data_type(data_type_id) DEFERRABLE INITIALLY DEFERRED, -- 右矩阵操作数数据类型
  compute_mode       TEXT NOT NULL CHECK (compute_mode IN ('standard', 'hf32', 'mx')), -- 矩阵乘模式：standard 标准 Mmad / hf32 开启 HF32 舍入模式 / mx MmadMx 缩放矩阵乘
  support            TEXT NOT NULL CHECK (support IN ('supported', 'unsupported', 'emulated')), -- 支持情况
  matrix_m           INTEGER NOT NULL CHECK (matrix_m > 0),            -- Cube 每拍 M 方向并行度 cube_m
  matrix_k           INTEGER NOT NULL CHECK (matrix_k > 0),            -- Cube 每拍 K 方向并行度 cube_k
  matrix_n           INTEGER NOT NULL CHECK (matrix_n > 0),            -- Cube 每拍 N 方向并行度 cube_n
  k0                 INTEGER NOT NULL CHECK (k0 > 0),                  -- L0 上 K 方向最小分形大小，决定 Mmad 对 K 的对齐粒度
  evidence           TEXT NOT NULL CHECK (evidence IN ('verified', 'partial', 'unverified')), -- 采信程度
  source_id          INTEGER NOT NULL REFERENCES source_document(source_id) DEFERRABLE INITIALLY DEFERRED, -- 来源
  source_line        INTEGER,                                          -- 来源中的行号
  source_quote       TEXT,                                             -- 原文摘录
  notes              TEXT,                                             -- 备注
  UNIQUE (npu_arch_id, component_id, left_data_type_id, right_data_type_id, compute_mode)
);

-- ----------------------------------------------------------------------------
-- spec 域 · 数据类型相对算力比例。
-- 记录同一执行单元在不同数据类型或计算模式（如 HF32、FP8、MXFP4）下相对于基准类型的算力比值或加速倍数。
-- ----------------------------------------------------------------------------
CREATE TABLE dtype_relative_perf (
  relative_perf_id      INTEGER PRIMARY KEY,                           -- 主键
  npu_arch_id           INTEGER NOT NULL REFERENCES npu_arch(npu_arch_id) DEFERRABLE INITIALLY DEFERRED, -- 所属架构
  component_id          INTEGER NOT NULL REFERENCES component(component_id) DEFERRABLE INITIALLY DEFERRED, -- 执行单元组件
  data_type_id          INTEGER NOT NULL REFERENCES data_type(data_type_id) DEFERRABLE INITIALLY DEFERRED, -- 被比较的数据类型
  compute_mode          TEXT NOT NULL CHECK (compute_mode IN ('standard', 'hf32')), -- 计算模式：standard 标准模式 / hf32 开启 HF32 模式
  baseline_data_type_id INTEGER NOT NULL REFERENCES data_type(data_type_id) DEFERRABLE INITIALLY DEFERRED, -- 比较基准数据类型
  relative_kind         TEXT NOT NULL CHECK (relative_kind IN ('fraction', 'speedup')), -- 比值类型：fraction 相对基准占比 / speedup 相对基准加速倍数
  relative_value        REAL NOT NULL CHECK (relative_value > 0),      -- 相对数值
  evidence              TEXT NOT NULL CHECK (evidence IN ('verified', 'partial', 'unverified')), -- 采信程度
  source_id             INTEGER NOT NULL REFERENCES source_document(source_id) DEFERRABLE INITIALLY DEFERRED, -- 来源
  source_line           INTEGER,                                       -- 来源中的行号
  source_quote          TEXT,                                          -- 原文摘录
  notes                 TEXT,                                          -- 备注
  UNIQUE (npu_arch_id, component_id, data_type_id, compute_mode, baseline_data_type_id, relative_kind)
);

-- ----------------------------------------------------------------------------
-- path 域 · 数据通路。
-- 数据能在哪些存储单元之间直接搬运、由哪条流水负责、带宽多少。写代码时先在这里
-- 确认通路存在，再选接口；status = removed 的通路在该架构上已被删除。
-- ----------------------------------------------------------------------------
CREATE TABLE data_path (
  data_path_id    INTEGER PRIMARY KEY,                                 -- 主键
  path_key        TEXT NOT NULL UNIQUE,                                -- 稳定标识：<架构>-<源>-TO-<目的>[-<说明>]
  npu_arch_id     INTEGER NOT NULL REFERENCES npu_arch(npu_arch_id) DEFERRABLE INITIALLY DEFERRED, -- 所属架构
  src_component_id INTEGER NOT NULL REFERENCES component(component_id) DEFERRABLE INITIALLY DEFERRED, -- 源存储单元
  via_component_id INTEGER REFERENCES component(component_id) DEFERRABLE INITIALLY DEFERRED, -- 中间经过的单元；直连为空
  dst_component_id INTEGER NOT NULL REFERENCES component(component_id) DEFERRABLE INITIALLY DEFERRED, -- 目的存储单元
  path_kind       TEXT NOT NULL CHECK (path_kind IN ('intra_core', 'inter_core')), -- 通路种类：intra_core 核内 / inter_core 核间
  pipeline_id     INTEGER REFERENCES pipeline(pipeline_id) DEFERRABLE INITIALLY DEFERRED, -- 负责搬运的流水线
  link_type       TEXT,                                                -- 中间介质或链路，如 SSBuffer、GM
  direction       TEXT NOT NULL DEFAULT 'one_way' CHECK (direction IN ('one_way', 'both_ways')), -- 方向：one_way 单向 / both_ways 双向
  status          TEXT NOT NULL CHECK (status IN ('supported', 'added', 'inherited', 'conditional', 'removed')), -- 现状：supported 现存 / added 相对上一代新增 / inherited 沿用上一代基线 / conditional 有条件成立 / removed 已删除
  bandwidth       REAL CHECK (bandwidth > 0),                          -- 搬运带宽，单位为字节/拍
  evidence        TEXT NOT NULL CHECK (evidence IN ('verified', 'partial', 'unverified')), -- 采信程度
  source_id       INTEGER NOT NULL REFERENCES source_document(source_id) DEFERRABLE INITIALLY DEFERRED, -- 来源
  source_line     INTEGER,                                             -- 来源中的行号（PDF 为页码）
  source_quote    TEXT,                                                -- 原文摘录
  notes           TEXT                                                 -- 备注：对应接口、使用限制
);

-- ----------------------------------------------------------------------------
-- path 域 · 数据通路的生效条件。
-- ----------------------------------------------------------------------------
CREATE TABLE data_path_condition (
  data_path_id INTEGER NOT NULL REFERENCES data_path(data_path_id) DEFERRABLE INITIALLY DEFERRED, -- 数据通路
  condition_id INTEGER NOT NULL REFERENCES condition(condition_id) DEFERRABLE INITIALLY DEFERRED, -- 生效条件
  PRIMARY KEY (data_path_id, condition_id)
);

-- ----------------------------------------------------------------------------
-- constraint 域 · 约束分类。
-- 官方“硬件约束以及解决方案建议”表里的分类，加上架构说明正文中提炼的规则分类。
-- ----------------------------------------------------------------------------
CREATE TABLE constraint_category (
  category_id INTEGER PRIMARY KEY,                                     -- 主键
  code        TEXT NOT NULL UNIQUE,                                    -- 分类编码
  name        TEXT NOT NULL,                                           -- 显示名
  description TEXT NOT NULL                                            -- 这一类约束关心什么
);

-- ----------------------------------------------------------------------------
-- constraint 域 · 硬件约束。
-- 写算子时必须遵守或应当注意的硬件限制。statement 和 recommendation 尽量保留原文；
-- 涉及的组件、条件、受影响的接口分别在三张关联表里。
-- ----------------------------------------------------------------------------
CREATE TABLE hardware_constraint (
  constraint_id     INTEGER PRIMARY KEY,                               -- 主键
  code              TEXT NOT NULL UNIQUE,                              -- 稳定标识：<架构>-<分类缩写>-<序号>
  npu_arch_id       INTEGER NOT NULL REFERENCES npu_arch(npu_arch_id) DEFERRABLE INITIALLY DEFERRED, -- 所属架构
  category_id       INTEGER NOT NULL REFERENCES constraint_category(category_id) DEFERRABLE INITIALLY DEFERRED, -- 约束分类
  category_label    TEXT,                                              -- 原文中的分类名，如 内存访问（GM）
  title             TEXT NOT NULL,                                     -- 一句话概括
  statement         TEXT NOT NULL,                                     -- 约束内容（原文）
  recommendation    TEXT,                                              -- 解决方案建议（原文）
  nature            TEXT NOT NULL CHECK (nature IN ('hard', 'soft', 'capacity')), -- 性质：hard 违反即出错或行为未定义 / soft 影响性能，建议遵守 / capacity 容量上限类说明
  severity          TEXT NOT NULL CHECK (severity IN ('blocking', 'warning', 'info')), -- 严重程度：blocking 会导致结果错误、挂死或编译失败 / warning 影响性能 / info 仅作说明
  feature_code      TEXT REFERENCES feature(code) DEFERRABLE INITIALLY DEFERRED, -- 关联的特性
  data_path_id      INTEGER REFERENCES data_path(data_path_id) DEFERRABLE INITIALLY DEFERRED, -- 关联的数据通路
  related_spec_id   INTEGER REFERENCES component_spec(spec_id) DEFERRABLE INITIALLY DEFERRED, -- 关联的组件规格值，如容量上限、计数器上限
  evidence          TEXT NOT NULL CHECK (evidence IN ('verified', 'partial', 'unverified')), -- 采信程度
  source_id         INTEGER NOT NULL REFERENCES source_document(source_id) DEFERRABLE INITIALLY DEFERRED, -- 来源
  source_line       INTEGER,                                           -- 来源中的行号（PDF 为页码）
  source_quote      TEXT,                                              -- 原文摘录
  notes             TEXT                                               -- 备注
);

-- ----------------------------------------------------------------------------
-- constraint 域 · 约束涉及的组件。
-- ----------------------------------------------------------------------------
CREATE TABLE constraint_component (
  constraint_id INTEGER NOT NULL REFERENCES hardware_constraint(constraint_id) DEFERRABLE INITIALLY DEFERRED, -- 约束
  component_id  INTEGER NOT NULL REFERENCES component(component_id) DEFERRABLE INITIALLY DEFERRED, -- 涉及的组件
  role          TEXT NOT NULL CHECK (role IN ('applies_to', 'affects')), -- 关系：applies_to 约束直接针对该组件 / affects 违反后会波及该组件
  PRIMARY KEY (constraint_id, component_id)
);

-- ----------------------------------------------------------------------------
-- constraint 域 · 约束的生效条件。
-- ----------------------------------------------------------------------------
CREATE TABLE constraint_condition (
  constraint_id INTEGER NOT NULL REFERENCES hardware_constraint(constraint_id) DEFERRABLE INITIALLY DEFERRED, -- 约束
  condition_id  INTEGER NOT NULL REFERENCES condition(condition_id) DEFERRABLE INITIALLY DEFERRED, -- 生效条件
  PRIMARY KEY (constraint_id, condition_id)
);

-- ----------------------------------------------------------------------------
-- constraint 域 · 约束影响的接口。
-- api_symbol 写 Ascend C 的接口名。
-- ----------------------------------------------------------------------------
CREATE TABLE constraint_api (
  constraint_id INTEGER NOT NULL REFERENCES hardware_constraint(constraint_id) DEFERRABLE INITIALLY DEFERRED, -- 约束
  api_symbol    TEXT NOT NULL,                                         -- 接口名，如 LoadData、SetFlag
  impact        TEXT NOT NULL CHECK (impact IN ('removed', 'unsupported', 'restricted', 'affected')), -- 影响：removed 该架构已删除 / unsupported 不支持 / restricted 部分场景不支持 / affected 行为或性能受影响
  note          TEXT,                                                  -- 具体影响说明
  PRIMARY KEY (constraint_id, api_symbol)
);

-- ----------------------------------------------------------------------------
-- feature 域 · 特性词表。
-- 跨架构可比的能力点，用来快速回答“某架构有没有某能力”。
-- ----------------------------------------------------------------------------
CREATE TABLE feature (
  code        TEXT PRIMARY KEY,                                        -- 主键：特性编码
  name        TEXT NOT NULL,                                           -- 显示名
  description TEXT NOT NULL                                            -- 这个特性指什么
);

-- ----------------------------------------------------------------------------
-- feature 域 · 各架构的特性支持情况。
-- ----------------------------------------------------------------------------
CREATE TABLE arch_feature (
  npu_arch_id   INTEGER NOT NULL REFERENCES npu_arch(npu_arch_id) DEFERRABLE INITIALLY DEFERRED, -- 架构
  feature_code  TEXT NOT NULL REFERENCES feature(code) DEFERRABLE INITIALLY DEFERRED, -- 特性
  support       TEXT NOT NULL CHECK (support IN ('supported', 'unsupported', 'emulated')), -- 支持情况
  product_scope TEXT,                                                  -- 仅部分产品具备时写明范围
  evidence      TEXT NOT NULL CHECK (evidence IN ('verified', 'partial', 'unverified')), -- 采信程度
  source_id     INTEGER NOT NULL REFERENCES source_document(source_id) DEFERRABLE INITIALLY DEFERRED, -- 来源
  source_line   INTEGER,                                               -- 来源中的行号（PDF 为页码）
  notes         TEXT,                                                  -- 备注
  PRIMARY KEY (npu_arch_id, feature_code)
);

-- ----------------------------------------------------------------------------
-- change 域 · 架构变更清单。
-- 从一个架构升级到另一个架构时改了什么、对代码有什么影响。迁移算子时按 area 逐项
-- 核对，受影响的接口见 arch_change_api，对应的约束见 hardware_constraint。
-- ----------------------------------------------------------------------------
CREATE TABLE arch_change (
  change_id          INTEGER PRIMARY KEY,                              -- 主键
  change_key         TEXT NOT NULL UNIQUE,                             -- 稳定标识
  from_arch_id       INTEGER NOT NULL REFERENCES npu_arch(npu_arch_id) DEFERRABLE INITIALLY DEFERRED, -- 变更前的架构
  to_arch_id         INTEGER NOT NULL REFERENCES npu_arch(npu_arch_id) DEFERRABLE INITIALLY DEFERRED, -- 变更后的架构
  area               TEXT NOT NULL CHECK (area IN ('move_unit', 'compute_unit', 'storage_unit', 'sync', 'other')), -- 变更领域：move_unit 搬运 / compute_unit 计算 / storage_unit 存储 / sync 同步 / other 其他
  seq                INTEGER NOT NULL,                                 -- 在原文表格中的顺序
  change             TEXT NOT NULL,                                    -- 变更内容（原文）
  impact             TEXT,                                             -- 产生的影响（原文）
  related_feature_code TEXT,                                           -- 对应的特性编码
  related_path_key   TEXT,                                             -- 对应的数据通路标识
  related_constraint_code TEXT,                                        -- 对应的约束编码
  evidence           TEXT NOT NULL CHECK (evidence IN ('verified', 'partial', 'unverified')), -- 采信程度
  source_id          INTEGER NOT NULL REFERENCES source_document(source_id) DEFERRABLE INITIALLY DEFERRED, -- 来源
  source_line        INTEGER,                                          -- 来源中的行号（PDF 为页码）
  notes              TEXT                                              -- 备注
);

-- ----------------------------------------------------------------------------
-- change 域 · 架构变更影响的接口。
-- ----------------------------------------------------------------------------
CREATE TABLE arch_change_api (
  change_id  INTEGER NOT NULL REFERENCES arch_change(change_id) DEFERRABLE INITIALLY DEFERRED, -- 架构变更
  api_symbol TEXT NOT NULL,                                            -- 接口名
  PRIMARY KEY (change_id, api_symbol)
);

-- ----------------------------------------------------------------------------
-- caveat 域 · 文档分歧登记。
-- 不同来源对同一事实说法不一致，或有数值无法复核时登记在这里。模型仍然选一个
-- 取值写入事实表（见 related_spec_id 与 resolution），同时把分歧公开，避免读者把
-- 有争议的数值当成定论。
-- ----------------------------------------------------------------------------
CREATE TABLE doc_conflict (
  conflict_id      INTEGER PRIMARY KEY,                                -- 主键
  code             TEXT NOT NULL UNIQUE,                               -- 稳定标识
  npu_arch_id      INTEGER REFERENCES npu_arch(npu_arch_id) DEFERRABLE INITIALLY DEFERRED, -- 涉及的架构；跨架构分歧为空
  topic            TEXT NOT NULL,                                      -- 争议点
  statement_a      TEXT NOT NULL,                                      -- 来源甲的说法
  source_a_id      INTEGER NOT NULL REFERENCES source_document(source_id) DEFERRABLE INITIALLY DEFERRED, -- 来源甲
  line_a           INTEGER,                                            -- 来源甲中的行号（PDF 为页码）
  statement_b      TEXT NOT NULL,                                      -- 来源乙的说法
  source_b_id      INTEGER NOT NULL REFERENCES source_document(source_id) DEFERRABLE INITIALLY DEFERRED, -- 来源乙
  line_b           INTEGER,                                            -- 来源乙中的行号（PDF 为页码）
  resolution       TEXT NOT NULL,                                      -- 模型采用哪种说法及理由
  related_spec_id  INTEGER REFERENCES component_spec(spec_id) DEFERRABLE INITIALLY DEFERRED, -- 模型保留的组件规格取值
  notes            TEXT                                                -- 备注
);

-- ----------------------------------------------------------------------------
-- meta 域 · 构建信息。键值对，记录模式版本、数据指纹、构建时间等。
-- ----------------------------------------------------------------------------
CREATE TABLE schema_meta (
  key   TEXT PRIMARY KEY,                                              -- 键
  value TEXT                                                           -- 值
);

-- ----------------------------------------------------------------------------
-- meta 域 · 数据字典。构建时从 schema.sql 的注释生成，不要手工修改。
-- ----------------------------------------------------------------------------
CREATE TABLE data_dictionary (
  table_name  TEXT NOT NULL,                                           -- 表名或视图名
  domain      TEXT NOT NULL,                                           -- 所属领域，取值见文件头的“表的分组”；视图为 view
  column_name TEXT NOT NULL DEFAULT '',                                -- 字段名；表级说明的行为空串
  ordinal     INTEGER NOT NULL,                                        -- 字段在表中的序号，从 1 开始；表级说明的行为 0
  comment     TEXT NOT NULL,                                           -- 注释原文
  PRIMARY KEY (table_name, column_name)
);

-- ============================================================================
-- 索引
-- ============================================================================
CREATE INDEX idx_npu_arch_source             ON npu_arch(source_id);
CREATE INDEX idx_series_arch                 ON product_series(npu_arch_id);
CREATE INDEX idx_product_series              ON product(series_id);
CREATE INDEX idx_sku_product                 ON sku(product_id);
CREATE INDEX idx_binning_series              ON binning(series_id);
CREATE INDEX idx_component_arch              ON component(npu_arch_id, parent_id);
CREATE INDEX idx_component_type              ON component(component_type_id);
CREATE INDEX idx_relation_src                ON component_relation(src_component_id);
CREATE INDEX idx_relation_dst                ON component_relation(dst_component_id);
CREATE INDEX idx_unit_dimension              ON unit(unit_dimension_id);
CREATE INDEX idx_metric_dimension            ON metric(unit_dimension_id);
CREATE INDEX idx_comp_spec_component         ON component_spec(component_id);
CREATE INDEX idx_comp_spec_metric            ON component_spec(metric_id);
CREATE INDEX idx_comp_spec_cond_cond         ON component_spec_condition(condition_id);
CREATE INDEX idx_prod_spec_product           ON product_spec(product_id);
CREATE INDEX idx_prod_spec_metric            ON product_spec(metric_id);
CREATE INDEX idx_prod_spec_cond_cond         ON product_spec_condition(condition_id);
CREATE INDEX idx_bin_spec_binning            ON binning_spec(binning_id);
CREATE INDEX idx_bin_spec_metric             ON binning_spec(metric_id);
CREATE INDEX idx_bin_spec_cond_cond          ON binning_spec_condition(condition_id);
CREATE INDEX idx_sku_spec_sku                ON sku_spec(sku_id);
CREATE INDEX idx_sku_spec_component          ON sku_spec(component_id);
CREATE INDEX idx_sku_spec_metric             ON sku_spec(metric_id);
CREATE INDEX idx_sku_spec_cond_cond          ON sku_spec_condition(condition_id);
CREATE INDEX idx_queue_core                  ON instruction_queue(core_component_id);
CREATE INDEX idx_throughput_arch_model       ON instruction_throughput(npu_arch_id, exec_model, api_layer);
CREATE INDEX idx_throughput_op               ON instruction_throughput(op_name, api_name);
CREATE INDEX idx_throughput_component        ON instruction_throughput(component_id);
CREATE INDEX idx_arch_dtype_type             ON arch_dtype(data_type_id);
CREATE INDEX idx_unit_dtype_component        ON unit_dtype(component_id);
CREATE INDEX idx_unit_dtype_type             ON unit_dtype(data_type_id);
CREATE INDEX idx_unit_conv_component         ON unit_dtype_conversion(component_id);
CREATE INDEX idx_unit_conv_src               ON unit_dtype_conversion(src_data_type_id);
CREATE INDEX idx_unit_conv_dst               ON unit_dtype_conversion(dst_data_type_id);
CREATE INDEX idx_cube_mmad_component         ON cube_mmad_spec(component_id);
CREATE INDEX idx_cube_mmad_left              ON cube_mmad_spec(left_data_type_id);
CREATE INDEX idx_dtype_rel_component         ON dtype_relative_perf(component_id);
CREATE INDEX idx_path_src                    ON data_path(src_component_id);
CREATE INDEX idx_path_dst                    ON data_path(dst_component_id);
CREATE INDEX idx_path_condition_cond         ON data_path_condition(condition_id);
CREATE INDEX idx_constraint_category         ON hardware_constraint(category_id);
CREATE INDEX idx_constraint_feature          ON hardware_constraint(feature_code);
CREATE INDEX idx_constraint_component_comp   ON constraint_component(component_id);
CREATE INDEX idx_constraint_condition_cond   ON constraint_condition(condition_id);
CREATE INDEX idx_feature_code                ON arch_feature(feature_code);
CREATE INDEX idx_change_from                 ON arch_change(from_arch_id);
CREATE INDEX idx_change_to                   ON arch_change(to_arch_id);
CREATE INDEX idx_conflict_spec               ON doc_conflict(related_spec_id);

-- ============================================================================
-- 完整性触发器：禁止跨架构引用
-- 每条关系两端的组件、约束、规格、指令吞吐必须属于同一个架构。
-- ============================================================================
CREATE TRIGGER trg_relation_arch_insert BEFORE INSERT ON component_relation
FOR EACH ROW WHEN EXISTS (SELECT 1 FROM component c WHERE c.component_id IN (NEW.src_component_id, NEW.dst_component_id) AND c.npu_arch_id <> NEW.npu_arch_id)
BEGIN SELECT RAISE(ABORT, 'component_relation: 组件必须与 npu_arch_id 同架构'); END;

CREATE TRIGGER trg_relation_arch_update BEFORE UPDATE OF npu_arch_id, src_component_id, dst_component_id ON component_relation
FOR EACH ROW WHEN EXISTS (SELECT 1 FROM component c WHERE c.component_id IN (NEW.src_component_id, NEW.dst_component_id) AND c.npu_arch_id <> NEW.npu_arch_id)
BEGIN SELECT RAISE(ABORT, 'component_relation: 组件必须与 npu_arch_id 同架构'); END;

CREATE TRIGGER trg_path_arch_insert BEFORE INSERT ON data_path
FOR EACH ROW WHEN EXISTS (SELECT 1 FROM component c WHERE c.component_id IN (NEW.src_component_id, NEW.via_component_id, NEW.dst_component_id) AND c.npu_arch_id <> NEW.npu_arch_id)
BEGIN SELECT RAISE(ABORT, 'data_path: 源、目的、经由的组件必须与 npu_arch_id 同架构'); END;

CREATE TRIGGER trg_path_arch_update BEFORE UPDATE OF npu_arch_id, src_component_id, via_component_id, dst_component_id ON data_path
FOR EACH ROW WHEN EXISTS (SELECT 1 FROM component c WHERE c.component_id IN (NEW.src_component_id, NEW.via_component_id, NEW.dst_component_id) AND c.npu_arch_id <> NEW.npu_arch_id)
BEGIN SELECT RAISE(ABORT, 'data_path: 源、目的、经由的组件必须与 npu_arch_id 同架构'); END;

CREATE TRIGGER trg_comp_spec_arch_insert BEFORE INSERT ON component_spec
FOR EACH ROW WHEN EXISTS (SELECT 1 FROM component c WHERE c.component_id = NEW.component_id AND c.npu_arch_id <> NEW.npu_arch_id)
BEGIN SELECT RAISE(ABORT, 'component_spec: 组件所属架构必须与 npu_arch_id 一致'); END;

CREATE TRIGGER trg_comp_spec_arch_update BEFORE UPDATE OF npu_arch_id, component_id ON component_spec
FOR EACH ROW WHEN EXISTS (SELECT 1 FROM component c WHERE c.component_id = NEW.component_id AND c.npu_arch_id <> NEW.npu_arch_id)
BEGIN SELECT RAISE(ABORT, 'component_spec: 组件所属架构必须与 npu_arch_id 一致'); END;

CREATE TRIGGER trg_prod_spec_arch_insert BEFORE INSERT ON product_spec
FOR EACH ROW WHEN EXISTS (SELECT 1 FROM product p JOIN product_series s ON s.series_id = p.series_id WHERE p.product_id = NEW.product_id AND s.npu_arch_id <> NEW.npu_arch_id)
BEGIN SELECT RAISE(ABORT, 'product_spec: 芯片型号所属架构必须与 npu_arch_id 一致'); END;

CREATE TRIGGER trg_prod_spec_arch_update BEFORE UPDATE OF npu_arch_id, product_id ON product_spec
FOR EACH ROW WHEN EXISTS (SELECT 1 FROM product p JOIN product_series s ON s.series_id = p.series_id WHERE p.product_id = NEW.product_id AND s.npu_arch_id <> NEW.npu_arch_id)
BEGIN SELECT RAISE(ABORT, 'product_spec: 芯片型号所属架构必须与 npu_arch_id 一致'); END;

CREATE TRIGGER trg_bin_spec_arch_insert BEFORE INSERT ON binning_spec
FOR EACH ROW WHEN EXISTS (SELECT 1 FROM binning b JOIN product_series s ON s.series_id = b.series_id WHERE b.binning_id = NEW.binning_id AND s.npu_arch_id <> NEW.npu_arch_id)
BEGIN SELECT RAISE(ABORT, 'binning_spec: 规格分档所属架构必须与 npu_arch_id 一致'); END;

CREATE TRIGGER trg_bin_spec_arch_update BEFORE UPDATE OF npu_arch_id, binning_id ON binning_spec
FOR EACH ROW WHEN EXISTS (SELECT 1 FROM binning b JOIN product_series s ON s.series_id = b.series_id WHERE b.binning_id = NEW.binning_id AND s.npu_arch_id <> NEW.npu_arch_id)
BEGIN SELECT RAISE(ABORT, 'binning_spec: 规格分档所属架构必须与 npu_arch_id 一致'); END;

CREATE TRIGGER trg_sku_spec_arch_insert BEFORE INSERT ON sku_spec
FOR EACH ROW WHEN EXISTS (SELECT 1 FROM sku k JOIN product p ON p.product_id = k.product_id JOIN product_series s ON s.series_id = p.series_id WHERE k.sku_id = NEW.sku_id AND s.npu_arch_id <> NEW.npu_arch_id)
  OR (NEW.component_id IS NOT NULL AND EXISTS (SELECT 1 FROM component c WHERE c.component_id = NEW.component_id AND c.npu_arch_id <> NEW.npu_arch_id))
BEGIN SELECT RAISE(ABORT, 'sku_spec: 规格型号与组件所属架构必须与 npu_arch_id 一致'); END;

CREATE TRIGGER trg_sku_spec_arch_update BEFORE UPDATE OF npu_arch_id, sku_id, component_id ON sku_spec
FOR EACH ROW WHEN EXISTS (SELECT 1 FROM sku k JOIN product p ON p.product_id = k.product_id JOIN product_series s ON s.series_id = p.series_id WHERE k.sku_id = NEW.sku_id AND s.npu_arch_id <> NEW.npu_arch_id)
  OR (NEW.component_id IS NOT NULL AND EXISTS (SELECT 1 FROM component c WHERE c.component_id = NEW.component_id AND c.npu_arch_id <> NEW.npu_arch_id))
BEGIN SELECT RAISE(ABORT, 'sku_spec: 规格型号与组件所属架构必须与 npu_arch_id 一致'); END;

-- ============================================================================
-- 完整性触发器：规格分档的归属关系
-- ============================================================================
CREATE TRIGGER trg_sku_binning_series_insert BEFORE INSERT ON sku_binning
FOR EACH ROW WHEN EXISTS (SELECT 1 FROM sku k JOIN product p ON p.product_id = k.product_id
                          JOIN binning b ON b.binning_id = NEW.binning_id
                          WHERE k.sku_id = NEW.sku_id AND p.series_id <> b.series_id)
BEGIN SELECT RAISE(ABORT, 'sku_binning: 规格型号与规格分档必须属于同一系列'); END;

CREATE TRIGGER trg_sku_binning_series_update BEFORE UPDATE OF sku_id, binning_id ON sku_binning
FOR EACH ROW WHEN EXISTS (SELECT 1 FROM sku k JOIN product p ON p.product_id = k.product_id
                          JOIN binning b ON b.binning_id = NEW.binning_id
                          WHERE k.sku_id = NEW.sku_id AND p.series_id <> b.series_id)
BEGIN SELECT RAISE(ABORT, 'sku_binning: 规格型号与规格分档必须属于同一系列'); END;

CREATE TRIGGER trg_sku_binning_axis_insert BEFORE INSERT ON sku_binning
FOR EACH ROW WHEN EXISTS (SELECT 1 FROM sku_binning x
                          JOIN binning o ON o.binning_id = x.binning_id
                          JOIN binning n ON n.binning_id = NEW.binning_id
                          WHERE x.sku_id = NEW.sku_id AND o.axis = n.axis)
BEGIN SELECT RAISE(ABORT, 'sku_binning: 一个规格型号在同一条规格轴上只能归属一个档位'); END;

CREATE TRIGGER trg_sku_binning_axis_update BEFORE UPDATE OF sku_id, binning_id ON sku_binning
FOR EACH ROW WHEN EXISTS (SELECT 1 FROM sku_binning x
                          JOIN binning o ON o.binning_id = x.binning_id
                          JOIN binning n ON n.binning_id = NEW.binning_id
                          WHERE x.sku_id = NEW.sku_id AND o.axis = n.axis)
BEGIN SELECT RAISE(ABORT, 'sku_binning: 一个规格型号在同一条规格轴上只能归属一个档位'); END;

CREATE TRIGGER trg_rule_segment_series_insert BEFORE INSERT ON sku_code_rule_segment
FOR EACH ROW WHEN NEW.binning_id IS NOT NULL AND EXISTS (
  SELECT 1 FROM sku_code_rule r JOIN binning b ON b.binning_id = NEW.binning_id
  WHERE r.rule_id = NEW.rule_id AND b.series_id <> r.series_id)
BEGIN SELECT RAISE(ABORT, 'sku_code_rule_segment: 档位必须属于规则所在的系列'); END;

CREATE TRIGGER trg_rule_segment_series_update BEFORE UPDATE OF rule_id, binning_id ON sku_code_rule_segment
FOR EACH ROW WHEN NEW.binning_id IS NOT NULL AND EXISTS (
  SELECT 1 FROM sku_code_rule r JOIN binning b ON b.binning_id = NEW.binning_id
  WHERE r.rule_id = NEW.rule_id AND b.series_id <> r.series_id)
BEGIN SELECT RAISE(ABORT, 'sku_code_rule_segment: 档位必须属于规则所在的系列'); END;

CREATE TRIGGER trg_queue_arch_insert BEFORE INSERT ON instruction_queue
FOR EACH ROW WHEN EXISTS (SELECT 1 FROM component c WHERE c.component_id IN (NEW.core_component_id, NEW.component_id) AND c.npu_arch_id <> NEW.npu_arch_id)
BEGIN SELECT RAISE(ABORT, 'instruction_queue: 核与执行单元必须与 npu_arch_id 同架构'); END;

CREATE TRIGGER trg_queue_arch_update BEFORE UPDATE OF npu_arch_id, core_component_id, component_id ON instruction_queue
FOR EACH ROW WHEN EXISTS (SELECT 1 FROM component c WHERE c.component_id IN (NEW.core_component_id, NEW.component_id) AND c.npu_arch_id <> NEW.npu_arch_id)
BEGIN SELECT RAISE(ABORT, 'instruction_queue: 核与执行单元必须与 npu_arch_id 同架构'); END;

CREATE TRIGGER trg_throughput_arch_insert BEFORE INSERT ON instruction_throughput
FOR EACH ROW WHEN EXISTS (SELECT 1 FROM component c WHERE c.component_id = NEW.component_id AND c.npu_arch_id <> NEW.npu_arch_id)
BEGIN SELECT RAISE(ABORT, 'instruction_throughput: 执行单元必须与 npu_arch_id 同架构'); END;

CREATE TRIGGER trg_throughput_arch_update BEFORE UPDATE OF npu_arch_id, component_id ON instruction_throughput
FOR EACH ROW WHEN EXISTS (SELECT 1 FROM component c WHERE c.component_id = NEW.component_id AND c.npu_arch_id <> NEW.npu_arch_id)
BEGIN SELECT RAISE(ABORT, 'instruction_throughput: 执行单元必须与 npu_arch_id 同架构'); END;

CREATE TRIGGER trg_unit_dtype_arch_insert BEFORE INSERT ON unit_dtype
FOR EACH ROW WHEN EXISTS (SELECT 1 FROM component c WHERE c.component_id = NEW.component_id AND c.npu_arch_id <> NEW.npu_arch_id)
BEGIN SELECT RAISE(ABORT, 'unit_dtype: 组件必须与 npu_arch_id 同架构'); END;

CREATE TRIGGER trg_unit_dtype_arch_update BEFORE UPDATE OF npu_arch_id, component_id ON unit_dtype
FOR EACH ROW WHEN EXISTS (SELECT 1 FROM component c WHERE c.component_id = NEW.component_id AND c.npu_arch_id <> NEW.npu_arch_id)
BEGIN SELECT RAISE(ABORT, 'unit_dtype: 组件必须与 npu_arch_id 同架构'); END;

CREATE TRIGGER trg_unit_conv_arch_insert BEFORE INSERT ON unit_dtype_conversion
FOR EACH ROW WHEN EXISTS (SELECT 1 FROM component c WHERE c.component_id = NEW.component_id AND c.npu_arch_id <> NEW.npu_arch_id)
BEGIN SELECT RAISE(ABORT, 'unit_dtype_conversion: 组件必须与 npu_arch_id 同架构'); END;

CREATE TRIGGER trg_unit_conv_arch_update BEFORE UPDATE OF npu_arch_id, component_id ON unit_dtype_conversion
FOR EACH ROW WHEN EXISTS (SELECT 1 FROM component c WHERE c.component_id = NEW.component_id AND c.npu_arch_id <> NEW.npu_arch_id)
BEGIN SELECT RAISE(ABORT, 'unit_dtype_conversion: 组件必须与 npu_arch_id 同架构'); END;

CREATE TRIGGER trg_cube_mmad_arch_insert BEFORE INSERT ON cube_mmad_spec
FOR EACH ROW WHEN EXISTS (SELECT 1 FROM component c WHERE c.component_id = NEW.component_id AND c.npu_arch_id <> NEW.npu_arch_id)
BEGIN SELECT RAISE(ABORT, 'cube_mmad_spec: 组件必须与 npu_arch_id 同架构'); END;

CREATE TRIGGER trg_cube_mmad_arch_update BEFORE UPDATE OF npu_arch_id, component_id ON cube_mmad_spec
FOR EACH ROW WHEN EXISTS (SELECT 1 FROM component c WHERE c.component_id = NEW.component_id AND c.npu_arch_id <> NEW.npu_arch_id)
BEGIN SELECT RAISE(ABORT, 'cube_mmad_spec: 组件必须与 npu_arch_id 同架构'); END;

CREATE TRIGGER trg_dtype_rel_arch_insert BEFORE INSERT ON dtype_relative_perf
FOR EACH ROW WHEN EXISTS (SELECT 1 FROM component c WHERE c.component_id = NEW.component_id AND c.npu_arch_id <> NEW.npu_arch_id)
BEGIN SELECT RAISE(ABORT, 'dtype_relative_perf: 组件必须与 npu_arch_id 同架构'); END;

CREATE TRIGGER trg_dtype_rel_arch_update BEFORE UPDATE OF npu_arch_id, component_id ON dtype_relative_perf
FOR EACH ROW WHEN EXISTS (SELECT 1 FROM component c WHERE c.component_id = NEW.component_id AND c.npu_arch_id <> NEW.npu_arch_id)
BEGIN SELECT RAISE(ABORT, 'dtype_relative_perf: 组件必须与 npu_arch_id 同架构'); END;

CREATE TRIGGER trg_constraint_component_insert BEFORE INSERT ON constraint_component
FOR EACH ROW WHEN EXISTS (SELECT 1 FROM hardware_constraint h JOIN component c ON c.component_id = NEW.component_id WHERE h.constraint_id = NEW.constraint_id AND c.npu_arch_id <> h.npu_arch_id)
BEGIN SELECT RAISE(ABORT, 'constraint_component: 组件必须与约束同架构'); END;

CREATE TRIGGER trg_constraint_component_update BEFORE UPDATE OF constraint_id, component_id ON constraint_component
FOR EACH ROW WHEN EXISTS (SELECT 1 FROM hardware_constraint h JOIN component c ON c.component_id = NEW.component_id WHERE h.constraint_id = NEW.constraint_id AND c.npu_arch_id <> h.npu_arch_id)
BEGIN SELECT RAISE(ABORT, 'constraint_component: 组件必须与约束同架构'); END;

CREATE TRIGGER trg_constraint_path_insert BEFORE INSERT ON hardware_constraint
FOR EACH ROW WHEN NEW.data_path_id IS NOT NULL AND EXISTS (SELECT 1 FROM data_path d WHERE d.data_path_id = NEW.data_path_id AND d.npu_arch_id <> NEW.npu_arch_id)
BEGIN SELECT RAISE(ABORT, 'hardware_constraint: 关联的数据通路必须与约束同架构'); END;

CREATE TRIGGER trg_constraint_path_update BEFORE UPDATE OF npu_arch_id, data_path_id ON hardware_constraint
FOR EACH ROW WHEN NEW.data_path_id IS NOT NULL AND EXISTS (SELECT 1 FROM data_path d WHERE d.data_path_id = NEW.data_path_id AND d.npu_arch_id <> NEW.npu_arch_id)
BEGIN SELECT RAISE(ABORT, 'hardware_constraint: 关联的数据通路必须与约束同架构'); END;

-- ============================================================================
-- 完整性触发器：规范单位
-- 四张规格表的单位必须与指标同量纲，且是规范单位或无法换算的计数单位。
-- ============================================================================
CREATE TRIGGER trg_comp_spec_unit_insert BEFORE INSERT ON component_spec
FOR EACH ROW WHEN NEW.unit_id IS NOT NULL AND EXISTS (
  SELECT 1 FROM metric m JOIN unit u ON u.unit_id = NEW.unit_id
  WHERE m.metric_id = NEW.metric_id AND (u.unit_dimension_id <> m.unit_dimension_id OR (u.is_base = 0 AND u.scale_to_base IS NOT NULL)))
BEGIN SELECT RAISE(ABORT, 'component_spec: unit_id 必须与指标同量纲，且为规范单位或不可换算的计数单位'); END;

CREATE TRIGGER trg_comp_spec_unit_update BEFORE UPDATE OF unit_id, metric_id ON component_spec
FOR EACH ROW WHEN NEW.unit_id IS NOT NULL AND EXISTS (
  SELECT 1 FROM metric m JOIN unit u ON u.unit_id = NEW.unit_id
  WHERE m.metric_id = NEW.metric_id AND (u.unit_dimension_id <> m.unit_dimension_id OR (u.is_base = 0 AND u.scale_to_base IS NOT NULL)))
BEGIN SELECT RAISE(ABORT, 'component_spec: unit_id 必须与指标同量纲，且为规范单位或不可换算的计数单位'); END;

CREATE TRIGGER trg_prod_spec_unit_insert BEFORE INSERT ON product_spec
FOR EACH ROW WHEN NEW.unit_id IS NOT NULL AND EXISTS (
  SELECT 1 FROM metric m JOIN unit u ON u.unit_id = NEW.unit_id
  WHERE m.metric_id = NEW.metric_id AND (u.unit_dimension_id <> m.unit_dimension_id OR (u.is_base = 0 AND u.scale_to_base IS NOT NULL)))
BEGIN SELECT RAISE(ABORT, 'product_spec: unit_id 必须与指标同量纲，且为规范单位或不可换算的计数单位'); END;

CREATE TRIGGER trg_prod_spec_unit_update BEFORE UPDATE OF unit_id, metric_id ON product_spec
FOR EACH ROW WHEN NEW.unit_id IS NOT NULL AND EXISTS (
  SELECT 1 FROM metric m JOIN unit u ON u.unit_id = NEW.unit_id
  WHERE m.metric_id = NEW.metric_id AND (u.unit_dimension_id <> m.unit_dimension_id OR (u.is_base = 0 AND u.scale_to_base IS NOT NULL)))
BEGIN SELECT RAISE(ABORT, 'product_spec: unit_id 必须与指标同量纲，且为规范单位或不可换算的计数单位'); END;

CREATE TRIGGER trg_bin_spec_unit_insert BEFORE INSERT ON binning_spec
FOR EACH ROW WHEN NEW.unit_id IS NOT NULL AND EXISTS (
  SELECT 1 FROM metric m JOIN unit u ON u.unit_id = NEW.unit_id
  WHERE m.metric_id = NEW.metric_id AND (u.unit_dimension_id <> m.unit_dimension_id OR (u.is_base = 0 AND u.scale_to_base IS NOT NULL)))
BEGIN SELECT RAISE(ABORT, 'binning_spec: unit_id 必须与指标同量纲，且为规范单位或不可换算的计数单位'); END;

CREATE TRIGGER trg_bin_spec_unit_update BEFORE UPDATE OF unit_id, metric_id ON binning_spec
FOR EACH ROW WHEN NEW.unit_id IS NOT NULL AND EXISTS (
  SELECT 1 FROM metric m JOIN unit u ON u.unit_id = NEW.unit_id
  WHERE m.metric_id = NEW.metric_id AND (u.unit_dimension_id <> m.unit_dimension_id OR (u.is_base = 0 AND u.scale_to_base IS NOT NULL)))
BEGIN SELECT RAISE(ABORT, 'binning_spec: unit_id 必须与指标同量纲，且为规范单位或不可换算的计数单位'); END;

CREATE TRIGGER trg_sku_spec_unit_insert BEFORE INSERT ON sku_spec
FOR EACH ROW WHEN NEW.unit_id IS NOT NULL AND EXISTS (
  SELECT 1 FROM metric m JOIN unit u ON u.unit_id = NEW.unit_id
  WHERE m.metric_id = NEW.metric_id AND (u.unit_dimension_id <> m.unit_dimension_id OR (u.is_base = 0 AND u.scale_to_base IS NOT NULL)))
BEGIN SELECT RAISE(ABORT, 'sku_spec: unit_id 必须与指标同量纲，且为规范单位或不可换算的计数单位'); END;

CREATE TRIGGER trg_sku_spec_unit_update BEFORE UPDATE OF unit_id, metric_id ON sku_spec
FOR EACH ROW WHEN NEW.unit_id IS NOT NULL AND EXISTS (
  SELECT 1 FROM metric m JOIN unit u ON u.unit_id = NEW.unit_id
  WHERE m.metric_id = NEW.metric_id AND (u.unit_dimension_id <> m.unit_dimension_id OR (u.is_base = 0 AND u.scale_to_base IS NOT NULL)))
BEGIN SELECT RAISE(ABORT, 'sku_spec: unit_id 必须与指标同量纲，且为规范单位或不可换算的计数单位'); END;

-- ============================================================================
-- 视图
-- 面向使用者的只读视图，已经把编码换成可读名称、把条件汇总成一列。
-- Agent 优先查视图；需要更细的过滤再回到基表。每个视图属于哪个领域，见文件开头“视图的分组”。
-- ============================================================================

-- ----------------------------------------------------------------------------
-- v_arch：架构总览，每个架构一行（有哪些系列和型号、覆盖了多少事实）。
-- ----------------------------------------------------------------------------
CREATE VIEW v_arch AS
SELECT a.npu_arch_id, a.code AS arch_code, a.name, a.dav_code, a.enum_name, a.core_mode, a.vector_arch,
       a.evidence, a.description,
       s.source_key, a.source_line,
       (SELECT group_concat(ps.code, ', ') FROM product_series ps WHERE ps.npu_arch_id = a.npu_arch_id) AS series_codes,
       (SELECT group_concat(p.code, ', ') FROM product p JOIN product_series ps ON ps.series_id = p.series_id
         WHERE ps.npu_arch_id = a.npu_arch_id) AS products,
       (SELECT COUNT(*) FROM component c WHERE c.npu_arch_id = a.npu_arch_id) AS components,
       (SELECT COUNT(*) FROM component_spec v WHERE v.npu_arch_id = a.npu_arch_id)
       + (SELECT COUNT(*) FROM sku_spec v WHERE v.npu_arch_id = a.npu_arch_id AND v.component_id IS NOT NULL) AS arch_specs,
       (SELECT COUNT(*) FROM data_path d WHERE d.npu_arch_id = a.npu_arch_id) AS data_paths,
       (SELECT COUNT(*) FROM hardware_constraint h WHERE h.npu_arch_id = a.npu_arch_id) AS constraint_count,
       (SELECT COUNT(*) FROM arch_feature f WHERE f.npu_arch_id = a.npu_arch_id) AS feature_count
FROM npu_arch a JOIN source_document s ON s.source_id = a.source_id;

-- ----------------------------------------------------------------------------
-- v_product_binning：某个芯片型号适用哪些规格分档。档位登记在系列一级，这里按型号展开，
-- basis 说明依据：
--   sku     该型号的规格型号登记了这个归属；
--   series  档位登记在型号所属的系列下，还没有任何规格型号归属，且该系列只有这一个型号。
--           一个系列有多个型号时不摊派，这样的档位只在 v_binning 里可见。
-- ----------------------------------------------------------------------------
CREATE VIEW v_product_binning AS
SELECT p.product_id, p.code AS product_code, b.binning_id, b.code AS binning_code, b.axis, 'sku' AS basis
  FROM product p JOIN sku k ON k.product_id = p.product_id
  JOIN sku_binning x ON x.sku_id = k.sku_id
  JOIN binning b ON b.binning_id = x.binning_id
UNION
SELECT p.product_id, p.code, b.binning_id, b.code, b.axis, 'series'
  FROM product p JOIN binning b ON b.series_id = p.series_id
 WHERE NOT EXISTS (SELECT 1 FROM sku_binning x WHERE x.binning_id = b.binning_id)
   AND (SELECT COUNT(*) FROM product q WHERE q.series_id = p.series_id) = 1;

-- ----------------------------------------------------------------------------
-- v_product：芯片型号及其所属系列、架构。binnings 是它适用的规格分档（见 v_product_binning）。
-- ----------------------------------------------------------------------------
CREATE VIEW v_product AS
SELECT p.product_id, p.code AS product_code, ps.code AS series_code, ps.name AS series_name, ps.soc_version,
       ps.doc_label, ps.workload, a.code AS arch_code, p.unified_call_name, p.enum_name AS soc_enum_name,
       p.positioning, p.evidence,
       (SELECT group_concat(x.code, ', ') FROM (SELECT k.code FROM sku k WHERE k.product_id = p.product_id
                                                 ORDER BY k.code) x) AS skus,
       (SELECT group_concat(x.code, ', ') FROM (SELECT pb.binning_code AS code FROM v_product_binning pb
                                                 WHERE pb.product_id = p.product_id ORDER BY pb.binning_code) x) AS binnings,
       (SELECT v.value_numeric FROM product_spec v JOIN metric m ON m.metric_id = v.metric_id
         WHERE v.product_id = p.product_id AND m.code = 'ai_die_count' LIMIT 1) AS ai_die_count,
       (SELECT v.value_text FROM product_spec v JOIN metric m ON m.metric_id = v.metric_id
         WHERE v.product_id = p.product_id AND m.code = 'device_scope' LIMIT 1) AS device_scope,
       (SELECT COUNT(*) FROM product_spec v WHERE v.product_id = p.product_id) AS spec_count
FROM product p JOIN product_series ps ON ps.series_id = p.series_id
JOIN npu_arch a ON a.npu_arch_id = ps.npu_arch_id;

-- ----------------------------------------------------------------------------
-- v_sku：规格型号、归属的规格分档及整芯片关键参数。参数先取 sku_spec 自己登记的读数，
-- 没有再取 binning_spec 所属档位的取值；同一指标登记了多行时取最大值。
-- ----------------------------------------------------------------------------
CREATE VIEW v_sku AS
SELECT k.sku_id, k.code AS sku_code, k.form, p.code AS product_code, ps.code AS series_code, a.code AS arch_code,
       k.platform_config_sha, k.evidence, sd.source_key, k.source_line, k.notes,
       (SELECT group_concat(x.code, '+') FROM (SELECT b.code FROM sku_binning x JOIN binning b
          ON b.binning_id = x.binning_id WHERE x.sku_id = k.sku_id ORDER BY b.code) x) AS binnings,
       COALESCE(
         (SELECT MAX(v.value_numeric) FROM sku_spec v JOIN metric m ON m.metric_id = v.metric_id
           WHERE v.sku_id = k.sku_id AND v.component_id IS NULL AND m.code = 'cube_core_count'),
         (SELECT MAX(v.value_numeric) FROM sku_binning x JOIN binning_spec v ON v.binning_id = x.binning_id
           JOIN metric m ON m.metric_id = v.metric_id
           WHERE x.sku_id = k.sku_id AND m.code = 'cube_core_count')
       ) AS cube_core_count,
       COALESCE(
         (SELECT MAX(v.value_numeric) FROM sku_spec v JOIN metric m ON m.metric_id = v.metric_id
           WHERE v.sku_id = k.sku_id AND v.component_id IS NULL AND m.code = 'vector_core_count'),
         (SELECT MAX(v.value_numeric) FROM sku_binning x JOIN binning_spec v ON v.binning_id = x.binning_id
           JOIN metric m ON m.metric_id = v.metric_id
           WHERE x.sku_id = k.sku_id AND m.code = 'vector_core_count')
       ) AS vector_core_count,
       COALESCE(
         (SELECT MAX(v.value_numeric) FROM sku_spec v JOIN metric m ON m.metric_id = v.metric_id
           WHERE v.sku_id = k.sku_id AND v.component_id IS NULL AND m.code = 'clock_frequency'),
         (SELECT MAX(v.value_numeric) FROM sku_binning x JOIN binning_spec v ON v.binning_id = x.binning_id
           JOIN metric m ON m.metric_id = v.metric_id
           WHERE x.sku_id = k.sku_id AND m.code = 'clock_frequency')
       ) AS clock_frequency_hz,
       COALESCE(
         (SELECT MAX(v.value_numeric) FROM sku_spec v JOIN metric m ON m.metric_id = v.metric_id
           WHERE v.sku_id = k.sku_id AND v.component_id IS NULL AND m.code = 'hbm_capacity'),
         (SELECT MAX(v.value_numeric) FROM sku_binning x JOIN binning_spec v ON v.binning_id = x.binning_id
           JOIN metric m ON m.metric_id = v.metric_id
           WHERE x.sku_id = k.sku_id AND m.code = 'hbm_capacity')
       ) AS hbm_capacity_bytes,
       COALESCE(
         (SELECT MAX(v.value_numeric) FROM sku_spec v JOIN metric m ON m.metric_id = v.metric_id
           WHERE v.sku_id = k.sku_id AND v.component_id IS NULL AND m.code = 'hbm_bandwidth'),
         (SELECT MAX(v.value_numeric) FROM sku_binning x JOIN binning_spec v ON v.binning_id = x.binning_id
           JOIN metric m ON m.metric_id = v.metric_id
           WHERE x.sku_id = k.sku_id AND m.code = 'hbm_bandwidth')
       ) AS hbm_bandwidth_bytes_per_s,
       COALESCE(
         (SELECT MAX(v.value_numeric) FROM sku_spec v JOIN metric m ON m.metric_id = v.metric_id
           WHERE v.sku_id = k.sku_id AND v.component_id IS NULL AND m.code = 'l2_cache_capacity'),
         (SELECT MAX(v.value_numeric) FROM sku_binning x JOIN binning_spec v ON v.binning_id = x.binning_id
           JOIN metric m ON m.metric_id = v.metric_id
           WHERE x.sku_id = k.sku_id AND m.code = 'l2_cache_capacity')
       ) AS l2_cache_bytes
FROM sku k JOIN product p ON p.product_id = k.product_id
JOIN product_series ps ON ps.series_id = p.series_id
JOIN npu_arch a ON a.npu_arch_id = ps.npu_arch_id
JOIN source_document sd ON sd.source_id = k.source_id;

-- ----------------------------------------------------------------------------
-- v_binning：规格分档一览，每个档位一行：所属系列与型号、这条轴上的关键参数、归属的 SKU。
-- ----------------------------------------------------------------------------
CREATE VIEW v_binning AS
SELECT b.binning_id, b.code AS binning_code, ps.code AS series_code, ps.name AS series_name, a.code AS arch_code,
       b.axis, b.name, b.description, b.evidence, sd.source_key, b.source_line, b.notes,
       (SELECT group_concat(x.code, ', ') FROM (SELECT p.code FROM product p WHERE p.series_id = ps.series_id
                                                 ORDER BY p.code) x) AS products,
       (SELECT group_concat(x.code, ', ') FROM (SELECT k.code FROM sku_binning s JOIN sku k
          ON k.sku_id = s.sku_id WHERE s.binning_id = b.binning_id ORDER BY k.code) x) AS skus,
       (SELECT COUNT(*) FROM sku_binning s WHERE s.binning_id = b.binning_id) AS sku_count,
       (SELECT v.value_numeric FROM binning_spec v JOIN metric m ON m.metric_id = v.metric_id
         WHERE v.binning_id = b.binning_id AND m.code = 'cube_core_count' LIMIT 1) AS cube_core_count,
       (SELECT v.value_numeric FROM binning_spec v JOIN metric m ON m.metric_id = v.metric_id
         WHERE v.binning_id = b.binning_id AND m.code = 'vector_core_count' LIMIT 1) AS vector_core_count,
       (SELECT v.value_numeric FROM binning_spec v JOIN metric m ON m.metric_id = v.metric_id
         WHERE v.binning_id = b.binning_id AND m.code = 'clock_frequency' LIMIT 1) AS clock_frequency_hz,
       (SELECT v.value_numeric FROM binning_spec v JOIN metric m ON m.metric_id = v.metric_id
         WHERE v.binning_id = b.binning_id AND m.code = 'hbm_capacity' LIMIT 1) AS hbm_capacity_bytes,
       (SELECT v.value_numeric FROM binning_spec v JOIN metric m ON m.metric_id = v.metric_id
         WHERE v.binning_id = b.binning_id AND m.code = 'hbm_bandwidth' LIMIT 1) AS hbm_bandwidth_bytes_per_s,
       (SELECT v.value_numeric FROM binning_spec v JOIN metric m ON m.metric_id = v.metric_id
         WHERE v.binning_id = b.binning_id AND m.code = 'l2_cache_capacity' LIMIT 1) AS l2_cache_bytes
FROM binning b JOIN product_series ps ON ps.series_id = b.series_id
JOIN npu_arch a ON a.npu_arch_id = ps.npu_arch_id
JOIN source_document sd ON sd.source_id = b.source_id;

-- ----------------------------------------------------------------------------
-- v_sku_code_rule：SoC 版本号的编号规则，每个位段取值一行：规则属于哪个系列、这个取值对应哪个
-- 规格分档（binning_code 为空表示登记了这个取值，但它不带来新的档位）。
-- ----------------------------------------------------------------------------
CREATE VIEW v_sku_code_rule AS
SELECT r.code AS rule_code, ps.code AS series_code, a.code AS arch_code, r.pattern, r.evidence AS rule_evidence,
       rs.source_key AS rule_source_key, r.source_line AS rule_source_line, r.notes AS rule_notes,
       g.segment, g.value, b.code AS binning_code, b.axis AS binning_axis,
       g.evidence, gs.source_key, g.source_line, g.notes
FROM sku_code_rule r JOIN product_series ps ON ps.series_id = r.series_id
JOIN npu_arch a ON a.npu_arch_id = ps.npu_arch_id
JOIN source_document rs ON rs.source_id = r.source_id
JOIN sku_code_rule_segment g ON g.rule_id = r.rule_id
LEFT JOIN binning b ON b.binning_id = g.binning_id
JOIN source_document gs ON gs.source_id = g.source_id;

-- ----------------------------------------------------------------------------
-- v_component：组件树，每个节点一行。base_specs 汇总了该节点上不带条件的架构级规格。
-- ----------------------------------------------------------------------------
CREATE VIEW v_component AS
SELECT c.npu_arch_id, a.code AS arch_code, c.node_key, c.name, ct.code AS type_code, ct.category AS type_category,
       ct.description AS type_description, pc.node_key AS parent_key, c.instance_count, c.is_logical,
       c.evidence, s.source_key, c.source_line,
       (SELECT group_concat(x.t, '; ') FROM (
          SELECT m.code || '=' || COALESCE(v.value_text, CAST(v.value_numeric AS TEXT)) AS t
            FROM component_spec v JOIN metric m ON m.metric_id = v.metric_id
           WHERE v.component_id = c.component_id
             AND NOT EXISTS (SELECT 1 FROM component_spec_condition sc WHERE sc.spec_id = v.spec_id)
           ORDER BY m.code) x) AS base_specs
FROM component c JOIN npu_arch a ON a.npu_arch_id = c.npu_arch_id
JOIN component_type ct ON ct.component_type_id = c.component_type_id
LEFT JOIN component pc ON pc.component_id = c.parent_id
JOIN source_document s ON s.source_id = c.source_id;

-- ----------------------------------------------------------------------------
-- v_spec：规格统一只读视图（联合 component_spec、product_spec、binning_spec、sku_spec 四张窄表）。
-- display 列把规范单位换算成便于阅读的写法：字节按二进制换算成 KiB、MiB、GiB，带宽与算力按
-- 千进制，频率用 GHz、MHz。sku_code 非空且 subject_kind = sku_component 表示该 SKU 上的组件读数。
-- ----------------------------------------------------------------------------
CREATE VIEW v_spec AS
SELECT b.*,
       CASE
         WHEN b.value_numeric IS NULL THEN b.value_text
         WHEN b.unit_code = 'B' AND b.value_numeric >= 1073741824 THEN RTRIM(RTRIM(CAST(ROUND(b.value_numeric / 1073741824.0, 6) AS TEXT), '0'), '.') || ' GiB'
         WHEN b.unit_code = 'B' AND b.value_numeric >= 1048576 THEN RTRIM(RTRIM(CAST(ROUND(b.value_numeric / 1048576.0, 6) AS TEXT), '0'), '.') || ' MiB'
         WHEN b.unit_code = 'B' AND b.value_numeric >= 1024 THEN RTRIM(RTRIM(CAST(ROUND(b.value_numeric / 1024.0, 6) AS TEXT), '0'), '.') || ' KiB'
         WHEN b.unit_code = 'B/s' AND b.value_numeric >= 1e12 THEN RTRIM(RTRIM(CAST(ROUND(b.value_numeric / 1e12, 6) AS TEXT), '0'), '.') || ' TB/s'
         WHEN b.unit_code = 'B/s' AND b.value_numeric >= 1e9 THEN RTRIM(RTRIM(CAST(ROUND(b.value_numeric / 1e9, 6) AS TEXT), '0'), '.') || ' GB/s'
         WHEN b.unit_code = 'op/s' AND b.value_numeric >= 1e12 THEN RTRIM(RTRIM(CAST(ROUND(b.value_numeric / 1e12, 6) AS TEXT), '0'), '.') || ' Tops'
         WHEN b.unit_code = 'op/s' AND b.value_numeric >= 1e9 THEN RTRIM(RTRIM(CAST(ROUND(b.value_numeric / 1e9, 6) AS TEXT), '0'), '.') || ' Gops'
         WHEN b.unit_code = 'Hz' AND b.value_numeric >= 1e9 THEN RTRIM(RTRIM(CAST(ROUND(b.value_numeric / 1e9, 6) AS TEXT), '0'), '.') || ' GHz'
         WHEN b.unit_code = 'Hz' AND b.value_numeric >= 1e6 THEN RTRIM(RTRIM(CAST(ROUND(b.value_numeric / 1e6, 6) AS TEXT), '0'), '.') || ' MHz'
         WHEN b.unit_code = 'count' THEN RTRIM(RTRIM(CAST(ROUND(b.value_numeric, 6) AS TEXT), '0'), '.')
         ELSE RTRIM(RTRIM(CAST(ROUND(b.value_numeric, 6) AS TEXT), '0'), '.') || ' ' || b.unit_code
       END AS display
FROM (
        SELECT s.spec_key, a.code AS arch_code, s.npu_arch_id,
               c.node_key AS subject, NULL AS sku_code, NULL AS binning_code,
               'component' AS subject_kind, NULL AS sku_component,
               m.code AS metric_code, m.name AS metric_name, m.runtime_query,
               s.value_numeric, s.value_text, u.code AS unit_code,
               (SELECT group_concat(x.code, '+') FROM (
                  SELECT cn.code FROM component_spec_condition sc JOIN condition cn ON cn.condition_id = sc.condition_id
                   WHERE sc.spec_id = s.spec_id ORDER BY cn.code) x) AS conditions,
               s.value_kind, s.bound, s.evidence, s.symbol, s.symbol_expr, s.derivation,
               sd.source_key, s.source_line, s.source_table, s.source_quote, s.notes
          FROM component_spec s
          JOIN npu_arch a ON a.npu_arch_id = s.npu_arch_id
          JOIN component c ON c.component_id = s.component_id
          JOIN metric m ON m.metric_id = s.metric_id
          LEFT JOIN unit u ON u.unit_id = s.unit_id
          JOIN source_document sd ON sd.source_id = s.source_id
        UNION ALL
        SELECT s.spec_key, a.code AS arch_code, s.npu_arch_id,
               p.code AS subject, NULL AS sku_code, NULL AS binning_code,
               'product' AS subject_kind, NULL AS sku_component,
               m.code AS metric_code, m.name AS metric_name, m.runtime_query,
               s.value_numeric, s.value_text, u.code AS unit_code,
               (SELECT group_concat(x.code, '+') FROM (
                  SELECT cn.code FROM product_spec_condition sc JOIN condition cn ON cn.condition_id = sc.condition_id
                   WHERE sc.spec_id = s.spec_id ORDER BY cn.code) x) AS conditions,
               s.value_kind, s.bound, s.evidence, NULL AS symbol, NULL AS symbol_expr, s.derivation,
               sd.source_key, s.source_line, s.source_table, s.source_quote, s.notes
          FROM product_spec s
          JOIN npu_arch a ON a.npu_arch_id = s.npu_arch_id
          JOIN product p ON p.product_id = s.product_id
          JOIN metric m ON m.metric_id = s.metric_id
          LEFT JOIN unit u ON u.unit_id = s.unit_id
          JOIN source_document sd ON sd.source_id = s.source_id
        UNION ALL
        SELECT s.spec_key, a.code AS arch_code, s.npu_arch_id,
               bn.code AS subject, NULL AS sku_code, bn.code AS binning_code,
               'binning' AS subject_kind, NULL AS sku_component,
               m.code AS metric_code, m.name AS metric_name, m.runtime_query,
               s.value_numeric, s.value_text, u.code AS unit_code,
               (SELECT group_concat(x.code, '+') FROM (
                  SELECT cn.code FROM binning_spec_condition sc JOIN condition cn ON cn.condition_id = sc.condition_id
                   WHERE sc.spec_id = s.spec_id ORDER BY cn.code) x) AS conditions,
               s.value_kind, s.bound, s.evidence, NULL AS symbol, NULL AS symbol_expr, s.derivation,
               sd.source_key, s.source_line, s.source_table, s.source_quote, s.notes
          FROM binning_spec s
          JOIN npu_arch a ON a.npu_arch_id = s.npu_arch_id
          JOIN binning bn ON bn.binning_id = s.binning_id
          JOIN metric m ON m.metric_id = s.metric_id
          LEFT JOIN unit u ON u.unit_id = s.unit_id
          JOIN source_document sd ON sd.source_id = s.source_id
        UNION ALL
        SELECT s.spec_key, a.code AS arch_code, s.npu_arch_id,
               COALESCE(c.node_key, k.code) AS subject, k.code AS sku_code, NULL AS binning_code,
               CASE WHEN s.component_id IS NOT NULL THEN 'sku_component' ELSE 'sku' END AS subject_kind,
               CASE WHEN s.component_id IS NOT NULL THEN k.code || ' 上的 ' || c.name END AS sku_component,
               m.code AS metric_code, m.name AS metric_name, m.runtime_query,
               s.value_numeric, s.value_text, u.code AS unit_code,
               (SELECT group_concat(x.code, '+') FROM (
                  SELECT cn.code FROM sku_spec_condition sc JOIN condition cn ON cn.condition_id = sc.condition_id
                   WHERE sc.spec_id = s.spec_id ORDER BY cn.code) x) AS conditions,
               s.value_kind, s.bound, s.evidence, NULL AS symbol, NULL AS symbol_expr, s.derivation,
               sd.source_key, s.source_line, s.source_table, s.source_quote, s.notes
          FROM sku_spec s
          JOIN npu_arch a ON a.npu_arch_id = s.npu_arch_id
          JOIN sku k ON k.sku_id = s.sku_id
          LEFT JOIN component c ON c.component_id = s.component_id
          JOIN metric m ON m.metric_id = s.metric_id
          LEFT JOIN unit u ON u.unit_id = s.unit_id
          JOIN source_document sd ON sd.source_id = s.source_id
       ) b;

-- ----------------------------------------------------------------------------
-- v_queue_depth：各核的指令队列深度。
-- ----------------------------------------------------------------------------
CREATE VIEW v_queue_depth AS
SELECT q.npu_arch_id, a.code AS arch_code, core.node_key AS core_key, unit.node_key AS unit_key, unit.name AS unit_name,
       pl.code AS pipeline, q.depth,
       CASE WHEN q.depth IS NULL THEN '该核上没有这条指令队列' ELSE '最多缓存 ' || q.depth || ' 条待执行指令' END AS meaning,
       q.evidence, s.source_key, q.source_line, q.notes
FROM instruction_queue q JOIN npu_arch a ON a.npu_arch_id = q.npu_arch_id
JOIN component core ON core.component_id = q.core_component_id
JOIN component unit ON unit.component_id = q.component_id
JOIN pipeline pl ON pl.pipeline_id = q.pipeline_id
JOIN source_document s ON s.source_id = q.source_id;

-- ----------------------------------------------------------------------------
-- v_instruction_throughput：核内指令理论吞吐与单核发射微基准视图。
-- ----------------------------------------------------------------------------
CREATE VIEW v_instruction_throughput AS
SELECT t.throughput_id, t.throughput_key, t.npu_arch_id, a.code AS arch_code,
       c.node_key AS unit_key, t.exec_model, t.api_layer, t.op_name, t.api_name,
       t.src_dtype, t.dst_dtype, t.sub_pipeline, t.hw_instruction,
       t.throughput, t.rate_unit,
       RTRIM(RTRIM(CAST(ROUND(t.throughput, 6) AS TEXT), '0'), '.') || ' ' || t.rate_unit AS throughput_display,
       t.issue_slots, t.issue_cycles, t.value_kind, t.evidence,
       sd.source_key, t.source_line, t.notes
FROM instruction_throughput t
JOIN npu_arch a ON a.npu_arch_id = t.npu_arch_id
JOIN component c ON c.component_id = t.component_id
JOIN source_document sd ON sd.source_id = t.source_id;

-- ----------------------------------------------------------------------------
-- v_arch_dtype：各架构语言层面内置数据类型支持视图。
-- ----------------------------------------------------------------------------
CREATE VIEW v_arch_dtype AS
SELECT d.arch_dtype_id, d.npu_arch_id, a.code AS arch_code, dt.code AS data_type,
       d.support, d.evidence, s.source_key, d.source_line, d.source_quote, d.notes
FROM arch_dtype d
JOIN npu_arch a ON a.npu_arch_id = d.npu_arch_id
JOIN data_type dt ON dt.data_type_id = d.data_type_id
JOIN source_document s ON s.source_id = d.source_id;

-- ----------------------------------------------------------------------------
-- v_unit_dtype：各执行单元单操作数类型能力视图（compute / load / store / channel_merge / channel_split）。
-- ----------------------------------------------------------------------------
CREATE VIEW v_unit_dtype AS
SELECT d.unit_dtype_id, d.npu_arch_id, a.code AS arch_code, c.node_key AS unit_key,
       dt.code AS data_type, d.capability, d.support, d.evidence,
       s.source_key, d.source_line, d.source_quote, d.notes
FROM unit_dtype d
JOIN npu_arch a ON a.npu_arch_id = d.npu_arch_id
JOIN component c ON c.component_id = d.component_id
JOIN data_type dt ON dt.data_type_id = d.data_type_id
JOIN source_document s ON s.source_id = d.source_id;

-- ----------------------------------------------------------------------------
-- v_unit_dtype_conversion：各单元随路量化与反量化支持视图（src_data_type -> dst_data_type）。
-- ----------------------------------------------------------------------------
CREATE VIEW v_unit_dtype_conversion AS
SELECT d.conversion_id, d.npu_arch_id, a.code AS arch_code, c.node_key AS unit_key,
       st.code AS src_data_type, dt.code AS dst_data_type, d.conversion_kind, d.support,
       d.evidence, s.source_key, d.source_line, d.source_quote, d.notes
FROM unit_dtype_conversion d
JOIN npu_arch a ON a.npu_arch_id = d.npu_arch_id
JOIN component c ON c.component_id = d.component_id
JOIN data_type st ON st.data_type_id = d.src_data_type_id
JOIN data_type dt ON dt.data_type_id = d.dst_data_type_id
JOIN source_document s ON s.source_id = d.source_id;

-- ----------------------------------------------------------------------------
-- v_cube_mmad_spec：Cube 矩阵乘（Mmad / MmadMx）操作数与每拍并行度视图。
-- ----------------------------------------------------------------------------
CREATE VIEW v_cube_mmad_spec AS
SELECT d.mmad_spec_id, d.npu_arch_id, a.code AS arch_code, c.node_key AS unit_key,
       lt.code AS left_data_type, rt.code AS right_data_type, d.compute_mode, d.support,
       d.matrix_m, d.matrix_k, d.matrix_n, d.k0,
       d.evidence, s.source_key, d.source_line, d.source_quote, d.notes
FROM cube_mmad_spec d
JOIN npu_arch a ON a.npu_arch_id = d.npu_arch_id
JOIN component c ON c.component_id = d.component_id
JOIN data_type lt ON lt.data_type_id = d.left_data_type_id
JOIN data_type rt ON rt.data_type_id = d.right_data_type_id
JOIN source_document s ON s.source_id = d.source_id;

-- ----------------------------------------------------------------------------
-- v_dtype_relative_perf：数据类型与计算模式相对算力比例视图。
-- ----------------------------------------------------------------------------
CREATE VIEW v_dtype_relative_perf AS
SELECT d.relative_perf_id, d.npu_arch_id, a.code AS arch_code, c.node_key AS unit_key,
       dt.code AS data_type, d.compute_mode, bt.code AS baseline_data_type,
       d.relative_kind, d.relative_value,
       d.evidence, s.source_key, d.source_line, d.source_quote, d.notes
FROM dtype_relative_perf d
JOIN npu_arch a ON a.npu_arch_id = d.npu_arch_id
JOIN component c ON c.component_id = d.component_id
JOIN data_type dt ON dt.data_type_id = d.data_type_id
JOIN data_type bt ON bt.data_type_id = d.baseline_data_type_id
JOIN source_document s ON s.source_id = d.source_id;

-- ----------------------------------------------------------------------------
-- v_dtype_support：数据类型支持统一兼容视图（联合五张规范化类型窄表）。
-- 保留给 query.py dtype 与既有跨角色 SQL 检索；精准查询优先使用上方五张专用视图。
-- ----------------------------------------------------------------------------
CREATE VIEW v_dtype_support AS
SELECT d.npu_arch_id, a.code AS arch_code, 'arch' AS scope, NULL AS unit_key,
       dt.code AS data_type, NULL AS paired_data_type, 'language' AS role, d.support,
       NULL AS matrix_m, NULL AS matrix_k, NULL AS matrix_n, NULL AS k0,
       NULL AS relative_kind, NULL AS relative_value, NULL AS baseline_data_type,
       d.evidence, s.source_key, d.source_line, d.source_quote, d.notes
  FROM arch_dtype d
  JOIN npu_arch a ON a.npu_arch_id = d.npu_arch_id
  JOIN data_type dt ON dt.data_type_id = d.data_type_id
  JOIN source_document s ON s.source_id = d.source_id
UNION ALL
SELECT d.npu_arch_id, a.code AS arch_code, 'unit' AS scope, c.node_key AS unit_key,
       dt.code AS data_type, NULL AS paired_data_type, d.capability AS role, d.support,
       NULL AS matrix_m, NULL AS matrix_k, NULL AS matrix_n, NULL AS k0,
       NULL AS relative_kind, NULL AS relative_value, NULL AS baseline_data_type,
       d.evidence, s.source_key, d.source_line, d.source_quote, d.notes
  FROM unit_dtype d
  JOIN npu_arch a ON a.npu_arch_id = d.npu_arch_id
  JOIN component c ON c.component_id = d.component_id
  JOIN data_type dt ON dt.data_type_id = d.data_type_id
  JOIN source_document s ON s.source_id = d.source_id
UNION ALL
SELECT d.npu_arch_id, a.code AS arch_code, 'unit' AS scope, c.node_key AS unit_key,
       st.code AS data_type, dt.code AS paired_data_type, d.conversion_kind AS role, d.support,
       NULL AS matrix_m, NULL AS matrix_k, NULL AS matrix_n, NULL AS k0,
       NULL AS relative_kind, NULL AS relative_value, NULL AS baseline_data_type,
       d.evidence, s.source_key, d.source_line, d.source_quote, d.notes
  FROM unit_dtype_conversion d
  JOIN npu_arch a ON a.npu_arch_id = d.npu_arch_id
  JOIN component c ON c.component_id = d.component_id
  JOIN data_type st ON st.data_type_id = d.src_data_type_id
  JOIN data_type dt ON dt.data_type_id = d.dst_data_type_id
  JOIN source_document s ON s.source_id = d.source_id
UNION ALL
SELECT d.npu_arch_id, a.code AS arch_code, 'unit' AS scope, c.node_key AS unit_key,
       lt.code AS data_type, rt.code AS paired_data_type, 'compute' AS role, d.support,
       d.matrix_m, d.matrix_k, d.matrix_n, d.k0,
       NULL AS relative_kind, NULL AS relative_value, NULL AS baseline_data_type,
       d.evidence, s.source_key, d.source_line, d.source_quote, d.notes
  FROM cube_mmad_spec d
  JOIN npu_arch a ON a.npu_arch_id = d.npu_arch_id
  JOIN component c ON c.component_id = d.component_id
  JOIN data_type lt ON lt.data_type_id = d.left_data_type_id
  JOIN data_type rt ON rt.data_type_id = d.right_data_type_id
  JOIN source_document s ON s.source_id = d.source_id
UNION ALL
SELECT d.npu_arch_id, a.code AS arch_code, 'unit' AS scope, c.node_key AS unit_key,
       dt.code AS data_type,
       CASE WHEN d.compute_mode = 'hf32' AND dt.code = 'float' THEN 'hf32' END AS paired_data_type,
       'relative_perf' AS role, 'supported' AS support,
       NULL AS matrix_m, NULL AS matrix_k, NULL AS matrix_n, NULL AS k0,
       d.relative_kind, d.relative_value, bt.code AS baseline_data_type,
       d.evidence, s.source_key, d.source_line, d.source_quote, d.notes
  FROM dtype_relative_perf d
  JOIN npu_arch a ON a.npu_arch_id = d.npu_arch_id
  JOIN component c ON c.component_id = d.component_id
  JOIN data_type dt ON dt.data_type_id = d.data_type_id
  JOIN data_type bt ON bt.data_type_id = d.baseline_data_type_id
  JOIN source_document s ON s.source_id = d.source_id;

-- ----------------------------------------------------------------------------
-- v_data_path：数据通路清单。conditions 为空表示无条件成立；status 为 removed 的通路是
-- 迁移到该架构时被删除的通路，保留下来用于回答“原来能走的通路现在还能不能走”。
-- ----------------------------------------------------------------------------
CREATE VIEW v_data_path AS
SELECT d.npu_arch_id, a.code AS arch_code, d.path_key,
       src.node_key AS src, via.node_key AS via, dst.node_key AS dst,
       d.path_kind, pl.code AS pipeline, d.link_type, d.direction, d.status,
       d.bandwidth, CASE WHEN d.bandwidth IS NULL THEN NULL ELSE CAST(d.bandwidth AS INTEGER) || ' B/cycle' END AS bandwidth_display,
       (SELECT group_concat(x.code, '+') FROM (
          SELECT cn.code FROM data_path_condition dc JOIN condition cn ON cn.condition_id = dc.condition_id
           WHERE dc.data_path_id = d.data_path_id ORDER BY cn.code) x) AS conditions,
       d.evidence, s.source_key, d.source_line, d.source_quote, d.notes
FROM data_path d JOIN npu_arch a ON a.npu_arch_id = d.npu_arch_id
JOIN component src ON src.component_id = d.src_component_id
LEFT JOIN component via ON via.component_id = d.via_component_id
JOIN component dst ON dst.component_id = d.dst_component_id
LEFT JOIN pipeline pl ON pl.pipeline_id = d.pipeline_id
JOIN source_document s ON s.source_id = d.source_id;

-- ----------------------------------------------------------------------------
-- v_constraint：约束清单，已汇总涉及的组件、生效条件和受影响的接口。
-- ----------------------------------------------------------------------------
CREATE VIEW v_constraint AS
SELECT h.constraint_id, h.code, h.npu_arch_id, a.code AS arch_code, cc.code AS category_code, cc.name AS category_name,
       h.category_label, h.title, h.statement, h.recommendation, h.nature, h.severity, h.feature_code,
       dp.path_key AS data_path_key, sv.spec_key AS related_spec_key,
       (SELECT group_concat(x.t, '; ') FROM (
          SELECT CASE WHEN r.role = 'affects' THEN '[波及] ' ELSE '' END || c.node_key AS t
            FROM constraint_component r JOIN component c ON c.component_id = r.component_id
           WHERE r.constraint_id = h.constraint_id ORDER BY r.role DESC, c.node_key) x) AS components,
       (SELECT group_concat(x.code, '+') FROM (
          SELECT cn.code FROM constraint_condition rc JOIN condition cn ON cn.condition_id = rc.condition_id
           WHERE rc.constraint_id = h.constraint_id ORDER BY cn.code) x) AS conditions,
       (SELECT group_concat(x.t, '; ') FROM (
          SELECT ca.api_symbol || '(' || ca.impact || ')' AS t FROM constraint_api ca
           WHERE ca.constraint_id = h.constraint_id ORDER BY ca.api_symbol) x) AS apis,
       h.evidence, s.source_key, h.source_line, h.source_quote, h.notes
FROM hardware_constraint h JOIN npu_arch a ON a.npu_arch_id = h.npu_arch_id
JOIN constraint_category cc ON cc.category_id = h.category_id
LEFT JOIN data_path dp ON dp.data_path_id = h.data_path_id
LEFT JOIN component_spec sv ON sv.spec_id = h.related_spec_id
JOIN source_document s ON s.source_id = h.source_id;

-- ----------------------------------------------------------------------------
-- v_component_constraint：按组件列出约束，回答“用这个存储单元要注意什么”。
-- ----------------------------------------------------------------------------
CREATE VIEW v_component_constraint AS
SELECT a.code AS arch_code, c.node_key AS component_key, r.role, h.code AS constraint_code, h.title,
       h.nature, h.severity, h.statement, h.recommendation,
       (SELECT group_concat(x.code, '+') FROM (
          SELECT cn.code FROM constraint_condition rc JOIN condition cn ON cn.condition_id = rc.condition_id
           WHERE rc.constraint_id = h.constraint_id ORDER BY cn.code) x) AS conditions,
       h.source_line
FROM constraint_component r JOIN hardware_constraint h ON h.constraint_id = r.constraint_id
JOIN component c ON c.component_id = r.component_id
JOIN npu_arch a ON a.npu_arch_id = h.npu_arch_id;

-- ----------------------------------------------------------------------------
-- v_feature：各架构的特性支持情况，一行一个“架构 + 特性”。
-- ----------------------------------------------------------------------------
CREATE VIEW v_feature AS
SELECT f.npu_arch_id, a.code AS arch_code, f.feature_code, ft.name AS feature_name, ft.description,
       f.support, f.product_scope, f.evidence, s.source_key, f.source_line, f.notes
FROM arch_feature f JOIN npu_arch a ON a.npu_arch_id = f.npu_arch_id
JOIN feature ft ON ft.code = f.feature_code
JOIN source_document s ON s.source_id = f.source_id;

-- ----------------------------------------------------------------------------
-- v_change：架构变更清单，已汇总受影响的接口。
-- ----------------------------------------------------------------------------
CREATE VIEW v_change AS
SELECT ch.change_id, ch.change_key, fa.code AS from_arch, ta.code AS to_arch, ch.area, ch.seq, ch.change, ch.impact,
       (SELECT group_concat(x.api_symbol, ', ') FROM (
          SELECT ca.api_symbol FROM arch_change_api ca WHERE ca.change_id = ch.change_id ORDER BY ca.api_symbol) x) AS apis,
       ch.related_feature_code, ch.related_path_key, ch.related_constraint_code,
       ch.evidence, s.source_key, ch.source_line
FROM arch_change ch JOIN npu_arch fa ON fa.npu_arch_id = ch.from_arch_id
JOIN npu_arch ta ON ta.npu_arch_id = ch.to_arch_id
JOIN source_document s ON s.source_id = ch.source_id;

-- ----------------------------------------------------------------------------
-- v_conflict：文档分歧登记。
-- ----------------------------------------------------------------------------
CREATE VIEW v_conflict AS
SELECT x.conflict_id, x.code, x.npu_arch_id, a.code AS arch_code, x.topic,
       x.statement_a, sa.source_key AS source_a, x.line_a, x.statement_b, sb.source_key AS source_b, x.line_b,
       x.resolution, sv.spec_key AS related_spec_key, x.notes
FROM doc_conflict x LEFT JOIN npu_arch a ON a.npu_arch_id = x.npu_arch_id
JOIN source_document sa ON sa.source_id = x.source_a_id
JOIN source_document sb ON sb.source_id = x.source_b_id
LEFT JOIN component_spec sv ON sv.spec_id = x.related_spec_id;

-- ----------------------------------------------------------------------------
-- v_coverage：每个架构在各领域登记了多少条事实。数字为 0 的领域说明来源没有记载，
-- 不代表该能力不存在。
-- ----------------------------------------------------------------------------
CREATE VIEW v_coverage AS
SELECT a.code AS arch_code,
       (SELECT COUNT(*) FROM component c WHERE c.npu_arch_id = a.npu_arch_id) AS components,
       (SELECT COUNT(*) FROM component_spec v WHERE v.npu_arch_id = a.npu_arch_id)
       + (SELECT COUNT(*) FROM sku_spec v WHERE v.npu_arch_id = a.npu_arch_id AND v.component_id IS NOT NULL) AS arch_specs,
       (SELECT COUNT(*) FROM product_spec v WHERE v.npu_arch_id = a.npu_arch_id)
       + (SELECT COUNT(*) FROM binning_spec v WHERE v.npu_arch_id = a.npu_arch_id)
       + (SELECT COUNT(*) FROM sku_spec v WHERE v.npu_arch_id = a.npu_arch_id AND v.component_id IS NULL) AS product_specs,
       (SELECT COUNT(*) FROM binning_spec v WHERE v.npu_arch_id = a.npu_arch_id) AS binning_specs,
       (SELECT COUNT(*) FROM sku k JOIN product p ON p.product_id = k.product_id
          JOIN product_series ps ON ps.series_id = p.series_id WHERE ps.npu_arch_id = a.npu_arch_id) AS sku_count,
       (SELECT COUNT(*) FROM instruction_queue q WHERE q.npu_arch_id = a.npu_arch_id) AS queue_depths,
       (SELECT COUNT(*) FROM instruction_throughput t WHERE t.npu_arch_id = a.npu_arch_id) AS throughput_rows,
       (SELECT COUNT(*) FROM v_dtype_support d WHERE d.npu_arch_id = a.npu_arch_id) AS dtype_rows,
       (SELECT COUNT(*) FROM data_path d WHERE d.npu_arch_id = a.npu_arch_id AND d.status <> 'removed') AS live_paths,
       (SELECT COUNT(*) FROM data_path d WHERE d.npu_arch_id = a.npu_arch_id AND d.status = 'removed') AS removed_paths,
       (SELECT COUNT(*) FROM hardware_constraint h WHERE h.npu_arch_id = a.npu_arch_id) AS constraint_count,
       (SELECT COUNT(*) FROM arch_feature f WHERE f.npu_arch_id = a.npu_arch_id) AS feature_count,
       (SELECT COUNT(*) FROM arch_change c WHERE c.to_arch_id = a.npu_arch_id) AS incoming_changes,
       (SELECT COUNT(*) FROM doc_conflict c WHERE c.npu_arch_id = a.npu_arch_id) AS doc_conflicts
FROM npu_arch a;

-- ----------------------------------------------------------------------------
-- v_source：来源清单及每份来源支撑了多少条事实。
-- ----------------------------------------------------------------------------
CREATE VIEW v_source AS
SELECT sd.source_id, sd.source_key, sd.title, sd.publisher, sd.tier, sd.doc_kind, sd.repo, sd.path, sd.url,
       sd.commit_hash, sd.sha256, a.code AS arch_code, sd.product_scope, sd.retrieved_at,
       (SELECT COUNT(*) FROM component_spec v WHERE v.source_id = sd.source_id)
     + (SELECT COUNT(*) FROM product_spec v WHERE v.source_id = sd.source_id)
     + (SELECT COUNT(*) FROM binning_spec v WHERE v.source_id = sd.source_id)
     + (SELECT COUNT(*) FROM sku_spec v WHERE v.source_id = sd.source_id)
     + (SELECT COUNT(*) FROM instruction_throughput t WHERE t.source_id = sd.source_id)
     + (SELECT COUNT(*) FROM arch_dtype d WHERE d.source_id = sd.source_id)
     + (SELECT COUNT(*) FROM unit_dtype d WHERE d.source_id = sd.source_id)
     + (SELECT COUNT(*) FROM unit_dtype_conversion d WHERE d.source_id = sd.source_id)
     + (SELECT COUNT(*) FROM cube_mmad_spec d WHERE d.source_id = sd.source_id)
     + (SELECT COUNT(*) FROM dtype_relative_perf d WHERE d.source_id = sd.source_id)
     + (SELECT COUNT(*) FROM data_path d WHERE d.source_id = sd.source_id)
     + (SELECT COUNT(*) FROM hardware_constraint h WHERE h.source_id = sd.source_id)
     + (SELECT COUNT(*) FROM component c WHERE c.source_id = sd.source_id)
     + (SELECT COUNT(*) FROM component_relation r WHERE r.source_id = sd.source_id)
     + (SELECT COUNT(*) FROM instruction_queue q WHERE q.source_id = sd.source_id)
     + (SELECT COUNT(*) FROM arch_feature f WHERE f.source_id = sd.source_id)
     + (SELECT COUNT(*) FROM arch_change c WHERE c.source_id = sd.source_id)
     + (SELECT COUNT(*) FROM npu_arch n WHERE n.source_id = sd.source_id)
     + (SELECT COUNT(*) FROM product_series p WHERE p.source_id = sd.source_id)
     + (SELECT COUNT(*) FROM product p WHERE p.source_id = sd.source_id)
     + (SELECT COUNT(*) FROM sku k WHERE k.source_id = sd.source_id)
     + (SELECT COUNT(*) FROM binning b WHERE b.source_id = sd.source_id)
     + (SELECT COUNT(*) FROM sku_binning x WHERE x.source_id = sd.source_id)
     + (SELECT COUNT(*) FROM sku_code_rule r WHERE r.source_id = sd.source_id)
     + (SELECT COUNT(*) FROM sku_code_rule_segment g WHERE g.source_id = sd.source_id)
     + (SELECT COUNT(*) FROM doc_conflict c WHERE c.source_a_id = sd.source_id)
     + (SELECT COUNT(*) FROM doc_conflict c WHERE c.source_b_id = sd.source_id) AS fact_count
FROM source_document sd LEFT JOIN npu_arch a ON a.npu_arch_id = sd.npu_arch_id;
