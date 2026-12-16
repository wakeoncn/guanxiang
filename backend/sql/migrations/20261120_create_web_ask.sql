-- 20261120_create_web_ask.sql
-- Web 问数端：线程（可追问）与每轮任务/报告。
--
-- 只存「报告片段 + 图表规格 + SQL 轨迹」，不存完整 HTML（单份约 230KB，
-- 每次渲染现装壳即可），也不存任何密钥/连接串/完整结果行。
--
-- 任务状态机：pending → running → done / failed
--   claim_ask 用 `UPDATE ... WHERE status = 'pending'` 原子领取；
--   runner 每步刷新 heartbeat_at；启动时 fail_stale 回收超过 10 分钟
--   没心跳的任务，保证不会留下永久 running。

CREATE TABLE IF NOT EXISTS `sys_web_thread` (
  `id`          BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
  `user_id`     BIGINT UNSIGNED NOT NULL COMMENT '归属业务用户（sys_user.id）',
  `domain_id`   BIGINT UNSIGNED NOT NULL COMMENT '数据域 id',
  `title`       VARCHAR(200) NOT NULL COMMENT '线程标题（默认取首问）',
  `ask_count`   INT NOT NULL DEFAULT 0 COMMENT '已提问轮数',
  `last_ask_at` DATETIME DEFAULT NULL,
  `created_at`  DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
  `updated_at`  DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
  PRIMARY KEY (`id`),
  KEY `idx_web_thread_user` (`user_id`, `updated_at`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='Web 问数线程';

CREATE TABLE IF NOT EXISTS `sys_web_ask` (
  `id`                BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
  `thread_id`         BIGINT UNSIGNED NOT NULL,
  `user_id`           BIGINT UNSIGNED NOT NULL COMMENT '冗余归属，所有读写按它兜底',
  `seq`               INT NOT NULL COMMENT '线程内轮次（从 1 起）',
  `question`          VARCHAR(2000) NOT NULL,
  `status`            VARCHAR(16) NOT NULL DEFAULT 'pending'
    COMMENT 'pending/running/done/failed',
  `stage`             VARCHAR(32) DEFAULT NULL
    COMMENT 'planning/exploring/querying/reporting/done/failed',
  `answer_md`         MEDIUMTEXT DEFAULT NULL COMMENT '分析结论（Markdown 源文）',
  `charts_json`       MEDIUMTEXT DEFAULT NULL COMMENT '图表规格与代码派生的数据',
  `steps_json`        MEDIUMTEXT DEFAULT NULL COMMENT '动作/SQL/摘要/行数/耗时（不含完整结果行）',
  `context_json`      MEDIUMTEXT DEFAULT NULL COMMENT '本轮对话上下文摘要（供追问）',
  `report_fragment`   MEDIUMTEXT DEFAULT NULL COMMENT '清洗后的 HTML 片段（报告壳按需装配）',
  `warnings_json`     TEXT DEFAULT NULL COMMENT '数字核对/图表告警',
  `error_message`     VARCHAR(500) DEFAULT NULL COMMENT '失败原因（中文，不含内部细节）',
  `report_ready`      TINYINT NOT NULL DEFAULT 0,
  `cost_ms`           INT DEFAULT NULL,
  `prompt_tokens`     INT DEFAULT NULL,
  `completion_tokens` INT DEFAULT NULL,
  `created_at`        DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
  `started_at`        DATETIME DEFAULT NULL,
  `heartbeat_at`      DATETIME DEFAULT NULL,
  `finished_at`       DATETIME DEFAULT NULL,
  PRIMARY KEY (`id`),
  UNIQUE KEY `uk_web_ask_seq` (`thread_id`, `seq`),
  KEY `idx_web_ask_user` (`user_id`, `created_at`),
  KEY `idx_web_ask_status` (`status`, `heartbeat_at`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='Web 问数任务与报告';
