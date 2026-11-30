# External CI consumer · AMC continuity ledger (no AMC runtime)

This is a **copyable template for another repository**, not evidence that any
external project already depends on AMC. It deliberately pins the public
`main` conformance publication squash commit and never installs AMC, starts a
database, invokes hosted models or touches secret credentials.

## What the consumer workflow actually tests

The template has **two separate checks**:

1. **Upstream baseline:** AMC's pinned reference verifier passes its own 12 frozen cases.
2. **Consumer conformance:** a `continuity_verifier.py` file in **your repository** passes those exact same cases. **This second check is required**, not an optional recommendation.

If you only copy the YAML, the workflow **fails with an explicit missing
verifier error**. That failure is intentional: copying upstream CI is not an
independent implementation. If you copy AMC's reference verifier verbatim,
you have a pinned dependency but **not** an independently developed verifier.

## Integrate in an unrelated repository

1. Copy `amc-continuity.yml` to `.github/workflows/amc-continuity.yml`.
2. Implement `continuity_verifier.py` at your repository root using your own
   parser and decision logic. The runner passes **one local JSON file path**
   as the first positional argument; print one JSON response to stdout.
   Supported decisions are `PASS` (exit 0), `FAIL` (exit 1),
   `UNKNOWN` (exit 2).
3. Your output must have `decision`, a nonempty `reasons` array with
   the stable reason code for the case, and exactly these booleans:
   `physical_effect_verified=false`,
   `actor_authorization_verified=false`,
   `snapshot_authenticity_verified=false`. Do not fabricate attestations.
4. Run your workflow on Push or Pull Request. It checks both the AMC
   baseline and **your own independent verifier**. Publish the CI run URL
   and commit SHA when seeking an independent-review record in
   [#70](https://github.com/hippoley/Agent-Memory-Core-v0.1.0/issues/70).
5. Review upstream changes before updating the **immutable** AMC pin
   `7ea81d242f471374e58b60eb34287696e2f95d55`.
   Pin your own implementation's revision in any third-party report.

To inspect the exact input/output contract and failure conditions, start with
[the frozen manifest](../../conformance/vectors/continuity-ledger-v1.json),
[the standalone runner](../../tools/run_continuity_vectors.py) and
[the reference implementation](../../tools/verify_continuity_receipt.py).
The reference is useful for **comparison**, not a replacement for independent work.

**Local reproduction (from the AMC checkout):**

```sh
python -I -S tools/run_continuity_vectors.py
python -I -S tools/run_continuity_vectors.py --verifier /absolute/path/to/your/continuity_verifier.py
```


Submit your external CI run permalink and commit SHA to
[issue #70](https://github.com/hippoley/Agent-Memory-Core-v0.1.0/issues/70)
or a minimal failing vector. An AMC-owned demo, copied template, green CI or
star is **not** independent third-party adoption.

**Scope limitation:** the `amc.continuity-ledger-vectors.v1` profile only
checks decisions against caller-provided JSON snapshots. It never asserts
cryptographic source provenance, actor authority, atomic remote capture,
physical-effect causality or external trust.
