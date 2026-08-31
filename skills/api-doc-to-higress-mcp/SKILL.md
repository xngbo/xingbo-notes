---
name: api-doc-to-higress-mcp
description: 根据 API 接口文档自动生成 Higress mcp-server 插件的 REST-to-MCP YAML 配置（mcp.yaml），并提供配套部署脚本，可将生成的配置通过 Higress Console API 直接部署。当用户提供接口文档（md/txt/网页）并要求生成、编写或转换 MCP 配置、mcp.yaml、mcp-server 工具定义，或要求部署到 Higress 时使用。
---

# API 文档转 MCP YAML 配置

将接口文档转换为 Higress mcp-server 插件可直接使用的 YAML 配置。完整字段规范与示例见 [reference.md](reference.md)。

## 工作流程

```
任务进度：
- [ ] 0. 开工前一次性确认全部所需信息（含是否需要部署）
- [ ] 1. 收集输入：接口文档 + 目标服务/工具命名
- [ ] 2. 解析文档：端点、方法、参数、认证、响应与错误
- [ ] 3. 确认不确定项（向用户提问）
- [ ] 4. 生成 <服务名>-mcp.yaml
- [ ] 5. YAML 语法校验并核对检查清单
- [ ] 6. 部署到 Higress Console（可选，用户要求时）
```

### 步骤 0：开工前一次性确认全部所需信息

开始任务前，先向用户一次性问清并收齐所有需要的信息，避免任务中途停下等信息。第一项必须问清：**是否需要部署到 Higress**——暂不部署的可先只做生成，部署信息留到步骤 6 再补齐。

**生成配置所需**（必收）：

- API 接口文档（md/txt/网页，或 OpenAPI/Swagger JSON）
- 服务名/工具命名偏好（无偏好时可给建议值让用户确认，见步骤 3 第 3 条）
- 接口认证方式与凭证处理偏好：默认 securitySchemes 连接级透传（见步骤 3 第 4 条）；若用户要求走 `server.config` 固定凭证，需同时提供凭证值；若有既有 mcp.yaml 参照，一并提供（沿用其风格）

**部署所需**（仅当用户要求部署到 Higress 时收集，各项含义详见步骤 6）：

- Console 地址（管理面）与账号、密码（向用户说明：密码将以会话内环境变量方式注入，不写入任何文件）
- 上游服务名与端口（可选：不提供时由脚本按 mcp.yaml 接口地址自动推导，先校验是否已注册、未注册则自动创建服务来源）
- Higress 网关对外地址（数据面，用于拼出 MCP 客户端连接地址）

信息不全时，一次性列出全部缺项集中询问，避免多次中途打断用户。

### 步骤 1：收集输入

读取用户提供的接口文档，确认：

- 输出文件名与路径（默认 `<服务名>-mcp.yaml`，服务名用小写连字符，与接口文档同目录）
- 用户是否提供既有 mcp.yaml 参照（有则沿用其 server 结构、认证头写法、URL 风格）
- 后端网关地址（见步骤 3 提问项）

### 步骤 2：解析文档

从文档中提取以下要素，缺一不可；文档未说明的列入待确认清单：

| 要素 | 文档中的典型位置 |
|------|------------------|
| 请求地址与方式 | "请求地址"、"请求方式"、curl 示例 |
| 认证 | "HTTP Header"、"调用示例"中的 token/appkey 头 |
| 请求参数 | "请求参数"表格、"请求样例" JSON body |
| 参数类型/必填/默认值 | 参数表的类型列、描述文字 |
| 响应与错误码 | "响应结果"、"错误处理"表格 |

参数位置判定规则：

1. **接口文档中的 header 参数一律不写入 args**：认证类/凭证类 header（API Key、Token、AppKey）用 `securitySchemes` 连接级透传（默认策略，见步骤 3 第 4 条）或 `server.config` 固定凭证；非认证的固定业务 header 用 `requestTemplate.headers` 模板写死或 `{{.config.x}}` 注入（写法见 reference.md）
2. GET 请求的业务参数（含 curl 中 `?a=b` 形式）→ `position: query`
3. POST/PUT 的 JSON body 参数 → `position: body`
4. URL 路径占位符（如 `/api/{id}`，URL 中保留 `{id}` 写法）→ `position: path`
5. Cookie 参数 → `position: cookie`（少见，文档明确时才用）

备选：不逐个指定 position 时，可用批量模式（四选一互斥）：`argsToUrlParam`（GET 参数全入 query）、`argsToJsonBody`、`argsToFormBody`、手写 `body` 模板。参数少或位置混杂时优先逐个 position；若用户提供了既有配置则沿用其风格。

