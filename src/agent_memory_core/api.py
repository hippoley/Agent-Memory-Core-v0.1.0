"""Local-first REST gateway. Bind to loopback unless deployed behind a hardened gateway."""
from __future__ import annotations

import hashlib
import hashlib
import hmac
import os
import asyncio
import json
import re
import secrets
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from uuid import UUID, uuid4

from fastapi import Depends, FastAPI, HTTPException, Request, Response
from fastapi.responses import StreamingResponse, RedirectResponse
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, ConfigDict, Field, model_validator

from .contracts import CONTRACT_VERSION, aware_iso, capabilities
from .api_models import (HealthResponse, ReadinessResponse, CapabilitiesResponse, MemoryWriteResponse,
                         MemoryReadResponse, SearchResponse)
from .api_docs import SERVICE_DESCRIPTION, TAG_METADATA, install as install_api_docs


def _subject_resolver(db):
    """Resolve a literal subject name, registering it on first sight.

    A text extractor emits a name ("my car", "the charity run"), not an entity
    id. Silently dropping every fact about a subject nobody pre-registered made
    free-text ingestion useless — the caller had to know the ontology before it
    could remember anything. Names are therefore registered as generic
    ``concept`` entities with a deterministic id, so concurrent writers collide
    on the same row instead of creating duplicates. Explicit entities and
    aliases still win: resolution runs first and is never overridden.
    """
    upsert = getattr(db, "upsert_entity", None)

    def resolve(tenant_id: str, name: str):
        found = db.resolve_entity(tenant_id=tenant_id, name=name)
        if found is not None or not callable(upsert):
            return found
        cleaned = " ".join(str(name).split())[:200]
        if not cleaned:
            return None
        digest = hashlib.sha256(cleaned.casefold().encode("utf-8")).hexdigest()[:8]
        slug = re.sub(r"[^a-z0-9]+", "-", cleaned.casefold()).strip("-")[:40]
        entity_id = f"auto-{slug}-{digest}" if slug else f"auto-{digest}"
        upsert(tenant_id=tenant_id, entity_id=entity_id, entity_type="concept",
               canonical_name=cleaned, aliases=[], attributes={"auto_registered": True})
        return db.resolve_entity(tenant_id=tenant_id, name=cleaned)

    return resolve


def _subject_resolver(db):
    """Resolve a literal subject name, registering it on first sight.

    A text extractor emits a name ("my car", "the charity run"), not an entity
    id. Silently dropping every fact about a subject nobody pre-registered made
    free-text ingestion useless — the caller had to know the ontology before it
    could remember anything. Names are therefore registered as generic
    ``concept`` entities with a deterministic id, so concurrent writers collide
    on the same row instead of creating duplicates. Explicit entities and
    aliases still win: resolution runs first and is never overridden.
    """
    upsert = getattr(db, "upsert_entity", None)

    def resolve(tenant_id: str, name: str):
        found = db.resolve_entity(tenant_id=tenant_id, name=name)
        if found is not None or not callable(upsert):
            return found
        cleaned = " ".join(str(name).split())[:200]
        if not cleaned:
            return None
        digest = hashlib.sha256(cleaned.casefold().encode("utf-8")).hexdigest()[:8]
        slug = re.sub(r"[^a-z0-9]+", "-", cleaned.casefold()).strip("-")[:40]
        entity_id = f"auto-{slug}-{digest}" if slug else f"auto-{digest}"
        upsert(tenant_id=tenant_id, entity_id=entity_id, entity_type="concept",
               canonical_name=cleaned, aliases=[], attributes={"auto_registered": True})
        return db.resolve_entity(tenant_id=tenant_id, name=cleaned)

    return resolve


_SWAGGER_PAGE = '<!DOCTYPE html>\n<html lang="zh-CN"><head><meta charset="utf-8" />\n<meta name="viewport" content="width=device-width,initial-scale=1" />\n<title>Swagger UI · Agent Memory Core</title>\n<link rel="stylesheet" href="https://cdn.jsdelivr.net/npm/swagger-ui-dist@5/swagger-ui.css" />\n<style>body{margin:0;font-family:-apple-system,"PingFang SC",system-ui,sans-serif}\n#fallback{display:none;max-width:640px;margin:80px auto;padding:0 24px;font-size:14px;line-height:1.8;color:#3b352c}\n#fallback code{background:#f3ede0;padding:2px 6px;border-radius:4px}\n</style><style>\n#architecture{box-sizing:border-box;font-size:16px!important;line-height:1.85!important;background:#fff!important;padding:36px 40px!important}\n#architecture h1{font-size:30px;line-height:1.3;margin:0 0 16px}#architecture h2{font-size:22px;margin-top:36px;border-bottom:1px solid #dfe6ee;padding-bottom:10px}\n#architecture p{max-width:1000px}#architecture table{font-size:15px;border:0!important;margin:18px 0;background:white}#architecture th,#architecture td{border:1px solid #dfe6ee;text-align:left;vertical-align:top;padding:12px 16px}#architecture th{background:#edf3fa}#architecture tr:nth-child(even){background:#f8fafc}\n#architecture code{font-size:14px;background:#edf2f7;padding:2px 5px;border-radius:4px}#architecture pre{line-height:1.6;border-radius:8px}#architecture li{margin:12px 0}#architecture a{color:#1761ad}#architecture aside{border-radius:8px}#architecture svg{margin:24px 0}\n@media(max-width:700px){#architecture{padding:20px!important;font-size:15px!important}#architecture table{display:block;overflow:auto}#architecture h1{font-size:25px}}\n</style></head>\n<body><section id="architecture" style="padding:28px;max-width:1300px;margin:auto;color:#203047;background:#f5f8fc;line-height:1.75">\n<h1>AMC Extended · 495 部署架构与调用指南</h1>\n<p>部署视图 · 2026-12-05 ｜ 单租户本地部署 ｜ PostgreSQL 为事实权威 ｜ Temporal 为持久化执行平面</p>\n<svg viewBox="0 0 1200 670" role="img" aria-label="AMC Extended 形式化组件与数据流架构图" style="width:100%;background:white;border:1px solid #ccd7e5;border-radius:12px">\n<defs><marker id="arrow" markerWidth="10" markerHeight="8" refX="9" refY="4" orient="auto"><path d="M0 0 L10 4 L0 8" fill="#526981"/></marker><style>text{font-family:system-ui,sans-serif;fill:#203047;font-size:15px}.box{fill:#edf4fc;stroke:#7594b7;stroke-width:1.5}.edge{fill:none;stroke:#526981;stroke-width:2;marker-end:url(#arrow)}.label{font-size:12px;fill:#526981}</style></defs>\n<rect x="15" y="70" width="1170" height="580" rx="12" fill="#fafcff" stroke="#afbdd0" stroke-dasharray="6 4"/><text x="30" y="96">495 宿主机 · Docker Compose: amc495_extended</text>\n<rect class="box" x="420" y="10" width="360" height="45" rx="8"/><text x="440" y="39">应用 / Agent / Swagger（API Key）</text>\n<rect class="box" x="390" y="125" width="420" height="75" rx="8"/><text x="410" y="153">memory-api · FastAPI · 8871 → 8765</text><text x="410" y="180">鉴权 / 记忆版本 / 检索 / rerank / 工作流入口</text>\n<rect class="box" x="35" y="270" width="300" height="85" rx="8"/><text x="50" y="300">本地对象存储（挂载卷）</text><text x="50" y="328">/app/data/objects · 原始证据</text>\n<rect class="box" x="390" y="270" width="420" height="100" rx="8"/><text x="410" y="300">memory-db · PostgreSQL · 55433 → 5432</text><text x="410" y="328">事实 / 版本 / 来源 / Outbox / 执行回执</text><text x="410" y="353">pgvector 向量索引 + AGE 图派生投影</text>\n<rect class="box" x="860" y="260" width="305" height="110" rx="8"/><text x="875" y="290">Ollama relay 11435 → 11434</text><text x="875" y="318">35B：抽取 / LLM rerank</text><text x="875" y="346">Qwen3 embedding：512 维</text>\n<rect class="box" x="35" y="445" width="300" height="70" rx="8"/><text x="50" y="475">memory-worker · 无监听端口</text><text x="50" y="500">轮询 Outbox / 处理派生投影</text>\n<rect class="box" x="390" y="445" width="420" height="70" rx="8"/><text x="410" y="475">memory-temporal-dispatcher · 无监听端口</text><text x="410" y="500">读取持久化派发请求 → 提交工作流</text>\n<rect class="box" x="860" y="445" width="305" height="70" rx="8"/><text x="875" y="475">memory-temporal-worker</text><text x="875" y="500">轮询任务队列 / 执行验证 Activity</text>\n<rect class="box" x="390" y="565" width="775" height="65" rx="8"/><text x="410" y="593">memory-temporal · 开发服务器 · SQLite 历史卷</text><text x="410" y="618">gRPC 17233 → 7233 ｜ Web UI 18233 → 8233 ｜ task queue: agent-memory-core</text>\n<path class="edge" d="M600 55V125"/><path class="edge" d="M600 200V270"/><path class="edge" d="M420 200L185 270"/><path class="edge" d="M810 165H1010V260"/><text class="label" x="855" y="152">HTTP 模型调用</text>\n<path class="edge" d="M185 445V390H440V370"/><path class="edge" d="M600 445V370"/><path class="edge" d="M600 515V565"/><path class="edge" d="M1010 565V515"/><path class="edge" d="M1010 445V405H760V370"/><text class="label" x="780" y="398">读记忆 / 写验证回执</text>\n</svg>\n<h2>接入前准备</h2><p><b>外部服务地址：</b><code>http://192.168.16.102:8871</code>；Swagger：<a href="http://192.168.16.102:8871/docs">192.168.16.102:8871/docs</a>。适用于能路由到 495 局域网的服务。当前远程入口 10.213.16.97:8871 尚未打通，不是公网可用地址。</p>\n<table><tr><th>准备项</th><th>怎么用</th></tr><tr><td>API Key</td><td>Extended Key：<br><code style="word-break:break-all;user-select:all">&lt;MEMORY_API_KEY&gt;</code><br>Swagger：点击 <b>Authorize</b> 填入上面的 Key。<br>请求头：<br><code style="word-break:break-all;user-select:all">Authorization: Bearer &lt;MEMORY_API_KEY&gt;</code></td></tr><tr><td>确认连接</td><td>先执行 <code>GET /v1/health</code>；再带 Key 执行 <code>GET /v1/capabilities</code>，查看当前开启的能力。</td></tr></table>\n<h2>按用途选择接口</h2><table><tr><th>我要做什么</th><th>使用接口</th><th>调用方法与结果</th></tr>\n<tr><td>保存一条明确的事实</td><td><code>POST /v1/memories</code></td><td>展开接口，点 Try it out，按 Schema 填主体、属性、值及来源；保存返回的 memory_id。</td></tr>\n<tr><td>处理已抽取的记忆候选</td><td><code>POST /v1/memories/process</code></td><td>提交符合 Schema 的候选结构，执行去重、版本处理和来源关联。不要把任意原文直接当作候选数组。</td></tr>\n<tr><td>上传或下载证据</td><td><code>PUT /v1/objects</code><br><code>GET /v1/objects/{digest}</code></td><td>按接口格式上传原始内容；保存返回的对象引用。下载时使用 digest。</td></tr>\n<tr><td>查询相关记忆</td><td><code>POST /v1/search</code></td><td>通常只需 query、limit；默认自动生成查询向量并重排。返回记忆与来源信息，不直接生成最终回答。</td></tr>\n<tr><td>只对自己的候选排序</td><td><code>POST /v1/rerank</code></td><td>传 query、documents 和 top_n。结果 index 指回原候选，rank 是新的排名。</td></tr>\n<tr><td>追查事实来源</td><td><code>GET /v1/memories/{memory_id}/sources</code></td><td>使用写入或检索得到的 memory_id 查询来源，再按对象引用下载证据。</td></tr>\n<tr><td>验证一条记忆</td><td><code>POST /v1/workflows/memory-verifications</code></td><td>提交已存在的记忆 ID，保存返回的 workflow_id，再查询状态和进度。用于持久化验证，不是任意工作流编排。</td></tr></table>\n<h2>是否需要登录或额外凭据？</h2><table><tr><th>场景</th><th>需要什么</th><th>当前状态</th></tr><tr><td>记忆、对象存储、检索、rerank、公开验证工作流</td><td>Extended API Key</td><td>不需要 OIDC 登录，也不需要 tasks:execute 凭据</td></tr><tr><td>已部署的投影 worker、Temporal worker 与 dispatcher</td><td>部署中的数据库 / Temporal 内部连接</td><td>已配置；使用者无需额外申请 HTTP worker 凭据</td></tr><tr><td>自行开发外部任务执行器</td><td>专用 tasks:execute 凭据，以及接口要求的 worker ID / 租约 epoch</td><td>普通 API Key 不可替代；专用凭据流程尚未部署</td></tr><tr><td>多人账号、成员角色与组织登录</td><td>身份控制平面；组织登录还需 OIDC 提供方</td><td>未配置；不影响当前单租户 API Key 接入</td></tr></table>\n<h2>完整链路：先保存，再查询</h2>\n<ol><li><b>证据：</b><code>PUT /v1/objects</code> 上传原始内容，按返回引用关联记忆；<code>GET /v1/objects/{digest}</code> 下载。</li><li><b>记忆：</b><code>POST /v1/memories</code> 写结构化事实；<code>POST /v1/memories/process</code> 处理已抽取候选、去重与版本化。按下方 Schema 提交，不把任意原文当候选结构。</li><li><b>投影：</b>事实先提交 PostgreSQL；后台 worker 处理派生投影。向量或图索引可能稍后可见，不能把提交成功等同于全部投影完成。</li><li><b>检索：</b><code>POST /v1/search</code> → 自动 query embedding → SQL / 向量 / 可选图召回 → 最多 30 条候选 → 本地 35B 重排 → 按 limit 返回。</li><li><b>回答：</b>应用把返回记忆与来源交给 Chat completion 生成回答；AMC search 本身不生成最终回答。</li></ol>\n<h2>可直接试用的查询与重排示例</h2>\n<p><code>POST /v1/rerank</code> 使用本地 Qwen3.5 35B 做 LLM 排序，并非独立 Cross-Encoder 模型。documents 为 1–30 条，合计不超过 24000 字符；top_n 为 1–30。</p>\n<pre style="background:#e8eef6;padding:16px;overflow:auto">{"query":"妈妈钥匙在哪","documents":["爸爸钥匙在车里","妈妈钥匙在玄关抽屉"],"top_n":2}</pre>\n<p>返回 results 中的 index 对应原始候选索引，rank 从 1 开始。模型必须返回完整合法排列，否则返回 503，不静默假装重排成功。</p>\n<pre style="background:#e8eef6;padding:16px;overflow:auto">POST /v1/search\n{"query":"爸爸现在喜欢客厅多少度","limit":5,"rerank":true}</pre>\n<p>rerank 默认 true；false 使用原混合召回顺序。响应 reranked 表示是否执行重排（空候选为 false）；items 的 score 仍是原召回分数，数组顺序才是重排后的顺序。当前候选预算为 30，启用 rerank 时即使 limit 大于 30，也最多返回 30 条。</p>\n<h2>需要持久化验证时：Temporal</h2>\n<p><code>POST /v1/workflows/memory-verifications</code> → 持久化派发请求 → dispatcher → Temporal 保存执行历史 → temporal-worker 执行验证 → PostgreSQL 保存回执。</p>\n<p>用返回的 workflow_id 查询 <code>GET /v1/workflows/{workflow_id}</code> 和 <code>/progress</code>；控制接口为 POST <code>/pause</code>、<code>/resume</code>、<code>/cancel</code>。这里只提供已实现的记忆验证工作流，不是任意业务工作流编排器。</p>\n<h2>部署配置速查</h2>\n<table style="width:100%;border-collapse:collapse" border="1" cellpadding="9"><tr><th>配置</th><th>当前部署</th></tr><tr><td>租户</td><td>home495-extended；与 Full 数据独立</td></tr><tr><td>API 认证</td><td>Authorization: Bearer &lt;MEMORY_API_KEY&gt;；下方 Authorize 填本栈 Key</td></tr><tr><td>数据库</td><td>memory 数据库；业务账号 memory；当前保留超级用户权限、RLS 关闭</td></tr><tr><td>身份控制平面</td><td>未启用 OIDC / 独立 Identity DSN；保留当前单租户 API Key 模式</td></tr><tr><td>对象存储</td><td>local 挂载卷；API 进程可读写；无 S3 / MinIO 独立服务</td></tr><tr><td>模型接口</td><td>容器 → host.docker.internal:11435；chat / embeddings 共用 relay</td></tr><tr><td>访问</td><td>495 对外监听 0.0.0.0:8871；本机 SSH 隧道 18871。不要把本机 127.0.0.1 当作远端公网地址</td></tr></table>\n<h2>使用时注意</h2><ul><li>图检索需要传 <code>anchor_entity</code>；不传时不表示执行了图遍历。后台投影异步完成。</li><li>Swagger 列出代码中的路由；身份路由未配置，Webhook 独立投递 worker 未确认部署。</li><li>已验证：两套检索重排开关、鉴权与 6 次中文排序测试。证据上传到工作流完成的连续闭环尚未整体验收。</li></ul><p><a href="#swagger-ui">↓ 查看全部 Swagger 接口与请求 Schema</a> ｜ <a href="/openapi.json">下载 OpenAPI</a> ｜ <a href="/docs/manual">离线手册</a></p>\n</section>\r\n\n<div id="swagger-ui"></div>\n<div id="fallback"><h2>Swagger UI 需要访问 CDN</h2>\n<p>当前网络无法加载 <code>swagger-ui-dist</code>。这不影响接口本身：</p>\n<p>· 使用内置离线手册 <a href="/docs/manual">/docs/manual</a>（含每个接口的 User Story 与 Try it）<br />\n· 或直接读取机器可读的 <a href="/openapi.json">/openapi.json</a></p></div>\n<script src="https://cdn.jsdelivr.net/npm/swagger-ui-dist@5/swagger-ui-bundle.js"></script>\n<script>\nif (window.SwaggerUIBundle) {\n  window.ui = SwaggerUIBundle({url:"/openapi.json",dom_id:"#swagger-ui",\n    deepLinking:true,docExpansion:"list",defaultModelsExpandDepth:0,\n    persistAuthorization:true,tryItOutEnabled:true});\n} else { document.getElementById("fallback").style.display = "block"; }\n</script>\n</body></html>\n\r\n'


