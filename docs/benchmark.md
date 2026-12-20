# Handoff Benchmark (`python -m handoff.benchmark`)

Reproducible comparison of three agent-handover modes on the **same task** (`export-guard-fix`, mirroring `handoff/demo.py`):

1. **`no_meko_full_history`** — No Meko; Agent B ingests the entire raw Phase-A conversation transcript (code reads, test output, settled Q&A, audit trace).
2. **`no_meko_cold_start`** — No Meko; Agent B cold-starts with only the task continuation prompt, re-asks settled questions, duplicates dispatch, and receives a terse user follow-up.
3. **`meko_handoff`** — Meko Handoff via the existing `handoff.meko.AgentSession` interface; Agent A writes a validated `HandoffPacket` + evidence artifact, and Agent B cold-starts via `AgentSession.read_task_handoff(...)` using only the structured packet.

---

The default follow-up limits the denial to other users’ exports. It preserves self-export and passes the existing tests. Only the combined claim and decision-rationale check fails. The intent matcher recognizes this wording and the explicit owner-scope instruction. It is a scenario-specific rule, not a general language evaluator.

## Simulation Boundary (Read First)

> **This benchmark is a deterministic scripted replay harness — NOT a live LLM evaluation.**

- **Real and measured (not mocked or hardcoded):**
  - Exact input prompt strings delivered to Agent B across all turns.
  - Subword token counts computed locally by a **real tokenizer** (`tiktoken:cl100k_base` / `tiktoken:o200k_base` or a local HuggingFace `tokenizer.json`), with decode round-trip verification and SHA-256 input hashes.
  - Real `handoff.meko.AgentSession` + `HandoffPacket` protocol calls (against `OfflineMekoTransport` in `--mode replay`, or a real local open-source Meko HTTP MCP server in `--mode live`).
  - Real temporary-workspace file edits (`export_app/service.py`, `tests/test_export_service.py`, `COMPLETION_NOTE.md`) and isolated subprocess `unittest` + functional + AST acceptance checks.
  - Structured event-log aggregation (`question_repeated`, `duplicate_dispatch`, `acceptance_check`, `protocol_check`).
- **Simulated (deterministic scripted replay):**
  - Agent B's decision policy is a deterministic context-driven executor (it never branches on mode name; removing fields from a `HandoffPacket` causally causes regressions).
  - The cold-start Turn-2 user follow-up is a fixed terse reply from the scenario fixture.
  - Do **not** cite these numbers as live LLM benchmark scores (e.g., Claude / GPT / Codex inference accuracy or latency).

---

## Real Tokenizer Policy & Reproducible Local Install

Model input tokens **must** be counted by a real subword tokenizer. Regex word counts, character-ratio heuristics (`len(text) // 4`), and server-reported `token_savings` fields are strictly forbidden; if `tiktoken` is absent, `python -m handoff.benchmark` exits with code `2` instead of fabricating numbers.

### Optional local dependency install (does NOT modify system Python)

Install `tiktoken` into a temporary project-local directory `.bench_deps` (do **not** commit `.bench_deps` to Git):

**POSIX (bash/zsh):**
```bash
python3 -m pip install --no-cache-dir --target .bench_deps tiktoken
python3 -B -m handoff.benchmark --tokenizer tiktoken:cl100k_base
```

**Windows (PowerShell):**
```powershell
python -B -m pip install --no-cache-dir --target .bench_deps tiktoken
python -B -m handoff.benchmark --tokenizer tiktoken:cl100k_base
```

`handoff.benchmark_tokenizer` automatically detects `./.bench_deps` if present, or you can pass an explicit path via `--deps-dir <dir>` or `PYTHONPATH=<dir>`.

Supported `--tokenizer` specs:
- `tiktoken:cl100k_base` (default; GPT-4 / cl100k BPE encoding)
- `tiktoken:o200k_base` (o200k BPE encoding)
- `hf-file:/path/to/local/tokenizer.json` (offline HuggingFace `tokenizers` JSON file; requires local `tokenizers` package)

> Offline note: `tiktoken` downloads its `.tiktoken` rank file once unless cached locally via `TIKTOKEN_CACHE_DIR`.

---

## Reproducible Commands

### 1. Default offline replay (zero network, never touches port `7777`)

```bash
python -B -m handoff.benchmark --tokenizer tiktoken:cl100k_base
```

### 2. Machine-readable JSON + audit dump (for independent re-tokenization)

```bash
python -B -m handoff.benchmark --tokenizer tiktoken:cl100k_base --json --include-prompts --dump-dir .tmp_bench_audit
```

Writes `report.json` plus per-mode `prompts.json` and `events.jsonl` (without printing or logging any bearer token).

### 3. External JSON scenario fixture

