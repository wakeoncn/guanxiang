-- ============================================================
-- 多数据库接入：驱动扩展参数 + 管理端加密密码
--
-- 1. params：驱动扩展参数（JSON 文本），按驱动白名单解析；
--    例如 PostgreSQL 的 schema/sslmode、Oracle 的 mode、SQL Server 的 instance。
-- 2. password_ciphertext：AES-256-GCM 密文（base64(nonce+ct+tag)）。
--    主密钥只经环境变量 GUANXIANG_SECRET_KEY 注入，本列不存明文。
-- 3. password_key_id：主密钥指纹（sha256(key)[:8]），用于识别密钥轮换。
-- 4. password_updated_at：密码最后更新时间（界面展示与审计参考）。
--
-- 兼容性：存量行 password_ciphertext 为 NULL 时继续走 secret_ref 环境变量；
-- secret_ref 列保留，不删除。
-- 幂等：由 sys_migration 台账保证只执行一次。
-- ============================================================

ALTER TABLE sys_datasource
  ADD COLUMN params TEXT NULL
  COMMENT '驱动扩展参数（JSON，按驱动白名单解析）' AFTER charset;

ALTER TABLE sys_datasource
  ADD COLUMN password_ciphertext TEXT NULL
  COMMENT 'AES-256-GCM 密文（base64(nonce+ct+tag)）；明文绝不落库' AFTER secret_ref;

ALTER TABLE sys_datasource
  ADD COLUMN password_key_id VARCHAR(16) NULL
  COMMENT '加密主密钥指纹（SHA-256 前 8 位）' AFTER password_ciphertext;

ALTER TABLE sys_datasource
  ADD COLUMN password_updated_at DATETIME NULL
  COMMENT '密码最后更新时间；NULL=未在界面保存过密码' AFTER password_key_id;
