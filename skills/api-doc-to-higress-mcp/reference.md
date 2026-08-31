# mcp.yaml 字段规范与示例

Higress mcp-server 插件（REST-to-MCP）配置字段参考，依据官方文档 https://higress.ai/docs/ai/mcp-server/。

## 顶层结构

```yaml
server:
  description: "<服务用途一句话，中文>"
  name: "<小写连字符服务名，如 my-service-mcp>"
tools:
- args: [...]
  description: "<工具功能说明>"
  name: "<snake_case 工具名，如 my_query_tool>"
  requestTemplate:
    method: "<GET|POST|PUT|DELETE>"
    url: "<完整请求 URL>"
  responseTemplate:
    body: ""
```

说明：标准 Higress 部署中，请求的实际转发目标由 MCP server 关联的上游服务（部署时 services 指定）决定，url 主机通常仅占位，可保留接口文档原值或使用占位；但部分部署形态（如经二级网关转发、认证与主机绑定）可能要求 url 指向特定网关地址——以目标环境既有配置风格为准。

## server 级可选字段

| 字段 | 说明 |
|------|------|
| type | 服务器类型：`rest`（默认，REST-to-MCP）/ `mcp-proxy`（代理后端 MCP 服务，需配 mcpServerURL、transport；需 Higress ≥ 2.1.9，以官方版本说明为准）。本 skill 只处理 rest 场景 |
| config | 服务器级配置对象（如 apiKey），模板中用 `{{.config.字段}}` 引用 |
| securitySchemes | 认证方案定义（推荐默认策略：apiKey 连接级透传），供工具 `security`/`requestTemplate.security` 引用，见"认证与透传"章节 |
| passthroughAuthHeader | 是否透传客户端 Authorization 头，默认 false |

顶层还可配 `allowTools`（工具白名单数组，不配则允许全部工具）。

## args 参数字段

| 字段 | 必填 | 说明 |
|------|------|------|
| name | 是 | 参数名，与接口文档一致 |
| description | 是 | 面向 AI 调用方的说明：格式、枚举对照、示例、默认值、约束 |
| position | 是 | query / path / body / cookie；不指定时受批量模式（argsToXxx）控制。平台层面还存在 header 取值，但本 skill 约定不使用：接口需要的 header 不写入 args，见下方"header 的正确处理方式" |
| type | 是 | string / number / integer / boolean / array / object |
| required | 是 | true / false |
| default | 否 | 默认值；有默认值时在 description 中一并说明 |
| enum | 否 | 枚举取值列表 |
| items | array 必填 | 数组元素定义：`items: {type: string}` 或 object 结构 |
| properties | object 参数 | 嵌套字段定义，每个子字段含 description、type，可再嵌套 |

header 的正确处理方式（本 skill 约定：接口需要的 header 一律不写成 args 参数——无 `position: header` 写法，亦无 `x-header-name` 字段，后者非官方字段勿使用）：

1. 认证/凭证类 → `securitySchemes` 连接级透传（默认，见文末"认证与透传"章节）
2. 网关侧固定凭证 → `server.config` + `requestTemplate.headers` 引用 `{{.config.xxx}}`：

```yaml
server:
  name: "xxx-mcp"
  config:
    apiKey: "your-api-key"   # 凭证放网关侧，不暴露给调用方
tools:
- requestTemplate:
    headers:
    - key: "X-API-Key"
      value: "{{.config.apiKey}}"
```

3. 非认证的固定业务 header → `requestTemplate.headers` 直接写死：

```yaml
requestTemplate:
  headers:
  - key: "X-App-Source"
    value: "mcp-gateway"
```

## 参数传递模式

逐个 `position` 与批量模式可共存：指定了 position 的参数按 position 处理，未指定的受批量选项影响。

四种批量方式互斥（多选会加载失败）：

