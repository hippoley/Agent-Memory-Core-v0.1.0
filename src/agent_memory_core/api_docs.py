"""Developer-facing API documentation: request purpose, steps, examples and tags.

Each operation documents its purpose, concrete calling steps, and a runnable
example. Descriptions should name the caller only when the caller affects
authorization or request behavior.

Call guides are injected into OpenAPI. Tests check that every route has a purpose, calling steps, and an example. Add a guide when adding a route.

Keys are ``(METHOD, path_template)`` exactly as FastAPI registers them.
"""
from __future__ import annotations

from dataclasses import dataclass, field

SERVICE_DESCRIPTION = """\
AMC Extended HTTP API。运行时接口定义由 `/openapi.json` 提供，完整调用说明见 `/docs`。

## 认证

除 `GET /v1/health` 外，接口要求 `Authorization: Bearer <credential>`。兼容部署使用 `MEMORY_API_KEY`；身份部署可使用 Session 或带作用域的 API Credential。身份部署按 `X-Memory-Tenant` 选择已加入的租户。租户归属由服务端认证上下文确定，请求体不能覆盖。

## 数据约定与错误码

- `valid_from` / `valid_to` 表示事实有效时间；`recorded_at` 表示系统记录时间。时间戳必须包含时区。
- `DELETE` 对记忆执行软删除并保留审计记录；它不会删除对象存储中的证据文件。
- `401/403` 表示凭据无效或权限不足；`404` 表示当前租户下找不到资源；`409` 表示状态或幂等冲突；`422` 表示请求校验失败。
- `503` 表示所需适配器或可选能力不可用。先检查 `/v1/capabilities`。
- `POST /v1/memories/process` 返回 `CREATED`、`DUPLICATE`、`SUPERSEDES`、`CONTRADICTION` 或 `MERGED` 之一。
"""

TAG_METADATA = [
    {"name": "系统",
     "description": "进程健康、数据库就绪与实例能力查询。"},
    {"name": "身份与租户",
     "description": "OIDC 登录、Session、租户成员关系及 API Credential 的签发和撤销。"},
    {"name": "记忆",
     "description": "记忆写入、列表、主体查询、软删除和谓词基数策略。"},
    {"name": "检索",
     "description": "混合检索、查询向量和候选重排。响应列出实际使用及降级的通道。"},
    {"name": "知识图谱",
     "description": "实体、别名和实体关系的写入与查询；AGE 图投影按能力配置启用。"},
    {"name": "证据对象",
     "description": "证据对象上传和下载。对象以内容 SHA-256 寻址。"},
    {"name": "设备观测",
     "description": "设备观测的幂等写入、事件时间查询和区间聚合。"},
    {"name": "事件与 Webhook",
     "description": "事件分页、SSE 订阅、Webhook 配置及失败投递重放。"},
    {"name": "工作流",
     "description": "Temporal 记忆校验工作流的创建、状态查询、暂停、恢复和取消。"},
    {"name": "持久化任务",
     "description": "持久化任务、Worker 租约、版本化检查点和状态更新。"},
    {"name": "上下文交接",
     "description": "上下文快照与交接记录的创建、校验和接收。"},
]


@dataclass(frozen=True)
class CallGuide:
    """Purpose, constraints, and a request example for one route."""

    purpose: str
    steps: tuple[str, ...] = field(default_factory=tuple)
    example: str = ""

    def as_dict(self) -> dict:
        return {
            "purpose": self.purpose,
            "steps": list(self.steps),
            "example": self.example,
        }

    def markdown(self) -> str:
        lines = [f"**用途：** {self.purpose}"]
        if self.steps:
            lines += ["", "**调用要点：**"]
            for index, step in enumerate(self.steps, start=1):
                lines.append(f"{index}. {step}")
        if self.example:
            lines += ["", "**请求示例：**", "", "```bash", self.example.strip(), "```"]
        return "\n".join(lines)


CURL = 'curl -s -H "Authorization: Bearer $MEMORY_API_KEY" -H "Content-Type: application/json"'