另：若用户提供的是 OpenAPI/Swagger JSON，可先经 Console 的 `swaggerToMcpConfig` 端点生成初稿再精修（用法与降级策略见 reference.md）。

### 步骤 3：确认不确定项

生成前必须向用户确认（若文档与上下文均无法推断）：

1. **网关地址**：标准 Higress 部署中，请求的实际转发目标由 MCP server 关联的上游服务（部署时 services 指定）决定，url 主机通常仅占位，可保留接口文档原值（如 `https://api.example.com/v1/...`）或使用占位主机；但部分部署形态（如经二级网关转发、认证与主机绑定）可能要求 url 指向特定网关地址——以目标环境既有配置风格为准，无法确定时询问用户。
2. **动态值参数**：如时间戳、签名，无法在静态 YAML 生成，设为必填参数由调用方传入，并在描述中写明取值规则与有效期。
3. **命名**：服务名（小写连字符，如 `my-service-mcp`）与工具名（snake_case，如 `my_query_tool`），可先给建议值让用户确认。
4. **认证凭证方式**：推荐默认策略为 **SSE 连接级 header 透传**——`server.securitySchemes` 定义 apiKey 方案（in: header），每个工具配 `security`（passthrough: true）+ `requestTemplate.security`，MCP 客户端在连接 headers 中传凭证，Higress 提取后透传给后端，args 中不出现认证参数。备选：网关侧固定（`server.config` 存凭证 + `requestTemplate.headers` 引用 `{{.config.xxx}}`）、`passthroughAuthHeader` 透传客户端 Authorization 头（见 reference.md）。凭证类 header 禁止写成 args 参数。用户提供了既有配置则沿用其惯例，否则问用户。

### 步骤 4：生成 YAML

结构与写法规范详见 [reference.md](reference.md)。核心要求：

- 顶层为 `server`（description、name）+ `tools` 数组，每个接口一个工具；REST-to-MCP 场景 `server.type` 可省略（默认 rest）
- 每个工具含 `args`、`description`、`requestTemplate`（method、url）、`responseTemplate`（默认 `body: ""`，即原样返回）
- 参数 description 写给 AI 调用方看：写清取值格式、枚举/对照表、示例值、默认值、约束（如有效期、上限）
- 工具 description 概括功能与典型使用流程；文档中的响应状态码与错误码表应写入工具 description 末尾
- 需要改造响应为 AI 友好格式时用 `responseTemplate.body` 模板（`{{.字段}}` GJSON 路径）或 `prependBody`/`appendBody` 附加说明；后端非 2xx 时可配 `errorResponseTemplate`
- 互斥约束（违反会加载失败）：`body`/`argsToJsonBody`/`argsToUrlParam`/`argsToFormBody` 四选一；`responseTemplate.body` 与 prepend/appendBody 互斥；显式 `body` 模板会忽略所有 `position: body` 参数
- 字符串值用双引号；长中文描述按 100 列内折行（行尾 `\` 续行）；用户提供了既有配置时沿用其风格
- 模板语法：URL/headers/body 中引用参数用 `{{.args.参数名}}`，引用 `server.config` 用 `{{.config.字段}}`，复杂结构用 `{{toJson .args.xxx}}`

### 步骤 5：校验

生成后建议立即做 YAML 语法校验（可选校验方法之一）：

```bash
python -c "import yaml; d=yaml.safe_load(open(r'<输出文件>',encoding='utf-8')); print(len(d['tools']),'tools ok')"
```

解析失败则修复后重跑，直到通过。本地无 PyYAML（`import yaml` 报 ModuleNotFoundError）时按以下顺序降级：

1. 一次性安装：`pip install pyyaml`（或 `pip3 install pyyaml`），安装后重跑上述命令；命令中的 `python` 若不存在请换 `python3`
2. 换用其他等价校验工具（如 yamllint）
3. 均不可用时，对照 reference.md 的顶层结构与格式规范逐项人工比对，并在交付说明中注明未做机器校验

### 步骤 6：部署到 Higress Console（可选）

触发条件：用户要求将生成的配置部署/配置到 Higress。优先使用随 skill 发布的部署脚本 `scripts/higress_console.py`（Python ≥ 3.7 纯标准库）；完整端点说明与手工 curl 降级路径见 [reference.md](reference.md) 的"部署到 Higress Console（REST API）"章节。

脚本路径说明：`scripts/higress_console.py` 是相对本 skill 根目录的路径，实际执行应使用绝对路径（如 `python "<skill根目录>/scripts/higress_console.py"`）；命令中的 `python` 若不存在请换 `python3`。

部署所需信息按步骤 0 的"部署所需"清单执行：开工前已收集的直接使用，未收集的此时补齐。要点：Console 地址可用脚本 `--console` 或环境变量 `HIGRESS_CONSOLE_URL`（设置写法：bash `export ...`，PowerShell `$env:...`）；密码仅经环境变量 `HIGRESS_CONSOLE_PWD` 或脚本交互输入提供（设置写法同上），严禁写入任何文件，脚本不提供密码命令行参数，避免进入 shell 历史；Higress 网关对外地址（数据面）与 Console 管理面地址、mcp.yaml 内 url 占位主机是三个不同概念，勿混用。

执行序列（优先用脚本，各子命令用法见 reference.md"脚本化部署（推荐）"）：

1. 验证连通与凭据：`check` 子命令（GET /system/info；401 = 凭据错误）
2. 上游服务来源：`mcp put` 默认自动处理——未传 `--service` 时，脚本从 mcp.yaml 的接口地址推导服务来源（主机/端口/协议/类型/名称），先校验（GET /v1/services）已注册则复用，未注册则自动创建（POST /v1/service-sources）；需要指定既有服务时用 `--service "<服务名:端口>"` 覆盖，用 `--no-auto-source` 关闭自动推导（两者二选一）。各工具后端主机不一致、url 含占位主机或推导名称不合法时自动推导会报错，此时改用 `--service` 或先 `service-source add` 自定义创建
3. 同名检查与预览：`mcp put --dry-run` 只打印 payload 不发请求；正式 `mcp put` 时脚本自动 GET 同名检查，已存在则打印新旧工具差异摘要，需 `--yes` 确认覆盖
4. 应用配置：`mcp put`（PUT /v1/mcpServer，type 用 `OPEN_API`，rawConfigurations 为完整 mcp.yaml 文本）
5. 读回验证：脚本在 PUT 成功后自动 GET 比对 rawConfigurations，也可用 `mcp get <name>` 复核
6. 告知用户 MCP 客户端连接地址（两个接入点）：SSE `http://<higress-gateway-ip>/mcp-servers/{name}/sse`、Streamable HTTP `http://<higress-gateway-ip>/mcp-servers/{name}`；提供 `--gateway-base` 时脚本输出完整地址，否则占位提示

