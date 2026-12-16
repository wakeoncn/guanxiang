-- 20261101_create_admin_audit.sql
-- 管理操作审计（约束 7：写操作全审计）。
-- 与问数审计 sys_audit_log 分表：问数审计按业务用户归因、量级大；
-- 管理审计按管理员归因、需长期留存并支持按动作检索。
-- detail 只存变更摘要，**绝不**存密钥明文/密码（写入侧再脱敏，见 app.admin.audit）。

CREATE TABLE IF NOT EXISTS sys_admin_audit_log (
  id         BIGINT UNSIGNED AUTO_INCREMENT PRIMARY KEY,
  admin_id   BIGINT UNSIGNED NOT NULL COMMENT '管理员 sys_admin_user.id',
  admin_role VARCHAR(32) NULL COMMENT '操作时角色（system_admin/business_admin/data_admin）',
  action     VARCHAR(64) NOT NULL COMMENT '动作键，如 apikey.issue / upload.confirm / apply.approve',
  target     VARCHAR(200) NULL COMMENT '操作对象（资源 id / 名称 / 批次号等）',
  detail     JSON NULL COMMENT '变更摘要（脱敏后；不含密钥、密码、连接串）',
  ip         VARCHAR(64) NULL COMMENT '来源 IP',
  status     TINYINT NOT NULL DEFAULT 1 COMMENT '1成功 0失败（失败也留痕）',
  created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
  KEY idx_admin_time (admin_id, created_at),
  KEY idx_action_time (action, created_at)
) COMMENT='管理操作审计日志（与问数审计分表）';
