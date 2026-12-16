-- 20261101_alter_sys_api_key.sql
-- API Key 增强：过期（长期凭据退路）、域收窄（最小授权）、用量计数；
-- 调用明细仍在 sys_audit_log 归因——加 api_key_id 列。
--
-- 幂等性：台账（sys_migration）保证只执行一次；表由 20261023 建表迁移创建，
-- 该迁移不含以下列，故直接 ALTER 即可（无需 information_schema 判定）。

ALTER TABLE sys_api_key
  ADD COLUMN expires_at DATETIME NULL
    COMMENT '过期时间；NULL=长期有效（到期后校验直接 401）' AFTER last_used_at,
  ADD COLUMN domain_ids JSON NULL
    COMMENT '限定的数据域 id 数组；NULL=随绑定用户的全部域（Key 级收窄，只减不增）' AFTER expires_at,
  ADD COLUMN total_calls BIGINT UNSIGNED NOT NULL DEFAULT 0
    COMMENT '累计成功查询次数（fail-safe 自增）' AFTER domain_ids,
  ADD KEY idx_expires (expires_at);

ALTER TABLE sys_audit_log
  ADD COLUMN api_key_id BIGINT UNSIGNED NULL
    COMMENT 'API Key 归因：经 Key 调用时记录（NULL=JWT/会话身份）' AFTER user_id,
  ADD KEY idx_api_key (api_key_id);