脚本不可用时降级为手工 curl（完整序列见 reference.md"手工 curl 方式（降级路径）"）。

错误分支：401 → 重新向用户确认凭据；ValidationException 且提示 Redis → 先在 Console 系统设置中配置 Redis 后重试；services 中服务不存在 → `service-source add`（或指引在 Console 界面创建）后重试；swaggerToMcpConfig 失败 → 降级为手工生成。

## 完成检查清单

- [ ] 开工前已确认全部所需信息（含是否需要部署，见步骤 0），无中途停下等信息

- [ ] server.name 小写连字符、description 概括服务用途
- [ ] 文档中每个接口对应一个 tool，无遗漏接口、无虚构参数
- [ ] 每个参数：name、position、type、required、description 齐全
- [ ] 认证走 `securitySchemes` 透传：server 级定义方案（id、type: apiKey、in: header、name 即 HTTP 头名），每个工具配 `security`（passthrough: true）与 `requestTemplate.security`（同 id），args 中不含认证参数；备选方案见步骤 3 第 4 条
- [ ] args 中不得出现任何 header 参数（`position: header`）：认证/凭证类走 securitySchemes 透传或 server.config 固定凭证，非认证固定 header 走 requestTemplate.headers
- [ ] requestTemplate.method 与文档请求方式一致，url 路径与查询串与文档一致（主机按目标环境配置风格填写，见步骤 3 第 1 条）；path 参数在 url 中保留 `{占位符}`
- [ ] body 传递方式与批量模式（argsToJsonBody 等）无互斥冲突
- [ ] 文档中的错误码/状态码已写入工具 description
- [ ] YAML 语法校验通过（`yaml.safe_load` 或等价工具）
- [ ] （若部署）优先用 `scripts/higress_console.py`（mcp put 含 dry-run/同名确认/读回验证护栏）；PUT 成功且读回的 rawConfigurations 与生成内容一致，已告知客户端连接地址
- [ ] （若部署）Console 密码仅经 `HIGRESS_CONSOLE_PWD` 环境变量或脚本交互输入，未写入任何文件、日志或命令回显
- [ ] 未修改文档中无关的既有文件
