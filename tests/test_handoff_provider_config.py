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