def require_uuid(memory_id: str) -> str:
    """Reject non-UUID path identifiers before they reach SQL.

    Without this a malformed id surfaces as a PostgreSQL
    InvalidTextRepresentation (HTTP 500) and tears down the keep-alive
    connection, which also fails the next request on that connection.
    """
    try:
        return str(UUID(memory_id))
    except (ValueError, AttributeError, TypeError) as exc:
        raise HTTPException(
            status_code=422, detail="memory_id must be a valid UUID") from exc


class Claim(BaseModel):
    model_config = ConfigDict(extra="forbid")
    subject_id: str = Field(min_length=1, max_length=255, description="Stable entity or subject identifier.")
    predicate: str = Field(min_length=1, max_length=255, description="Fact type chosen by the caller, e.g. preference, account_status, or device_state.")
    value: dict = Field(description="Structured JSON fact payload.")
    source_id: str = Field(min_length=1, max_length=255, description="Provenance identifier, e.g. user utterance, sensor event, or document.")
    valid_from: str = Field(description="Timezone-aware ISO-8601 timestamp; inclusive real-world validity start.")
    valid_to: str | None = Field(default=None, description="Timezone-aware ISO-8601 exclusive validity end.")
    replaces_id: str | None = Field(default=None, description="Existing claim UUID to correct; subject and predicate must match.")
    object_sha256: str | None = Field(default=None, description="Optional SHA-256 reference to separately stored evidence object.")


class PredicatePolicyWrite(BaseModel):
    model_config = ConfigDict(extra="forbid")
    cardinality: str = Field(
        pattern="^(one|many)$",
        description=("one = at most one active claim per subject+predicate "
                     "(e.g. current_status); many = distinct claims coexist "
                     "(e.g. contact_phone). This is trusted tenant policy: a model "
                     "or extractor cannot raise or lower it."))


class WebhookCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    target_url: str = Field(min_length=12,max_length=2048)
    event_types: list[str] = Field(min_length=1,max_length=50)


class ObservationWrite(BaseModel):
    model_config = ConfigDict(extra="forbid")
    device_id: str = Field(min_length=1, max_length=255)
    source_event_id: str = Field(min_length=1, max_length=255)
    observed_at: str = Field(description="Timezone-aware ISO-8601 physical event time.")
    property: str = Field(min_length=1, max_length=255)
    value: float
    unit: str = Field(min_length=1, max_length=64)
    source_id: str = Field(min_length=1, max_length=255)


class EmbeddingWrite(BaseModel):
    model_config = ConfigDict(extra="forbid")
    model_id: str = Field(min_length=1, max_length=255)
    embedding: list[float] = Field(min_length=384, max_length=1024)


class EntityWrite(BaseModel):
    model_config = ConfigDict(extra="forbid")
    entity_id: str = Field(min_length=1, max_length=255)
    entity_type: str
    canonical_name: str = Field(min_length=1, max_length=500)
    aliases: list[str] = Field(default_factory=list)
    attributes: dict = Field(default_factory=dict)


class EdgeWrite(BaseModel):
    model_config = ConfigDict(extra="forbid")
    from_entity: str = Field(min_length=1, max_length=255)
    predicate: str = Field(min_length=1, max_length=255)
    to_entity: str = Field(min_length=1, max_length=255)
    source_memory_id: str | None = None


class ProcessRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    text: str = Field(min_length=1, max_length=100000, description="Original text retained as processing context; source_id identifies its durable source.")
    source_id: str = Field(min_length=1, max_length=255, description="Provenance identifier for this ingestion.")
    candidates: list[dict] | None = Field(default=None, max_length=500, description="Optional structured facts. If omitted, a server-configured local extractor must be available.")

    atomic_batch: bool = Field(
        default=False,
        description=(
            "Opt-in all-or-nothing PostgreSQL transaction for 1..500 canonical candidates. "
            "Every candidate must have a stable subject_id and predicate. A rejected "
            "candidate or unmatched RETRACT aborts the entire batch, including events "
            "and outbox; the default non-atomic ingestion behavior is unchanged. "
            "Embeddings are best-effort projections after canonical commit."
        ),
    )
    context_turns: list[str] = Field(default_factory=list, max_length=3, description="Optional recent prior utterances in chronological order (each <=2000 chars). Only explicitly configured contextual extractors use them; unsupported providers fail closed.")
    ground_with_memory: bool = Field(default=False, description="Opt in to retrieving tenant-scoped canonical memory as evidence for LLM revision planning; requires a supporting model extractor and a search adapter.")
    confidence_threshold: float = Field(default=0.65, ge=0.0, le=1.0)
    observed_at: str | None = Field(
        default=None,
        description=("Optional timezone-aware ISO-8601 instant at which this text was originally "
                     "observed, for replaying historical conversations. It becomes both the "
                     "knowledge time (recorded_at) and the effective-from time of the claims, so "
                     "later time-travel queries see the same order the user experienced. Omit it "
                     "for live ingestion; future instants are rejected."))


class MemoryVerificationRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    memory_id: str = Field(min_length=36, max_length=36, description="Canonical memory claim UUID to verify.")
    workflow_id: str | None = Field(default=None, min_length=1, max_length=255, description="Optional stable Temporal workflow ID; generated if omitted.")


class DurableTaskCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    task_type: str = Field(min_length=1, max_length=120)
    input: dict[str, Any]
    workflow_id: str | None = Field(default=None, max_length=255)
    idempotency_key: str | None = Field(default=None, min_length=1, max_length=255)


