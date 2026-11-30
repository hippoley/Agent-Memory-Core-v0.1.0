"""Guard the two independently executable public onboarding paths.

Unlike keyword-only README tests, this checks section order and exercises the
actual published zero-dependency CLI using Python's isolated stdlib mode.
"""
from __future__ import annotations

import json
from pathlib import Path
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]


def test_first_contact_precedes_full_stack_and_describes_boundaries():
    english = (ROOT / "README.md").read_text(encoding="utf-8")
    chinese = (ROOT / "docs/START-HERE.zh-CN.md").read_text(encoding="utf-8")
    assert english.index("## Start here:") < english.index("## Quickstart")
    assert english.index("## Start here:") < english.index("## Evidence levels")
    assert chinese.index("## 第一次接触") < chinese.index("## 视觉系统")
    for text in (english, chinese):
        assert "git clone --branch main --single-branch" in text
        assert "python -I -S tools/run_continuity_vectors.py" in text
        assert "python scripts/demo_local.py" in text
        assert "physical_execution_verified=false" in text
        assert "third_party_adoption_verified=false" in text
        assert "Docker Compose v2" in text
        assert "issues/70" in text
    acceptance_guide = ROOT / "docs/LOCAL-ACCEPTANCE-AND-RECOVERY.md"
    assert acceptance_guide.is_file()
    detail = acceptance_guide.read_text(encoding="utf-8")
    assert "docs/LOCAL-ACCEPTANCE-AND-RECOVERY.md" in english
    assert "python scripts/check_restart_persistence.py capture" in detail
    assert "python scripts/check_restart_persistence.py verify" in detail
    assert "AGENT_MEMORY_CORE_LOCAL_DEMO_READY" in detail
    assert "issues/57" in detail
    assert (ROOT / "tools/run_continuity_vectors.py").is_file()
    assert (ROOT / "tools/verify_continuity_receipt.py").is_file()
    assert (ROOT / "conformance/vectors/continuity-ledger-v1.json").is_file()
    assert "examples/external-ci/README.md" in english
    sample = (ROOT / "examples/external-ci/amc-continuity.yml").read_text(encoding="utf-8")
    assert "  push:" in sample and "  pull_request:" in sample
    assert "repository: hippoley/Agent-Memory-Core-v0.1.0" in sample
    assert "ref: 7ea81d242f471374e58b60eb34287696e2f95d55" in sample
    assert "python -I -S tools/run_continuity_vectors.py" in sample
    assert "physical_execution_verified" in sample
    assert "third_party_adoption_verified" in sample
    assert 'test -f "${GITHUB_WORKSPACE}/continuity_verifier.py"' in sample
    assert '--verifier "${GITHUB_WORKSPACE}/continuity_verifier.py"' in sample
    assert "Run same frozen decisions against consumer-owned implementation" in sample


def test_readme_offline_command_is_executable_without_amc_install():
    completed = subprocess.run(
        [sys.executable, "-I", "-S", str(ROOT / "tools/run_continuity_vectors.py")],
        cwd=ROOT, capture_output=True, text=True, timeout=45,
    )
    assert completed.returncode == 0, completed.stderr[-3000:]
    report = json.loads(completed.stdout)
    assert report["schema"] == "amc.continuity-vector-report.v1"
    assert (report["cases"], report["passed"], report["failed"]) == (12, 12, 0)
    assert report["all_passed"] is True
    assert report["physical_execution_verified"] is False
    assert report["third_party_adoption_verified"] is False


def test_external_conformance_harness_rejects_always_pass_candidate(tmp_path):
    """A downstream CI must fail if a consumer implementation cheats with PASS."""
    candidate = tmp_path / "continuity_verifier.py"
    candidate.write_text(
        "import json\n"
        "print(json.dumps({'decision': 'PASS', 'reasons': ['LEDGER_CONSISTENT_ONLY'], "
        "'physical_effect_verified': False, 'actor_authorization_verified': False, "
        "'snapshot_authenticity_verified': False}))\n",
        encoding="utf-8",
    )
    completed = subprocess.run(
        [sys.executable, "-I", "-S", str(ROOT / "tools/run_continuity_vectors.py"),
         "--verifier", str(candidate)],
        cwd=ROOT, capture_output=True, text=True, timeout=45,
    )
    assert completed.returncode != 0
    report = json.loads(completed.stdout)
    assert report["all_passed"] is False
    assert report["failed"] > 0
    assert report["passed"] > 0  # stub executed; it did not merely crash
    assert report["third_party_adoption_verified"] is False
