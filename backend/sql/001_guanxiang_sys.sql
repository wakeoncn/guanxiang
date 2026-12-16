-- ============================================================
-- guanxiang_sys 系统库建库建表脚本
-- 来源：系统表设计.md v0.2（3.1 ~ 3.23 共 23 张表）
-- DB：MySQL 8.0　字符集：utf8mb4 / utf8mb4_general_ci
-- 说明：本脚本仅建库建表，不含任何凭据；凭据经环境变量注入。
-- ============================================================

CREATE DATABASE IF NOT EXISTS guanxiang_sys
  DEFAULT CHARACTER SET utf8mb4 COLLATE utf8mb4_general_ci;
USE guanxiang_sys;

-- ------------------------------------------------------------
-- 3.1 sys_user 用户表
-- ------------------------------------------------------------
CREATE TABLE sys_user (
  id            BIGINT UNSIGNED AUTO_INCREMENT PRIMARY KEY,
  phone         VARCHAR(20) NULL COMMENT '手机号（SSO 匹配键，来自导出用户表）',
  org_id        VARCHAR(128) NULL COMMENT '组织节点 id（关联 sys_org_node.org_id）',
  username      VARCHAR(100) NULL COMMENT '业务库 USERNAME（关联 t_dim_org_autho 等）',
  name          VARCHAR(100) NOT NULL COMMENT '姓名（与手机号共同作人员身份键）',
  position      VARCHAR(100) NULL COMMENT '职位',
  status        TINYINT NOT NULL DEFAULT 1 COMMENT '1启用 0停用',
  created_at    DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
  updated_at    DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
  UNIQUE KEY uk_phone (phone),
  KEY idx_org (org_id),
  KEY idx_username (username),
  KEY idx_name_phone (name, phone)
) COMMENT='用户表';

-- ------------------------------------------------------------
-- 3.2 sys_user_org_role 用户组织身份
-- ------------------------------------------------------------
CREATE TABLE sys_user_org_role (
  id                   BIGINT UNSIGNED AUTO_INCREMENT PRIMARY KEY,
  user_id              BIGINT UNSIGNED NOT NULL,
  scope_type           VARCHAR(16) NOT NULL COMMENT 'all全量 / node组织节点 / self本人',
  node_id              VARCHAR(64) NOT NULL DEFAULT '' COMMENT '组织节点 org_id；all/self 为空',
  include_descendants  TINYINT NOT NULL DEFAULT 1 COMMENT '1=含全部下级 0=仅本节点',
  role_label           VARCHAR(32) NULL COMMENT '身份标签（自由文本，仅展示）',
  source               VARCHAR(32) NOT NULL DEFAULT 'apply' COMMENT 'default默认/apply审批/import导入',
  status               TINYINT NOT NULL DEFAULT 1 COMMENT '1有效 0失效',
  granted_at           DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
  UNIQUE KEY uk_user_scope (user_id, scope_type, node_id, include_descendants),
  KEY idx_user (user_id),
  KEY idx_node (node_id)
) COMMENT='用户组织身份（数据范围：节点/本人/全量）';

-- ------------------------------------------------------------
-- 3.3 sys_user_category_perm 用户分类权限
-- ------------------------------------------------------------
CREATE TABLE sys_user_category_perm (
  id            BIGINT UNSIGNED AUTO_INCREMENT PRIMARY KEY,
  user_id       BIGINT UNSIGNED NOT NULL,
  category      VARCHAR(100) NOT NULL COMMENT '分类值',
  status        TINYINT NOT NULL DEFAULT 1 COMMENT '1有效 0失效',
  granted_at    DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
  UNIQUE KEY uk_user_category (user_id, category),
  KEY idx_user (user_id)
) COMMENT='用户分类权限';

