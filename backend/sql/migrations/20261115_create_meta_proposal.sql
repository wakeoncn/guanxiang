-- 20261115_create_meta_proposal.sql
-- AI 元数据提取（G3）：提取任务 + 提案 + 表关系。
--
-- 核心约束（约束 5：AI 产出即提案）：
--   提案在 `status='pending'` 时**什么都不影响**。它不进 sys_table_meta、
--   不进白名单、不出现在 /api/analysis/schema。只有管理员采纳（approved）
--   之后才由 app.meta.apply 写进语义层——未审批的提案对问数链路不可见。
--
-- payload 存 AI 原始提案，edited_payload 存管理员改过的版本：
--   两列都留，才能回答「这条到底是 AI 说的还是人改的」。
--   生效时**优先用 edited_payload**（人的判断高于模型）。

CREATE TABLE IF NOT EXISTS sys_meta_job (
  id             BIGINT UNSIGNED AUTO_INCREMENT PRIMARY KEY,
  datasource_id  BIGINT UNSIGNED NOT NULL COMMENT '关联 sys_datasource.id',
  domain_id      BIGINT UNSIGNED NULL COMMENT '提案拟归属的数据域',
  scope          JSON NULL COMMENT '任务范围 {"tables": ["t_a", ...]}；空=该库全部基表',
  status         VARCHAR(16) NOT NULL DEFAULT 'pending'
    COMMENT 'pending/running/done/partial/failed',
  total_tables   INT NOT NULL DEFAULT 0 COMMENT '计划处理表数',
  done_tables    INT NOT NULL DEFAULT 0 COMMENT '成功产出提案的表数',
  failed_tables  INT NOT NULL DEFAULT 0 COMMENT '提取失败（或无结果）的表数',
  skipped_tables INT NOT NULL DEFAULT 0 COMMENT '已有待审提案而跳过的表数',
  proposal_count INT NOT NULL DEFAULT 0 COMMENT '本次新生成的提案数',
  message        VARCHAR(500) NULL COMMENT '结论说明（脱敏；partial/failed 时写清哪一步不行）',
  created_by     BIGINT UNSIGNED NOT NULL COMMENT '发起的管理员 sys_admin_user.id',
  started_at     DATETIME NULL,
  finished_at    DATETIME NULL,
  created_at     DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
  updated_at     DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
  KEY idx_job_status (status),
  KEY idx_job_ds (datasource_id)
) COMMENT='AI 元数据提取任务（状态轮询：running → done/partial/failed）';

CREATE TABLE IF NOT EXISTS sys_meta_proposal (
  id             BIGINT UNSIGNED AUTO_INCREMENT PRIMARY KEY,
  job_id         BIGINT UNSIGNED NULL COMMENT '来源任务；手工上传的首传设计没有任务',
  kind           VARCHAR(16) NOT NULL
    COMMENT 'table_semantics=给已有表提语义；table_design=首传文件建新表',
  datasource_id  BIGINT UNSIGNED NULL COMMENT '目标数据源',
  domain_id      BIGINT UNSIGNED NULL COMMENT '拟归属数据域',
  target_table   VARCHAR(128) NOT NULL COMMENT '提案针对的表名',
  payload        JSON NOT NULL COMMENT 'AI 原始提案（结构见 app.llm.parse_extract_semantics）',
  edited_payload JSON NULL COMMENT '管理员编辑后的版本；NULL=未编辑。生效时优先用它',
  confidence     DECIMAL(4,3) NULL COMMENT 'AI 自评置信度；NULL=未给出（不猜）',
  low_confidence TINYINT NOT NULL DEFAULT 0 COMMENT '1=低于阈值，界面要显眼提示',
  status         VARCHAR(16) NOT NULL DEFAULT 'pending'
    COMMENT 'pending/approved/rejected',
  reject_reason  VARCHAR(500) NULL,
  reviewed_by    BIGINT UNSIGNED NULL COMMENT '审批人 sys_admin_user.id',
  reviewed_at    DATETIME NULL,
  applied_at     DATETIME NULL COMMENT '写入语义层的时间；NULL=批准了但还没生效',
  created_at     DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
  updated_at     DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
  -- 同一任务对同一张表同一种提案只留一条：重复提取不该堆出一串一样的待办
  UNIQUE KEY uk_proposal_job_table (job_id, target_table, kind),
  KEY idx_proposal_status (status, kind),
  KEY idx_proposal_target (target_table)
) COMMENT='AI 元数据提案（pending 时对问数链路完全不可见）';

CREATE TABLE IF NOT EXISTS sys_table_relation (
  id          BIGINT UNSIGNED AUTO_INCREMENT PRIMARY KEY,
  from_table  VARCHAR(128) NOT NULL,
  from_column VARCHAR(128) NULL,
  to_table    VARCHAR(128) NOT NULL,
  to_column   VARCHAR(128) NULL,
  relation    VARCHAR(32) NOT NULL DEFAULT 'many_to_one'
    COMMENT 'many_to_one / one_to_many / one_to_one',
  domain_id   BIGINT UNSIGNED NULL,
  source      VARCHAR(32) NOT NULL DEFAULT 'ai' COMMENT 'ai / manual',
  proposal_id BIGINT UNSIGNED NULL COMMENT '来自哪条提案（可回溯）',
  status      TINYINT NOT NULL DEFAULT 1,
  created_at  DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
  updated_at  DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
  UNIQUE KEY uk_relation (from_table, from_column, to_table, to_column),
  KEY idx_rel_from (from_table),
  KEY idx_rel_to (to_table)
) COMMENT='表关系（采纳提案后生效）';
