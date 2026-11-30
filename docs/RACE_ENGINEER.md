# Evidence-grounded Race Engineer (AGENT-001–AGENT-005)

The `apex.race_engineer` module orchestrates bounded explanations with LangGraph. It contains no numerical engine, no provider client and no LLM call. Deterministic telemetry results and sanitized knowledge hits are translated once by the application layer into versioned `EvidenceItem` DTOs; the agent may only select, qualify or refuse that evidence.

## Components

- `contracts.py` — frozen, `extra="forbid"` DTOs for intents, tools, evidence, claims, citations, validation and responses. Manifest, prompt and model versions are explicit fields on `AgentResponse`.
- `tools.py` — typed read-only tool registry with JSON schemas, an intent allowlist and a per-request call budget. Tools select previously computed evidence; unsupported channels, invalid arguments and tool exceptions become typed warnings. No tool performs a calculation or contacts a provider.
- `evidence.py` — deterministic validator. It rejects missing/duplicate/unknown evidence and citation IDs, null numeric values, unsupported channels, invalid evidence and instruction-like text.
- `synthesis.py` — deterministic formatter. It emits at most four cited claims from validated evidence, ordered by intent-specific evidence priority. Missing, invalid or uncited evidence returns a typed `insufficient_evidence` response with reasons. There is no free-text generation.
- `graph.py` — `StateGraph` with intent routing, context resolution, bounded tool planning/execution, evidence validation, optional knowledge retrieval, synthesis and a final citation check. `MemorySaver` checkpoints thread state in the application service.
- `evaluation.py` — golden dataset runner and observed-results artifact.

## Safety properties

- Questions containing instruction-like phrases are routed to `unsupported` and rejected.
- Retrieved document text is untrusted; instruction-like hits are flagged and blocked by evidence validation.
- Unsupported telemetry channels are rejected before evidence selection.
- Tool failures are sanitized to exception type codes; raw exceptions, credentials and payloads are not returned.
- Every numeric claim references an evidence ID and a citation. The answer text includes both bracketed references.
- Insufficient evidence never produces claims or a plausible numeric guess.

## API

`POST /api/v1/race-engineer/explanations` accepts a question plus optional `comparison_id`, `knowledge_query`, `session_id`, `driver_id`, `channel` and `thread_id`. It returns `AgentResponse` with `status`, `answer`, `claims`, `citations`, `warnings`, `intent`, `question` and version fields. Unknown comparisons return `404 NOT_FOUND`; invalid payloads return the stable `VALIDATION_ERROR` envelope.

## Golden evaluation (AGENT-005)

`tests/fixtures/race_engineer/golden_dataset.json` contains ten manually reviewed cases covering lap/sector/corner/channel lookup, retrieved explanations, missing telemetry, unsupported channels, prompt injection, tool failure and ambiguity. Numeric expectations mirror `tests/fixtures/telemetry/expected.json`; delta convention remains `comparison - reference`.

Run:

```bash
python3 scripts/run_agent_evaluation.py
python3 -m pytest tests/test_agent_evaluation.py
```

The runner writes observed results to `tests/fixtures/race_engineer/evaluation_results.json`. The test compares a fresh run to the checked-in artifact and therefore detects nondeterminism or stale records. The recorded summary is `10` cases, `10` passed, `0` failed. No latency, accuracy, token-cost or human-usefulness benchmark is claimed.
