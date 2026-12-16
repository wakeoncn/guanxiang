-- 20261029_datasource_query_source.sql
-- 平台查询源标记：业务库不再有「内置」一说，它就是一个普通的数据源登记行。
--
-- 背景：原先问数/上传/权限预览都直接连 config.SALES（.env 里的连接信息），
-- 「数据接入」页看不到它，管理员在界面上改不了它——平台明明有数据，
-- 数据接入却是空的。从这条迁移起，运行时连接**只从 sys_datasource 解析**：
--   is_default = 1 且 status = 1 的那一行就是平台查询源（全局唯一）。
--
-- 密码仍然只经环境变量：本表只有 secret_ref（环境变量名），没有密码列。
--
-- 存量部署：执行本迁移后，用 `python scripts/register_query_source.py`
-- 把现有的业务库登记成查询源（不打印任何凭据）。

ALTER TABLE `sys_datasource`
  ADD COLUMN `is_default` TINYINT NOT NULL DEFAULT 0
    COMMENT '1=平台查询源（问数/上传/权限预览都连它）；全局唯一'
    AFTER `read_only`,
  ADD KEY `idx_ds_default` (`is_default`);
