# 安全

> [中文](security.md) · [English](security.en.md) · [日本語](security.ja.md) · [Español](security.es.md) · [Français](security.fr.md) · [Deutsch](security.de.md)

## 密钥

- `.env` 不入库、不打印、不粘贴到对话；只经环境变量注入。
- 数据源密码两种来源：环境变量 `secret_ref`，或管理端 AES-256-GCM 密文
  （主密钥 `GUANXIANG_SECRET_KEY`）。明文不落库、不出接口、不进审计。
- 大模型密钥只存环境变量名（默认 `LLM_<CODE>_API_KEY`）。
- API Key 明文仅签发时返回一次；库中只存 SHA-256。

## 权限

- 权限只在服务端注入；调用方 SQL 永远不可信。
- 无有效身份 → `WHERE 1=0`；强管控维度无规则 → 空结果（fail-closed）。
- 表/列白名单、SQL AST 校验、只读执行、审计四层防线对所有驱动一致。
- 组织树节点按闭包展开；节点不存在/展开过大时拒绝，不静默放开。

## 报告

- 报告是不可信内容：服务端按允许清单重建，危险标签整棵子树丢弃。
- 报告壳使用随机 nonce 的 CSP，禁止外部资源、内联脚本与表单提交。
- 前端用 `sandbox="allow-scripts"`（无 `allow-same-origin`）iframe 承载。
- 数值与图表数据只从查询结果行派生，模型不抄数、不算数。
- 报告响应带 `Cache-Control: no-store`、`nosniff`、`no-referrer` 等头。

## 审计与错误

- 管理写操作写 `sys_admin_audit_log`；查询写 `sys_audit_log`。
- 错误响应统一带中文 `detail`、`error_code`、`request_id`（`X-Request-Id`）。
- 错误文案不回显请求值、账号、主机、密钥或堆栈。

## 漏洞报告

见 [SECURITY.md](../SECURITY.md)。不要在公开 Issue 中披露漏洞细节或任何密钥。