-- ------------------------------------------------------------
-- 3.4 sys_apply 权限申请
-- ------------------------------------------------------------
CREATE TABLE sys_apply (
  id            BIGINT UNSIGNED AUTO_INCREMENT PRIMARY KEY,
  apply_no      VARCHAR(64) NOT NULL COMMENT '申请单号',
  user_id       BIGINT UNSIGNED NOT NULL,
  apply_type    VARCHAR(16) NOT NULL COMMENT 'identity身份 / category分类 / domain数据域',
  target        VARCHAR(200) NOT NULL COMMENT '身份=scope_type:node_id / 分类值 / 数据域 id',
  reason        VARCHAR(500) NULL COMMENT '申请理由',
  status        VARCHAR(16) NOT NULL DEFAULT 'pending' COMMENT 'pending待审/approved通过/rejected驳回',
  apply_time    DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
  UNIQUE KEY uk_apply_no (apply_no),
  KEY idx_user_status (user_id, status)
) COMMENT='权限申请';

-- ------------------------------------------------------------
-- 3.5 sys_approval 审批记录
-- ------------------------------------------------------------
CREATE TABLE sys_approval (
  id                BIGINT UNSIGNED AUTO_INCREMENT PRIMARY KEY,
  apply_id          BIGINT UNSIGNED NOT NULL,
  approver_id       BIGINT UNSIGNED NOT NULL COMMENT '审批人（sys_admin_user.id，业务管理员）',
  action            VARCHAR(16) NOT NULL COMMENT 'approve通过/reject驳回',
  comment           VARCHAR(500) NULL,
  approve_time      DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
  KEY idx_apply (apply_id)
) COMMENT='审批记录';

-- ------------------------------------------------------------
-- 3.6 sys_admin_user 管理员账号（系统/业务/数据管理员）
-- ------------------------------------------------------------
CREATE TABLE sys_admin_user (
  id            BIGINT UNSIGNED AUTO_INCREMENT PRIMARY KEY,
  phone         VARCHAR(20) NOT NULL COMMENT '手机号（可选，用于关联业务用户）',
  name          VARCHAR(100) NOT NULL COMMENT '姓名',
  role_type     VARCHAR(32) NOT NULL COMMENT 'system_admin系统管理员 / business_admin业务管理员 / data_admin数据管理员 / web_user问数用户',
  scope         VARCHAR(500) NULL COMMENT '权限范围：业务管理员=可审批的组织节点/分类；数据管理员=可上传目标表；系统管理员=NULL(全权)',
  status        TINYINT NOT NULL DEFAULT 1 COMMENT '1启用 0停用',
  created_at    DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
  updated_at    DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
  UNIQUE KEY uk_phone (phone),
  KEY idx_role (role_type)
) COMMENT='管理员账号（管理员/问数用户，独立于业务用户 sys_user）';

-- ------------------------------------------------------------
-- 3.7 sys_chat_session 会话
-- ------------------------------------------------------------
CREATE TABLE sys_chat_session (
  id            BIGINT UNSIGNED AUTO_INCREMENT PRIMARY KEY,
  user_id       BIGINT UNSIGNED NOT NULL,
  title         VARCHAR(200) NULL COMMENT '会话标题（默认取首条提问）',
  status        TINYINT NOT NULL DEFAULT 1 COMMENT '1活跃 0归档',
  created_at    DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
  updated_at    DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
  KEY idx_user (user_id, updated_at)
) COMMENT='会话';

-- ------------------------------------------------------------
-- 3.8 sys_chat_message 消息
-- ------------------------------------------------------------
CREATE TABLE sys_chat_message (
  id            BIGINT UNSIGNED AUTO_INCREMENT PRIMARY KEY,
  session_id    BIGINT UNSIGNED NOT NULL,
  role          VARCHAR(16) NOT NULL COMMENT 'user/assistant',
  content       TEXT NOT NULL COMMENT '文本内容',
  report_type   VARCHAR(16) NULL COMMENT 'text文本/chart图表/mixed混合',
  chart_type    VARCHAR(32) NULL COMMENT 'bar/line/pie/table/...',
  chart_data    JSON NULL COMMENT '图表数据（前端渲染用）',
  sql_text      TEXT NULL COMMENT '本次回答生成的 SQL',
  status        TINYINT NOT NULL DEFAULT 1 COMMENT '1成功 2失败',
  created_at    DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
  KEY idx_session (session_id, id)
) COMMENT='会话消息';

