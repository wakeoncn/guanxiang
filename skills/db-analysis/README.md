# 数据库分析技能（db-analysis）

把观象问数的只读分析能力打包成 AI 助手技能：助手通过 `scripts/dq.py` 调用
`/api/analysis/*`，所有查询走数据域白名单、行级权限注入与审计。

## 前置

1. 后端运行：`http://<主机>:8001`，`GET /healthz` 返回 `{"status":"ok"}`。
2. 管理员签发 API Key（绑定具体业务用户，权限随该用户）。
3. 复制 `config.example.yaml` 为 `config.yaml`，填写 `base_url` 与 `api_key`。
   `config.yaml` 含密钥，不要提交到仓库、上传网盘或转发他人。

## 使用

```bash
python scripts/dq.py check
python scripts/dq.py domains
python scripts/dq.py schema --domain 1
python scripts/dq.py query --domain 1 --sql "SELECT ... LIMIT 100"
```

详细工作流与配置说明见 [SKILL.md](SKILL.md)；通用示例见
[references/usage.md](references/usage.md)。
