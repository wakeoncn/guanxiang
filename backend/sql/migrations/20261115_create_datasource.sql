-- 20261115_create_datasource.sql
-- 数据源注册（G3：AI 数据接入的第一步——先把「接哪个库」登记清楚）。
--
-- 红线（约束 2：密钥只经配置文件与环境变量传递）：
--   本表**只存密码的环境变量名**（secret_ref，如 DS_SALES_PASSWORD），
--   密码本身绝不落库、绝不出接口、绝不进日志与审计。
--   因此本表可以整表导出给运维看，也不会泄露任何凭据。
--
-- last_check_* 是「连通测试」的留痕：管理员点一次测试就更新一次，
-- 界面据此显示「上次检测时间 / 结果」。NULL = 从未检测（不是失败）。

CREATE TABLE IF NOT EXISTS sys_datasource (
  id          BIGINT UNSIGNED AUTO_INCREMENT PRIMARY KEY,
  code        VARCHAR(64)  NOT NULL COMMENT '数据源编码（全局唯一，大写字母数字下划线）',
  name        VARCHAR(200) NOT NULL COMMENT '中文名（界面展示）',
  host        VARCHAR(255) NOT NULL,
  port        INT          NOT NULL DEFAULT 3306,
  db_user     VARCHAR(128) NOT NULL,
  db_name     VARCHAR(128) NOT NULL COMMENT '库名',
  charset     VARCHAR(32)  NOT NULL DEFAULT 'utf8mb4',
  secret_ref  VARCHAR(128) NOT NULL COMMENT '密码的环境变量名，如 DS_SALES_PASSWORD；密码本身不落库',
  domain_id   BIGINT UNSIGNED NULL COMMENT '归属数据域；NULL=尚未归属',
  read_only   TINYINT      NOT NULL DEFAULT 1 COMMENT '1=只读接入（默认）；0=允许写（上传落库用）',
  status      TINYINT      NOT NULL DEFAULT 1 COMMENT '1启用 0停用',
  remark      VARCHAR(500) NULL,
  last_check_at      DATETIME     NULL COMMENT '上次连通测试时间；NULL=从未检测',
  last_check_ok      TINYINT      NULL COMMENT '1通过 0失败 NULL=从未检测',
  last_check_message VARCHAR(500) NULL COMMENT '上次测试的中文结论（脱敏后，不含主机/账号/密码）',
  created_at  DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
  updated_at  DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
  UNIQUE KEY uk_ds_code (code),
  KEY idx_ds_domain (domain_id),
  KEY idx_ds_status (status)
) COMMENT='数据源注册（密码只存环境变量引用，绝不落库）';