```yaml
requestTemplate:
  body: |            # 1) 手写模板，最灵活；注意：显式 body 会忽略所有 position: body 参数
    {
      "query": "{{.args.query}}",
      "filters": {{toJson .args.filters}}
    }
  argsToJsonBody: true   # 2) 未指定 position 的参数直接作为 JSON body
  argsToUrlParam: true   # 3) 未指定 position 的参数拼入 URL query（适合纯 GET 接口）
  argsToFormBody: true   # 4) 表单编码 body
```

path 参数：url 中保留 `{参数名}` 占位符，参数设 `position: path`，如：

```yaml
requestTemplate:
  url: "http://<gateway-host>/api/users/{{.args.userId}}"   # 也可写成 /api/users/{userId} + position: path
```

固定请求头（网关侧凭证）：

```yaml
server:
  name: "xxx-mcp"
  config:
    apiKey: "your-api-key"   # 凭证放网关侧，不暴露给调用方
tools:
- requestTemplate:
    headers:
    - key: "Authorization"
      value: "Bearer {{.config.apiKey}}"
```

## 模板语法（GJSON Template，含全部 Sprig 函数）

- 请求侧：`{{.args.参数名}}` 引用工具参数，`{{.config.字段}}` 引用 server.config
- 响应侧：GJSON 路径访问字段，如 `{{.data.list.#.title}}`；支持 `if`/`range` 控制结构与 `toJson`、`default`、`upper`、`b64enc`、`now` 等 Sprig 函数

## 响应与错误模板

```yaml
responseTemplate:
  body: |            # 响应体改造模板（与 prependBody/appendBody 互斥）；空串 "" 表示原样返回
    # 结果：{{.data.title}}
  prependBody: "字段说明：…\n原始响应："   # 保留原响应、前置/追加上下文，三者互斥
  appendBody: "…"
errorResponseTemplate: "请求失败，后端返回：{{.}}"   # 后端状态码 >=300 或 <200 时套用
```

## 嵌套结构写法

数组元素为对象：

```yaml
- description: "过滤条件列表，每个元素为 {\"field\": 限定字段, \"value\": 限定值}"
  items:
    properties:
      field:
        description: "限定字段，如 status、category"
        type: "string"
      value:
        description: "限定值"
        type: "string"
    type: "object"
  name: "filters"
  position: "body"
  required: false
  type: "array"
```

对象参数：

```yaml
- description: "排序方式"
  name: "sort"
  position: "body"
  properties:
    sort_name:
      description: "预置排序名称，如 relevance"
      type: "string"
    sorts:
      description: "排序字段列表"
      items:
        properties:
          by:
            description: "排序字段，如 createdAt、price"
            type: "string"
          order:
            description: "排序方式，默认为 DESC 降序"
            enum:
            - "ASC"
            - "DESC"
            type: "string"
        type: "object"
      type: "array"
  required: false
  type: "object"
```

## 描述撰写规范

- 参数 description：写取值格式与示例。枚举/对照类信息内联，如：`资源类型前缀：book（图书）、video（视频）…；如 "book_10001"`
- 默认值参数：`页大小，默认为 20，不能超过 100`
- 时效/约束参数：`签名（由 API 密钥与请求参数计算），5 分钟内有效，过期将返回 signatureExpired 错误`
- 工具 description：功能 + 前置依赖（如需先调用列表接口获取 id）+ 状态码 + 错误码表，一段写完

## 格式规范

- 字符串一律双引号；字符串内的引号用 `\"` 转义
- 长描述折行：行尾加 `\` 换行续写，续行缩进对齐（用户提供了既有配置时参照其风格）
- args 内字段按 description → name → position → required → type 排列

## 完整示例 1：GET + query 参数（默认策略：securitySchemes 透传）

```yaml
server:
  description: "用户信息查询相关接口"
  name: "my-service-mcp"
  securitySchemes:
  - id: "UpstreamApiKey"     # 认证方案 id，工具处引用
    type: "apiKey"
    in: "header"
    name: "X-API-Key"        # HTTP 头名，即客户端连接 headers 中的键
