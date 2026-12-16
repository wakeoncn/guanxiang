-- 20261203_add_web_depth.sql
-- Web 问数：思考深度档位（快速20 / 跨域40 / 多域60 / 更长80 / 最高200）。
--
-- 线程保存当前默认档（追问沿用），任务保存本轮采用的档（重试沿用同一预算）。
-- 旧数据默认「跨域 40」：比原先 12–18 步更深，升级后不会反而变浅。

ALTER TABLE `sys_web_thread`
  ADD COLUMN `depth` VARCHAR(16) NOT NULL DEFAULT 'cross_domain'
    COMMENT '思考深度：fast/cross_domain/multi_domain/extended/maximum'
    AFTER `domain_ids_json`;

ALTER TABLE `sys_web_ask`
  ADD COLUMN `depth` VARCHAR(16) NOT NULL DEFAULT 'cross_domain'
    COMMENT '本轮采用的思考深度（重试沿用）'
    AFTER `question`;