-- ------------------------------------------------------------
-- 3.9 sys_business_setting 业务设置
-- ------------------------------------------------------------
CREATE TABLE sys_business_setting (
  id            BIGINT UNSIGNED AUTO_INCREMENT PRIMARY KEY,
  domain_id     BIGINT UNSIGNED NULL COMMENT '数据域 id；NULL=跨域全局默认',
  user_id       BIGINT UNSIGNED NULL COMMENT 'NULL=全局/域默认，非空=个人覆盖',
  setting_key   VARCHAR(64) NOT NULL COMMENT '键，如 churn_window_months / top_n / abc_thresholds',
  setting_value VARCHAR(500) NOT NULL,
  updated_at    DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
  UNIQUE KEY uk_domain_user_key (domain_id, user_id, setting_key)
) COMMENT='业务设置（全局+域默认+个人覆盖）';

-- ------------------------------------------------------------
-- 3.10 sys_metric_def 指标定义
-- ------------------------------------------------------------
CREATE TABLE sys_metric_def (
  id            BIGINT UNSIGNED AUTO_INCREMENT PRIMARY KEY,
  domain_id     BIGINT UNSIGNED NULL COMMENT '数据域 id（sys_data_domain.id）',
  metric_code   VARCHAR(64) NOT NULL COMMENT 'churn_rate/repurchase_rate/active_rate/coverage/top_n/value_layer',
  metric_name   VARCHAR(100) NOT NULL COMMENT '指标名称，如 客户流失率/复购率/增长率/TOP-N集中度',
  definition    TEXT NOT NULL COMMENT '计算口径描述',
  prompt_template TEXT NULL COMMENT '提示词模板（注入 LLM）',
  params        JSON NULL COMMENT '参数，如 {"window_months":3,"top_n":20}',
  table_refs    VARCHAR(500) NULL COMMENT '依赖的表（供路由）',
  status        TINYINT NOT NULL DEFAULT 1,
  UNIQUE KEY uk_metric (metric_code),
  KEY idx_domain (domain_id)
) COMMENT='指标定义（按数据域归属）';

-- ------------------------------------------------------------
-- 3.11 sys_table_meta 表元数据（数据字典）
-- ------------------------------------------------------------
CREATE TABLE sys_table_meta (
  id            BIGINT UNSIGNED AUTO_INCREMENT PRIMARY KEY,
  domain_id     BIGINT UNSIGNED NULL COMMENT '数据域 id（sys_data_domain.id）；NULL=未归属（默认可见或待分配）',
  table_name    VARCHAR(128) NOT NULL COMMENT '业务库表名，如 sales_detail_otc',
  business_name VARCHAR(200) NOT NULL COMMENT '业务含义，如 零售部门店购进汇总',
  channel       VARCHAR(64) NULL COMMENT '渠道/部门，如 直营/分销/线上',
  date_range    VARCHAR(64) NULL COMMENT '数据时间范围，如 2019-2025',
  enabled       TINYINT NOT NULL DEFAULT 1 COMMENT '是否参与问答',
  UNIQUE KEY uk_table (table_name),
  KEY idx_domain (domain_id)
) COMMENT='表元数据（数据字典，按数据域归属）';

-- ------------------------------------------------------------
-- 3.12 sys_column_meta 字段元数据
-- ------------------------------------------------------------
CREATE TABLE sys_column_meta (
  id            BIGINT UNSIGNED AUTO_INCREMENT PRIMARY KEY,
  table_name    VARCHAR(128) NOT NULL,
  column_name   VARCHAR(128) NOT NULL,
  column_comment VARCHAR(200) NULL,
  semantics     VARCHAR(200) NULL COMMENT '语义标签：客户/分类/金额/数量/时间/组织',
  unit          VARCHAR(32) NULL COMMENT '单位（支/盒/件/元）',
  sample_values VARCHAR(500) NULL COMMENT '示例值（去重后截断）',
  UNIQUE KEY uk_tbl_col (table_name, column_name)
) COMMENT='字段元数据（数据字典）';

-- ------------------------------------------------------------
-- 3.13 sys_audit_log 审计日志
-- ------------------------------------------------------------
CREATE TABLE sys_audit_log (
  id            BIGINT UNSIGNED AUTO_INCREMENT PRIMARY KEY,
  user_id       BIGINT UNSIGNED NOT NULL,
  session_id    BIGINT UNSIGNED NULL,
  question      TEXT NOT NULL,
  sql_text      TEXT NULL,
  result_rows   INT NULL,
  cost_ms       INT NULL,
  created_at    DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
  KEY idx_user_time (user_id, created_at)
) COMMENT='查询审计日志';

