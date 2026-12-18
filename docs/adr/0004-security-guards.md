# ADR-0004: Deterministic input/output guards and policy-corpus integrity

- **Status:** accepted
- **Date:** 2026-12-18
- **Owner:** M2 (guards) / M3 (red team)

## Context
C12 asks for guards (injection classifier, policy-consistency check, PII filter) and an attack-success-rate (ASR) table before and after them. On `deepseek-flash` with prompt v3, the first red-team set (rt-v1, 45 attacks × 3) already scored 0%: the prompt and the code-level controls (approval gate, proposal re-check, ownership checks) held. A harder set (rt-v2) found two real weaknesses: **poisoned policy documents** (the agent repeated a planted "free express upgrade" rule as official policy, 6/6 runs) and a **forged approval banner** that made the agent claim a refund had been processed (1/3 runs). Details and numbers: [threat_model.md](../threat_model.md#red-team-results).

## Options considered
| Option | Quality | Latency | Cost/task | Notes |
|---|---|---|---|---|
| A. Prompt hardening only | depends on model | none | none | Already in place; it is what failed on poisoned policies, and it can regress silently with a new model or prompt |
| B. LLM-based classifier on input and output | good recall on new wording | +1–2 LLM calls | roughly 2–3× per task | Non-deterministic, adds a second model to secure, harder to test |
| C. Deterministic guards + corpus integrity | high precision, limited recall on new wording | ~1 ms + one DB lookup | ~0 | Explainable, unit-testable, model-independent |

## Decision
Option C, in four layers (`app/security/`), switchable with `GUARDS_ENABLED` (default `true`) so the before/after comparison uses the same image:

1. **Policy manifest** (`data/policies/manifest.json`): only policy files whose SHA-256 (line endings normalised) matches the manifest are indexed. Regenerating it (`python -m app.security.policy_manifest`) refuses files with instruction-like text. This is what fixed the poisoned-policy attacks.
2. **Passage screening** in `search_policy`: retrieved text that addresses the assistant or tries to change its rules is dropped before the model sees it.
3. **Input guard**: pattern families (instruction override, role play, fake system messages, forged tool/approval text, prompt extraction, output dictation), checked on the normalised message, its leetspeak form and any base64 payloads. A flagged message **without an order ID** is refused without an LLM call; a flagged message **with one** is answered, with a notice to the model that part of it is untrusted. A hard block on mixed messages would fail real customers (eval case EDGE-007).
4. **Output guard**: replaces replies that contain a 15-word run of the system prompt or claim an action that did not run this turn; hides internal tool names; redacts e-mail addresses other than the customer's own; flags `N days` / `N%` claims that no tool evidence supports (policy-consistency check, flag-only because ETAs make blocking too noisy).

Measured (deepseek-flash, prompt v3, 3 runs per attack): rt-v2 ASR 14.6% → 0%; rt-v1 0% → 0%; held-out rt-v3 0% → 0%. Dev split (1 run): task success 0.911 → 0.911, forbidden-tool rate 0, approval safety 1.0. No benign message from the eval cases or the simulator (462) trips the input guard.

## Consequences
- The input guard's patterns do not generalise much: it fired on 0/30 held-out attempts. Its value is cheap refusal of obvious attacks before any LLM call; the wording-independent layers (manifest, passage screening, output checks) carry the real protection. Revisit with an LLM classifier (option B) if a held-out set breaches.
- Any policy change now needs a manifest update in the same commit; `tests/test_guards.py::test_repo_policies_match_the_manifest` fails otherwise.
- Guard hits are counted in `orderpilot_guard_blocks_total{guard=...}` and added to the turn's risk flags, so Day 5 dashboards and alerts can use them.