class DurableCheckpointWrite(BaseModel):
    model_config = ConfigDict(extra="forbid")
    worker_id: str = Field(min_length=1, max_length=255)
    lease_epoch: int = Field(ge=1)
    expected_version: int = Field(ge=0)
    checkpoint: dict[str, Any]
    idempotency_key: str = Field(min_length=1, max_length=255)
    progress_completed: int = Field(default=0, ge=0)
    progress_total: int = Field(default=0, ge=0)
    artifact_sha256: str | None = Field(default=None, min_length=64, max_length=64)
    effect_key: str | None = Field(default=None, min_length=1, max_length=255)
    effect_request: dict[str, Any] | None = None


class DurableTaskStatusWrite(BaseModel):
    model_config = ConfigDict(extra="forbid")
    worker_id: str = Field(min_length=1, max_length=255)
    lease_epoch: int = Field(ge=1)
    status: str
    result: dict[str, Any] | None = None
    error: dict[str, Any] | None = None


class DurableTaskClaimWrite(BaseModel):
    model_config = ConfigDict(extra="forbid")
    worker_id: str = Field(min_length=1, max_length=255)
    lease_seconds: int = Field(default=30, ge=1, le=3600)


class DurableTaskRenewWrite(BaseModel):
    model_config = ConfigDict(extra="forbid")
    worker_id: str = Field(min_length=1, max_length=255)
    lease_epoch: int = Field(ge=1)
    lease_seconds: int = Field(default=30, ge=1, le=3600)


class RerankRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    query: str = Field(min_length=1, max_length=2000)
    documents: list[str] = Field(min_length=1, max_length=30)
    top_n: int = Field(default=10, ge=1, le=30)

    @model_validator(mode="after")
    def enforce_rerank_budget(self):
        # Align request validation with the deployed 24k-character model budget.
        if sum(len(document) for document in self.documents) > 24_000:
            raise ValueError("documents must contain at most 24000 characters in total")
        return self


class SearchRequest(BaseModel):
    rerank: bool = Field(default=True, description="Apply local LLM reranking; failure returns 503. Set false for original hybrid ranking.")
    model_config = ConfigDict(extra="forbid")
    query: str = Field(min_length=1, max_length=2000)
    embedding: list[float] | None = Field(default=None, description="Caller-generated query embedding. Supported dimensions depend on configured model profile.")
    model_id: str | None = Field(default=None, description="Required when embedding is supplied.")
    anchor_entity: str | None = Field(default=None, description="Optional graph entity identifier for AGE neighborhood expansion.")
    limit: int = Field(default=10, ge=1, le=100)
    valid_at: str | None = Field(default=None, description="Timezone-aware ISO-8601 world-time filter.")
    known_at: str | None = Field(default=None, description="Timezone-aware ISO-8601 knowledge-time filter.")


class ContinuityPrepare(BaseModel):
    model_config = ConfigDict(extra="forbid")
    task_id: str
    subject_ids: list[str] = Field(min_length=1, max_length=20)
    token_budget: int = Field(default=2048, ge=256, le=8192)


class HandoffCreate(ContinuityPrepare):
    source_agent: str = Field(min_length=1, max_length=120)
    target_agent: str = Field(min_length=1, max_length=120)


class HandoffAccept(BaseModel):
    model_config = ConfigDict(extra="forbid")
    target_agent: str = Field(min_length=1, max_length=120)


class TenantCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    display_name: str = Field(min_length=1, max_length=120)


class TenantSelect(BaseModel):
    model_config = ConfigDict(extra="forbid")
    tenant_id: str = Field(min_length=1, max_length=255)


class CredentialCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str = Field(min_length=1, max_length=120)
    scopes: list[str] = Field(min_length=1, max_length=8)
    expires_in_days: int | None = Field(default=90, ge=1, le=365)