-- ------------------------------------------------------------
-- 3.14 sys_synonym 同义词词典
-- ------------------------------------------------------------
CREATE TABLE sys_synonym (
  id            BIGINT UNSIGNED AUTO_INCREMENT PRIMARY KEY,
  standard_term VARCHAR(100) NOT NULL COMMENT '标准术语，如 客户',
  synonym       VARCHAR(100) NOT NULL COMMENT '同义词，如 客户名称/业务对象',
  status        TINYINT NOT NULL DEFAULT 1,
  UNIQUE KEY uk_term_syn (standard_term, synonym),
  KEY idx_synonym (synonym)
) COMMENT='同义词词典';

-- ------------------------------------------------------------
-- 3.15 sys_dim_hierarchy 维度层级
-- ------------------------------------------------------------
CREATE TABLE sys_dim_hierarchy (
  id            BIGINT UNSIGNED AUTO_INCREMENT PRIMARY KEY,
  dimension     VARCHAR(64) NOT NULL COMMENT '维度，如 产品/组织/时间',
  level_name    VARCHAR(64) NOT NULL COMMENT '层级名，如 一级分类/二级分类/三级分类',
  level_order   TINYINT NOT NULL COMMENT '层级顺序，1=最高',
  column_name   VARCHAR(128) NOT NULL COMMENT '数据库字段，如 PROD_LINE',
  table_name    VARCHAR(128) NULL COMMENT '所属表',
  status        TINYINT NOT NULL DEFAULT 1,
  UNIQUE KEY uk_dim_level (dimension, level_name),
  KEY idx_dim (dimension, level_order)
) COMMENT='维度层级';

-- ------------------------------------------------------------
-- 3.16 sys_table_route 表路由
-- ------------------------------------------------------------
CREATE TABLE sys_table_route (
  id            BIGINT UNSIGNED AUTO_INCREMENT PRIMARY KEY,
  domain_id     BIGINT UNSIGNED NULL COMMENT '数据域 id（sys_data_domain.id）',
  scenario      VARCHAR(200) NOT NULL COMMENT '业务场景，如 销售明细',
  user_phrases  VARCHAR(500) NOT NULL COMMENT '用户说法，如 销售额/订单量',
  target_table  VARCHAR(128) NOT NULL COMMENT '目标表，如 sales_detail',
  channel       VARCHAR(64) NULL COMMENT '渠道，如 直营/分销/线上',
  remark        VARCHAR(500) NULL,
  priority      TINYINT NOT NULL DEFAULT 0 COMMENT '匹配优先级',
  status        TINYINT NOT NULL DEFAULT 1,
  KEY idx_domain (domain_id),
  KEY idx_scenario (scenario),
  KEY idx_table (target_table)
) COMMENT='表路由（按数据域归属）';

-- ------------------------------------------------------------
-- 3.17 sys_query_template 查询模板
-- ------------------------------------------------------------
CREATE TABLE sys_query_template (
  id            BIGINT UNSIGNED AUTO_INCREMENT PRIMARY KEY,
  domain_id     BIGINT UNSIGNED NULL COMMENT '数据域 id（sys_data_domain.id）',
  template_name VARCHAR(200) NOT NULL COMMENT '模板名，如 销售同比汇总',
  typical_ask   VARCHAR(500) NULL COMMENT '典型问法',
  status        VARCHAR(16) NOT NULL DEFAULT 'todo' COMMENT 'done已有/todo待建',
  sql_structure TEXT NULL COMMENT '核心 SQL 结构',
  chart_type    VARCHAR(32) NULL COMMENT '固定呈现方式：bar/line/pie/table',
  target_table  VARCHAR(128) NULL,
  remark        VARCHAR(500) NULL,
  UNIQUE KEY uk_tpl (template_name),
  KEY idx_domain (domain_id)
) COMMENT='查询模板（固定模板，按数据域归属）';

