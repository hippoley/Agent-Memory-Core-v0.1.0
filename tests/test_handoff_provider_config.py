"""Fail-closed config regression for controlled verified Provider admission."""
from benchmarks.handoff.provider_fencing import provider_fence


def test_signed_source_policy_without_db_fence_must_fail_closed(monkeypatch):
    monkeypatch.delenv("PROVIDER_REQUIRE_AMC_FENCE", raising=False)
    monkeypatch.setenv("PROVIDER_REQUIRE_SIGNED_SOURCE", "1")
    with provider_fence({"effect_key": "x"}, {}) as allowed:
        assert allowed is False


def test_legacy_unfenced_provider_retains_opt_in_compatibility(monkeypatch):
    monkeypatch.delenv("PROVIDER_REQUIRE_AMC_FENCE", raising=False)
    monkeypatch.delenv("PROVIDER_REQUIRE_SIGNED_SOURCE", raising=False)
    with provider_fence({"effect_key": "x"}, {}) as allowed:
        assert allowed is True


def test_fenced_provider_missing_database_configuration_denies(monkeypatch):
    monkeypatch.setenv("PROVIDER_REQUIRE_AMC_FENCE", "1")
    monkeypatch.setenv("PROVIDER_REQUIRE_SIGNED_SOURCE", "1")
    monkeypatch.delenv("MEMORY_TEST_DSN", raising=False)
    with provider_fence({"effect_key": "x"}, {}) as allowed:
        assert allowed is False
    monkeypatch.setenv("MEMORY_TEST_DSN", "   ")
    with provider_fence({"effect_key": "x"}, {}) as allowed:
        assert allowed is False


def test_fenced_provider_rejects_malformed_event_before_database(monkeypatch):
    monkeypatch.setenv("PROVIDER_REQUIRE_AMC_FENCE", "1")
    monkeypatch.setenv("PROVIDER_REQUIRE_SIGNED_SOURCE", "1")
    monkeypatch.setenv("MEMORY_TEST_DSN", "postgresql://must-not-be-opened")
    for malformed in (None, [], "effect", 42, {}, {"effect_key": None},
                      {"effect_key": []}, {"effect_key": ""}):
        with provider_fence(malformed, {}) as allowed:
            assert allowed is False


def test_invalid_security_flag_spelling_never_degrades_to_legacy(monkeypatch):
    # Previously both flags as "true" entered the bearer-only allow path.
    monkeypatch.delenv("MEMORY_TEST_DSN", raising=False)
    for fence, source in (
        ("true", "true"), ("TRUE", "0"), ("yes", "0"),
        ("0", "true"), ("1", "true"), ("", "0"), ("0", " "),
    ):
        monkeypatch.setenv("PROVIDER_REQUIRE_AMC_FENCE", fence)
        monkeypatch.setenv("PROVIDER_REQUIRE_SIGNED_SOURCE", source)
        with provider_fence({"effect_key": "x"}, {}) as allowed:
            assert allowed is False, (fence, source)


def test_explicit_legacy_opt_out_uses_only_zero_or_absent_flags(monkeypatch):
    monkeypatch.setenv("PROVIDER_REQUIRE_AMC_FENCE", "0")
    monkeypatch.setenv("PROVIDER_REQUIRE_SIGNED_SOURCE", "0")
    with provider_fence({"effect_key": "x"}, {}) as allowed:
        assert allowed is True


def test_fenced_provider_rejects_nonjson_events_and_bad_headers_pre_db(monkeypatch):
    monkeypatch.setenv("PROVIDER_REQUIRE_AMC_FENCE", "1")
    monkeypatch.setenv("PROVIDER_REQUIRE_SIGNED_SOURCE", "1")
    monkeypatch.setenv("MEMORY_TEST_DSN", "postgresql://must-not-be-opened")
    base = {"effect_key": "x", "request_id": "run:effect", "payload": {"subject": "s"}}
    for bad in (
        {**base, "payload": None},
        {**base, "payload": ["not", "a", "dict"]},
        {**base, "request_id": None},
        {**base, "request_id": ""},
        {**base, "payload": {"value": float("nan")}},
        {**base, "payload": {"value": float("inf")}},
        {**base, "payload": {"value": object()}},
    ):
        with provider_fence(bad, {}) as allowed:
            assert allowed is False
    for bad_headers in (None, [], "header"):
        with provider_fence(base, bad_headers) as allowed:
            assert allowed is False


def test_real_httpmessage_headers_reach_fenced_database_boundary(monkeypatch):
    # BaseHTTPRequestHandler.headers is email.message.Message, not a dict.
    # Previously a dict-only guard caused both real integration arms to 403.
    from email.message import Message
    import pytest
    from agent_memory_core import postgres

    monkeypatch.setenv("PROVIDER_REQUIRE_AMC_FENCE", "1")
    monkeypatch.setenv("PROVIDER_REQUIRE_SIGNED_SOURCE", "1")
    monkeypatch.setenv("MEMORY_TEST_DSN", "postgresql://sentinel-no-network")
    headers = Message()
    headers["X-AMC-Tenant"] = "tenant-test"
    headers["X-AMC-Task"] = "11111111-1111-4111-8111-111111111111"
    headers["X-AMC-Worker"] = "worker-test"
    headers["X-AMC-Epoch"] = "1"

    def sentinel_db(_dsn):
        raise RuntimeError("FENCED_DB_BOUNDARY_REACHED")

    monkeypatch.setattr(postgres, "PostgresMemory", sentinel_db)
    request = {"effect_key": "test", "request_id": "test-request",
               "payload": {"subject": "test"}}
    with pytest.raises(RuntimeError, match="FENCED_DB_BOUNDARY_REACHED"):
        with provider_fence(request, headers):
            pass
