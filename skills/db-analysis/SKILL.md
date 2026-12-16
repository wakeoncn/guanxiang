---
name: db-analysis
description: 只读数据库分析技能。通过本地脚本查询观象问数服务：列出可用数据域、查看表结构与指标口径、执行 SELECT 并分析结果。适用于趋势、TOP-N、占比、同比/环比、达成率等探索式分析。当用户要查数据、分析数据库、算指标或看报表时使用。
---

# 数据库分析

通过 `scripts/dq.py` 调用观象问数服务的分析接口，只读查询业务数据库并完成分析。
命令中的 `scripts/dq.py` 均相对本技能包根目录。

## 能力与边界

- **只读**：仅允许单条 SELECT（含 WITH/CTE）；写操作由服务端拒绝。
- **数据范围**：仅限当前 API Key 绑定的用户有权限的数据域，以及域内已登记的表/列。
- **行级权限**：服务端按用户身份（组织节点/本人/分类）自动过滤；看不到的数据就是无权限。
- **结果上限**：单次最多 1000 行，超出会截断（`truncated: true`）。
- **时间限制**：单次查询默认 30 秒超时；超时请缩小范围或先聚合。

## 配置（首次使用）

服务地址与 API Key 从当前工作目录的 `config.yaml` 读取。**密钥不经过对话**：
不要向用户索要密钥，不要让用户把密钥粘贴到聊天窗口，也不要读取配置文件内容。

### 首次配置流程

1. 检查配置：

   ```bash
   python scripts/dq.py check
   ```

   `valid: true` 即就绪。`valid: false` 时按输出中 `ok: false` 的项处理。

2. 文件不存在时，提示用户自行复制示例并填写：

   > 技能包自带 `config.example.yaml`。请复制为 `config.yaml`，填写 `api_key`，
   > 保存后告诉我，我来检查。

   也可运行 `python scripts/dq.py init` 生成示例；仍由用户自己填密钥。

3. 文件不合法时，把 `check` 报出的问题原样转告用户，让其在编辑器中修正。
   常见问题：`api_key` 未配置、`base_url` 缺失/格式错、YAML 缩进/引号错误、
   401（密钥错误/吊销）、无法连接（服务未启动/地址不通）。

4. 用户改好后再次运行 `check`，`valid: true` 即可开始。

### 配置格式

```yaml
base_url: http://127.0.0.1:8001
api_key: "管理员签发的密钥"
timeout_seconds: 90
```

搜索顺序：`--config <路径>` → `GUANXIANG_CONFIG` → `./config.yaml` →
`./.guanxiang/config.yaml` → `~/.guanxiang/config.yaml`。

## 工作流

1. `python scripts/dq.py domains`：列出可用数据域，确认用户问题的域。
2. `python scripts/dq.py schema --domain <id>`：查看表、列、指标口径。
3. 构造单条 SELECT：只引用已登记的表/列；先聚合再取明细；加时间过滤。
4. `python scripts/dq.py query --domain <id> --sql "SELECT ..."`：执行。
5. 基于返回行解释结论；说明口径、时间范围、限制（如截断）。
6. 数字只来自查询结果，不编造、不估算。

## 输出约定

- 明确写出数据域、时间范围、指标口径与筛选条件。
- 结果被截断时明确说明；需要全量时先聚合或缩小范围。
- 不展示 API Key、连接串、主机地址或内部错误堆栈。
- 查询失败时把服务端的中文原因与错误码转告用户，便于管理员定位。
