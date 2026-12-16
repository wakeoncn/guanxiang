-- ============================================================
-- G1-1 行级权限：通用维度值规则模型
-- 设计要点：语义层登记的**任意维度**均可注册为权限维度并配置值规则；
-- 引擎不含任何业务角色映射，权限完全由数据驱动（无角色硬编码）。
-- 幂等：全部 CREATE TABLE IF NOT EXISTS，可重复执行。
-- ============================================================

-- 权限维度注册表：把「语义层的一个维度」登记为「可管控的权限维度」。
-- source_table/source_column：维度取值的来源（业务库）。
-- resolve_kind=direct：事实表本身含该维度列 → 直接 col IN (...) 过滤；
-- resolve_kind=mapped：事实表不含该列，经 resolve_table 映射到成员行
--                     （resolve_table 约定为「成员 × 年月」切片表：
--                      列 resolve_column 为成员键，另有 year/month 期间列）。
CREATE TABLE IF NOT EXISTS sys_perm_dimension (
  id             BIGINT UNSIGNED AUTO_INCREMENT PRIMARY KEY,
  dimension_key  VARCHAR(64) NOT NULL COMMENT '维度键（全局唯一），对应语义层维度列',
  dimension_name VARCHAR(200) NOT NULL COMMENT '维度显示名（管理端展示）',
  domain_id      BIGINT UNSIGNED NULL COMMENT '所属数据域；NULL=跨域通用维度',
  source_table   VARCHAR(128) NOT NULL COMMENT '维度取值来源表（业务库）',
  source_column  VARCHAR(128) NOT NULL COMMENT '维度取值来源列',
  resolve_kind   VARCHAR(16) NOT NULL DEFAULT 'direct'
    COMMENT 'direct=事实表含该列直接过滤；mapped=经解析表映射到成员行',
  resolve_table  VARCHAR(128) NULL COMMENT 'resolve_kind=mapped 时的解析表（成员×年月）',
  resolve_column VARCHAR(128) NULL COMMENT 'resolve_kind=mapped 时解析表中的成员键列',
  governed       TINYINT NOT NULL DEFAULT 0
    COMMENT '是否强管控：1=用户无该维度规则即 1=0；0=不收紧（新注册维度默认不收紧）',
  expand_descendants TINYINT NOT NULL DEFAULT 0
    COMMENT '1=维度值命中组织节点时展开为该节点及全部下级；0=不展开',
  status         TINYINT NOT NULL DEFAULT 1 COMMENT '1启用 0停用',
  UNIQUE KEY uk_perm_dim (dimension_key),
  KEY idx_domain (domain_id)
) COMMENT='权限维度注册表（任意语义维度均可注册，无业务角色硬编码）';

-- 维度值权限规则：一个用户在一个域（或全域）上，某维度可见的值集合。
-- rule_values=["*"] 表示该维度全量（不收紧）。
-- 注意：domain_id 为 NULL 时 MySQL 唯一键不约束重复（NULL 互不相等），
-- 引擎按「域专属 ∪ 全域」并集合并，重复行幂等无副作用；
-- 写入方一律先 DELETE（domain_id <=> ?）再 INSERT。
CREATE TABLE IF NOT EXISTS sys_perm_rule (
  id            BIGINT UNSIGNED AUTO_INCREMENT PRIMARY KEY,
  user_id       BIGINT UNSIGNED NOT NULL COMMENT '业务用户 sys_user.id',
  domain_id     BIGINT UNSIGNED NULL COMMENT 'NULL=全域通用',
  dimension_key VARCHAR(64) NOT NULL COMMENT '权限维度键（sys_perm_dimension.dimension_key）',
  rule_values   JSON NOT NULL COMMENT '值集合数组，如 ["华南","西南"]；["*"]=该维度全量',
  source        VARCHAR(32) NOT NULL DEFAULT 'manual' COMMENT 'manual手工/apply审批/migrated存量迁移',
  status        TINYINT NOT NULL DEFAULT 1 COMMENT '1有效 0失效',
  granted_at    DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
  UNIQUE KEY uk_perm_rule (user_id, domain_id, dimension_key),
  KEY idx_user (user_id),
  KEY idx_dim (dimension_key)
) COMMENT='维度值权限规则（不同维度 AND，同维度多值 OR）';

-- 维度值字典：管理端下拉来源。从 source_table.source_column DISTINCT 同步（上限 5000）。
CREATE TABLE IF NOT EXISTS sys_dim_value (
  id            BIGINT UNSIGNED AUTO_INCREMENT PRIMARY KEY,
  dimension_key VARCHAR(64) NOT NULL,
  dim_value     VARCHAR(200) NOT NULL,
  status        TINYINT NOT NULL DEFAULT 1 COMMENT '1有效 0失效（来源表已不存在的值）',
  synced_at     DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
  UNIQUE KEY uk_dim_val (dimension_key, dim_value),
  KEY idx_dim (dimension_key)
) COMMENT='维度值字典（管理端下拉来源；从来源表 DISTINCT 同步）';