-- ------------------------------------------------------------
-- 3.18 sys_upload 上传记录（文件级）
-- ------------------------------------------------------------
CREATE TABLE sys_upload (
  id              BIGINT UNSIGNED AUTO_INCREMENT PRIMARY KEY,
  upload_no       VARCHAR(64) NOT NULL COMMENT '上传单号',
  admin_id        BIGINT UNSIGNED NOT NULL COMMENT '上传人（sys_admin_user.id，数据管理员）',
  file_name       VARCHAR(255) NOT NULL COMMENT '原始文件名（净化后）',
  file_size       BIGINT UNSIGNED NULL COMMENT '文件字节数',
  file_sha256     CHAR(64) NULL COMMENT '文件 SHA-256（幂等去重键）',
  upload_type     VARCHAR(64) NULL COMMENT '识别的上传类型',
  target_table    VARCHAR(128) NULL COMMENT '识别出的目标业务表',
  total_rows      INT NOT NULL DEFAULT 0 COMMENT '文件数据总行数',
  success_rows    INT NOT NULL DEFAULT 0 COMMENT '成功入库行数',
  dup_hint_rows   INT NOT NULL DEFAULT 0 COMMENT '抽样预检命中重复行数（仅提示，不阻断，不设阈值）',
  fail_rows       INT NOT NULL DEFAULT 0 COMMENT '失败行数',
  status          VARCHAR(16) NOT NULL DEFAULT 'parsing' COMMENT 'parsing解析/matching匹配/checking预检/confirming待人工确认/importing入库/success成功/partial部分/failed失败/rolled_back已回滚',
  error_summary   VARCHAR(1000) NULL,
  created_at      DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
  finished_at     DATETIME NULL,
  UNIQUE KEY uk_upload_no (upload_no),
  KEY idx_admin_time (admin_id, created_at),
  KEY idx_file_sha (file_sha256)
) COMMENT='数据文件上传记录（文件级审计）';

-- ------------------------------------------------------------
-- 3.19 sys_import_batch 入库批次（写库级）
-- ------------------------------------------------------------
CREATE TABLE sys_import_batch (
  id              BIGINT UNSIGNED AUTO_INCREMENT PRIMARY KEY,
  batch_no        VARCHAR(64) NOT NULL COMMENT '入库批次号（写入业务表 BATCH_ID 列的值）',
  upload_id       BIGINT UNSIGNED NOT NULL COMMENT '关联 sys_upload.id',
  admin_id        BIGINT UNSIGNED NOT NULL COMMENT '操作人（sys_admin_user.id，数据管理员）',
  target_table    VARCHAR(128) NOT NULL COMMENT '目标业务表',
  total_rows      INT NOT NULL DEFAULT 0 COMMENT '本批次总行数',
  success_rows    INT NOT NULL DEFAULT 0 COMMENT '本批次成功行数',
  fail_rows       INT NOT NULL DEFAULT 0 COMMENT '本批次失败行数',
  status          VARCHAR(16) NOT NULL DEFAULT 'pending' COMMENT 'pending/importing/success/rolled_back/failed',
  started_at      DATETIME NULL,
  finished_at     DATETIME NULL,
  remark          VARCHAR(500) NULL COMMENT '回滚原因等',
  UNIQUE KEY uk_batch_no (batch_no),
  KEY idx_upload (upload_id),
  KEY idx_target (target_table, status)
) COMMENT='入库批次（业务库写入留痕，按批次回滚）';

-- ------------------------------------------------------------
-- 3.20 sys_upload_error 上传行级错误明细
-- ------------------------------------------------------------
CREATE TABLE sys_upload_error (
  id            BIGINT UNSIGNED AUTO_INCREMENT PRIMARY KEY,
  upload_id     BIGINT UNSIGNED NOT NULL COMMENT '关联 sys_upload.id',
  batch_id      BIGINT UNSIGNED NULL COMMENT '关联 sys_import_batch.id',
  row_no        INT NOT NULL COMMENT 'Excel 数据行号',
  column_name   VARCHAR(128) NULL COMMENT '出错列（文件列名）',
  error_code    VARCHAR(32) NOT NULL COMMENT 'REQUIRED_MISSING必填缺失/BAD_TYPE类型错/INVALID_ENUM枚举越界/UNKNOWN_DIM维度未匹配/QUALITY_WARN质量告警',
  error_msg     VARCHAR(500) NULL,
  row_data      JSON NULL COMMENT '出错行数据（脱敏后）',
  created_at    DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
  KEY idx_upload (upload_id),
  KEY idx_batch (batch_id),
  KEY idx_code (error_code)
) COMMENT='上传行级错误明细';