tools:
- args:
  - description: "搜索关键词，支持用户名/昵称模糊匹配，如 \"alex\""
    name: "keyword"
    position: "query"
    required: true
    type: "string"
  - description: "页码，从 1 开始，默认为 1"
    name: "page"
    position: "query"
    required: false
    type: "integer"
  - description: "页大小，默认为 20，不能超过 100"
    name: "pageSize"
    position: "query"
    required: false
    type: "integer"
  description: "按关键词搜索用户，返回匹配的用户分页列表；成功返回状态码 200 及列表 JSON，关键词为空返回\
    \ 400；错误码：missingKeyword（关键词为空）、rateLimitExceeded（触发限流）……"
  name: "my_query_tool"
  security:                  # 客户端 → 网关：提取连接级凭证
    id: "UpstreamApiKey"
    passthrough: true
  requestTemplate:
    security:                # 网关 → 后端：使用提取到的凭证
      id: "UpstreamApiKey"
    method: "GET"
    url: "https://api.example.com/v1/users"
  responseTemplate:
    body: ""
```

## 完整示例 2：POST + body 参数 + 固定请求头注入（server.config + requestTemplate.headers；tools 数组元素节选）

demo 接口要求固定业务头 `X-Request-Source`（非认证）；header 一律不进 args，改由 requestTemplate.headers 注入：

```yaml
- args:
  - description: "订单类型，如 retail（零售订单）、wholesale（批发订单）"
    name: "orderType"
    position: "body"
    required: true
    type: "string"
  - description: "订单号，格式为大写字母 + 日期 + 序号，如 \"ORD20260826001\""
    name: "orderId"
    position: "body"
    required: true
    type: "string"
  - description: "返回字段列表，可为空"
    items:
      type: "string"
    name: "returned_fields"
    position: "body"
    required: false
    type: "array"
  description: "根据订单类型和订单号获取单笔订单的详细信息（金额、状态、物流信息）"
  name: "order_get"
  requestTemplate:
    headers:
    - key: "X-Request-Source"
      value: "mcp-gateway"
    method: "POST"
    url: "https://api.example.com/v1/orders/get"
  responseTemplate:
    body: ""
```

## 认证与透传（推荐默认策略）

MCP 客户端在 SSE 连接 headers 中携带凭证（如 `X-API-Key`），Higress 提取后透传给后端，args 中不出现认证参数：

```yaml
server:
  name: "xxx-mcp"
  securitySchemes:
  - id: "UpstreamApiKey"     # 方案 id，工具处引用
    type: "apiKey"
    in: "header"             # 凭证位置：header 或 query
    name: "X-API-Key"        # HTTP 头名，即客户端连接 headers 中的键
tools:
- name: "xxx_tool"
  security:                  # 客户端 → 网关：提取连接级凭证
    id: "UpstreamApiKey"
    passthrough: true        # 关键：凭证透传给后端
  requestTemplate:
    security:                # 网关 → 后端：使用提取到的凭证
      id: "UpstreamApiKey"
    method: "GET"
    url: "https://api.example.com/v1/xxx"
```

客户端连接配置示例（JSON，SSE 接入点；Streamable HTTP 客户端把 url 改为不带 `/sse` 后缀的地址即可，见下方接入点规则）：

```json
{
  "key": "my-service",
  "transport": "sse",
  "url": "http://<higress-gateway-ip>/mcp-servers/my-service-mcp/sse",
  "headers": { "X-API-Key": "<your-api-key>" }
}
```

接入点规则（部署成功后 Higress 自动暴露，两个并存）：

- SSE：`http://<higress-gateway-ip>/mcp-servers/{mcp-name}/sse`
- Streamable HTTP：`http://<higress-gateway-ip>/mcp-servers/{mcp-name}`（无 /mcp 后缀）

备选认证方式（按需使用）：

1. 网关侧固定凭证：`server.config` + `requestTemplate.headers` 引用 `{{.config.xxx}}`（见"header 的正确处理方式"与"固定请求头"章节）
2. 透传客户端 Authorization 头：`server.passthroughAuthHeader: true`（仅作用于 Authorization 头，全局生效）
3. 凭证类 header 禁止写成 args 参数（`position: header`）由调用方逐次传入

