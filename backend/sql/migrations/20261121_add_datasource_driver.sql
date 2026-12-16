-- ============================================================
-- 数据源驱动：mysql（远端库）/ sqlite（本地只读演示文件）
-- SQLite 的 db_name 存数据库文件绝对路径，因此放宽列宽。
-- 幂等：由 sys_migration 台账保证只执行一次。
-- ============================================================

ALTER TABLE sys_datasource
  ADD COLUMN driver VARCHAR(16) NOT NULL DEFAULT 'mysql'
  COMMENT '驱动：mysql（远端库）/ sqlite（本地只读文件）' AFTER code;

ALTER TABLE sys_datasource
  MODIFY COLUMN db_name VARCHAR(500) NOT NULL
  COMMENT '库名；SQLite 为数据库文件绝对路径';
