"""数据源接入（G3）：注册外部库 → 连通测试 → 内省（表/列/采样）→ AI 元数据提案。

三层各管一件事：
  registry.py   注册表（sys_datasource）与密码解析——**密码只存环境变量名**；
  connect.py    真连（建连 / 只读执行 / 连通测试）；
  introspect.py information_schema 内省与采样（只读，标识符一律反引号包裹）。
"""
