-- 20261101_generalize_user_org_role.sql
-- 身份模型通用化：用户数据范围一律按 org_level（层级）解析，role_type 退化为
-- 自由标签（可空、仅展示）。唯一键随之从「角色名」改为「层级 + 层级键」。
--
-- 幂等性：迁移台账（sys_migration）保证只执行一次；但全新部署会先执行 001
-- （已是新结构），因此索引变更用 information_schema 判定，避免重复执行报错。
-- 不含任何业务角色名称。

-- ① 归一：同一 (user_id, org_level, org_key) 只保留最早一行
DELETE t1 FROM sys_user_org_role t1
  JOIN sys_user_org_role t2
    ON t1.user_id = t2.user_id
   AND t1.org_level = t2.org_level
   AND t1.org_key = t2.org_key
   AND t1.id > t2.id;

-- ② 旧唯一键（含 role_type）存在则删除
SET @has_old_key := (
  SELECT COUNT(*) FROM information_schema.STATISTICS
   WHERE TABLE_SCHEMA = DATABASE()
     AND TABLE_NAME = 'sys_user_org_role'
     AND INDEX_NAME = 'uk_user_role_org'
);
SET @ddl := IF(@has_old_key > 0,
  'ALTER TABLE sys_user_org_role DROP INDEX uk_user_role_org',
  'DO 0');
PREPARE stmt FROM @ddl;
EXECUTE stmt;
DEALLOCATE PREPARE stmt;

-- ③ 新唯一键（层级 + 层级键）不存在则添加
SET @has_new_key := (
  SELECT COUNT(*) FROM information_schema.STATISTICS
   WHERE TABLE_SCHEMA = DATABASE()
     AND TABLE_NAME = 'sys_user_org_role'
     AND INDEX_NAME = 'uk_user_level_org'
);
SET @ddl := IF(@has_new_key = 0,
  'ALTER TABLE sys_user_org_role ADD UNIQUE KEY uk_user_level_org (user_id, org_level, org_key)',
  'DO 0');
PREPARE stmt FROM @ddl;
EXECUTE stmt;
DEALLOCATE PREPARE stmt;

-- ④ 列语义对齐（MODIFY 本身幂等）
ALTER TABLE sys_user_org_role
  MODIFY COLUMN role_type VARCHAR(32) NULL
    COMMENT '身份标签（自由文本，仅展示；权限一律按 org_level 解析）',
  MODIFY COLUMN org_level TINYINT NOT NULL
    COMMENT '身份层级：0=全量，组织层级按节点解析，5=本人',
  MODIFY COLUMN org_key VARCHAR(200) NOT NULL
    COMMENT '层级键：组织层级=组织节点/层级值；全量/本人层级固定 *';
