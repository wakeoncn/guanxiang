-- 管理员登录改为「用户名 + 密码」：新增登录列，手机号降为可选历史字段。
--
-- 背景：管理员身份由用户名 + 口令校验（早期手机号匹配逻辑已退役）。
-- 现在登录只看 username + password_hash，手机号只用来关联业务用户（可为空）。
-- 口令只存 PBKDF2-SHA256 哈希（见 app/password.py），本文件不写入任何口令。

ALTER TABLE `sys_admin_user`
  ADD COLUMN `username` VARCHAR(64) NULL COMMENT '登录用户名（唯一；NULL=未开通登录）' AFTER `id`,
  ADD COLUMN `password_hash` VARCHAR(255) NULL COMMENT '口令哈希 pbkdf2_sha256$迭代$盐$摘要；NULL=不可登录',
  ADD COLUMN `user_id` BIGINT UNSIGNED NULL COMMENT '关联业务用户（登录后同时具备其数据视角）；NULL=纯管理员' AFTER `password_hash`,
  ADD UNIQUE KEY `uk_username` (`username`),
  MODIFY COLUMN `phone` VARCHAR(20) NULL COMMENT '手机号（可选，仅用于关联业务用户）';
