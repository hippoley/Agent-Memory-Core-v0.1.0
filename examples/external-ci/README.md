# External CI consumer · AMC continuity ledger (no AMC runtime)

This is a **copyable template for another repository**, not evidence that any
external project already depends on AMC. It deliberately pins the public
`main` conformance publication squash commit and never installs AMC, starts a
database, invokes hosted models or touches secret credentials.

1. Copy `amc-continuity.yml` into your own repository at
   `.github/workflows/amc-continuity.yml`.
2. Commit and run the workflow. It clones a *pinned immutable SHA* from AMC
   into `amc-contract/`, runs the untrusted-JSON consistency vectors with
   Python's isolated stdlib mode and checks the result fields.
3. To test your own independent verifier, replace the runner invocation
   with `python -I -S tools/run_continuity_vectors.py --verifier /absolute/path/to/your_verifier.py`
   and publish the independent verifier's commit/URL.
4. Pin updates explicitly: review the upstream diff, change the SHA in this
   workflow, and record why its input/output contract remains compatible.

Submit your external CI run permalink and commit SHA to
[issue #70](https://github.com/hippoley/Agent-Memory-Core-v0.1.0/issues/70)
or a minimal failing vector. An AMC-owned demo, copied template, green CI or
star is **not** independent third-party adoption.

**Scope limitation:** the `amc.continuity-ledger-vectors.v1` profile only
checks decisions against caller-provided JSON snapshots. It never asserts
cryptographic source provenance, actor authority, atomic remote capture,
physical-effect causality or external trust.