## 进阶：securitySchemes 完整能力（按需使用）

`securitySchemes` 还支持 http basic/bearer 类型、`defaultCredential` 网关侧默认凭证、`requestTemplate.security.credential` 覆盖默认值，适合后端需固定凭证、多租户不同凭证等场景（`defaultCredential` 与 `credential` 需 Higress ≥ 2.1.9，以官方版本说明为准）：

```yaml
server:
  name: "xxx-mcp"
  securitySchemes:
  - id: "ClientBearer"
    type: "http"
    scheme: "bearer"
  - id: "BackendApiKey"
    type: "apiKey"
    in: "header"
    name: "X-API-Key"
    defaultCredential: "the-key"
tools:
- name: "get_xxx"
  security:                   # 客户端 → 网关认证；passthrough: true 时提取客户端凭证透传
    id: "ClientBearer"
    passthrough: true
  requestTemplate:
    security:                 # 网关 → 后端认证；credential 可覆盖 defaultCredential
      id: "BackendApiKey"
    url: "http://<gateway-host>/api/items/{{.args.itemId}}"
    method: "GET"
```

适用场景：后端需固定凭证、客户端凭证需透传给后端、多租户不同凭证。

## 部署到 Higress Console（REST API）

生成的 mcp.yaml 无需手工粘贴到控制台，可通过 Console REST API 直接应用。用户需提供 Console 地址（管理面）、账号密码与网关对外地址（数据面，用于拼出 MCP 客户端连接地址——它与 Console 管理面地址、mcp.yaml 内 url 占位主机是三个不同概念）；上游服务信息可选，不提供时脚本 `mcp put` 按 mcp.yaml 接口地址自动推导注册。端点定义以官方 Console API 文档为准：https://higress.ai/swagger。

### 前置条件（部署前逐项确认）

1. Higress 版本 ≥ 2.1.0（MCP Server 功能要求）；`defaultCredential`、`requestTemplate.security.credential`、`mcp-proxy` 等进阶能力需 ≥ 2.1.9（以官方版本说明为准）
2. Console 已配置 Redis：PUT /v1/mcpServer 依赖 Redis，未配置时报 ValidationException，需先在 Console 系统设置中配置 Redis 再重试
3. 上游服务：上游服务指 PUT /v1/mcpServer 请求体 `services[].name` 指定的服务（而非 requestTemplate.url 的主机）。用脚本部署时 `mcp put` 默认自动处理（从 mcp.yaml 接口地址推导，先校验是否已注册、未注册则自动创建服务来源）；手工 curl 时则需已配置为 Higress 服务来源，可通过 `GET /v1/services` 确认，不存在时先创建服务来源（见"补充：创建服务来源"小节）
4. Console API 可达：地址形如 `http://<console-host>:<port>`

### 脚本化部署（推荐）

随 skill 发布的 `scripts/higress_console.py`（Python ≥ 3.7 纯标准库，Windows/Mac/Linux 通用）封装了本章全部 Console API 调用，优先使用。

脚本路径说明：本章示例中的 `scripts/higress_console.py` 是相对本 skill 根目录的路径，实际执行应使用绝对路径（如 `python "<skill根目录>/scripts/higress_console.py"`）；命令中的 `python` 若不存在请换 `python3`。

准备（建议任务开始前备齐：部署所需信息宜在开工前一次性向用户收齐，见 SKILL.md 步骤 0，避免中途停下等信息；会话内执行，密码严禁写入任何文件；脚本不提供密码命令行参数，未设环境变量时会交互式询问且不回显）：

```bash
# bash（macOS/Linux）
export HIGRESS_CONSOLE_URL="http://<console-host>:<port>"
export HIGRESS_CONSOLE_PWD="<password>"
```

```powershell
# PowerShell（Windows）
$env:HIGRESS_CONSOLE_URL="http://<console-host>:<port>"
$env:HIGRESS_CONSOLE_PWD="<password>"
```

子命令清单：