CALL_GUIDES: dict[tuple[str, str], CallGuide] = {
    ("POST", "/v1/context/prepare"): CallGuide(
        purpose="根据 task_id、主体 ID 列表和 token_budget 生成带来源的上下文包",
        steps=("提供存在的 task UUID、1–20 个主体 ID 和 256–8192 的 token_budget。",
               "返回版本化事实、来源、任务检查点和未决副作用，显式列出任何省略的事实 ID。",
               "超过预算、任务不属于当前租户或必需内容无法容纳时拒绝成功。"),
        example=CURL + """ -d '{"task_id":"<uuid>","subject_ids":["supplier-a"],"token_budget":4096}' $API/v1/context/prepare""",
    ),
    ("POST", "/v1/handoffs"): CallGuide(
        purpose="保存上下文快照及哈希，供目标 Agent 校验",
        steps=("使用当前租户的公开任务与事实读路径生成 Context Pack。",
               "保存不可变 JSON 与 SHA-256；source_agent/target_agent 是描述标签而非独立授权身份。",
               "快照保留未决副作用，不能据此认定副作用已执行。"),
        example=CURL + """ -d '{"task_id":"<uuid>","subject_ids":["supplier-a"],"token_budget":4096,"source_agent":"A","target_agent":"B"}' $API/v1/handoffs""",
    ),
    ("POST", "/v1/handoffs/{handoff_id}/accept"): CallGuide(
        purpose="检查交接快照、任务状态和事实版本；不执行外部副作用",
        steps=("必须通过当前租户权限验证；其他租户的收据返回 404。",
               "在同一数据库事务检查快照哈希、Task checkpoint、事实版本和未决副作用。",
               "冲突返回 409；接受不会触发外部执行，重复接受具有幂等语义。"),
        example=CURL + """ -d '{"target_agent":"B"}' $API/v1/handoffs/<uuid>/accept""",
    ),

    # --------------------------------------------------------------- Identity
    ("GET", "/v1/auth/oidc/login"): CallGuide(
        purpose="启动 OIDC Authorization Code + PKCE 登录",
        steps=("服务端从固定的 MEMORY_OIDC_ISSUER 获取 Discovery 元数据。",
               "浏览器被重定向到授权端点，使用 Authorization Code + PKCE S256。",
               "事务 Cookie 为 HttpOnly、签名保护且最多存活 10 分钟。"),
        example='打开 $API/v1/auth/oidc/login',
    ),
    ("GET", "/v1/auth/oidc/callback"): CallGuide(
        purpose="验证 OIDC 回调并创建或恢复登录 Session",
        steps=("服务端校验签名、Issuer、Audience、Expiry、Nonce 与 State。",
               "账号关联只使用 issuer + subject，不使用未经验证的 Email 自动合并账号。",
               "仅在 MEMORY_OIDC_ALLOW_SIGNUP=1 时允许新身份注册；新工作区与 Session 在同一数据库事务内创建。",
               "Session 使用 HttpOnly Cookie，CSRF Token 单独设置；登录后进入 Observatory。"),
        example='由身份提供商回调 $API/v1/auth/oidc/callback',
    ),
    ("GET", "/v1/identity/tenants"): CallGuide(
        purpose="列出当前 Session 可访问的租户和成员角色",
        steps=("只返回当前有效 Session 的 active Membership。",
               "已撤销、暂停的 Membership 和租户不会出现在列表中。",
               "API Credential 只返回它绑定的单个租户。"),
        example='curl -H "Authorization: Bearer $SESSION" $API/v1/identity/tenants',
    ),
    ("POST", "/v1/identity/tenants"): CallGuide(
        purpose="创建租户并授予当前 Principal Owner 角色",
        steps=("仅浏览器 Session 可以创建工作区；Legacy Key 和 API Credential 不可调用。",
               "新 Tenant 与 Owner Membership 在控制面事务中创建。",
               "服务端设置当前浏览器的工作区 Cookie；后续请求仍逐次验证 Membership。"),
        example='curl -X POST -H "X-Memory-Tenant: $TENANT" -H "X-CSRF-Token: $CSRF" -H "Content-Type: application/json" -b cookies.txt -d \'{"display_name":"Research"}\' $API/v1/identity/tenants',
    ),
    ("POST", "/v1/identity/select-tenant"): CallGuide(
        purpose="将当前 Session 切换到指定租户",
        steps=("仅浏览器 Session 可以切换；每个写请求必须通过 CSRF 校验。",
               "目标 Tenant 必须存在于该 Session 的 active Membership 列表中。",
               "切换成功后服务端更新工作区 Cookie；伪造或已撤销的 Membership 返回 403。"),
        example='curl -X POST -H "X-Memory-Tenant: $CURRENT_TENANT" -H "X-CSRF-Token: $CSRF" -H "Content-Type: application/json" -b cookies.txt -d \'{"tenant_id":"$TARGET_TENANT"}\' $API/v1/identity/select-tenant',
    ),
    ("POST", "/v1/identity/api-credentials"): CallGuide(
        purpose="为指定租户签发带作用域的 API Credential",
        steps=("仅 Owner/Admin Session 可签发 Credential；Credential 不能签发其他 Credential。",
               "支持 memory:read、memory:write、memory:* 与专用 tasks:execute；Worker 权限必须显式签发。默认 90 天有效。",
               "secret 只在创建响应中返回一次，服务端只保存哈希；使用时携带 X-Memory-Tenant。"),
        example='curl -X POST -b cookies.txt -H "X-Memory-Tenant: $TENANT" -H "X-CSRF-Token: $CSRF" -H "Content-Type: application/json" -d \'{"name":"my-agent","scopes":["memory:read","memory:write"]}\' $API/v1/identity/api-credentials',
    ),
    ("DELETE", "/v1/identity/api-credentials/{credential_id}"): CallGuide(
        purpose="撤销当前 Principal 签发的 API Credential",
        steps=("必须使用有效的浏览器 Session，不能用 API Credential 自行撤权。",
               "只能撤销当前 Principal 签发的 Credential；不存在返回 404。",
               "下次请求和后台执行会重新校验凭据状态。"),
        example='curl -X DELETE -b cookies.txt -H "X-Memory-Tenant: $TENANT" -H "X-CSRF-Token: $CSRF" $API/v1/identity/api-credentials/<uuid>',
    ),
    ("GET", "/v1/identity/me"): CallGuide(
        purpose="查询当前凭据对应的 Principal、租户和角色",
        steps=("每次请求都重新检查 Session/API Credential 与当前 Membership。",
               "租户通过 X-Memory-Tenant 选择，必须是该 Principal 当前加入的租户。",
               "兼容旧 Bearer Key 时返回 legacy 身份，不伪装成多用户 Principal。"),
        example='curl -H "Authorization: Bearer $SESSION" -H "X-Memory-Tenant: $TENANT" $API/v1/identity/me',
    ),
    ("POST", "/v1/auth/logout"): CallGuide(
        purpose="注销并撤销当前 Session",
        steps=("Session 通过服务端存储的 Token Hash 定位并撤销。",
               "Cookie 模式的写请求必须提供匹配的 CSRF Cookie 与 X-CSRF-Token。",
               "该接口不撤销独立签发的 API Credential。"),
        example='curl -X POST -H "Authorization: Bearer $SESSION" -H "X-Memory-Tenant: $TENANT" $API/v1/auth/logout',
    ),
    # ---------------------------------------------------------------- System
    ("GET", "/v1/health"): CallGuide(
        purpose="检查 API 进程是否存活",
        steps=("只探进程，不碰数据库；它返回 200 不代表依赖就绪。",
               "检查数据库是否能够处理请求时调用 `/v1/ready`。"),
        example="curl -s $API/v1/health",
    ),
    ("GET", "/v1/ready"): CallGuide(
        purpose="检查 PostgreSQL 连接和查询能力",
        steps=("探针只验证规范库，不验证 AGE、向量模型、对象存储或 Temporal。",
               "返回 503 时看服务日志中的 DSN/连接池错误，而不是重启进程。"),
        example=CURL + " $API/v1/ready",
    ),
    ("GET", "/v1/capabilities"): CallGuide(
        purpose="查询当前实例启用的能力和适配器",
        steps=("读取 `capabilities[]`，按 `name` 建索引。",
               "`memory.extraction.reason` 返回当前抽取服务标识；客户端可将该值用于状态展示。",
               "能力是部署态，不是租户态；多租户共享同一份。"),
        example=CURL + " $API/v1/capabilities",
    ),
    ("GET", "/v1/evaluation/search-config"): CallGuide(
        purpose="查询当前生效的隔离评估检索配置",
        steps=("必须带有效的 Bearer 凭据；租户由服务端授权决定。",
               "响应包含 aliases_enabled、alias_count 与规范化映射的 SHA-256，不直接泄露映射内容。",
               "搜索适配器不能证明有效映射时返回 409；未启用搜索时返回 503。",
               "在同一实例上更换别名应产生不同哈希，评测报告必须保存该哈希。"),
        example=CURL + " $API/v1/evaluation/search-config",
    ),
    # ---------------------------------------------------------------- Memory
    ("POST", "/v1/memories"): CallGuide(
        purpose="创建一条包含主体、谓词、值和来源的记忆",
        steps=("`valid_from` 必须是带时区的 ISO-8601；它是事实生效时间，不是写入时间。",
               "重复投递时带上 `Idempotency-Key`，同键同体会返回同一条 `id`，不同体会 409。",
               "要修正旧值就填 `replaces_id`，且 `subject_id`/`predicate` 必须与旧值一致。",
               "返回值里的 `embedded=false` 只表示向量化失败，事实已经落库。"),
        example=CURL + """ \\
  -H 'Idempotency-Key: gw-2026-11-12-0001' \\
  -d '{"subject_id":"bedroom","predicate":"current_temperature",
       "value":{"celsius":22.5},"source_id":"sensor:bedroom-01",
       "valid_from":"2026-11-12T09:00:00+08:00"}' \\
  $API/v1/memories""",
    ),
    ("GET", "/v1/memories"): CallGuide(
        purpose="分页查询当前租户的记忆；可选包含已替换记录",
        steps=("默认只返回当前有效事实；勾选 `include_superseded=true` 才看到历史。",
               "`known_at` 指定查询时系统可见的记录时间；`valid_at` 指定事实的有效时间。",
               "分页用 `limit`（≤500）+ `offset`，按 `recorded_at` 倒序。"),
        example=CURL + """ \\
  "$API/v1/memories?include_superseded=true&limit=50" """.rstrip(),
    ),
    ("GET", "/v1/predicate-policies"): CallGuide(
        purpose="列出租户的谓词基数策略",
        steps=("返回 `default: one`，表示未列出的谓词都只允许一条有效事实。",
               "策略是可信配置，写在 `memory_predicate_policies` 表里，模型无权修改。"),
        example=CURL + " $API/v1/predicate-policies",
    ),
    ("PUT", "/v1/predicate-policies/{predicate}"): CallGuide(
        purpose="设置指定谓词的基数策略为 one 或 many",
        steps=("`predicate` 必须是短 snake_case（`a-z0-9_`），否则 422。",
               "该谓词已有事实时修改策略会返回 409；需先处理已有记录。",
               "放宽为 `many` 不会删除任何数据；收紧为 `one` 只影响后续写入。"),
        example=CURL + """ -X PUT \\
  -d '{"cardinality":"many"}' \\
  $API/v1/predicate-policies/contact_phone""",
    ),
    ("GET", "/v1/memories/{subject_id}"): CallGuide(
        purpose="按主体和有效时间查询记忆",
        steps=("只传 `subject_id` 时，两个时间维度都取“现在”。",
               "问“上周三卧室多少度” → 传 `valid_at=上周三`、`known_at=现在`。",
               "问“上周三我们以为卧室多少度” → 两个参数都传上周三。"),
        example=CURL + """ \\
  "$API/v1/memories/bedroom?valid_at=2026-11-05T21:00:00%2B08:00" """.rstrip(),
    ),
    ("DELETE", "/v1/memories/{memory_id}"): CallGuide(
        purpose="软删除指定记忆",
        steps=("记忆状态改为 forgotten，不再出现在有效查询和检索中；记录与事件保留。",
               "随后会发出 `memory.claim.forgotten` 事件，下游投影可据此清理。",
               "重复删除同一条会返回 404。"),
        example=CURL + " -X DELETE $API/v1/memories/0f6c2f5e-3b1a-4c9d-9a1e-6d2b7c8f9a01",
    ),
    ("DELETE", "/v1/memories"): CallGuide(
        purpose="按 subject_id 和 predicate 批量软删除记忆",
        steps=("`subject_id` 与 `predicate` 至少给一个，否则 422。",
               "返回 `forgotten[]` 列表与 `count`；没有匹配项时返回空列表而非报错。"),
        example=CURL + """ -X DELETE \\
  "$API/v1/memories?subject_id=bedroom&predicate=current_temperature" """.rstrip(),
    ),
    ("POST", "/v1/memories/process"): CallGuide(
        purpose="提交文本或结构化候选，执行抽取、去重、版本处理和写入",
        steps=("`candidates` 为空时使用服务端配置的本地抽取器；两者都没有则 503。",
               "每条候选事实会被判定为 CREATED / DUPLICATE / SUPERSEDES / CONTRADICTION / MERGED 之一。",
               "`confidence_threshold` 以下的候选被计入 `rejected`，不落库。",
               "返回值里的 `relations[]` 就是演示时应当逐条讲给观众听的结果。"),
        example=CURL + """ \\
  -d '{"text":"其实卧室 23 度更合适","source_id":"demo:2"}' \\
  $API/v1/memories/process""",
    ),
    ("GET", "/v1/memories/{memory_id}/sources"): CallGuide(
        purpose="查询关联到指定记忆的来源记录",
        steps=("来源单独存储。一条记忆可关联多个来源；重复写入会补充来源，不会重复创建记忆。",
               "如果写入了 `object_sha256`，可再用 `/v1/objects/{digest}` 取回原始证据。"),
        example=CURL + " $API/v1/memories/0f6c2f5e-3b1a-4c9d-9a1e-6d2b7c8f9a01/sources",
    ),
    # --------------------------------------------------------------- Objects
    ("PUT", "/v1/objects"): CallGuide(
        purpose="上传证据对象并取得 SHA-256 内容地址",
        steps=("请求体就是原始字节，`Content-Type` 会被记录。",
               "空体或重复内容都返回 201，响应头 `X-Content-SHA256` 是地址。",
               "超过 10 MiB 返回 413；对象存储未启用返回 503。"),
        example='curl -s -X PUT -H "Authorization: Bearer $MEMORY_API_KEY" \\\n'
                '  --data-binary @note.txt $API/v1/objects',
    ),
    ("GET", "/v1/objects/{digest}"): CallGuide(
        purpose="按 SHA-256 下载证据对象",
        steps=("只返回本租户登记过的对象，跨租户一律 404。",
               "响应头同样带 `X-Content-SHA256`，客户端应自行校验。"),
        example=CURL + " $API/v1/objects/<sha256> --output evidence.bin",
    ),
    # ---------------------------------------------------------- Observations
    ("POST", "/v1/observations"): CallGuide(
        purpose="按 source_event_id 幂等写入设备观测",
        steps=("`source_event_id` 是设备侧唯一事件 id；重复上报返回 200 与 `duplicate:true`。",
               "同一个 `source_event_id` 携带不同读数会 409，说明设备侧时钟或 id 生成有问题。",
               "`observed_at` 是物理事件时间，不是上报时间。"),
        example=CURL + """ \\
  -d '{"device_id":"bedroom-01","source_event_id":"evt-8812",
       "observed_at":"2026-11-12T09:15:00+08:00","property":"temperature",
       "value":22.4,"unit":"celsius","source_id":"sensor:bedroom-01"}' \\
  $API/v1/observations""",
    ),
    ("GET", "/v1/observations/{device_id}/aggregate"): CallGuide(
        purpose="按设备和时间范围聚合观测值",
        steps=("`property` 必填；`start_at`/`end_at` 必须带时区。",
               "区间按事件时间半开，聚合在数据库内完成。"),
        example=CURL + """ \\
  "$API/v1/observations/bedroom-01/aggregate?property=temperature
   &start_at=2026-11-11T00:00:00%2B08:00&end_at=2026-11-12T00:00:00%2B08:00" """.rstrip(),
    ),
    ("GET", "/v1/observations/{device_id}"): CallGuide(
        purpose="按设备、属性和时间范围查询原始观测",
        steps=("`property` 必填，`limit` 默认 100。",
               "可选 `start_at`/`end_at` 收窄窗口，时间必须带时区。"),
        example=CURL + """ \\
  "$API/v1/observations/bedroom-01?property=temperature&limit=200" """.rstrip(),
    ),
    # ------------------------------------------------------------- Retrieval
    ("PUT", "/v1/memories/{memory_id}/embedding"): CallGuide(
        purpose="将调用方生成的向量关联到现有记忆",
        steps=("实例未启用向量能力时返回 503；先查 `/v1/capabilities`。",
               "维度必须是 384–512，且与后续查询用的模型一致。",
               "同一事实重复挂载会覆盖旧向量。"),
        example=CURL + """ -X PUT \\
  -d '{"model_id":"bge-m3","embedding":[0.01,0.02,"…"]}' \\
  $API/v1/memories/<uuid>/embedding""",
    ),
    ("POST", "/v1/search"): CallGuide(
        purpose="按查询文本执行混合检索并返回命中通道",
        steps=("省略 `embedding` 时，已配置的嵌入服务会生成查询向量。",
               "每个命中的 `channels[]` 标明召回通道（sql/vector/graph）；客户端可据此展示命中来源。",
               "`degraded_channels` 列出本次检索发生降级的通道；客户端应提示召回覆盖可能不完整。",
               "默认会执行本地重排；重排器不可用时仍返回混合检索结果，`reranked=false` 表示本次未完成重排。传 `rerank:false` 可主动跳过重排。",
               "未配置搜索适配器返回 503。"),
        example=CURL + """ \\
  -d '{"query":"卧室温度偏好","limit":10}' \\
  $API/v1/search""",
    ),
    # -------------------------------------------------------- Knowledge Graph
    ("POST", "/v1/entities"): CallGuide(
        purpose="创建或更新规范实体及其别名",
        steps=("`entity_id` 由调用方给定且租户内唯一，重复提交即更新。",
               "`aliases` 用于后续 `/v1/entities/resolve` 的模糊匹配。"),
        example=CURL + """ \\
  -d '{"entity_id":"bedroom","entity_type":"room","canonical_name":"主卧",
       "aliases":["主卧室","bedroom"],"attributes":{"floor":2}}' \\
  $API/v1/entities""",
    ),
    ("GET", "/v1/entities/resolve"): CallGuide(
        purpose="按名称或别名解析规范实体 ID",
        steps=("参数名是 `name`，不是 `query`。",
               "命中别名返回规范实体；找不到 404；同名歧义 409，需要先消歧。"),
        example=CURL + ' "$API/v1/entities/resolve?name=主卧室"',
    ),
    ("POST", "/v1/edges"): CallGuide(
        purpose="创建有向实体关系，并按配置投影到 AGE",
        steps=("关系先写规范表，再由 AGE 投影异步写入图；`projected_to_age` 是本次投影条数。",
               "图谱能力未启用时照常写入规范表，`projected_to_age` 为 0。"),
        example=CURL + """ \\
  -d '{"from_entity":"bedroom","predicate":"located_on","to_entity":"floor_2"}' \\
  $API/v1/edges""",
    ),
    # ---------------------------------------------------------------- Events
    ("GET", "/v1/events"): CallGuide(
        purpose="使用游标分页读取持久化事件",
        steps=("把上一页的 `next_cursor` 作为下一次的 `after`。",
               "`has_more=true` 表示可能还有下一页，应继续拉。",
               "事件按写入顺序单调递增，游标即最后一条的 `event_id`。"),
        example=CURL + ' "$API/v1/events?limit=100&after=<cursor>"',
    ),
    ("GET", "/v1/events/stream"): CallGuide(
        purpose="通过 SSE 订阅事件流并按事件 ID 恢复",
        steps=("标准 SSE：`id:` 是事件 id，`event:` 是事件类型，`data:` 是 JSON。",
               "断线重连时带 `Last-Event-ID` 或 `?after=` 即可续传。",
               "单连接最长 30 秒（`max_seconds` 1–30），到点正常结束，客户端重连即可。"),
        example='curl -N -H "Authorization: Bearer $MEMORY_API_KEY" $API/v1/events/stream',
    ),
    ("POST", "/v1/webhooks"): CallGuide(
        purpose="创建签名 Webhook 订阅以投递记忆事件",
        steps=("目标地址必须通过主机白名单校验，且必须是 https。",
               "响应里的 `signing_secret` 只返回这一次，请立即保存。",
               "签名算法：`sha256=HMAC-SHA256(secret, timestamp + '.' + raw_body)`。",
               "需要更新签名密钥或白名单时，由运维通过环境变量完成。"),
        example=CURL + """ \\
  -d '{"target_url":"https://example.com/hooks/memory",
       "event_types":["memory.claim.created","memory.claim.forgotten"]}' \\
  $API/v1/webhooks""",
    ),
    ("GET", "/v1/webhooks"): CallGuide(
        purpose="列出租户的 Webhook 订阅状态",
        steps=("只返回本租户的订阅；不含签名密钥。",
               "已撤销的订阅保留在列表里，`active` 为 false。"),
        example=CURL + " $API/v1/webhooks",
    ),
    ("GET", "/v1/webhooks/{subscription_id}/deliveries"): CallGuide(
        purpose="查询指定 Webhook 订阅的投递记录",
        steps=("`subscription_id` 必须是 UUID，否则 422。",
               "按时间倒序返回尝试记录，含响应码、尝试次数与下次重试时间。"),
        example=CURL + " $API/v1/webhooks/<uuid>/deliveries?limit=50",
    ),
    ("POST", "/v1/webhooks/deliveries/{delivery_id}/replay"): CallGuide(
        purpose="重排一条失败的 Webhook 投递",
        steps=("只能重放当前租户的失败投递；其他租户的 ID 返回 404。",
               "重放不会改变事件内容，只重置投递状态。"),
        example=CURL + " -X POST $API/v1/webhooks/deliveries/<uuid>/replay",
    ),
    ("DELETE", "/v1/webhooks/{subscription_id}"): CallGuide(
        purpose="撤销指定 Webhook 订阅",
        steps=("撤销是幂等的：已撤销的订阅再删返回 404。",
               "撤销后不再产生新投递，历史 `deliveries` 仍可查询。"),
        example=CURL + " -X DELETE $API/v1/webhooks/<uuid>",
    ),
    ("POST", "/v1/events/outbox/{event_id}/replay"): CallGuide(
        purpose="重新排队一条死信 Outbox 事件",
        steps=("只重放当前租户的失败 Outbox 事件；其他租户的 ID 返回 404。",
               "与 webhook 重放的区别：这里重放的是事务性 outbox 事件，通常用于内部投影。"),
        example=CURL + " -X POST $API/v1/events/outbox/<uuid>/replay",
    ),
    # ------------------------------------------------------------- Workflows
    ("POST", "/v1/workflows/memory-verifications"): CallGuide(
        purpose="为指定记忆启动 Temporal 校验工作流",
        steps=("需要实例启用 Temporal 且 worker 在线，否则 503。",
               "工作流 id 以租户前缀命名，跨租户无法查询或取消。",
               "`memory_id` 必须是 UUID。"),
        example=CURL + """ \\
  -d '{"memory_id":"0f6c2f5e-3b1a-4c9d-9a1e-6d2b7c8f9a01"}' \\
  $API/v1/workflows/memory-verifications""",
    ),
    ("GET", "/v1/workflows/{workflow_id}"): CallGuide(
        purpose="查询 Temporal 工作流状态",
        steps=("工作流 id 必须带本租户前缀，否则 404。",
               "返回 `status`、`run_id` 与 `workflow_type`。"),
        example=CURL + " $API/v1/workflows/t:memory-verify-<uuid>",
    ),
    ("POST", "/v1/workflows/{workflow_id}/cancel"): CallGuide(
        purpose="请求取消 Temporal 工作流",
        steps=("该接口仅提交取消请求；响应中的 `cancel_requested:true` 不代表工作流已终止。",
               "随后用 GET 同一路径确认最终状态。"),
        example=CURL + " -X POST $API/v1/workflows/t:memory-verify-<uuid>/cancel",
    ),
    ("GET", "/v1/workflows/{workflow_id}/progress"): CallGuide(
        purpose="读取持久化任务进度",
        steps=("工作流 id 必须带本租户前缀，否则 404。",
               "当前 VerifyMemoryWorkflow 暴露阶段和两步完成计数；这不是任意 Activity 的字节级检查点。"),
        example=CURL + " $API/v1/workflows/t:memory-verify-<uuid>/progress",
    ),
    ("POST", "/v1/workflows/{workflow_id}/pause"): CallGuide(
        purpose="请求在下一个阶段边界暂停工作流",
        steps=("暂停通过 Temporal Signal 持久化。",
               "正在执行的 Activity 不会被强制中断；暂停在下一个阶段边界生效。"),
        example=CURL + " -X POST $API/v1/workflows/t:memory-verify-<uuid>/pause",
    ),
    ("POST", "/v1/workflows/{workflow_id}/resume"): CallGuide(
        purpose="恢复已暂停的工作流",
        steps=("工作流 id 必须带本租户前缀，否则 404。",
               "恢复通过 Temporal Signal 发送；重复请求不会创建新的 Workflow ID。"),
        example=CURL + " -X POST $API/v1/workflows/t:memory-verify-<uuid>/resume",
    ),
    # ----------------------------------------------------------- Durable Tasks
    ("POST", "/v1/tasks"): CallGuide(
        purpose="创建带输入快照和幂等键的持久化任务",
        steps=("tenant_id 从当前认证上下文取得，不接受请求体指定租户。",
               "相同幂等键和相同请求返回原任务；相同键不同请求返回 409。",
               "任务创建与 memory.task.created Outbox 事件在同一事务提交。"),
        example=CURL + " -d '{\"task_type\":\"memory.batch.organize\",\"input\":{\"batch_size\":100},\"idempotency_key\":\"organize-001\"}' $API/v1/tasks",
    ),
    ("GET", "/v1/tasks"): CallGuide(
        purpose="分页查询当前租户的持久化任务",
        steps=("结果只包含当前认证租户的任务。",
               "limit 为 1–100，offset 从 0 开始。"),
        example=CURL + " '$API/v1/tasks?limit=50&offset=0'",
    ),
    ("GET", "/v1/tasks/{task_id}"): CallGuide(
        purpose="读取任务状态及最新检查点",
        steps=("task_id 必须是 UUID；跨租户资源统一返回 404。",
               "响应包含 checkpoint_version、progress 与最新 checkpoint。"),
        example=CURL + " $API/v1/tasks/<task-uuid>",
    ),
    ("POST", "/v1/tasks/worker/claim"): CallGuide(
        purpose="使用 tasks:execute Credential 原子领取待执行任务",
        steps=("必须使用身份模式签发的专用 API Credential；memory:write 或 memory:* 不会自动获得任务执行权。",
               "租户来自 Credential 的服务端身份，不接受请求体指定租户。",
               "成功响应返回 worker_id、lease_epoch、lease_expires_at 与最新 checkpoint；无任务时 task 为 null。"),
        example=CURL + " -d '{\"worker_id\":\"worker-01\",\"lease_seconds\":30}' $API/v1/tasks/worker/claim",
    ),
    ("POST", "/v1/tasks/{task_id}/lease/renew"): CallGuide(
        purpose="续期当前任务租约并校验 lease_epoch",
        steps=("每次续租都必须提交 task_id、worker_id 与 lease_epoch。",
               "只允许当前且未过期的租约续期；旧 Epoch 或过期租约返回 409。",
               "租约时间由 PostgreSQL clock_timestamp() 判定，不信任 Worker 本机时钟。"),
        example=CURL + " -d '{\"worker_id\":\"worker-01\",\"lease_epoch\":1,\"lease_seconds\":30}' $API/v1/tasks/<task-uuid>/lease/renew",
    ),
    ("POST", "/v1/tasks/{task_id}/checkpoints"): CallGuide(
        purpose="按 expected_version 提交任务检查点和进度",
        steps=("必须使用专用 tasks:execute API Credential，并同时提交 worker_id 与 lease_epoch。",
               "服务端在同一事务内校验当前租约、Epoch 和 expected_version；旧 Worker 返回 409。",
               "相同幂等键与完全相同内容重放返回原版本；内容不同则 409。",
               "effect_key 只记录副作用意图，不代表外部系统已经执行成功。"),
        example=CURL + " -d '{\"worker_id\":\"worker-01\",\"lease_epoch\":1,\"expected_version\":0,\"checkpoint\":{\"last_completed\":100},\"idempotency_key\":\"cp-001\",\"progress_completed\":100,\"progress_total\":1000}' $API/v1/tasks/<task-uuid>/checkpoints",
    ),
    ("POST", "/v1/tasks/{task_id}/status"): CallGuide(
        purpose="更新任务状态并写入 Outbox 事件",
        steps=("必须使用专用 tasks:execute API Credential，并同时提交 worker_id 与 lease_epoch。",
               "服务端通过当前租约与 Epoch 校验后才能完成、失败、暂停或取消任务。",
               "状态更新与 memory.task.status.changed Outbox 事件在同一事务提交。"),
        example=CURL + " -d '{\"worker_id\":\"worker-01\",\"lease_epoch\":1,\"status\":\"completed\",\"result\":{\"organized\":1000}}' $API/v1/tasks/<task-uuid>/status",
    ),
}


