-- ------------------------------------------------------------
-- 上传加固（G4-1）：批次写入方式
-- ------------------------------------------------------------
-- 维度表（sys_upload_type_route.batch_required = 0）走 upsert，不写 BATCH_ID，
-- 因此**不可回滚**（原值已被覆盖，删掉新行也回不到旧值）。批次表必须记住这条，
-- 否则「批次管理」页会给出一个点了必然失败的「回滚」按钮。
--
-- 老批次行默认 'insert'：迁移前建的批次都是追加写入，行为不变。
-- 幂等：apply_migrations.py 用 sys_migration 记账，重复执行会跳过本文件。
ALTER TABLE sys_import_batch
  ADD COLUMN write_mode VARCHAR(16) NOT NULL DEFAULT 'insert'
    COMMENT '写入方式：insert=追加（带 BATCH_ID，可按批次回滚）/ upsert=维度表存在即更新（不可回滚）'
    AFTER status;
