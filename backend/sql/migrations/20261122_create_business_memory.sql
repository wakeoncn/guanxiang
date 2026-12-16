-- 业务记忆：原始观察 -> 用户业务层 -> 全局业务层。
-- 只影响提示词上下文；不写语义层、白名单、权限或 SQL 防线。
-- target: sys

CREATE TABLE IF NOT EXISTS `sys_memory_observation` (
  `id`             BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
  `user_id`        BIGINT UNSIGNED NOT NULL,
  `domain_id`      BIGINT UNSIGNED NOT NULL,
  `thread_id`      BIGINT UNSIGNED DEFAULT NULL,
  `ask_id`         BIGINT UNSIGNED DEFAULT NULL,
  `kind`           VARCHAR(16) NOT NULL COMMENT 'question/correction',
  `content`        TEXT NOT NULL COMMENT '问题原文或用户纠正原文',
  `answer_excerpt` VARCHAR(2000) DEFAULT NULL COMMENT '结论摘录，最多 1000 字',
  `category_hint`  VARCHAR(32) DEFAULT NULL COMMENT '用户纠正时选择的类别',
  `dedup_key`      VARCHAR(80) NOT NULL COMMENT 'q:askid 或 c:uuid',
  `status`         VARCHAR(16) NOT NULL DEFAULT 'pending'
    COMMENT 'pending/processing/done/failed/skipped',
  `attempts`       INT NOT NULL DEFAULT 0,
  `run_id`         BIGINT UNSIGNED DEFAULT NULL,
  `last_error`     VARCHAR(500) DEFAULT NULL,
  `processed_at`   DATETIME DEFAULT NULL,
  `created_at`     DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
  `updated_at`     DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
  PRIMARY KEY (`id`),
  UNIQUE KEY `uk_mem_obs_dedup` (`dedup_key`),
  KEY `idx_mem_obs_pending` (`status`, `id`),
  KEY `idx_mem_obs_user` (`user_id`, `domain_id`, `created_at`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='业务记忆原始观察';

CREATE TABLE IF NOT EXISTS `sys_memory_user` (
  `id`                  BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
  `user_id`             BIGINT UNSIGNED NOT NULL,
  `domain_id`           BIGINT UNSIGNED NOT NULL,
  `memory_key`          VARCHAR(80) NOT NULL COMMENT 'ASCII snake_case，域内稳定键',
  `title`               VARCHAR(120) NOT NULL,
  `content`             MEDIUMTEXT NOT NULL,
  `category`            VARCHAR(32) NOT NULL DEFAULT 'definition',
  `confidence`          DECIMAL(4,3) DEFAULT NULL COMMENT '自动提炼置信度；人工为 NULL',
  `source`              VARCHAR(16) NOT NULL DEFAULT 'auto' COMMENT 'auto/user',
  `relation`            VARCHAR(16) NOT NULL DEFAULT 'local'
    COMMENT 'local/aligned/override',
  `global_memory_id`    BIGINT UNSIGNED DEFAULT NULL,
  `global_content_hash` VARCHAR(64) DEFAULT NULL COMMENT '比较时的组织记忆版本',
  `consolidatable`      TINYINT NOT NULL DEFAULT 1 COMMENT '1=可参与组织汇总',
  `status`              VARCHAR(16) NOT NULL DEFAULT 'active' COMMENT 'active/archived',
  `archived_reason`     VARCHAR(32) DEFAULT NULL COMMENT 'user_deleted/admin_archived',
  `version`             INT NOT NULL DEFAULT 1,
  `content_hash`        VARCHAR(64) NOT NULL,
  `consolidated_hash`   VARCHAR(64) DEFAULT NULL,
  `consolidated_at`     DATETIME DEFAULT NULL,
  `evidence_count`      INT NOT NULL DEFAULT 1,
  `evidence_json`       TEXT NULL COMMENT '最近一批 observation id',
  `created_at`          DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
  `updated_at`          DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
  PRIMARY KEY (`id`),
  UNIQUE KEY `uk_mem_user_key` (`user_id`, `domain_id`, `memory_key`),
  KEY `idx_mem_user_delta` (`domain_id`, `status`, `consolidated_hash`),
  KEY `idx_mem_user_list` (`user_id`, `domain_id`, `status`, `updated_at`),
  KEY `idx_mem_user_global` (`global_memory_id`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='用户业务层记忆';

CREATE TABLE IF NOT EXISTS `sys_memory_global` (
  `id`                    BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
  `domain_id`             BIGINT UNSIGNED NOT NULL,
  `memory_key`            VARCHAR(80) NOT NULL,
  `title`                 VARCHAR(120) NOT NULL,
  `content`               MEDIUMTEXT NOT NULL,
  `category`              VARCHAR(32) NOT NULL DEFAULT 'definition',
  `status`                VARCHAR(16) NOT NULL DEFAULT 'candidate'
    COMMENT 'candidate/active/archived',
  `source`                VARCHAR(16) NOT NULL DEFAULT 'consolidated'
    COMMENT 'consolidated/admin',
  `origin`                VARCHAR(16) NOT NULL DEFAULT 'consolidated',
  `admin_locked`          TINYINT NOT NULL DEFAULT 0 COMMENT '1=自动汇总不得覆盖',
  `supporting_user_count` INT NOT NULL DEFAULT 0,
  `confidence`            DECIMAL(4,3) DEFAULT NULL,
  `activation_reason`     VARCHAR(16) DEFAULT NULL COMMENT 'threshold/admin',
  `version`               INT NOT NULL DEFAULT 1,
  `content_hash`          VARCHAR(64) NOT NULL,
  `reviewed_by`           BIGINT UNSIGNED DEFAULT NULL,
  `reviewed_at`           DATETIME DEFAULT NULL,
  `activated_at`          DATETIME DEFAULT NULL,
  `archived_reason`       VARCHAR(200) DEFAULT NULL,
  `created_at`            DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
  `updated_at`            DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
  PRIMARY KEY (`id`),
  UNIQUE KEY `uk_mem_global_key` (`domain_id`, `memory_key`),
  KEY `idx_mem_global_status` (`domain_id`, `status`, `supporting_user_count`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='全局业务层记忆';

CREATE TABLE IF NOT EXISTS `sys_memory_link` (
  `id`               BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
  `global_memory_id` BIGINT UNSIGNED NOT NULL,
  `user_memory_id`   BIGINT UNSIGNED NOT NULL,
  `user_id`          BIGINT UNSIGNED NOT NULL COMMENT '冗余，用于 distinct 支持人数',
  `created_at`       DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
  PRIMARY KEY (`id`),
  UNIQUE KEY `uk_mem_link_pair` (`global_memory_id`, `user_memory_id`),
  KEY `idx_mem_link_user_memory` (`user_memory_id`),
  KEY `idx_mem_link_global_user` (`global_memory_id`, `user_id`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='组织记忆与用户记忆的来源链';

CREATE TABLE IF NOT EXISTS `sys_memory_run` (
  `id`              BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
  `run_type`        VARCHAR(16) NOT NULL DEFAULT 'scheduler' COMMENT 'scheduler/manual',
  `triggered_by`    BIGINT UNSIGNED DEFAULT NULL COMMENT '管理员 id；定时为空',
  `scope_domain_id` BIGINT UNSIGNED DEFAULT NULL,
  `scope_user_id`   BIGINT UNSIGNED DEFAULT NULL,
  `status`          VARCHAR(16) NOT NULL DEFAULT 'pending'
    COMMENT 'pending/running/succeeded/partial/failed',
  `stats_json`      JSON NULL COMMENT '计数与错误摘要，不含记忆正文',
  `error_message`   VARCHAR(500) DEFAULT NULL,
  `started_at`      DATETIME DEFAULT NULL,
  `heartbeat_at`    DATETIME DEFAULT NULL,
  `finished_at`     DATETIME DEFAULT NULL,
  `created_at`      DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
  PRIMARY KEY (`id`),
  KEY `idx_mem_run_status` (`status`, `heartbeat_at`),
  KEY `idx_mem_run_created` (`created_at`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='业务记忆整理运行记录';

CREATE TABLE IF NOT EXISTS `sys_memory_lease` (
  `lock_name`   VARCHAR(32) NOT NULL,
  `owner`       VARCHAR(80) NOT NULL COMMENT 'host:pid:uuid',
  `lease_until` DATETIME NOT NULL,
  `updated_at`  DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
  PRIMARY KEY (`lock_name`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='业务记忆整理租约';