CALL_GUIDES[("POST", "/v1/rerank")] = CallGuide(
    purpose="按查询相关性为候选文档排序",
    steps=("提交 query、documents 和 top_n。",
           "按响应中的 index 和 rank 读取排序结果；模型返回无效结果时响应 503。"),
    example=CURL + " -d '{\"query\":\"temperature\",\"documents\":[\"temperature sensor\"],\"top_n\":1}' $API/v1/rerank",
)


def install(app) -> None:
    """Inject developer call guides into OpenAPI and cache the schema."""
    original = app.openapi

    def openapi():
        if app.openapi_schema:
            return app.openapi_schema
        schema = original()
        category_names = {
            "System": "系统", "Identity": "身份与租户", "Memory": "记忆",
            "Retrieval": "检索", "Knowledge Graph": "知识图谱", "Objects": "证据对象",
            "Observations": "设备观测", "Events": "事件与 Webhook", "Workflows": "工作流",
            "Durable Tasks": "持久化任务", "Work Continuity": "上下文交接",
        }
        schema["tags"] = [{**tag, "name": category_names.get(tag["name"], tag["name"])}
                           for tag in schema.get("tags", [])]
        for path, operations in schema.get("paths", {}).items():
            for method, operation in operations.items():
                if method.lower() not in {"get", "post", "put", "delete", "patch"}:
                    continue
                guide = CALL_GUIDES.get((method.upper(), path))
                if guide is None:
                    continue
                operation["x-call-guide"] = guide.as_dict()
                operation["summary"] = guide.purpose
                operation["tags"] = [category_names.get(tag, tag) for tag in operation.get("tags", [])]
                existing = operation.get("description", "").strip()
                operation["description"] = guide.markdown() + (
                    "\n\n---\n\n" + existing if existing else "")
        app.openapi_schema = schema
        return schema

    app.openapi = openapi
