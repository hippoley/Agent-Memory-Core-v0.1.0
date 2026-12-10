"""Every documented operation must tell a caller what it is for.

The rule this file enforces is deliberately mechanical: if a route is
registered, it has a user story. Documentation that drifts behind the code is
worse than no documentation, so the check runs in CI rather than in review.
"""
from pathlib import Path

import pytest

pytest.importorskip("fastapi")
from fastapi.testclient import TestClient

from agent_memory_core.api import create_app
from agent_memory_core.api_docs import SERVICE_DESCRIPTION, STORIES

DOCS_HTML = Path(__file__).resolve().parents[1] / "src" / "agent_memory_core" / "resources" / "docs" / "api.html"


def _app():
    return create_app(api_key="k" * 32, tenant_id="t", store_factory=lambda: None,
                      capability_flags={"semantic": True})


def _documented_routes(app):
    """(METHOD, path) pairs that appear in the OpenAPI schema."""
    return {
        (method.upper(), route.path)
        for route in app.routes
        if getattr(route, "include_in_schema", True) and getattr(route, "methods", None)
        for method in route.methods
        if method in {"GET", "POST", "PUT", "DELETE", "PATCH"} and route.path.startswith("/v1/")
    }


def test_every_operation_has_a_user_story():
    app = _app()
    routes = _documented_routes(app)
    missing = sorted(routes - set(STORIES))
    assert not missing, f"endpoints without a user story: {missing}"


def test_no_story_points_at_a_removed_endpoint():
    stale = sorted(set(STORIES) - _documented_routes(_app()))
    assert not stale, f"stories for routes that no longer exist: {stale}"


def test_stories_are_complete():
    for key, story in STORIES.items():
        assert story.persona and story.goal and story.value, key
        assert story.steps, f"{key} needs at least one concrete step"
        assert story.example.strip(), f"{key} needs a runnable example"


def test_openapi_carries_story_and_keeps_technical_description():
    spec = _app().openapi()
    operations = [op for path in spec["paths"].values()
                  for method, op in path.items()
                  if method in {"get", "post", "put", "delete", "patch"}]
    assert operations
    for operation in operations:
        story = operation["x-user-story"]
        assert story["persona"] and story["goal"] and story["value"]
        assert "User story" in operation["description"]
        assert "```bash" in operation["description"]


def test_service_description_explains_auth_and_error_contract():
    for phrase in ("Authorization: Bearer", "422", "503", "valid_from"):
        assert phrase in SERVICE_DESCRIPTION


def test_docs_is_the_single_complete_architecture_guide_and_swagger_page():
    response = TestClient(_app()).get("/docs")
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/html")
    body = response.text
    assert "完整接口文档" in body
    assert 'id="quickstart"' in body
    assert 'id="migration"' in body
    assert 'id="api-reference"' in body
    assert "整体架构与数据流" in body
    assert "第一次调用：按这个顺序走" in body
    assert "理解记忆生命周期与常见结果" in body
    assert "Swagger API" in body
    assert 'id="swagger-ui"' in body
    assert "SwaggerUIBundle" in body
    assert 'url:"/openapi.json"' in body
    assert "persistAuthorization:false" in body
    assert "Authorization: Bearer $MEMORY_API_KEY" in body
    assert "Authorize" in body and "不要输入" in body
    assert "http://127.0.0.1:8871/v1/memories" in body
    assert "http://127.0.0.1:18871" not in body
    assert "替换成 AMC Extended API Key" in body
    assert "/docs/manual" not in body
    assert "/docs/quickstart" not in body


def test_legacy_documentation_urls_redirect_to_the_single_page():
    client = TestClient(_app())
    for path in ("/docs/manual", "/docs/quickstart", "/docs/swagger", "/redoc"):
        response = client.get(path, follow_redirects=False)
        assert response.status_code in {307, 308}
        assert response.headers["location"] == "/docs"


def test_docs_is_the_single_complete_architecture_guide_and_swagger_page():
    response = TestClient(_app()).get("/docs")
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/html")
    body = response.text
    assert "完整接口文档" in body
    assert 'id="quickstart"' in body
    assert 'id="migration"' in body
    assert 'id="api-reference"' in body
    assert "整体架构与数据流" in body
    assert "第一次调用：按这个顺序走" in body
    assert "理解记忆生命周期与常见结果" in body
    assert "Swagger API" in body
    assert 'id="swagger-ui"' in body
    assert "SwaggerUIBundle" in body
    assert 'url:"/openapi.json"' in body
    assert "persistAuthorization:false" in body
    assert "Authorization: Bearer $MEMORY_API_KEY" in body
    assert "Authorize" in body and "不要输入" in body
    assert "http://127.0.0.1:8871/v1/memories" in body
    assert "http://127.0.0.1:18871" not in body
    assert "替换成 AMC Extended API Key" in body
    assert "/docs/manual" not in body
    assert "/docs/quickstart" not in body


def test_legacy_documentation_urls_redirect_to_one_docs_page():
    client = TestClient(_app())
    for path in ("/docs/manual", "/docs/quickstart", "/docs/swagger", "/redoc"):
        response = client.get(path, follow_redirects=False)
        assert response.status_code in {307, 308}
        assert response.headers["location"] == "/docs"


def test_docs_page_contains_architecture_usage_and_swagger_in_order():
    response = TestClient(_app()).get("/docs")
    assert response.status_code == 200
    body = response.text
    positions = [body.index(text) for text in (
        "整体架构与数据流", "第一次调用：按这个顺序走",
        "理解记忆生命周期与常见结果", "Swagger API", 'id="swagger-ui"',
    )]
    assert positions == sorted(positions)
    assert "33 个 REST 接口" not in body
    assert "219 项自动化测试" not in body


def test_manual_asset_is_packaged():
    assert DOCS_HTML.is_file()
    packaged = (Path(__file__).resolve().parents[1] / "pyproject.toml").read_text(encoding="utf-8")
    assert "resources/docs/" in packaged