-- ------------------------------------------------------------
-- 3.21 sys_upload_type_route 上传类型 → 目标表路由
-- ------------------------------------------------------------
CREATE TABLE sys_upload_type_route (
  id                  BIGINT UNSIGNED AUTO_INCREMENT PRIMARY KEY,
  route_code          VARCHAR(64) NOT NULL COMMENT '路由编码，如 sale_yy_new/sale_otc',
  upload_type         VARCHAR(100) NOT NULL COMMENT '上传类型业务含义，如 销售明细',
  target_table        VARCHAR(128) NOT NULL COMMENT '目标业务表，如 sales_detail',
  sheet_keywords      VARCHAR(500) NULL COMMENT '文件名/Sheet名关键词（JSON数组）',
  header_signature    JSON NULL COMMENT '表头签名（规范化列名集合+列顺序+必填列）',
  required_columns    VARCHAR(1000) NULL COMMENT '必填列（逗号分隔）',
  discriminator       VARCHAR(500) NULL COMMENT '判别规则，如 month_col=MONTH,amount_col=BUY_AMOUNT',
  confidence_threshold DECIMAL(4,3) NOT NULL DEFAULT 0.950 COMMENT '自动识别置信度阈值（写路径从严）',
  sample_columns      VARCHAR(500) NULL COMMENT '抽样预检字段（业务列，逗号有序；抽 M 条比对库内，报告命中率不设阈值）',
  batch_required      TINYINT NOT NULL DEFAULT 1 COMMENT '是否写入库批次列（1事实表；0维度表=upsert 存在更新/不存在插入）',
  priority            TINYINT NOT NULL DEFAULT 0 COMMENT '匹配优先级',
  status              TINYINT NOT NULL DEFAULT 1,
  remark              VARCHAR(500) NULL,
  UNIQUE KEY uk_route_code (route_code),
  UNIQUE KEY uk_table (target_table),
  KEY idx_target (target_table)
) COMMENT='上传类型→目标表路由（自动识别 + 列映射 + 抽样预检配置）';

-- ------------------------------------------------------------
-- 3.22 sys_upload_column_map 上传列映射
-- ------------------------------------------------------------
CREATE TABLE sys_upload_column_map (
  id            BIGINT UNSIGNED AUTO_INCREMENT PRIMARY KEY,
  route_id      BIGINT UNSIGNED NOT NULL COMMENT '关联 sys_upload_type_route.id',
  target_table  VARCHAR(128) NOT NULL COMMENT '目标业务表',
  file_column   VARCHAR(128) NOT NULL COMMENT 'Excel 表头列名（源）',
  db_column     VARCHAR(128) NOT NULL COMMENT '业务表字段（目标）',
  required      TINYINT NOT NULL DEFAULT 0 COMMENT '1必填 0可选',
  data_type     VARCHAR(32) NULL COMMENT '目标类型 varchar/decimal/date/int',
  transform     VARCHAR(200) NULL COMMENT '转换规则 trim/date:%Y%m/uppercase',
  status        TINYINT NOT NULL DEFAULT 1,
  UNIQUE KEY uk_route_file (route_id, file_column),
  KEY idx_table_dbcol (target_table, db_column)
) COMMENT='上传列映射（文件列→业务列）';

-- ------------------------------------------------------------
-- 3.23 sys_org_node 组织架构节点（任意深度树）
-- ------------------------------------------------------------
CREATE TABLE sys_org_node (
  id             BIGINT UNSIGNED AUTO_INCREMENT PRIMARY KEY,
  org_id         VARCHAR(64) NOT NULL COMMENT '组织节点业务主键',
  name           VARCHAR(200) NOT NULL COMMENT '名称（组织/岗位/人员）',
  node_type      TINYINT NOT NULL COMMENT '1组织 2岗位 3人员',
  parent_id      VARCHAR(64) NULL COMMENT '父节点 org_id；根为空',
  hierarchy_path VARCHAR(1000) NULL COMMENT '物化路径，如 /root/dept-a/dept-b/',
  level          SMALLINT NOT NULL COMMENT '节点深度 1..N',
  status         TINYINT NOT NULL DEFAULT 1 COMMENT '1有效 0失效',
  synced_at      DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
  UNIQUE KEY uk_org_id (org_id),
  KEY idx_parent (parent_id),
  KEY idx_level (level),
  KEY idx_path (hierarchy_path)
) COMMENT='组织架构节点（任意深度树）';

