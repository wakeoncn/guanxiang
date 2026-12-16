-- 20261216_generic_permission_model.sql
-- 组织/权限模型通用化：任意深度组织树 + 节点/本人/全量身份 + 分类维度。
--
-- 说明：
--   * 本文件只做「新列/新表」的幂等结构补充，保证 SQLite/PostgreSQL 结构
--     编译器也能安全执行；旧列的数据回填与旧表删除由
--     scripts/migrate_generic_permission.py 按驱动执行。
--   * 新库（001 已含新列/新表）执行时为幂等空操作或补列。
--   * 旧列 org_level/org_key/org_type/hierarchy_id/category 不在此文件删除，
--     避免不同驱动对 DROP COLUMN 的兼容性差异。

ALTER TABLE `sys_org_node`
  ADD COLUMN `node_type` TINYINT NULL COMMENT '1组织 2岗位 3人员',
  ADD COLUMN `hierarchy_path` VARCHAR(1000) NULL COMMENT '物化路径';

ALTER TABLE `sys_user_org_role`
  ADD COLUMN `scope_type` VARCHAR(16) NULL COMMENT 'all全量 / node组织节点 / self本人',
  ADD COLUMN `node_id` VARCHAR(64) NOT NULL DEFAULT '' COMMENT '组织节点 org_id；all/self 为空',
  ADD COLUMN `include_descendants` TINYINT NOT NULL DEFAULT 1 COMMENT '1=含全部下级 0=仅本节点',
  ADD COLUMN `role_label` VARCHAR(32) NULL COMMENT '身份标签（仅展示）';

ALTER TABLE `sys_perm_dimension`
  ADD COLUMN `expand_descendants` TINYINT NOT NULL DEFAULT 0
    COMMENT '1=维度值命中组织节点时展开为该节点及全部下级；0=不展开';

CREATE TABLE IF NOT EXISTS `sys_org_closure` (
  `ancestor_id`   VARCHAR(64) NOT NULL COMMENT '祖先节点 org_id',
  `descendant_id` VARCHAR(64) NOT NULL COMMENT '后代节点 org_id（含自身）',
  `depth`         SMALLINT NOT NULL COMMENT '0=自身，1=直接下级……',
  PRIMARY KEY (`ancestor_id`, `descendant_id`),
  KEY `idx_descendant` (`descendant_id`)
) COMMENT='组织树闭包（用于节点及全部下级的快速展开）';

CREATE TABLE IF NOT EXISTS `sys_user_category_perm` (
  `id`         BIGINT UNSIGNED AUTO_INCREMENT PRIMARY KEY,
  `user_id`    BIGINT UNSIGNED NOT NULL,
  `category`   VARCHAR(100) NOT NULL COMMENT '分类值',
  `status`     TINYINT NOT NULL DEFAULT 1 COMMENT '1有效 0失效',
  `granted_at` DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
  UNIQUE KEY `uk_user_category` (`user_id`, `category`),
  KEY `idx_user` (`user_id`)
) COMMENT='用户分类权限';