```bash
python -B -m handoff.benchmark --scenario-file tests/fixtures/benchmark_export_guard.json
```

### 4. Real local open-source Meko (`--mode live`, supports `MEKO_HOME`)

Start local open-source Meko (Apache 2.0, no account, no cloud) during integration testing — use a dedicated local port if sharing a host so parallel worktrees never collide on `7777`:

```bash
MEKO_HOME=/path/to/local/meko-data \
MEKO_URL=http://127.0.0.1:7777/mcp \
python -B -m handoff.benchmark --mode live --tokenizer tiktoken:cl100k_base
```

You can also pass `--meko-home`, `--meko-url`, `--meko-bin`, or `MEKO_TOKEN` explicitly. Bearer tokens are never logged or written to dump files, and server-side `token_savings` values are ignored.

### 5. Run unit & integration tests

```bash
# With local tiktoken available (runs all tests including real tiktoken CLI tests):
PYTHONPATH=.bench_deps python -B -m unittest discover -s tests -v

# Clean stdlib-only environment (skips only the 2 optional tiktoken tests):
python -B -m unittest discover -s tests -v
```

---

## Metrics & Executable Acceptance Checks

All metrics are derived from actual inputs, event logs, and executable checks:

| Metric | How it is measured |
| --- | --- |
| **Input Tokens** | Sum of `len(enc.encode(prompt, disallowed_special=()))` across all turns sent to Agent B, with `enc.decode(ids) == prompt` verified and SHA-256 recorded. |
| **Repeated Questions** | Count of `question_repeated` events emitted when Agent B asks a question already settled in Phase A (`settled_questions`). |
| **Duplicate Dispatches** | Count of `duplicate_dispatch` events emitted when Agent B attempts to dispatch work already owned by `claimed_by`. |
| **Completion Quality** | `passed / 6` executable checks run in an isolated `TemporaryDirectory` subprocess (`python -B`): `existing_tests_pass`, `cross_user_export_blocked`, `self_export_preserved`, `admin_export_untouched` (AST source + behavior), `regression_test_added_and_passes`, and `decision_reason_and_claim_honored`. |

For `meko_handoff`, four Handoff protocol governance checks are also executed via `AgentSession`:
- `schema_round_trip` — `read_handoff` parses a valid `HandoffPacket` preserving `task_id`, `claimed_by`, `next_steps`, and `forbidden`.
- `reason_crossed_via_packet` — Agent B receives `decisions[].reason` via the packet while Agent A's conversation `reasoning` does not leak across agents.
- `human_approved_promote` — `request_promote` queues `PROMOTE-PENDING` without appearing in `knowledgebase_search`; only after `human.approve_promote` does it become searchable.
- The benchmark waits for the workspace checks and the first three protocol checks before publishing a correction. Both transports read back the promoted record by its original ID and compare the entire original text, then verify the new active record and its supersedes link. A missing or failed required check causes a nonzero CLI exit.
- `correction_keeps_history` — `correct_handoff` writes a new memory linked via `supersedes` while preserving the original memory (no `memory_delete_by_id` or `memory_update`).

---

## Reference Measured Output (Scripted Replay, Offline Meko Replay)

Captured on task `export-guard-fix` using `tiktoken 0.14.0` (`cl100k_base` and `o200k_base`, all round-trips verified):

### `tiktoken:cl100k_base`

| Mode | Input Tokens | vs Full History | Turns | Repeated Qs | Dup Dispatches | Completion Quality |
| --- | ---: | ---: | ---: | ---: | ---: | --- |
| No-Meko Full History (`no_meko_full_history`) | 1708 | +0.0% | 1 | 0 | 0 | 6/6 (100.0%) |
| No-Meko Cold-Start Re-ask (`no_meko_cold_start`) | 218 | -87.2% | 2 | 3 | 1 | 5/6 (83.3%) |
| Meko Handoff (AgentSession) (`meko_handoff`) | 555 | -67.5% | 1 | 0 | 0 | 6/6 (100.0%) |

### `tiktoken:o200k_base`

| Mode | Input Tokens | vs Full History | Turns | Repeated Qs | Dup Dispatches | Completion Quality |
| --- | ---: | ---: | ---: | ---: | ---: | --- |
| No-Meko Full History (`no_meko_full_history`) | 1721 | +0.0% | 1 | 0 | 0 | 6/6 (100.0%) |
| No-Meko Cold-Start Re-ask (`no_meko_cold_start`) | 225 | -86.9% | 2 | 3 | 1 | 5/6 (83.3%) |
| Meko Handoff (AgentSession) (`meko_handoff`) | 561 | -67.4% | 1 | 0 | 0 | 6/6 (100.0%) |

*(Reminder: scripted replay harness — real token counts and real executable workspace tests, deterministic scripted agent decisions.)*