| 命令 | 作用 |
|------|------|
| check | 验证 Console 地址与凭据（GET /system/info；401 = 凭据错误） |
| services | 列出已注册服务（GET /v1/services，名称+端口表格） |
| service-source add | 创建服务来源（POST /v1/service-sources；支持 --json-file 传完整请求体；名称仅支持字母/数字/短划线，禁点号） |
| service-source update | 修改服务来源（PUT /v1/service-sources/{name}；危险操作，需 --confirm，会直接影响依赖该服务的线上路由，见"危险操作规则"） |
| mcp list | 列出全部 MCP server（GET /v1/mcpServer） |
| mcp get <name> | 查看详情与工具名摘要（--raw 输出 rawConfigurations 全文） |
| mcp put | 部署/更新 MCP server（核心命令，见下） |
| mcp delete <name> | 删除（必须 --confirm，见"危险操作规则"） |
| swagger-to-mcp | OpenAPI/Swagger JSON 转 mcp.yaml 初稿（失败时降级提示手工编写） |

典型序列（与本章流程一一对应，占位符版）：

```bash
python scripts/higress_console.py check
# mcp put 默认自动处理上游服务来源（从 mcp.yaml 接口地址推导，先校验、未注册则自动注册），可省略 services 与 --service：
python scripts/higress_console.py mcp put --file my-service-mcp.yaml --name my-service-mcp --dry-run
python scripts/higress_console.py mcp put --file my-service-mcp.yaml --name my-service-mcp --gateway-base "http://<gateway-host>:<port>" --yes
python scripts/higress_console.py mcp get my-service-mcp
# 需指定既有服务、或自动推导失败（各工具后端主机不一致 / url 含占位主机 / 推导名称不合法）时，改用显式 --service：
python scripts/higress_console.py services
# 服务不存在时可先手工创建（static 类型最小参数，字段以官方文档为准）：
python scripts/higress_console.py service-source add --name my-upstream-service --type static --domain "<后端IP>:<端口>"
python scripts/higress_console.py mcp put --file my-service-mcp.yaml --name my-service-mcp --service "<已注册的服务名>:8080" --yes
```

说明：

- `mcp put --dry-run`：只打印将要提交的 JSON payload（rawConfigurations 超长时截断显示），不发送任何请求，用于预览与验证；此模式不需要 Console 地址与密码；未传 `--service` 时同样会打印自动推导结果（主机/端口/协议/来源类型/推导名称，以及将复用或自动创建）
- `mcp put` 默认自动服务来源：未传 `--service` 时，从 mcp.yaml 各工具 `requestTemplate.url` 推导服务来源——主机为 IP → static（domain=ip:port），为域名 → dns（domain 不带端口、端口独立）；端口取 URL 显式端口，否则 https→443、http→80；协议 https→HTTPS、http→HTTP；来源名称 = 域名点号换短划线（如 api-example-com）。推导后先校验（GET /v1/services 宽松匹配：服务名等于推导名、带 .dns/.static 类型后缀、或域名相同，命中即复用）；未注册则自动创建（POST /v1/service-sources，新增写操作、无需 --confirm）并复核取回实际服务名:端口用于 PUT；各工具后端主机不一致、url 含模板变量/占位主机、或推导名称不合法时报错，要求改用 `--service` 或统一接口地址；用 `--no-auto-source` 可关闭自动推导（此时必须传 `--service`，二者二选一）
- `mcp put`（不带 --dry-run，显式 `--service` 时）：自动执行上游服务注册预检（GET /v1/services 校验 --service 的名称:端口，未命中时警告，未加 --yes 则拒绝继续）→ 同名存在性检查（已存在时打印新旧工具差异摘要，需 `--yes` 确认覆盖）→ PUT → GET 读回验证一致性 → 输出 SSE 与 Streamable HTTP 两个客户端连接地址（提供 `--gateway-base` 时输出完整地址，否则占位提示，网关地址脚本无法自动得知，以实际环境为准）
- `mcp put` 常用可选参数：`--service "<服务名:端口>"`（显式指定上游服务，优先级最高，跳过自动推导）、`--no-auto-source`（关闭自动推导/注册，与 --service 二选一）、`--description "<描述>"`（MCP server 描述）、`--domains "<域名1,域名2>"`（生效域名，逗号分隔，默认不限）、`--gateway-base "http://<gateway-host>:<port>"`（Higress 网关对外地址，提供时输出完整的 SSE 与 Streamable HTTP 两个客户端连接地址）
- `--service` 的服务名与端口以 `services` 命令显示为准；static 服务来源创建后，实际服务名可能与来源名不同，务必先 services 复核
- service-source 的 --type 支持 nacos/nacos2/nacos3/zookeeper/consul/eureka/static/dns；脚本会本地预校验：名称仅支持字母/数字/短划线（不支持点号）、static 只认 IP（ip:port）、dns 填域名且 --port 必传（1-65535）；--protocol 可选 HTTP/HTTPS/gRPC/gRPCS（不传即"未指定"）；static 之外的其他类型字段各异，拿不准时用 --json-file 直接传完整请求体，字段以官方 Console API 文档为准