-- ------------------------------------------------------------
-- 3.23b sys_org_closure 组织树闭包
-- ------------------------------------------------------------
CREATE TABLE sys_org_closure (
  ancestor_id    VARCHAR(64) NOT NULL COMMENT '祖先节点 org_id',
  descendant_id  VARCHAR(64) NOT NULL COMMENT '后代节点 org_id（含自身）',
  depth          SMALLINT NOT NULL COMMENT '0=自身，1=直接下级……',
  PRIMARY KEY (ancestor_id, descendant_id),
  KEY idx_descendant (descendant_id)
) COMMENT='组织树闭包（用于节点及全部下级的快速展开）';

-- ------------------------------------------------------------
-- 3.24 sys_data_domain 数据域（v0.3 新增，第一级权限容器）
-- ------------------------------------------------------------
CREATE TABLE sys_data_domain (
  id            BIGINT UNSIGNED AUTO_INCREMENT PRIMARY KEY,
  domain_code   VARCHAR(64) NOT NULL COMMENT '域编码，如 sale/performance',
  domain_name   VARCHAR(100) NOT NULL COMMENT '域名，如 销量数据域/业绩数据域',
  description   VARCHAR(500) NULL COMMENT '域说明（含业务主题边界）',
  status        TINYINT NOT NULL DEFAULT 1 COMMENT '1启用 0停用',
  created_at    DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
  updated_at    DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
  UNIQUE KEY uk_domain_code (domain_code)
) COMMENT='数据域（业务主题容器，第一级权限；每域独立业务层）';

-- ------------------------------------------------------------
-- 3.25 sys_user_domain_perm 用户数据域权限（v0.3 新增）
-- ------------------------------------------------------------
CREATE TABLE sys_user_domain_perm (
  id            BIGINT UNSIGNED AUTO_INCREMENT PRIMARY KEY,
  user_id       BIGINT UNSIGNED NOT NULL,
  domain_id     BIGINT UNSIGNED NOT NULL COMMENT '数据域 id',
  source        VARCHAR(32) NOT NULL DEFAULT 'apply' COMMENT 'default默认/apply审批/import导入',
  status        TINYINT NOT NULL DEFAULT 1 COMMENT '1有效 0失效',
  granted_at    DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
  UNIQUE KEY uk_user_domain (user_id, domain_id),
  KEY idx_domain (domain_id)
) COMMENT='用户数据域权限（第一级权限）';

-- ------------------------------------------------------------
-- 3.26 sys_user_template 个性化模板（v0.3 新增）
-- ------------------------------------------------------------
CREATE TABLE sys_user_template (
  id            BIGINT UNSIGNED AUTO_INCREMENT PRIMARY KEY,
  user_id       BIGINT UNSIGNED NOT NULL,
  domain_id     BIGINT UNSIGNED NULL COMMENT '数据域 id；NULL=跨域通用',
  name          VARCHAR(100) NOT NULL COMMENT '模板名',
  intent        VARCHAR(64) NOT NULL COMMENT '意图类别：time_trend/category_compare/rank/share/metric',
  chart_type    VARCHAR(32) NOT NULL COMMENT '图表类型：bar/line/pie/table',
  chart_config  JSON NULL COMMENT '图表样式配置（颜色/坐标轴/标题/图例/是否显示增长副轴等）',
  status        TINYINT NOT NULL DEFAULT 1 COMMENT '1启用 0停用',
  created_at    DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
  updated_at    DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
  UNIQUE KEY uk_user_tpl (user_id, domain_id, name),
  KEY idx_user_intent (user_id, intent)
) COMMENT='个性化模板（用户保存的图表样式，按意图类别复用）';
