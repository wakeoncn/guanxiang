"""数据文件上传入库（P4）：S0–S9 流水线。

模块划分：
  signature —— 表头规范化 / 结构签名 / 内容指纹 / 路由匹配（纯函数）
  parser    —— xlsx / csv 解析为 (表头, 数据行)
  identify  —— 文件 → 目标表路由 + 列映射（纯函数）
  quality   —— 质量预检 + 单元格值转换（纯函数，规则型）
  pipeline  —— S0–S9 编排（preview / confirm / rollback），IO 走注入连接
"""
