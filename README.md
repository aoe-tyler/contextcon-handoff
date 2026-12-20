# Handoff — Switch coding agents and keep the decision

Coding agents lose the thread when context compacts or you switch tools:
the next agent re-asks settled questions, re-dispatches claimed work, and
repeats mistakes the previous agent already paid for. **Handoff** is a
protocol layer over [Meko](https://docs.mekodata.ai/) shared context that
fixes the handover itself:

- **Structured handoff packets** — `done / blocked / next / forbidden /
  evidence / decisions` *with mandatory reasons*, schema-validated and
  written to Meko memory so another agent cold-starts from `context_search`
  and continues without re-asking.
- **Claim guard** — every packet names who claimed the task, so a second
  sequential write for the same task is rejected and audit-logged.
- **Human-approved promotion** — an agent can only *request* that a lesson
  become shared team knowledge (`PROMOTE-PENDING`); a human approves before
  `memory_promote` makes it searchable in shared knowledge.
- **Corrections keep history** — a corrected packet supersedes the old one
  by link; nothing is overwritten or deleted, so "why did we do it that way?"
  stays answerable.

Built for Yugabyte ContextCon, Theme 01 "One Memory, Every Coding Agent".

## Installation and Quick Start

### Requirements

- **Core protocol, demo, and unit tests**: Python 3.10+ (standard library only).
- **Token benchmark and full 45/45 unit tests**: optional `tiktoken==0.14.0`
  (first run needs network access or a cached `cl100k_base` vocabulary).
- **Live local Meko checks**: disposable Linux environment with
  [open-source Meko](https://docs.mekodata.ai/reference/meko/) on `PATH`
  and at `~/.local/bin/meko` (tested with Python 3.12.16 and Meko 1.20261215.0).
- **Real CLI MCP probe (`scripts/client_probe/check.sh`)**: Linux, Python 3.11+,
  GNU `timeout`, and both `claude` and `codex` CLIs on `PATH`.

### 1. Clone and run offline tests & replay

```bash
git clone https://github.com/aoe-tyler/contextcon-handoff.git
cd contextcon-handoff

python3 -m venv .venv
. .venv/bin/activate
python3 -m pip install tiktoken==0.14.0

# Full unit & integration test suite (45/45 passing)
python3 -m unittest discover -s tests -v

# Reproducible scripted comparison (offline replay, cl100k_base)
python3 -m handoff.benchmark --mode replay
```

Without `tiktoken`, `python3 -m unittest discover -s tests -v` still runs
the core standard-library suite (43 tests, skipping the 2 optional tokenizer
tests).

### 2. Run live checks against local open-source Meko

Start an isolated local Meko server on loopback port `7777` in a fresh data
directory:

```bash
# Install open-source Meko (Apache 2.0, no account needed)
curl -fsSL https://mekodata.ai/install.sh | sh

# Shell 1: start an isolated loopback instance
export MEKO_HOME="$(mktemp -d)"
echo "$MEKO_HOME"
meko serve --port 7777
```

In a second shell (with the same virtual environment activated and `MEKO_HOME`
set to the absolute directory printed in Shell 1):

```bash
meko status
python3 -m handoff.demo
python3 -m handoff.benchmark --mode live
bash scripts/client_probe/check.sh
```

Look for `DEMO OK`, the measured comparison table (`1,708 / 218 / 555`
input tokens; `6/6`, `5/6`, `6/6` checks), and `CLIENT MCP OK`. Stop the
foreground Meko server with `Ctrl+C` when finished.

## How it maps to Meko

| Handoff concept | Meko primitive |
|---|---|
| Packet storage + cold-start read | `memory_add` / `context_search` + active/promoted inventories |
| Decision trace | `conversation_add_message` with `plan`, decision reasons, and metadata |
| Evidence files | `artifact_put` / `artifact_get` (packet names the evidence file; wrapper supports hash lookup) |
| Shared team knowledge | `PROMOTE-PENDING` request + human-approved `memory_promote` + `knowledgebase_search` |
| Per-agent identity | `agent_id` + own `conversation_id` (auto-injected by `AgentSession`) |
| Storage | Local open-source Meko ([SQLite with sqlite-vec](https://docs.mekodata.ai/concepts/what-is-meko/)); YugabyteDB/Cloud not tested here |

Protocol-layer additions where local Meko has no built-in semantics yet:
claim guard before write, pending-review promotion marker, `supersedes`
correction chains, and decision reasons carried inside the packet (because
conversation reasoning does not cross agents in local Meko search).

## Operating limits

- **Inventory size**: local Meko returns at most 20 entries per memory list;
  when active or promoted inventory is incomplete, Handoff conservatively
  refuses writes rather than risking an unchecked duplicate claim.
- **Concurrency**: claim check and write are separate calls; serialize
  dispatch per datapack and task when strict uniqueness is required. Direct
  MCP clients bypass the Python guard.
- **Approval**: production promotion requires a human; the demo and benchmark
  simulate the reviewer and the wrapper does not enforce an auth boundary.
- **Scope of measurements**: real CLI interop uses scripted tool selection
  with no paid model inference; token counts come from a single deterministic
  scripted export-fix replay (`tiktoken:cl100k_base`), not billing data or
  autonomous LLM benchmarks.

## Documentation and Submission Materials

- [Submission documentation (revised)](submission/submission.revised.md)
- [Demo video shooting script (04:30, silent + captions)](submission/video.revised.md) · [English subtitles (.srt)](submission/handoff.en.srt)
- [Verification record](docs/verification.md)
- [Benchmark method and audit output](docs/benchmark.md)
- [Claim guard specification and limits](docs/claims.md)
- [Local interop bridge](docs/interop.md)