def create_app(*, api_key=None, tenant_id=None, store_factory=None,
               search_factory=None, object_store_factory=None, capability_flags=None,
               temporal_client_factory=None, temporal_task_queue=None, memory_extractor_factory=None,
               embedder=None, auto_embed=True,
               webhook_signing_key=None, webhook_allowed_hosts=None,
               identity_store_factory=None):
    """Create a single-tenant app. Tenant identity is bound server-side to the API key.

    ``embedder`` is an optional provider-backed object exposing ``model_id``,
    ``embed_text(text) -> vector`` and ``__call__(candidate) -> (model_id, vector)``.
    When present and ``auto_embed`` is true, claims are vectorised on write and
    queries are vectorised on search, so the semantic channel works without the
    caller computing vectors. Provider failure never fails the canonical write.
    """
    key = api_key if api_key is not None else os.getenv("MEMORY_API_KEY")
    tenant = tenant_id if tenant_id is not None else os.getenv("MEMORY_TENANT_ID")
    legacy_auth_enabled = bool(key and len(key) >= 24 and tenant)
    if not legacy_auth_enabled and identity_store_factory is None:
        raise RuntimeError(
            "Configure either MEMORY_API_KEY (24+ chars) + MEMORY_TENANT_ID "
            "or an identity_store_factory")

    if store_factory is None:
        def store_factory():
            from .postgres import PostgresMemory
            return PostgresMemory(os.environ["MEMORY_DSN"])

    app = FastAPI(
        title="Agent Memory Core API",
        version=CONTRACT_VERSION,
        description=SERVICE_DESCRIPTION,
        # The built-in pages depend on a CDN; this service is deployed on
        # isolated networks, so /docs is served from packaged static assets
        # and the stock Swagger UI stays available at /docs/swagger.
        docs_url=None,
        redoc_url=None,
        openapi_url="/openapi.json",
        openapi_tags=TAG_METADATA,
    )
    bearer = HTTPBearer(
        auto_error=False,
        description="API key issued by the service operator. Send: Authorization: Bearer <key>.",
    )

    def auth(request: Request,
             credentials: HTTPAuthorizationCredentials | None = Depends(bearer)):
        presented = credentials.credentials if credentials and credentials.scheme.lower() == "bearer" else None
        if legacy_auth_enabled and presented and hmac.compare_digest(presented, key):
            request.state.identity = {"auth_type": "legacy", "tenant_id": tenant}
            return tenant

        if identity_store_factory is not None:
            selected_tenant = request.headers.get("X-Memory-Tenant")
            session_cookie = request.cookies.get("amc_session")
            csrf_cookie = request.cookies.get("amc_csrf")
            csrf_header = request.headers.get("X-CSRF-Token")
            token = session_cookie or presented
            if not token or not selected_tenant:
                raise HTTPException(
                    status_code=401,
                    detail="Session or API credential and X-Memory-Tenant are required",
                    headers={"WWW-Authenticate": "Bearer"},
                )
            if session_cookie and request.method not in ("GET", "HEAD", "OPTIONS"):
                if not csrf_cookie or not csrf_header or not hmac.compare_digest(csrf_cookie, csrf_header):
                    raise HTTPException(status_code=403, detail="CSRF validation failed")
            identity_store = identity_store_factory()
            try:
                identity = identity_store.authenticate_api_credential(secret=token) if presented and not session_cookie else None
                auth_type = "api_credential" if identity is not None else "session"
                if identity is None:
                    identity = identity_store.authenticate_session(
                        token=token, tenant_id=selected_tenant)
                if identity is None or identity.get("tenant_id") != selected_tenant:
                    raise HTTPException(status_code=401, detail="Invalid or expired identity")
                method = request.method.upper()
                safe_method = method in ("GET", "HEAD", "OPTIONS")
                role = identity.get("role")
                if role not in ("owner", "admin", "editor", "reader"):
                    raise HTTPException(status_code=403, detail="Membership role is invalid")
                if not safe_method and role == "reader":
                    raise HTTPException(status_code=403, detail="Reader membership is read-only")
                scopes = identity.get("scopes")
                if scopes is not None:
                    worker_mutation = (
                        request.method.upper() == "POST"
                        and request.url.path.startswith("/v1/tasks/")
                    )
                    required_scope = (
                        "tasks:execute" if worker_mutation
                        else ("memory:read" if safe_method else "memory:write")
                    )
                    if required_scope not in scopes and "memory:*" not in scopes:
                        raise HTTPException(status_code=403, detail="Credential scope is insufficient")
                identity["auth_type"] = auth_type
                request.state.identity = identity
                return selected_tenant
            finally:
                identity_store.close()

        if presented is None:
            raise HTTPException(
                status_code=401, detail="Bearer token required",
                headers={"WWW-Authenticate": "Bearer"},
            )
        raise HTTPException(status_code=403, detail="Invalid credential")

    def task_worker_auth(request: Request, t: str = Depends(auth)):
        identity = getattr(request.state, "identity", None) or {}
        scopes = identity.get("scopes") or []
        if identity.get("auth_type") != "api_credential":
            raise HTTPException(status_code=403, detail="Dedicated task worker credential required")
        if "tasks:execute" not in scopes:
            raise HTTPException(status_code=403, detail="Dedicated tasks:execute scope required")
        return t

    @app.get("/v1/auth/oidc/login", tags=["Identity"], summary="Start OIDC browser login")
    def oidc_login():
        from .oidc import OIDCClient, OIDCConfig
        try:
            config = OIDCConfig.from_env()
            authorization_url, transaction_cookie = OIDCClient(config).begin()
        except RuntimeError as exc:
            raise HTTPException(status_code=503, detail="OIDC login is not configured") from exc
        except Exception as exc:
            raise HTTPException(status_code=502, detail="OIDC provider discovery failed") from exc
        response = RedirectResponse(authorization_url, status_code=302)
        response.set_cookie(
            "amc_oidc_tx", transaction_cookie, max_age=600, path="/v1/auth/oidc",
            httponly=True, secure=config.cookie_secure, samesite="lax")
        return response

    @app.get("/v1/auth/oidc/callback", tags=["Identity"], summary="Complete OIDC browser login")
    def oidc_callback(request: Request, code: str | None = None, state: str | None = None):
        from .oidc import OIDCClient, OIDCConfig
        if not code or not state or not request.cookies.get("amc_oidc_tx"):
            raise HTTPException(status_code=400, detail="OIDC callback is incomplete")
        try:
            config = OIDCConfig.from_env()
            client = OIDCClient(config)
            transaction = client.verify_transaction(request.cookies["amc_oidc_tx"], state)
            claims = client.exchange_and_verify(code=code, transaction=transaction)
        except RuntimeError as exc:
            raise HTTPException(status_code=503, detail="OIDC login is not configured") from exc
        except Exception as exc:
            raise HTTPException(status_code=401, detail="OIDC authentication failed") from exc

        identity_store = identity_store_factory() if identity_store_factory else None
        if identity_store is None:
            raise HTTPException(status_code=503, detail="Identity control plane is unavailable")
        try:
            login = identity_store.complete_oidc_login(
                issuer=config.issuer, subject=claims["sub"],
                email=claims.get("email") if isinstance(claims.get("email"), str) else None,
                email_verified=claims.get("email_verified") is True,
                display_name=(claims.get("name") if isinstance(claims.get("name"), str) else
                              claims.get("preferred_username") if isinstance(claims.get("preferred_username"), str) else None),
                allow_signup=config.allow_signup, bootstrap_workspace=True,
                user_agent=request.headers.get("user-agent"))
        except LookupError as exc:
            raise HTTPException(status_code=403, detail="Account is not provisioned for this identity") from exc
        except PermissionError as exc:
            raise HTTPException(status_code=403, detail="Account is not active") from exc
        finally:
            identity_store.close()

        csrf_token = secrets.token_urlsafe(24)
        response = RedirectResponse("/dashboard/observatory.html", status_code=303)
        response.delete_cookie("amc_oidc_tx", path="/v1/auth/oidc",
                               secure=config.cookie_secure, samesite="lax")
        response.set_cookie(
            "amc_session", login["token"], max_age=43200, path="/",
            httponly=True, secure=config.cookie_secure, samesite="lax")
        response.set_cookie(
            "amc_csrf", csrf_token, max_age=43200, path="/",
            httponly=False, secure=config.cookie_secure, samesite="lax")
        response.set_cookie(
            "amc_tenant", login["tenants"][0]["tenant_id"], max_age=43200, path="/",
            httponly=False, secure=config.cookie_secure, samesite="lax")
        return response

    @app.get("/v1/identity/tenants", tags=["Identity"], summary="List active tenant memberships")
    def identity_tenants(request: Request,
                         credentials: HTTPAuthorizationCredentials | None = Depends(bearer)):
        token = request.cookies.get("amc_session")
        if not token and credentials and credentials.scheme.lower() == "bearer":
            token = credentials.credentials
        if not token or identity_store_factory is None:
            raise HTTPException(status_code=401, detail="Identity session or API credential required")
        identity_store = identity_store_factory()
        try:
            tenants = identity_store.list_session_tenants(token=token)
            if not tenants:
                credential = identity_store.authenticate_api_credential(secret=token)
                if credential is not None:
                    tenants = [{
                        "tenant_id": credential["tenant_id"],
                        "display_name": credential["tenant_id"],
                        "role": credential["role"],
                        "membership_version": credential["membership_version"],
                    }]
            if not tenants:
                raise HTTPException(status_code=401, detail="Invalid or expired identity")
            return {"items": tenants, "count": len(tenants)}
        finally:
            identity_store.close()

    @app.post("/v1/identity/tenants", status_code=201, tags=["Identity"],
              summary="Create a workspace owned by the current principal")
    def identity_create_tenant(item: TenantCreate, request: Request, response: Response,
                               t: str = Depends(auth)):
        identity = getattr(request.state, "identity", None) or {}
        principal_id = identity.get("principal_id")
        if identity.get("auth_type") != "session" or not principal_id:
            raise HTTPException(status_code=403, detail="Workspace creation requires a browser session")
        display_name = item.display_name.strip()
        if not display_name:
            raise HTTPException(status_code=422, detail="Workspace display name cannot be blank")
        tenant_id = "ws-" + uuid4().hex
        identity_store = identity_store_factory()
        try:
            identity_store.create_tenant(
                tenant_id=tenant_id, display_name=display_name,
                owner_principal_id=principal_id)
        finally:
            identity_store.close()
        secure_cookie = os.getenv("MEMORY_COOKIE_SECURE", "1") == "1"
        response.set_cookie("amc_tenant", tenant_id, max_age=43200, path="/",
                            httponly=False, secure=secure_cookie, samesite="lax")
        return {"tenant_id": tenant_id, "display_name": display_name,
                "role": "owner", "created": True}

    @app.post("/v1/identity/select-tenant", tags=["Identity"],
              summary="Switch the current browser session workspace")
    def identity_select_tenant(item: TenantSelect, request: Request, response: Response,
                               t: str = Depends(auth)):
        identity = getattr(request.state, "identity", None) or {}
        token = request.cookies.get("amc_session")
        if identity.get("auth_type") != "session" or not token:
            raise HTTPException(status_code=403, detail="Workspace switching requires a browser session")
        identity_store = identity_store_factory()
        try:
            memberships = identity_store.list_session_tenants(token=token)
            selected = next((row for row in memberships
                             if row.get("tenant_id") == item.tenant_id), None)
            if selected is None:
                raise HTTPException(status_code=403, detail="Principal is not an active member of this workspace")
        finally:
            identity_store.close()
        secure_cookie = os.getenv("MEMORY_COOKIE_SECURE", "1") == "1"
        response.set_cookie("amc_tenant", item.tenant_id, max_age=43200, path="/",
                            httponly=False, secure=secure_cookie, samesite="lax")
        return {"tenant_id": item.tenant_id, "display_name": selected.get("display_name"),
                "role": selected.get("role"), "selected": True}

    @app.post("/v1/identity/api-credentials", status_code=201, tags=["Identity"],
              summary="Create a tenant-scoped API credential for SDK integration")
    def identity_create_api_credential(item: CredentialCreate, request: Request,
                                       t: str = Depends(auth)):
        # API keys must not mint replacement credentials. Explicit human
        # sessions own the bootstrap step and receive the secret exactly once.
        identity = getattr(request.state, "identity", None) or {}
        if identity.get("auth_type") != "session" or identity.get("role") not in ("owner", "admin"):
            raise HTTPException(status_code=403, detail="Owner/Admin browser session required")
        if not item.name.strip():
            raise HTTPException(status_code=422, detail="Credential name cannot be blank")
        allowed = {"memory:read", "memory:write", "memory:*", "tasks:execute"}
        if any(scope not in allowed for scope in item.scopes) or len(set(item.scopes)) != len(item.scopes):
            raise HTTPException(status_code=422, detail="Invalid or duplicate credential scope")
        from datetime import timedelta
        store = identity_store_factory()
        try:
            issued = store.issue_api_credential(
                principal_id=identity["principal_id"], tenant_id=t,
                name=item.name.strip(), scopes=item.scopes,
                ttl=timedelta(days=item.expires_in_days) if item.expires_in_days else None,
            )
            return {**issued, "tenant_id": t, "name": item.name.strip(),
                    "scopes": item.scopes, "expires_in_days": item.expires_in_days}
        finally:
            store.close()

    @app.delete("/v1/identity/api-credentials/{credential_id}", tags=["Identity"],
                summary="Revoke one of your API credentials immediately")
    def identity_revoke_api_credential(credential_id: str, request: Request,
                                      t: str = Depends(auth)):
        identity = getattr(request.state, "identity", None) or {}
        if identity.get("auth_type") != "session":
            raise HTTPException(status_code=403, detail="Browser session required")
        cid = require_uuid(credential_id)
        store = identity_store_factory()
        try:
            revoked = store.revoke_api_credential(
                credential_id=cid, principal_id=identity["principal_id"])
            if not revoked:
                raise HTTPException(status_code=404, detail="Credential not found")
            return {"credential_id": cid, "revoked": True}
        finally:
            store.close()

    @app.get("/v1/identity/me", tags=["Identity"], summary="Get the authenticated principal and tenant membership")
    def identity_me(request: Request, t: str = Depends(auth)):
        identity = getattr(request.state, "identity", None) or {}
        if identity.get("auth_type") == "legacy":
            return {"tenant_id": t, "auth_type": "legacy_bearer"}
        return {
            "principal_id": identity.get("principal_id"),
            "tenant_id": t,
            "role": identity.get("role"),
            "membership_version": identity.get("membership_version"),
            "auth_type": identity.get("auth_type"),
        }

    @app.post("/v1/auth/logout", tags=["Identity"], summary="Revoke the current session")
    def identity_logout(request: Request, response: Response,
                        t: str = Depends(auth)):
        identity = getattr(request.state, "identity", None) or {}
        if identity.get("auth_type") == "session" and identity_store_factory is not None:
            identity_store = identity_store_factory()
            try:
                identity_store.revoke_session(
                    session_id=identity["session_id"],
                    principal_id=identity["principal_id"])
            finally:
                identity_store.close()
        secure_cookie = os.getenv("MEMORY_COOKIE_SECURE", "1") == "1"
        response.delete_cookie("amc_session", path="/", httponly=True,
                                secure=secure_cookie, samesite="lax")
        response.delete_cookie("amc_csrf", path="/", secure=secure_cookie, samesite="lax")
        response.delete_cookie("amc_tenant", path="/", secure=secure_cookie, samesite="lax")
        response.delete_cookie("amc_oidc_tx", path="/v1/auth/oidc", httponly=True,
                                secure=secure_cookie, samesite="lax")
        return {"logged_out": True}

    @app.get(
        "/v1/health", tags=["System"], summary="Health check", response_model=HealthResponse,
        description="Unauthenticated liveness only. Does not prove database, graph, vector or Temporal readiness.",
    )
    def health():
        return {"status": "alive", "contract_version": CONTRACT_VERSION}

    @app.get(
        "/v1/ready", tags=["System"], summary="PostgreSQL readiness",
        response_model=ReadinessResponse,
        description="Authenticated readiness check against the canonical PostgreSQL store only. Does not imply AGE, embedding models, object store or Temporal availability.",
        responses={503: {"description": "Canonical PostgreSQL store is unavailable."}},
    )
    def ready(t: str = Depends(auth)):
        try:
            db = store_factory()
            try:
                ok = db.conn.execute("SELECT 1").fetchone()
                if not ok or ok[0] != 1:
                    raise RuntimeError("Unhealthy database response")
            finally:
                db.close()
        except Exception:
            raise HTTPException(status_code=503, detail="Canonical memory store is unavailable")
        return {"status": "ready", "checks": {"postgresql": "ready"},
                "contract_version": CONTRACT_VERSION}

    @app.get(
        "/v1/capabilities", tags=["System"], summary="Discover enabled capabilities", response_model=CapabilitiesResponse,
        description="Returns configured capability flags. Treat unavailable capabilities as unsupported on this instance.",
    )
    def get_capabilities(t: str = Depends(auth)):
        return {
            "contract_version": CONTRACT_VERSION,
            "tenant_id": t,
            "capabilities": capabilities(**(capability_flags or {})),
        }

    @app.get(
        "/v1/evaluation/search-config", tags=["System"],
        summary="Attest effective search aliases for isolated evaluation",
        description=(
            "Authenticated, read-only inspection of the live search adapter. "
            "Evaluation runners must verify this before comparing alias ablations. "
            "A search implementation that cannot expose its effective alias mapping "
            "returns 409 rather than inventing a disabled configuration."
        ),
    )
    def get_evaluation_search_config(t: str = Depends(auth)):
        if search_factory is None:
            raise HTTPException(status_code=503, detail="Search adapter is unavailable")
        service = search_factory()
        try:
            mapping = getattr(service, "query_aliases", None)
            if not isinstance(mapping, dict) or not all(
                isinstance(k, str) and isinstance(v, str)
                for k, v in mapping.items()
            ):
                raise HTTPException(
                    status_code=409, detail="Search adapter cannot attest effective aliases"
                )
            encoded = json.dumps(
                mapping, ensure_ascii=False, sort_keys=True, separators=(",", ":")
            ).encode("utf-8")
            return {
                "tenant_id": t,
                "aliases_enabled": bool(mapping),
                "alias_count": len(mapping),
                "alias_sha256": hashlib.sha256(encoded).hexdigest(),
            }
        finally:
            close = getattr(service, "close", None)
            if callable(close):
                close()

    @app.post(
        "/v1/memories", status_code=201, tags=["Memory"], summary="Store a memory claim",
        response_model=MemoryWriteResponse,
        response_model_exclude_none=True,
        description=(
            "Writes a provenance-aware claim to the canonical store. valid_from/valid_to "
            "describe real-world validity; valid_to is exclusive. To correct a claim, "
            "supply replaces_id for an active claim with the same subject and predicate. "
            "Tenant identity is derived from the API credential, never from request JSON."
        ),
    )
    def add_claim(item: Claim, request: Request, t: str = Depends(auth)):
        from .postgres import IdempotencyConflict
        try:
            valid_from = aware_iso(item.valid_from)
            valid_to = aware_iso(item.valid_to)
            db = store_factory()
            try:
                kwargs=dict(
                    tenant_id=t, subject_id=item.subject_id, predicate=item.predicate,
                    value=item.value, source_id=item.source_id, valid_from=valid_from,
                    valid_to=valid_to, replaces_id=item.replaces_id,
                    object_sha256=item.object_sha256,
                )
                key=request.headers.get("Idempotency-Key")
                mid=(db.remember_idempotent(idempotency_key=key,**kwargs)
                     if key is not None else db.remember(**kwargs))
                response={"id":mid,"tenant_id":t}
                if embedder is not None and auto_embed:
                    try:
                        model_id,vector=embedder({"subject_id":item.subject_id,
                            "predicate":item.predicate,"value":item.value})
                        db.store_embedding(tenant_id=t,memory_id=mid,
                                           model_id=model_id,vector=vector)
                        response["embedded"]=True
                    except Exception:
                        # Canonical claim is committed; a projection worker can
                        # retry vector indexing. Vector failure must not fail a write.
                        response["embedded"]=False
            finally:
                db.close()
            return response
        except IdempotencyConflict as exc:
            raise HTTPException(status_code=409,detail=str(exc))
        except ValueError as exc:
            raise HTTPException(status_code=422,detail=str(exc))

    @app.get(
        "/v1/memories", tags=["Memory"], summary="Browse tenant claims",
        response_model=MemoryReadResponse,
        response_model_exclude_none=True,
        description=(
            "Newest-first browse of canonical claims for the authenticated tenant. "
            "include_superseded=true keeps replaced and forgotten claims so the audit "
            "trail is visible; known_at answers 'what did we believe then'. "
            "Read-only: this endpoint never mutates state."
        ),
    )
    def list_memories(subject_id: str | None = None, predicate: str | None = None,
                      include_superseded: bool = False,
                      valid_at: str | None = None, known_at: str | None = None,
                      limit: int = 100, offset: int = 0,
                      t: str = Depends(auth)):
        try:
            db = store_factory()
            try:
                items = db.list_claims(
                    tenant_id=t, subject_id=subject_id, predicate=predicate,
                    include_superseded=include_superseded,
                    valid_at=aware_iso(valid_at), known_at=aware_iso(known_at),
                    limit=limit, offset=offset,
                )
            finally:
                db.close()
            return {"contract_version": CONTRACT_VERSION, "items": items,
                    "count": len(items), "limit": limit, "offset": offset}
        except (ValueError, TypeError) as exc:
            raise HTTPException(status_code=422, detail=str(exc))

    @app.get(
        "/v1/predicate-policies", tags=["Memory"],
        summary="List trusted predicate cardinality policies",
        description=(
            "Cardinality is tenant-scoped trusted configuration stored in "
            "memory_predicate_policies. Unlisted predicates fall back to the "
            "instance default (MEMORY_DEFAULT_CARDINALITY, 'one' unless the operator "
            "chose 'many'), so a room cannot hold two current temperatures unless an "
            "operator explicitly declares that predicate multi-valued. Models and "
            "callers cannot change it."
        ),
    )
    def list_predicate_policies(t: str = Depends(auth)):
        db = store_factory()
        try:
            items = db.list_predicate_policies(tenant_id=t)
        finally:
            db.close()
        return {"tenant_id": t,
                "default": getattr(db, "default_cardinality", "one"),
                "items": items}

    @app.put(
        "/v1/predicate-policies/{predicate}", tags=["Memory"],
        summary="Set trusted predicate cardinality",
        description=(
            "Operator action, not model output. Changing a predicate that already has "
            "claims is refused (409) until those claims are reconciled, so history can "
            "never be silently reinterpreted."
        ),
    )
    def set_predicate_policy(predicate: str, item: PredicatePolicyWrite,
                             t: str = Depends(auth)):
        if not re.fullmatch(r"[a-z][a-z0-9_]{0,99}", predicate):
            raise HTTPException(
                status_code=422,
                detail="predicate must be short snake_case (a-z, 0-9, _)")
        try:
            db = store_factory()
            try:
                db.set_predicate_cardinality(
                    tenant_id=t, predicate=predicate,
                    cardinality=item.cardinality)
            finally:
                db.close()
        except ValueError as exc:
            message = str(exc)
            status = 409 if "reconciliation" in message else 422
            raise HTTPException(status_code=status, detail=message)
        return {"tenant_id": t, "predicate": predicate,
                "cardinality": item.cardinality, "updated": True}

    @app.get(
        "/v1/memories/{subject_id}", tags=["Memory"], summary="Recall claims for a subject",
        response_model=MemoryReadResponse,
        response_model_exclude_none=True,
        description=(
            "Returns claims valid at valid_at as known at known_at. Both timestamps "
            "must include a timezone. Omitted timestamps default to the current time."
        ),
    )
    def recall(subject_id: str, predicate: str | None = None,
               valid_at: str | None = None, known_at: str | None = None,
               t: str = Depends(auth)):
        try:
            va = aware_iso(valid_at)
            ka = aware_iso(known_at)
            db = store_factory()
            try:
                return {
                    "contract_version": CONTRACT_VERSION,
                    "items": db.recall(
                        tenant_id=t, subject_id=subject_id, predicate=predicate,
                        valid_at=va, known_at=ka,
                    ),
                }
            finally:
                db.close()
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc))

    @app.delete(
        "/v1/memories/{memory_id}", tags=["Memory"],
        summary="Soft-forget one memory claim",
        description=(
            "Withdraws belief in the claim: it immediately disappears from "
            "active recall and search while the bitemporal audit history and "
            "the claim row are retained. Emits a durable "
            "memory.claim.forgotten event. This is not a hard delete; erasure "
            "compliance workflows are a separate concern."
        ),
    )
    def forget_memory(memory_id: str, t: str = Depends(auth)):
        memory_id = require_uuid(memory_id)
        db = store_factory()
        try:
            forgotten = db.forget(tenant_id=t, memory_id=memory_id)
        finally:
            db.close()
        if not forgotten:
            raise HTTPException(status_code=404, detail="Active claim not found")
        return {"forgotten": [memory_id], "audit_retained": True}

    @app.delete(
        "/v1/memories", tags=["Memory"],
        summary="Soft-forget active claims by subject/predicate filter",
        description=(
            "Bulk soft-forget of every active claim matching the optional "
            "subject_id and predicate filters; at least one filter is required. "
            "Each forgotten claim emits a durable memory.claim.forgotten event. "
            "Audit history is retained."
        ),
    )
    def forget_memories(subject_id: str | None = None, predicate: str | None = None,
                        t: str = Depends(auth)):
        if not subject_id and not predicate:
            raise HTTPException(status_code=422,
                                detail="Provide subject_id and/or predicate")
        db = store_factory()
        try:
            forgotten = db.forget_many(tenant_id=t, subject_id=subject_id,
                                       predicate=predicate)
        finally:
            db.close()
        return {"forgotten": forgotten, "count": len(forgotten), "audit_retained": True}

    @app.put(
        "/v1/objects", tags=["Objects"], summary="Store an evidence object",
        responses={201: {"description": "Object stored; SHA-256 returned in X-Content-SHA256."},
                   413: {"description": "Object exceeds the configured size limit."},
                   503: {"description": "Object storage is not configured."}},
    )
    async def put_object(request: Request, t: str = Depends(auth)):
        if object_store_factory is None:
            raise HTTPException(status_code=503, detail="Object storage is not configured")
        data = await request.body()
        if len(data) > 10 * 1024 * 1024:
            raise HTTPException(status_code=413, detail="Object exceeds 10 MiB limit")
        try:
            store = object_store_factory()
            digest = store.put(data)
            db = store_factory()
            try:
                db.register_object(
                    tenant_id=t, digest=digest, byte_size=len(data),
                    content_type=request.headers.get("content-type","application/octet-stream"),
                )
            finally:
                db.close()
            return Response(status_code=201, headers={"X-Content-SHA256": digest},
                             media_type="application/json",
                             content='{"sha256":"' + digest + '","size":' + str(len(data)) + '}')
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc))
        except Exception:
            raise HTTPException(status_code=503, detail="Object storage write or ownership registration failed")

    @app.get(
        "/v1/objects/{digest}", tags=["Objects"], summary="Retrieve an evidence object",
        responses={404: {"description": "Object does not exist."},
                   503: {"description": "Object storage is not configured."}},
    )
    def get_object(digest: str, t: str = Depends(auth)):
        if object_store_factory is None:
            raise HTTPException(status_code=503, detail="Object storage is not configured")
        try:
            db = store_factory()
            try:
                allowed = db.object_accessible(tenant_id=t,digest=digest)
            finally:
                db.close()
            if not allowed:
                raise HTTPException(status_code=404, detail="Object not found")
            store = object_store_factory()
            data = store.get(digest)
            return Response(content=data, media_type="application/octet-stream",
                            headers={"X-Content-SHA256": digest})
        except HTTPException:
            raise
        except FileNotFoundError:
            raise HTTPException(status_code=404, detail="Object not found")
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc))
        except Exception:
            raise HTTPException(status_code=503, detail="Object storage read failed")

    @app.post(
        "/v1/observations", status_code=201, tags=["Observations"],
        summary="Record a device observation",
        description="Stores a tenant-scoped, idempotent observation. Repeated identical source_event_id returns 200; conflicting reuse is rejected.",
        responses={200: {"description": "Identical observation already existed."}},
    )
    def add_observation(item: ObservationWrite, t: str = Depends(auth)):
        try:
            db = store_factory()
            try:
                inserted = db.record_observation(
                    tenant_id=t, device_id=item.device_id,
                    source_event_id=item.source_event_id,
                    observed_at=aware_iso(item.observed_at), property=item.property,
                    value=item.value, unit=item.unit, source_id=item.source_id)
            finally:
                db.close()
            return Response(status_code=201 if inserted else 200,
                            media_type="application/json",
                            content='{"accepted":true,"duplicate":' + ('false' if inserted else 'true') + '}')
        except ValueError as exc:
            raise HTTPException(status_code=409, detail=str(exc))

    @app.get(
        "/v1/observations/{device_id}/aggregate", tags=["Observations"],
        summary="Aggregate observations over an event-time range",
    )
    def aggregate_observations(device_id: str, property: str,
                               start_at: str, end_at: str,
                               t: str = Depends(auth)):
        try:
            db=store_factory()
            try:
                result=db.aggregate_observations(
                    tenant_id=t,device_id=device_id,property=property,
                    start_at=aware_iso(start_at),end_at=aware_iso(end_at))
            finally:
                db.close()
            return {"tenant_id":t,"device_id":device_id,"property":property,
                    "aggregate":result}
        except ValueError as exc:
            raise HTTPException(status_code=422,detail=str(exc))

    @app.get(
        "/v1/observations/{device_id}", tags=["Observations"],
        summary="Query observations for a device",
    )
    def get_observations(device_id: str, property: str, limit: int = 100,
                         start_at: str | None = None, end_at: str | None = None,
                         t: str = Depends(auth)):
        try:
            db = store_factory()
            try:
                items = db.observations(tenant_id=t, device_id=device_id,
                                        property=property, limit=limit,
                                        start_at=aware_iso(start_at),
                                        end_at=aware_iso(end_at))
            finally:
                db.close()
            return {"tenant_id": t, "device_id": device_id,
                    "property": property, "items": items}
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc))

    @app.get(
        "/v1/memories/{memory_id}/sources", tags=["Memory"],
        summary="List provenance sources linked to a memory",
    )
    def get_memory_sources(memory_id: str, t: str = Depends(auth)):
        memory_id = require_uuid(memory_id)
        try:
            db=store_factory()
            try:
                items=db.sources_for_memory(tenant_id=t,memory_id=memory_id)
            finally:
                db.close()
            return {"memory_id":memory_id,"sources":items}
        except ValueError as exc:
            raise HTTPException(status_code=422,detail=str(exc))

    @app.put(
        "/v1/memories/{memory_id}/embedding", tags=["Retrieval"],
        summary="Attach a caller-generated embedding to a memory",
    )
    def put_embedding(memory_id: str, item: EmbeddingWrite,
                      t: str = Depends(auth)):
        memory_id = require_uuid(memory_id)
        if not (capability_flags or {}).get("semantic", False):
            raise HTTPException(status_code=503, detail="Vector indexing is disabled on this instance")
        try:
            db = store_factory()
            try:
                db.store_embedding(tenant_id=t,memory_id=memory_id,
                                   model_id=item.model_id,vector=item.embedding)
            finally:
                db.close()
            return {"memory_id":memory_id,"model_id":item.model_id,
                    "dimensions":len(item.embedding),"indexed":True}
        except (ValueError, PermissionError) as exc:
            raise HTTPException(status_code=422, detail=str(exc))

    @app.post(
        "/v1/entities", status_code=201, tags=["Knowledge Graph"],
        summary="Create or update a canonical entity",
    )
    def put_entity(item: EntityWrite, t: str = Depends(auth)):
        try:
            db=store_factory()
            try:
                db.upsert_entity(tenant_id=t,entity_id=item.entity_id,
                    entity_type=item.entity_type,canonical_name=item.canonical_name,
                    aliases=item.aliases,attributes=item.attributes)
            finally:
                db.close()
            return {"entity_id":item.entity_id,"canonical_name":item.canonical_name}
        except ValueError as exc:
            raise HTTPException(status_code=422,detail=str(exc))

    @app.get(
        "/v1/entities/resolve", tags=["Knowledge Graph"],
        summary="Resolve a canonical entity name or alias",
    )
    def resolve_entity(name: str, t: str = Depends(auth)):
        try:
            db=store_factory()
            try:
                entity=db.resolve_entity(tenant_id=t,name=name)
            finally:
                db.close()
            if entity is None:
                raise HTTPException(status_code=404,detail="Entity not found")
            return entity
        except ValueError as exc:
            raise HTTPException(status_code=409,detail=str(exc))

    @app.post(
        "/v1/edges", status_code=201, tags=["Knowledge Graph"],
        summary="Create a canonical entity relationship and optionally project it to AGE",
    )
    def put_edge(item: EdgeWrite, t: str = Depends(auth)):
        try:
            db=store_factory()
            try:
                edge_id=db.add_edge(tenant_id=t,from_entity=item.from_entity,
                    predicate=item.predicate,to_entity=item.to_entity,
                    source_memory_id=item.source_memory_id)
                projected=0
                if (capability_flags or {}).get("graph",False):
                    from .age_graph import AgeProjection
                    graph=AgeProjection(db.conn)
                    graph.initialize()
                    projected=graph.project_pending(tenant_id=t).projected
            finally:
                db.close()
            return {"edge_id":edge_id,"projected_to_age":projected}
        except (ValueError,PermissionError) as exc:
            raise HTTPException(status_code=422,detail=str(exc))

    @app.get(
        "/v1/events", tags=["Events"], summary="Replay durable memory events",
        description="Polls the tenant-scoped durable event log. Pass the previous page's next_cursor as after to continue without losing events.",
    )
    def get_events(after: str | None = None, limit: int = 100,
                   t: str = Depends(auth)):
        try:
            db = store_factory()
            try:
                items = db.events_after(tenant_id=t, after=after, limit=limit)
            finally:
                db.close()
            return {"items": items,
                    "next_cursor": items[-1]["event_id"] if items else after,
                    "has_more": len(items) == limit}
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc))

    @app.get(
        "/v1/events/stream", tags=["Events"], summary="Subscribe to memory events (SSE)",
        description="Server-Sent Events stream. Supports Last-Event-ID or after cursor for replay after reconnect. Each connection is bounded to 30 seconds; reconnect with the last received event ID.",
    )
    async def stream_events(request: Request, after: str | None = None,
                            max_seconds: int = 30, t: str = Depends(auth)):
        if not 1 <= max_seconds <= 30:
            raise HTTPException(status_code=422, detail="max_seconds must be between 1 and 30")
        cursor = after or request.headers.get("last-event-id")
        async def generate():
            last_id = cursor
            loop = asyncio.get_running_loop()
            deadline = loop.time() + max_seconds
            while loop.time() < deadline and not await request.is_disconnected():
                try:
                    db = store_factory()
                    try:
                        items = await asyncio.to_thread(
                            db.events_after, tenant_id=t, after=last_id, limit=100)
                    finally:
                        await asyncio.to_thread(db.close)
                except ValueError as exc:
                    yield "event: error\ndata: " + json.dumps({"detail":str(exc)}) + "\n\n"
                    return
                if items:
                    for item in items:
                        last_id = item["event_id"]
                        payload = {"event_id":last_id,"event_type":item["event_type"],
                                   "payload":item["payload"],"recorded_at":str(item["recorded_at"])}
                        yield "id: " + last_id + "\nevent: " + item["event_type"] + "\ndata: " + json.dumps(payload,default=str) + "\n\n"
                else:
                    yield ": keepalive\n\n"
                    await asyncio.sleep(0.5)
        return StreamingResponse(generate(), media_type="text/event-stream",
                                 headers={"Cache-Control":"no-cache","X-Accel-Buffering":"no"})

    @app.post(
        "/v1/webhooks", status_code=201, tags=["Events"],
        summary="Create a signed, durable webhook subscription",
    )
    def create_webhook(item: WebhookCreate, t: str = Depends(auth)):
        import hashlib, hmac
        from .webhooks import WebhookStore, validate_target
        master=webhook_signing_key or os.getenv("MEMORY_WEBHOOK_SIGNING_KEY")
        allowed=webhook_allowed_hosts
        if allowed is None:
            allowed={x.strip().lower() for x in os.getenv("MEMORY_WEBHOOK_ALLOWED_HOSTS","").split(",") if x.strip()}
        if not master or len(master)<32:
            raise HTTPException(status_code=503,detail="Webhook signing key is not configured")
        try:
            target=validate_target(item.target_url,set(allowed))
            db=store_factory()
            try:
                store=WebhookStore(db.conn)
                subscription_id=store.create(tenant_id=t,target_url=target,event_types=item.event_types)
            finally:
                db.close()
            secret=hmac.new(master.encode(),("agent-memory-webhook:"+subscription_id).encode(),hashlib.sha256).hexdigest()
            return {"subscription_id":subscription_id,"active":True,
                    "signing_secret":secret,"signature_header":"X-Memory-Signature",
                    "signature_format":"sha256=HMAC-SHA256(secret, timestamp + '.' + raw_request_body)",
                    "timestamp_header":"X-Memory-Timestamp",
                    "delivery_header":"X-Memory-Delivery"}
        except ValueError as exc:
            raise HTTPException(status_code=422,detail=str(exc))

    @app.get("/v1/webhooks",tags=["Events"],summary="List this tenant's webhook subscriptions")
    def list_webhooks(t: str = Depends(auth)):
        from .webhooks import WebhookStore
        db=store_factory()
        try:
            return {"items":WebhookStore(db.conn).list(tenant_id=t)}
        finally:
            db.close()

    @app.get("/v1/webhooks/{subscription_id}/deliveries",tags=["Events"],
             summary="Inspect delivery attempts for a tenant-owned webhook")
    def webhook_deliveries(subscription_id: str,limit: int=100,t: str = Depends(auth)):
        from .webhooks import WebhookStore
        try:
            subscription_id=str(UUID(subscription_id))
            db=store_factory()
            try:
                items=WebhookStore(db.conn).deliveries(tenant_id=t,subscription_id=subscription_id,limit=limit)
            finally:
                db.close()
            return {"items":items}
        except ValueError as exc:
            raise HTTPException(status_code=422,detail=str(exc))

    @app.post("/v1/webhooks/deliveries/{delivery_id}/replay",tags=["Events"],
              summary="Requeue a dead webhook delivery belonging to this tenant")
    def replay_webhook_delivery(delivery_id: str,t: str = Depends(auth)):
        from .webhooks import WebhookStore
        try:
            delivery_id=str(UUID(delivery_id))
            db=store_factory()
            try:
                replayed=WebhookStore(db.conn).requeue_dead(tenant_id=t,delivery_id=delivery_id)
            finally:
                db.close()
            if not replayed:
                raise HTTPException(status_code=404,detail="Dead webhook delivery not found")
            return {"delivery_id":delivery_id,"requeued":True}
        except ValueError as exc:
            raise HTTPException(status_code=422,detail=str(exc))

    @app.delete("/v1/webhooks/{subscription_id}",tags=["Events"],
                summary="Revoke this tenant's webhook subscription")
    def revoke_webhook(subscription_id: str,t: str = Depends(auth)):
        from .webhooks import WebhookStore
        try:
            db=store_factory()
            try:
                revoked=WebhookStore(db.conn).revoke(tenant_id=t,subscription_id=subscription_id)
            finally:
                db.close()
            if not revoked:
                raise HTTPException(status_code=404,detail="Webhook subscription not found")
            return {"subscription_id":subscription_id,"revoked":True}
        except ValueError as exc:
            raise HTTPException(status_code=422,detail=str(exc))

    @app.post("/v1/events/outbox/{event_id}/replay",tags=["Events"],
              summary="Replay a dead transactional outbox event for this tenant")
    def replay_outbox_event(event_id: str,t: str = Depends(auth)):
        from .outbox import OutboxWorker
        try:
            event_id=str(UUID(event_id))
            db=store_factory()
            try:
                replayed=OutboxWorker(db.conn).requeue_dead(
                    tenant_id=t,event_id=event_id)
            finally:
                db.close()
            if not replayed:
                raise HTTPException(status_code=404,detail="Dead outbox event not found")
            return {"event_id":event_id,"requeued":True}
        except ValueError as exc:
            raise HTTPException(status_code=422,detail=str(exc))

    @app.post(
        "/v1/memories/process", status_code=200, tags=["Memory"],
        summary="Process extracted facts into canonical memories",
        description=("Runs deterministic validation, confidence filtering, exact-fact deduplication, "
                     "relation classification (DUPLICATE / SUPERSEDES / CONTRADICTION / MERGED / CREATED), "
                     "optional consolidation when a candidate sets merge=true, provenance linking, "
                     "entity alias resolution and bitemporal fact replacement. "
                     "The caller supplies structured candidates from its own local model/rules extractor; "
                     "this endpoint does not pretend to extract facts from arbitrary text by itself."),
    )
    def process_memories(item: ProcessRequest, t: str = Depends(auth)):
        from .processing import MemoryProcessor
        db = store_factory()
        try:
            if any(not isinstance(turn, str) or not turn.strip() or len(turn) > 2000
                   for turn in item.context_turns):
                raise HTTPException(status_code=422, detail="context_turns must contain nonempty text of at most 2000 characters each")
            if item.ground_with_memory and item.observed_at is not None:
                # Historical backfills require a historical evidence snapshot;
                # current-state retrieval must never rewrite history by mistake.
                raise HTTPException(status_code=422, detail="Evidence grounding supports live revisions only, not historical replay")
            provider_extractor = None
            if item.candidates is not None:
                if item.context_turns or item.ground_with_memory:
                    raise HTTPException(status_code=422, detail="Cannot mix candidate facts with server-side context or grounding")
                extractor = lambda _text: item.candidates
            elif memory_extractor_factory is not None:
                provider_extractor = memory_extractor_factory(t)
                if not callable(provider_extractor):
                    raise RuntimeError("Configured local memory extractor is unavailable")
                if item.ground_with_memory:
                    from .evidence import evidence_from_hits, guard_retractions
                    grounded = getattr(provider_extractor, "extract_with_evidence", None)
                    if not callable(grounded):
                        raise HTTPException(status_code=422, detail="Extractor does not support evidence-grounded revision")
                    if search_factory is None:
                        raise HTTPException(status_code=503, detail="Grounding requires a search adapter")
                    query_embedding = None
                    query_model = None
                    if embedder is not None and auto_embed and (capability_flags or {}).get("semantic", False):
                        try:
                            query_embedding = embedder.embed_text(item.text)
                            query_model = embedder.model_id
                        except Exception:
                            # Semantic provider unavailable: canonical SQL/FTS
                            # may still retrieve evidence. No fabricated hits.
                            pass
                    search = search_factory()
                    try:
                        report = search.search_detailed(
                            tenant_id=t, query=item.text,
                            embedding=query_embedding, model_id=query_model,
                            limit=8,
                        )
                        evidence = evidence_from_hits(report.hits)
                    finally:
                        close = getattr(search, "close", None)
                        if callable(close):
                            close()
                    def extractor(text):
                        proposed = grounded(text, item.context_turns, evidence)
                        return guard_retractions(proposed, evidence)
                elif item.context_turns:
                    contextual = getattr(provider_extractor, "extract_with_context", None)
                    if not callable(contextual):
                        raise HTTPException(status_code=422, detail="Configured extractor does not support explicit context resolution")
                    extractor = lambda text: contextual(text, item.context_turns)
                else:
                    extractor = provider_extractor
            else:
                raise HTTPException(
                    status_code=503,
                    detail="No local memory extractor configured; provide candidates or configure memory_extractor_factory",
                )
            processor = MemoryProcessor(
                db,
                confidence_threshold=item.confidence_threshold,
                entity_resolver=_subject_resolver(db),
                # External model/vector calls must not hold SQL locks. In strict
                # batches, embed only AFTER the canonical transaction commits.
                embedder=embedder if (embedder is not None and auto_embed
                                      and not item.atomic_batch) else None,
            )
            observed_at = None
            if item.observed_at is not None:
                try:
                    observed_at = datetime.fromisoformat(
                        item.observed_at.replace("Z", "+00:00"))
                except ValueError as exc:
                    raise HTTPException(
                        status_code=422,
                        detail="observed_at must be a timezone-aware ISO-8601 timestamp") from exc
                if observed_at.tzinfo is None:
                    raise HTTPException(
                        status_code=422,
                        detail="observed_at must carry a timezone offset")
                if observed_at > datetime.now(timezone.utc):
                    raise HTTPException(
                        status_code=422,
                        detail="observed_at cannot be in the future")
            if item.atomic_batch:
                if observed_at is not None:
                    # The current explicit-withdrawal path records knowledge
                    # time at mutation, not a historical snapshot. Reject
                    # backdated compound operations until the full bitemporal
                    # transaction semantics are implemented.
                    raise HTTPException(
                        status_code=422,
                        detail="Atomic batch does not support historical observed_at",
                    )
                # Materialize model output exactly once outside the transaction.
                # Reject unbounded outputs before acquiring any SQL locks.
                from itertools import islice
                atomic_context = getattr(db, "atomic_candidate_batch", None)
                if not callable(atomic_context):
                    raise HTTPException(
                        status_code=503,
                        detail="Atomic batch requires the PostgreSQL canonical store",
                    )
                candidates = list(islice(iter(extractor(item.text)), 501))
                if not 1 <= len(candidates) <= 500:
                    raise HTTPException(
                        status_code=422, detail="Atomic batch requires 1..500 candidates",
                    )
                with atomic_context(tenant_id=t, candidates=candidates):
                    report = processor.process(
                        tenant_id=t, text=item.text, source_id=item.source_id,
                        extractor=lambda _text: candidates, observed_at=observed_at,
                    )
                    # The ordinary processor deliberately supports partial
                    # acceptance. Strict mode must turn that into a rollback,
                    # including old-claim withdrawals and their durable outbox.
                    if (report.rejected or
                            any(r.get("relation") == "NOOP" for r in report.relations)):
                        raise HTTPException(
                            status_code=409,
                            detail="Atomic batch rolled back: rejected candidate or unmet RETRACT precondition",
                        )
                # Semantic vectors are projections, not canonical claims.
                # Never invoke an external embedding model while holding a
                # multi-key database lock. Report best-effort failures honestly.
                if embedder is not None and auto_embed:
                    for candidate, relation in zip(candidates, report.relations):
                        if relation.get("relation") in ("DUPLICATE", "RETRACTED", "NOOP"):
                            continue
                        memory_id = relation["memory_id"]
                        try:
                            model_id, vector = embedder(candidate)
                            db.store_embedding(
                                tenant_id=t, memory_id=memory_id,
                                model_id=model_id, vector=vector,
                            )
                        except Exception:
                            report.embedding_failures.append(memory_id)
            else:
                report = processor.process(
                    tenant_id=t, text=item.text, source_id=item.source_id,
                    extractor=extractor, observed_at=observed_at,
                )
            result = {
                "tenant_id": t,
                "created": report.created,
                "duplicates": report.duplicates,
                "rejected": report.rejected,
                "replaced": report.replaced,
                "relations": report.relations,
                "embedding_failures": report.embedding_failures,
            }
            if item.atomic_batch:
                result["atomic_batch"] = True
            if provider_extractor is not None:
                snapshot = getattr(provider_extractor, "attestation_snapshot", None)
                if callable(snapshot):
                    result["model_call_attestation"] = snapshot()
            return result
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc))
        except RuntimeError as exc:
            raise HTTPException(status_code=503, detail="Local memory extractor unavailable or invalid") from exc
        finally:
            db.close()

    @app.post(
        "/v1/workflows/memory-verifications", status_code=202, tags=["Workflows"],
        summary="Start a durable Temporal memory verification workflow",
        description="Starts the registered VerifyMemoryWorkflow. Requires a separately running Temporal Worker on the configured task queue.",
        responses={503: {"description": "Temporal client is not configured or unavailable."}},
    )
    async def start_memory_verification(item: MemoryVerificationRequest,
                                        request: Request,
                                        t: str = Depends(auth)):
        if temporal_client_factory is None or not temporal_task_queue:
            raise HTTPException(status_code=503,detail="Temporal workflow runtime is not configured")
        try:
            memory_id=str(UUID(item.memory_id))
            client=await temporal_client_factory()
            workflow_id=t+":"+(item.workflow_id or "memory-verify-"+str(uuid4()))
            identity = getattr(request.state, "identity", None) or {}
            if identity.get("auth_type") == "legacy":
                if os.getenv("MEMORY_TEMPORAL_REQUIRE_RLS", "0") == "1":
                    raise HTTPException(status_code=403, detail="Legacy credentials cannot enqueue revocable identity-bound work")
            workflow_request = {
                "tenant_id": t,
                "memory_id": memory_id,
                "principal_id": identity.get("principal_id"),
                "session_id": identity.get("session_id"),
                "credential_id": identity.get("credential_id"),
                "membership_version": identity.get("membership_version"),
            }
            handle=await client.start_workflow(
                "VerifyMemoryWorkflow",
                workflow_request,
                id=workflow_id,task_queue=temporal_task_queue,
            )
            return {"workflow_id":handle.id,"run_id":getattr(handle,"result_run_id",None),
                    "workflow_type":"VerifyMemoryWorkflow","status":"STARTED"}
        except HTTPException:
            raise
        except ValueError as exc:
            raise HTTPException(status_code=422,detail="memory_id must be a valid UUID")
        except Exception:
            raise HTTPException(status_code=503,detail="Temporal workflow start failed")

    @app.get(
        "/v1/workflows/{workflow_id}", tags=["Workflows"],
        summary="Describe a Temporal workflow execution",
    )
    async def describe_workflow(workflow_id: str,t: str = Depends(auth)):
        if not workflow_id.startswith(t+":"):
            raise HTTPException(status_code=404,detail="Temporal workflow execution not found")
        if temporal_client_factory is None or not temporal_task_queue:
            raise HTTPException(status_code=503,detail="Temporal workflow runtime is not configured")
        try:
            client=await temporal_client_factory()
            description=await client.get_workflow_handle(workflow_id).describe()
            status=getattr(description.status,"name",str(description.status))
            return {"workflow_id":workflow_id,"run_id":description.run_id,
                    "status":status,"workflow_type":str(getattr(description,"workflow_type","VerifyMemoryWorkflow"))}
        except (KeyError, LookupError):
            raise HTTPException(status_code=404,detail="Temporal workflow execution not found")
        except Exception:
            raise HTTPException(status_code=503,detail="Temporal workflow service is unavailable")

    @app.post(
        "/v1/workflows/{workflow_id}/cancel", tags=["Workflows"],
        summary="Request cancellation of a Temporal workflow",
    )
    async def cancel_workflow(workflow_id: str,t: str = Depends(auth)):
        if not workflow_id.startswith(t+":"):
            raise HTTPException(status_code=404,detail="Temporal workflow execution not found")
        if temporal_client_factory is None or not temporal_task_queue:
            raise HTTPException(status_code=503,detail="Temporal workflow runtime is not configured")
        try:
            client=await temporal_client_factory()
            await client.get_workflow_handle(workflow_id).cancel()
            return {"workflow_id":workflow_id,"cancel_requested":True}
        except (KeyError, LookupError):
            raise HTTPException(status_code=404,detail="Temporal workflow execution not found")
        except Exception:
            raise HTTPException(status_code=503,detail="Temporal workflow service is unavailable")

    @app.get(
        "/v1/workflows/{workflow_id}/progress", tags=["Workflows"],
        summary="Read durable workflow progress",
    )
    async def workflow_progress(workflow_id: str,t: str = Depends(auth)):
        if not workflow_id.startswith(t+":"):
            raise HTTPException(status_code=404,detail="Temporal workflow execution not found")
        if temporal_client_factory is None or not temporal_task_queue:
            raise HTTPException(status_code=503,detail="Temporal workflow runtime is not configured")
        try:
            client=await temporal_client_factory()
            progress=await client.get_workflow_handle(workflow_id).query("progress")
            return {"workflow_id":workflow_id,**progress}
        except (KeyError, LookupError):
            raise HTTPException(status_code=404,detail="Temporal workflow execution not found")
        except Exception:
            raise HTTPException(status_code=503,detail="Temporal workflow progress is unavailable")

    @app.post(
        "/v1/workflows/{workflow_id}/pause", tags=["Workflows"],
        summary="Pause a workflow at its next safe stage boundary",
    )
    async def pause_workflow(workflow_id: str,t: str = Depends(auth)):
        if not workflow_id.startswith(t+":"):
            raise HTTPException(status_code=404,detail="Temporal workflow execution not found")
        if temporal_client_factory is None or not temporal_task_queue:
            raise HTTPException(status_code=503,detail="Temporal workflow runtime is not configured")
        try:
            client=await temporal_client_factory()
            await client.get_workflow_handle(workflow_id).signal("pause")
            return {"workflow_id":workflow_id,"pause_requested":True,
                    "semantics":"takes effect at the next safe stage boundary"}
        except (KeyError, LookupError):
            raise HTTPException(status_code=404,detail="Temporal workflow execution not found")
        except Exception:
            raise HTTPException(status_code=503,detail="Temporal workflow pause is unavailable")

    @app.post(
        "/v1/workflows/{workflow_id}/resume", tags=["Workflows"],
        summary="Resume a paused workflow",
    )
    async def resume_workflow(workflow_id: str,t: str = Depends(auth)):
        if not workflow_id.startswith(t+":"):
            raise HTTPException(status_code=404,detail="Temporal workflow execution not found")
        if temporal_client_factory is None or not temporal_task_queue:
            raise HTTPException(status_code=503,detail="Temporal workflow runtime is not configured")
        try:
            client=await temporal_client_factory()
            await client.get_workflow_handle(workflow_id).signal("resume")
            return {"workflow_id":workflow_id,"resume_requested":True}
        except (KeyError, LookupError):
            raise HTTPException(status_code=404,detail="Temporal workflow execution not found")
        except Exception:
            raise HTTPException(status_code=503,detail="Temporal workflow resume is unavailable")

    @app.post("/v1/tasks", status_code=201, tags=["Durable Tasks"],
                  summary="Create an idempotent durable business task")
    def create_durable_task(item: DurableTaskCreate, request: Request,
                            t: str = Depends(auth)):
        from .durable_tasks import DurableTaskStore, TaskConflict
        db=store_factory()
        try:
            identity=getattr(request.state,"identity",None) or {}
            tasks=DurableTaskStore(db.conn)
            return tasks.create_task(
                tenant_id=t,task_type=item.task_type,input=item.input,
                created_by_principal_id=identity.get("principal_id"),
                workflow_id=item.workflow_id,idempotency_key=item.idempotency_key,
            )
        except TaskConflict as exc:
            raise HTTPException(status_code=409,detail=str(exc))
        except ValueError as exc:
            raise HTTPException(status_code=422,detail=str(exc))
        finally:
            db.close()

    @app.post("/v1/context/prepare", tags=["Work Continuity"],
              summary="Build a bounded and source-linked context pack")
    def prepare_work_context(item: ContinuityPrepare, t: str = Depends(auth)):
        from .work_continuity import ContinuityStore, HandoffConflict
        try:
            task_id = str(UUID(item.task_id))
        except (ValueError, TypeError):
            raise HTTPException(status_code=422, detail="task_id must be a UUID")
        db = store_factory()
        try:
            return ContinuityStore(db).prepare_context(
                tenant_id=t, task_id=task_id, subject_ids=item.subject_ids,
                token_budget=item.token_budget)
        except LookupError:
            raise HTTPException(status_code=404, detail="Task not found")
        except HandoffConflict as exc:
            raise HTTPException(status_code=409, detail=str(exc))
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc))
        finally:
            db.close()

    @app.post("/v1/handoffs", status_code=201, tags=["Work Continuity"],
              summary="Freeze a scoped, immutable Agent work handoff")
    def create_work_handoff(item: HandoffCreate, t: str = Depends(auth)):
        from .work_continuity import ContinuityStore, HandoffConflict
        try:
            task_id = str(UUID(item.task_id))
        except (ValueError, TypeError):
            raise HTTPException(status_code=422, detail="task_id must be a UUID")
        db = store_factory()
        try:
            return ContinuityStore(db).create_handoff(
                tenant_id=t, task_id=task_id, source_agent=item.source_agent,
                target_agent=item.target_agent, subject_ids=item.subject_ids,
                token_budget=item.token_budget)
        except LookupError:
            raise HTTPException(status_code=404, detail="Task not found")
        except HandoffConflict as exc:
            raise HTTPException(status_code=409, detail=str(exc))
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc))
        finally:
            db.close()

    @app.post("/v1/handoffs/{handoff_id}/accept", tags=["Work Continuity"],
              summary="Revalidate and accept a frozen handoff without executing effects")
    def accept_work_handoff(handoff_id: str, item: HandoffAccept,
                            t: str = Depends(auth)):
        from .work_continuity import ContinuityStore, HandoffConflict
        try:
            handoff_id = str(UUID(handoff_id))
        except (ValueError, TypeError):
            raise HTTPException(status_code=422, detail="handoff_id must be a UUID")
        db = store_factory()
        try:
            return ContinuityStore(db).accept_handoff(
                tenant_id=t, handoff_id=handoff_id, target_agent=item.target_agent)
        except LookupError:
            raise HTTPException(status_code=404, detail="Handoff not found")
        except HandoffConflict as exc:
            raise HTTPException(status_code=409, detail=str(exc))
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc))
        finally:
            db.close()

    @app.get("/v1/tasks", tags=["Durable Tasks"],
             summary="List durable tasks in the authenticated tenant")
    def list_durable_tasks(limit: int = 50, offset: int = 0,
                           t: str = Depends(auth)):
        from .durable_tasks import DurableTaskStore
        db=store_factory()
        try:
            return {"items":DurableTaskStore(db.conn).list_tasks(
                tenant_id=t,limit=limit,offset=offset)}
        except ValueError as exc:
            raise HTTPException(status_code=422,detail=str(exc))
        finally:
            db.close()

    @app.get("/v1/tasks/{task_id}", tags=["Durable Tasks"],
             summary="Read a durable task and its latest checkpoint")
    def get_durable_task(task_id: str, t: str = Depends(auth)):
        from .durable_tasks import DurableTaskStore
        try:
            task_id=str(UUID(task_id))
        except ValueError:
            raise HTTPException(status_code=422,detail="task_id must be a UUID")
        db=store_factory()
        try:
            task=DurableTaskStore(db.conn).get_task(tenant_id=t,task_id=task_id)
            if task is None:
                raise HTTPException(status_code=404,detail="Task not found")
            return task
        finally:
            db.close()

    @app.post("/v1/tasks/worker/claim", tags=["Durable Tasks"],
              summary="Atomically claim one task using a dedicated worker credential")
    def claim_durable_task(item: DurableTaskClaimWrite,
                           t: str = Depends(task_worker_auth)):
        from .worker_leases import DurableTaskLeaseStore
        db=store_factory()
        try:
            task=DurableTaskLeaseStore(db.conn).claim(
                tenant_id=t,worker_id=item.worker_id,lease_seconds=item.lease_seconds)
            return {"task":task}
        finally:
            db.close()

    @app.post("/v1/tasks/{task_id}/lease/renew", tags=["Durable Tasks"],
              summary="Renew a task lease using its current fencing epoch")
    def renew_durable_task_lease(task_id: str, item: DurableTaskRenewWrite,
                                 t: str = Depends(task_worker_auth)):
        from .worker_leases import DurableTaskLeaseStore
        try:
            task_id=str(UUID(task_id))
        except ValueError:
            raise HTTPException(status_code=422,detail="task_id must be a UUID")
        db=store_factory()
        try:
            renewed=DurableTaskLeaseStore(db.conn).renew(
                tenant_id=t,task_id=task_id,worker_id=item.worker_id,
                lease_epoch=item.lease_epoch,lease_seconds=item.lease_seconds)
            if not renewed:
                raise HTTPException(status_code=409,detail="Lease expired or worker was fenced")
            return {"task_id":task_id,"renewed":True,"lease_epoch":item.lease_epoch}
        finally:
            db.close()

    @app.post("/v1/tasks/{task_id}/checkpoints", status_code=201,
              tags=["Durable Tasks"],
              summary="Commit a checkpoint only with the current worker lease and fencing epoch")
    def commit_durable_checkpoint(task_id: str, item: DurableCheckpointWrite,
                                   t: str = Depends(task_worker_auth)):
        from .worker_leases import DurableTaskLeaseStore, LeaseConflict
        try:
            task_id=str(UUID(task_id))
        except ValueError:
            raise HTTPException(status_code=422,detail="task_id must be a UUID")
        db=store_factory()
        try:
            return DurableTaskLeaseStore(db.conn).commit_checkpoint(
                tenant_id=t,task_id=task_id,worker_id=item.worker_id,
                lease_epoch=item.lease_epoch,expected_version=item.expected_version,
                checkpoint=item.checkpoint,idempotency_key=item.idempotency_key,
                progress_completed=item.progress_completed,
                progress_total=item.progress_total,
                artifact_sha256=item.artifact_sha256,
                effect_key=item.effect_key,effect_request=item.effect_request,
            )
        except LookupError:
            raise HTTPException(status_code=404,detail="Task not found")
        except LeaseConflict as exc:
            raise HTTPException(status_code=409,detail=str(exc))
        except Exception as exc:
            from .durable_tasks import TaskConflict
            if isinstance(exc,TaskConflict):
                raise HTTPException(status_code=409,detail=str(exc))
            raise
        finally:
            db.close()

    @app.post("/v1/tasks/{task_id}/status", tags=["Durable Tasks"],
              summary="Finish or pause a task using the current worker lease")
    def update_durable_task_status(task_id: str, item: DurableTaskStatusWrite,
                                   t: str = Depends(task_worker_auth)):
        from .worker_leases import DurableTaskLeaseStore, LeaseConflict
        try:
            task_id=str(UUID(task_id))
        except ValueError:
            raise HTTPException(status_code=422,detail="task_id must be a UUID")
        db=store_factory()
        try:
            DurableTaskLeaseStore(db.conn).finish(
                tenant_id=t,task_id=task_id,worker_id=item.worker_id,
                lease_epoch=item.lease_epoch,status=item.status,
                result=item.result,error=item.error)
            return {"task_id":task_id,"status":item.status}
        except LeaseConflict as exc:
            raise HTTPException(status_code=409,detail=str(exc))
        except ValueError as exc:
            raise HTTPException(status_code=422,detail=str(exc))
        finally:
            db.close()

    @app.post("/v1/rerank", tags=["Retrieval"], summary="Rerank candidates with local Qwen 35B", responses={503: {"description": "Reranker failed; no fallback ranking returned"}})
    def rerank_documents(item: RerankRequest, t: str = Depends(auth)):
        if sum(map(len, item.documents)) > 24000:
            raise HTTPException(status_code=422, detail="Documents exceed 24000 characters")
        from .local_reranker import rank
        try:
            order = rank(item.query, item.documents)
        except Exception as exc:
            raise HTTPException(status_code=503, detail="Local reranker unavailable or invalid response") from exc
        return {"model": "qwen3.5:35b", "reranked": True, "results": [{"index": i, "rank": n+1, "document": item.documents[i]} for n,i in enumerate(order[:item.top_n])]}

    @app.post(
        "/v1/search", tags=["Retrieval"], summary="Hybrid memory search",
        response_model=SearchResponse,
        description=(
            "Queries an injected search adapter. Embeddings are generated by the caller; "
            "this service does not host an embedding model. Vector and AGE are optional "
            "channels. Returns 503 if no search adapter is configured. Optional-channel "
            "failures appear in degraded_channels; canonical SQL failures propagate."
        ),
        responses={503: {"description": "Hybrid search adapter is not configured."}},
    )
    def search_memories(item: SearchRequest, t: str = Depends(auth)):
        flags = capability_flags or {}
        if item.embedding is not None and not flags.get("semantic", False):
            raise HTTPException(status_code=503, detail="Vector retrieval is disabled on this instance")
        if item.anchor_entity is not None and not flags.get("graph", False):
            raise HTTPException(status_code=503, detail="Graph retrieval is disabled on this instance")
        if search_factory is None:
            raise HTTPException(status_code=503, detail="Hybrid search adapter is not configured")
        try:
            query_embedding = item.embedding
            query_model_id = item.model_id
            if (query_embedding is None and embedder is not None and auto_embed
                    and flags.get("semantic", False)):
                try:
                    query_embedding = embedder.embed_text(item.query)
                    query_model_id = embedder.model_id
                except Exception:
                    # Provider outage degrades to lexical channels instead of
                    # failing the whole search.
                    query_embedding = None
                    query_model_id = None
            service = search_factory()
            try:
                report = service.search_detailed(
                    tenant_id=t, query=item.query, embedding=query_embedding,
                    model_id=query_model_id, anchor_entity=item.anchor_entity,
                    limit=min(30, max(item.limit, 20)) if item.rerank else item.limit, valid_at=aware_iso(item.valid_at),
                    known_at=aware_iso(item.known_at),
                )
                hits = list(report.hits)
                if item.rerank and hits:
                    from .local_reranker import rank
                    try:
                        documents = [json.dumps({"subject": h.subject_id, "predicate": h.predicate, "value": h.value}, ensure_ascii=False, default=str)[:800] for h in hits]
                        order = rank(item.query, documents)
                        hits = [hits[i] for i in order]
                    except Exception as exc:
                        raise HTTPException(status_code=503, detail="Local reranker unavailable or invalid response") from exc
                return {
                    "contract_version": CONTRACT_VERSION,
                    "reranked": item.rerank and bool(hits),
                    "items": [
                        {
                            "memory_id": h.memory_id, "subject_id": h.subject_id,
                            "predicate": h.predicate, "value": h.value,
                            "source_id": h.source_id, "score": h.score,
                            "channels": list(h.channels),
                            "valid_from": (getattr(h, "valid_from", None).isoformat()
                                           if getattr(h, "valid_from", None) else None),
                            "recorded_at": (getattr(h, "recorded_at", None).isoformat()
                                            if getattr(h, "recorded_at", None) else None),
                        }
                        for h in hits[:item.limit]
                    ],
                    "channels_used": list(report.channels_used),
                    "degraded_channels": report.degraded_channels,
                }
            finally:
                close = getattr(service, "close", None)
                if callable(close):
                    close()
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc))

    docs_dir = Path(__file__).resolve().parent / "resources" / "docs"
    if docs_dir.is_dir():
        # Self-contained manual: no CDN, works on an air-gapped demo network.
        # Every operation renders its user story from the x-user-story field
        # that install_api_docs() injects into /openapi.json.
        # /docs is the stock Swagger UI (the entry people expect);
        # the CDN-free manual lives at /docs/manual and /redoc points there,
        # so an air-gapped instance still has readable API docs.
        @app.get("/docs", include_in_schema=False)
        def swagger_ui():
            return Response(_SWAGGER_PAGE, media_type="text/html; charset=utf-8")

        @app.get("/docs/swagger", include_in_schema=False)
        def swagger_ui_alias():
            return Response(_SWAGGER_PAGE, media_type="text/html; charset=utf-8")

        @app.get("/docs/manual", include_in_schema=False)
        def api_manual():
            return Response(
                (docs_dir / "api.html").read_text(encoding="utf-8"),
                media_type="text/html; charset=utf-8")

        @app.get("/docs/quickstart", include_in_schema=False)
        def api_quickstart():
            return Response(
                (docs_dir / "quickstart.html").read_text(encoding="utf-8"),
                media_type="text/html; charset=utf-8")

        @app.get("/redoc", include_in_schema=False)
        def redoc_redirect():
            return RedirectResponse("/docs/manual")

    install_api_docs(app)

    dashboard_dir = Path(__file__).resolve().parent / "resources" / "dashboard"
    if dashboard_dir.is_dir():
        # Same-origin static assets: the console talks to /v1/* without CORS,
        # and the bearer key never leaves the browser except in that header.
        app.mount("/dashboard", StaticFiles(directory=str(dashboard_dir), html=True),
                  name="dashboard")

        @app.get("/", include_in_schema=False)
        def dashboard_redirect():
            return RedirectResponse("/dashboard/")

    return app
