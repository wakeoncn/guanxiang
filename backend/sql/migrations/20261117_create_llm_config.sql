-- 20261117_create_llm_config.sql
-- 大模型配置：可以登记多个，全局只有一个在生效（is_default = 1）。
--
-- 背景：大模型原先完全由环境变量决定（ANTHROPIC_API_KEY 有就走 Anthropic，
-- 否则走 OpenAI 兼容端点），管理端看不到、也换不了。现在改成一张登记表：
-- 管理员在「安全与审计 → 大模型」里登记多个端点，启用其中一个；切换立即生效。
--
-- 三条硬规矩（与数据源注册表一致）：
--   1. 本表**没有密钥列**：只有 `secret_ref`（环境变量名，默认 LLM_<编码>_API_KEY）。
--   2. `secret_ref` 由 `code` 派生（脚本可为存量部署显式指定），不接受界面填写。
--   3. `is_default = 1` 全局唯一，由应用层「先清后置」保证；停用/未启用只是候选。
--
-- 存量部署：执行本迁移后，用 `python scripts/register_llm_config.py`
-- 把现有的 LLM_* / ANTHROPIC_* 环境变量登记为启用中的那条（不打印任何凭据）。

CREATE TABLE IF NOT EXISTS `sys_llm_config` (
  `id`                 BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
  `code`               VARCHAR(32)  NOT NULL COMMENT '编码（派生密钥变量名 LLM_<编码>_API_KEY）',
  `name`               VARCHAR(200) NOT NULL COMMENT '显示名',
  `provider`           VARCHAR(16)  NOT NULL DEFAULT 'openai'
    COMMENT 'openai=OpenAI 兼容端点；anthropic=Anthropic Messages 协议',
  `base_url`           VARCHAR(255) NOT NULL COMMENT '接口地址（不含 /chat/completions 或 /v1/messages）',
  `model`              VARCHAR(128) NOT NULL COMMENT '模型名',
  `secret_ref`         VARCHAR(128) NOT NULL COMMENT 'API Key 所在的**环境变量名**（不存值）',
  `is_default`         TINYINT      NOT NULL DEFAULT 0
    COMMENT '1=当前启用的大模型（全局唯一，先清后置）',
  `remark`             VARCHAR(500) DEFAULT NULL,
  `last_check_at`      DATETIME     DEFAULT NULL,
  `last_check_ok`      TINYINT      DEFAULT NULL COMMENT 'NULL=从未检测；1=正常；0=失败',
  `last_check_message` VARCHAR(500) DEFAULT NULL COMMENT '检测结论（脱敏后落库）',
  `created_at`         DATETIME     NOT NULL DEFAULT CURRENT_TIMESTAMP,
  `updated_at`         DATETIME     NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
  PRIMARY KEY (`id`),
  UNIQUE KEY `uk_llm_code` (`code`),
  KEY `idx_llm_default` (`is_default`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='大模型配置（密钥只经环境变量）';