### 认证方式（二选一，推荐 Basic Auth；脚本已内置 Basic Auth）

1. HTTP Basic Auth：每个请求带 `-u "admin:$HIGRESS_CONSOLE_PWD"`（即 Authorization: Basic 头；密码经环境变量注入，见下方 curl 序列），无需先登录，最简单
2. Session 方式：`POST /session/login`，请求体 `{"username":"admin","password":"<password>","autoLogin":false}`，成功后携带响应 Set-Cookie 下发的 `_hi_sess` Cookie 发起后续请求；登出用 `GET /session/logout`

所有端点的响应统一包装为 `{success, message, data}`。

### 核心端点

| 端点 | 方法 | 用途 |
|------|------|------|
| /system/info | GET | 验证连通与认证（401 = 凭据错误） |
| /v1/services | GET | 查询已注册服务（部署前确认上游服务存在） |
| /v1/mcpServer | PUT | 创建/更新 MCP server（按 name 幂等） |
| /v1/mcpServer/{name} | GET | 读回验证（比对 rawConfigurations） |
| /v1/mcpServer/{name} | DELETE | 删除 MCP server（危险操作，须遵守"危险操作规则"） |
| /v1/mcpServer/swaggerToMcpConfig | POST | 可选：OpenAPI/Swagger 文档转 mcp.yaml 初稿 |
| /v1/service-sources | POST | 创建服务来源（见"补充：创建服务来源"） |

PUT /v1/mcpServer 请求体 schema：

```json
{
  "name": "my-service-mcp",
  "description": "服务描述",
  "type": "OPEN_API",
  "domains": [],
  "services": [{"name": "<已注册的服务名>", "port": 8080, "version": "1.0", "weight": 100}],
  "rawConfigurations": "<完整 mcp.yaml 文本，作为 JSON 字符串>"
}
```

要点：

- type 固定用 `OPEN_API`
- services 必填，其中 name 必须是网关已注册的服务
- rawConfigurations 非空且包含 `tools:` 时插件自动启用
- 后端自动创建路由 `mcp-server-{name}`（路径前缀 `/mcp-servers/{name}`）并挂载 mcp-server 插件，无需手工建路由

### 手工 curl 方式（降级路径，占位符版）

脚本不可用时的降级方式，流程语义与"脚本化部署"一致：

实操提示：

- rawConfigurations 是长 YAML 字符串嵌入 JSON，建议用 `jq -Rs` 或 Python `json.dumps(open(...).read())` 生成请求体，避免手工转义
- 密码经环境变量注入：先在会话内执行 `export HIGRESS_CONSOLE_PWD='<password>'`（PowerShell 用 `$env:HIGRESS_CONSOLE_PWD='<password>'`；严禁写入任何文件）；以下命令中 URL 与变量统一加双引号，避免 `<port>` 等占位符被 shell 解析为重定向

1. 验证连通与凭据（401 = 凭据错误，重新向用户确认）：

