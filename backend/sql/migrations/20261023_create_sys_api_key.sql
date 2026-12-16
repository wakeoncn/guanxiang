-- 分析接口 API Key（数据库分析技能等 AI 工具专用，AI 工具等无法走浏览器登录）。
-- 明文仅创建接口返回一次，库里只存 SHA-256 摘要；Key 绑定业务用户，
-- 域权限/行级权限/审计全部继承该用户；status=0 即时吊销。

CREATE TABLE IF NOT EXISTS sys_api_key (
  id           BIGINT UNSIGNED AUTO_INCREMENT PRIMARY KEY,
  key_prefix   VARCHAR(16) NOT NULL COMMENT '密钥前 8 位（展示/识别用，非完整密钥）',
  key_hash     CHAR(64) NOT NULL COMMENT 'SHA-256 摘要（不存明文）',
  user_id      BIGINT UNSIGNED NOT NULL COMMENT '绑定的业务用户 sys_user.id',
  name         VARCHAR(100) NOT NULL COMMENT '用途说明，如 AI助手-数据库分析',
  status       TINYINT NOT NULL DEFAULT 1 COMMENT '1启用 0停用（吊销）',
  last_used_at DATETIME NULL COMMENT '最近使用时间（fail-safe 更新）',
  created_at   DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
  updated_at   DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
  UNIQUE KEY uk_key_hash (key_hash),
  KEY idx_user (user_id)
) COMMENT='分析接口 API Key（权限随绑定用户，可即时吊销）';
