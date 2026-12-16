-- 20261123_add_web_thread_domains.sql
-- Web 问数：一个线程可以覆盖多个数据域（首页多选标签 → 一份合并报告）。
--
-- `domain_id` 继续保留为该列表的首个域（主域），存量代码与存量线程无需迁移；
-- 新列只存完整列表，NULL 表示「仅 domain_id」。不在此回填历史行：
-- SQLite 结构编译器只接受 CREATE/ALTER，运行时用 thread_domain_ids() 回退。

ALTER TABLE `sys_web_thread`
  ADD COLUMN `domain_ids_json` TEXT DEFAULT NULL
    COMMENT '多域分析：全部数据域 id（JSON 数组）；NULL=仅 domain_id'
    AFTER `domain_id`;