```bash
curl -s -u "admin:$HIGRESS_CONSOLE_PWD" "http://<console-host>:<port>/system/info"
```

2. 确认上游服务已注册（在返回的 data 列表中找到 services 要用的服务名与端口）：

```bash
curl -s -u "admin:$HIGRESS_CONSOLE_PWD" "http://<console-host>:<port>/v1/services"
```

3. 检查同名 MCP server 是否已存在（已存在时向用户展示差异——至少原有工具名/数量 vs 新配置——明确确认覆盖后再进入下一步）：

```bash
curl -s -u "admin:$HIGRESS_CONSOLE_PWD" "http://<console-host>:<port>/v1/mcpServer/my-service-mcp"
```

4. 生成请求体并应用（幂等，name 相同即更新）：

```bash
jq -Rs '{name: "my-service-mcp", description: "服务描述", type: "OPEN_API", domains: [], services: [{name: "<已注册的服务名>", port: 8080, version: "1.0", weight: 100}], rawConfigurations: .}' my-service-mcp.yaml > payload.json
curl -s -u "admin:$HIGRESS_CONSOLE_PWD" -H "Content-Type: application/json" -X PUT -d @payload.json "http://<console-host>:<port>/v1/mcpServer"
```

Python 等价写法（无 jq 时）：

```bash
python -c "import json; print(json.dumps({'name':'my-service-mcp','description':'服务描述','type':'OPEN_API','domains':[],'services':[{'name':'<已注册的服务名>','port':8080,'version':'1.0','weight':100}],'rawConfigurations':open('my-service-mcp.yaml',encoding='utf-8').read()}))" > payload.json
```

5. 读回验证（比对 data 中 rawConfigurations 与生成内容一致）：

```bash
curl -s -u "admin:$HIGRESS_CONSOLE_PWD" "http://<console-host>:<port>/v1/mcpServer/my-service-mcp"
```

6. 告知用户 MCP 客户端连接地址（两个接入点）：SSE `http://<higress-gateway-ip>/mcp-servers/my-service-mcp/sse`、Streamable HTTP `http://<higress-gateway-ip>/mcp-servers/my-service-mcp`

### 常见错误与处理

| 现象 | 原因与处理 |
|------|------------|
| 401 | 凭据错误，重新向用户确认账号密码 |
| ValidationException（提示 Redis） | Console 未配置 Redis，先在系统设置中配置后重试 |
| 提示服务不存在 | services 中的服务未注册，先创建服务来源（见"补充：创建服务来源"）再 PUT |
| swaggerToMcpConfig 调用失败 | 该能力依赖 Console 镜像内置脚本，可能不可用，降级为手工生成 |
| 查询不存在的 MCP server 返回 502 | 部分 Console 版本对不存在的 mcpServer 名字返回 502 而非 404；脚本已兼容（404 与 502 都视为不存在）；手工 curl 时需同样将 502 视为不存在 |

### 补充：创建服务来源（POST /v1/service-sources）

`mcp put` 默认会自动完成本节操作（从接口地址推导 → 校验是否已注册 → 未注册则自动创建）；手工创建仅在需要自定义（自定义名称、类型或字段）时使用。命名与类型规则（Console 创建表单实测校验）：

- **名称**：仅支持大小写字母、数字与短划线（-），以字母或数字开头、不以短划线结尾，长度不超过 63 字符，**不支持点号**（如 `my.service` 会被拒）
- **static 类型**：域名列表只认 IP，地址写在 domain 字段（ip:port 格式，多个逗号分隔），port 固定填 80
- **dns 类型**：域名列表填域名（不带端口），端口用独立的"服务端口"字段（1-65535）
- **服务协议（protocol）**：未指定/HTTP/HTTPS/gRPC/gRPCS；脚本 --protocol 不传则不提交该字段（即"未指定"）
- 兼容性：部分 Console 版本对不存在的 mcpServer 名字返回 502 而非 404，脚本已兼容

static 类型最小请求体（真实字段依据官方 openapi.json）：

```json
{
  "name": "my-upstream-service",
  "type": "static",
  "domain": "<后端IP>:<端口>",
  "port": 80,
  "protocol": "http"
}
```

```bash
curl -s -u "admin:$HIGRESS_CONSOLE_PWD" -H "Content-Type: application/json" -X POST -d '{"name":"my-upstream-service","type":"static","domain":"<后端IP>:<端口>","port":80,"protocol":"http"}' "http://<console-host>:<port>/v1/service-sources"
```

dns 类型示例（域名不带端口，端口走独立字段）：

```json
{
  "name": "my-dns-source",
  "type": "dns",
  "domain": "backend.example.com",
  "port": 8080,
  "protocol": "http"
}
```

说明：type 还支持 nacos/nacos2/nacos3/zookeeper/consul/eureka，字段各异；更新走 PUT /v1/service-sources/{name} 且需 version 字段；完整字段以官方 Console API 文档为准：https://higress.ai/swagger。创建后回到 `GET /v1/services` 确认实际服务名（static 来源生成的服务名可能与来源名不同，以列表显示为准）再继续 PUT；不便使用 API 时，也可指引用户在 Console 界面完成服务来源创建后重试。脚本方式：

```bash
# static（名称禁点号；地址只认 IP）
python scripts/higress_console.py service-source add --name my-upstream-service --type static --domain "<后端IP>:<端口>"
# dns（域名不带端口，--port 必传 1-65535；--protocol 可选 HTTP/HTTPS/gRPC/gRPCS）
python scripts/higress_console.py service-source add --name my-dns-source --type dns --domain "backend.example.com" --port 8080 --protocol HTTP
```

### 可选：Swagger 转 MCP 初稿

用户提供的是 OpenAPI/Swagger 文档时，可先调 `POST /v1/mcpServer/swaggerToMcpConfig`，请求体 `{"content": "<OpenAPI/Swagger JSON 字符串>"}`，返回 `{data: "<mcp yaml 字符串>"}`，得到初稿后再按本规范精修。

### 危险操作规则（必须遵守）

DELETE /v1/mcpServer/{name}：

- 仅当用户明确、具体地要求删除某个 MCP server 时才执行，模糊表述不算
- 执行前先 `GET /v1/mcpServer/{name}` 读回，向用户复述目标 name 与影响面：关联路由（`mcp-server-{name}`）与 mcp-server 插件配置一并删除，线上 MCP 客户端立即不可用
- 获得用户确认后才调用 DELETE；脚本方式为 `python scripts/higress_console.py mcp delete <name> --confirm`（必须显式 --confirm，执行前脚本会先读回并打印上述影响面）
- 误删可通过重新 PUT 同名配置恢复

PUT /v1/service-sources/{name}（service-source update）：

- update 是写操作，会直接影响依赖该服务来源的线上路由与服务解析，仅当用户明确要求修改服务来源时才执行
- 执行前先读回现有配置（GET /v1/service-sources/{name}，端点不支持时跳过读回）并向用户复述现有配置与影响面，获得确认后再执行；拿不准字段时用 --json-file 传完整请求体（官方 schema 要求携带 version 字段）
- 脚本方式为 `python scripts/higress_console.py service-source update ... --confirm`（必须显式 --confirm，执行前脚本会先读回并打印影响面，无 --confirm 拒绝执行）

### 凭据安全规则（必须遵守）

- 账号密码只在会话内向用户索取，仅用于当前 curl/API 调用
- 严禁将密码写入任何文件（包括生成的 yaml、临时脚本、日志留存）；实际执行时经会话内环境变量注入（bash：`export HIGRESS_CONSOLE_PWD='<password>'`；PowerShell：`$env:HIGRESS_CONSOLE_PWD='<password>'`）
- 展示调用命令时密码一律用占位符 `<password>`（或环境变量 `$HIGRESS_CONSOLE_PWD`），不回显真实密码
- curl 命令中 URL 与含占位符的变量统一加双引号，避免 `<port>` 等被 shell 解析为重定向
