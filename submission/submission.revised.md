# Handoff — Switch coding agents and keep the decision

**ContextCon · Theme 01 · One Memory, Every Coding Agent**  
Submission documentation · Revised edition

Alice can export Bob’s report because they belong to the same organization. A coding agent investigates, then runs out of context. The next agent has to decide whether to disable exports, add another check, or tighten the one already there.

The detail worth saving is **why Alice must still be able to export her own report**. Subscribers rely on that feature. A fix that blocks every export would close the gap and break the product.

Handoff saves the decision, its reason, the task owner and the next action together in a Meko datapack. It grew out of repeated questions and duplicate assignments in our own multi-agent work. We tested it with synthetic data.

## What crossed the tool boundary

**Claude Code wrote a packet. A fresh Codex process retrieved it.** The two real command-line clients used the same local Meko server through the Model Context Protocol (MCP). We used a small, independently checkable task for this test.

1. The test harness connected both clients with `meko agent connect claude` and `meko agent connect codex`. A local fixture supplied Claude Code’s tool call and packet. Claude Code called `memory_add` and exited.
2. The reader started Codex with only the datapack ID and task ID as task context. The Codex app-server opened a conversation and called `context_search`.
3. The reader checked the recovered reason, “export requires capitals,” and applied the packet’s uppercase instruction to a random value. The output matched the writer’s expected bytes. The probe printed `CLIENT MCP OK`.

This establishes that the decision and instruction survived a client switch. **Scripts selected the tools and executed the instruction.** We used no model inference. We have not demonstrated autonomous code generation, a model independently applying a learned rule, or a design-to-merge lifecycle. The export fix below is a separate replay. [Client probe](../scripts/client_probe/check.sh) · [Verification record](../docs/verification.md)

## What the receiving agent gets

A compact rendering of the export example after a correction, adapted from [the protocol demo](../handoff/demo.py):

| Packet field | Information the next agent can use |
|---|---|
| `task_id` and `claimed_by` | `export-guard-fix` · `codex:agent-b` on the corrected packet |
| `done` and `blocked` | The first agent handed off as context ran low. A later inspection found an existing check that only separates organizations. |
| `next_steps` | Tighten the check to cover ownership. Add a regression test for another user’s report. |
| `forbidden` | Preserve self-export. Leave the admin path alone. Avoid assigning the task twice. |
| `decisions` | Tighten the existing check. Design rationale recorded in the packet (not observed from the synthetic fixture): a second check would duplicate logging and could drift from the first. |
| `evidence` | `artifact:export-guard-evidence.md` |
| `supersedes` and `correction_reason` | Link to the earlier memory. The first inspection missed the existing check. |

The [schema](../handoff/schema.py) requires a task ID, claimant and next steps. Every supplied decision needs a reason. We put that reason inside the packet because the first agent’s conversation reasoning did not appear in the second agent’s search results in our local test.

## Where Meko fits

Two paths use the same kind of store. The CLI probe exercises the clients’ direct MCP connections. The Python path adds checks before writing and when selecting a packet.

```text
Claude Code CLI ── memory_add ────────┐
Fresh Codex CLI ── context_search ────┤
                                      ├── Local Meko MCP endpoint
Python demo and benchmark             │       └── Datapack per run
  └── AgentSession ── protocol checks ┘
```

| Meko capability | Handoff’s use and the evidence it leaves |
|---|---|
| Conversations and decision traces | `AgentSession` supplies agent, datapack and conversation IDs. A packet write adds a `conversation_add_message` entry with a plan, decision reasons and task metadata. |
| Memory and retrieval | `memory_add` stores readable text and structured JSON. The task-specific reader combines `context_search` with active and promoted inventories to select one current packet for the exact task. Ambiguous histories stop the read. |
| Shared learning and knowledge | A request writes a `PROMOTE-PENDING` marker. The workflow requires a human decision before `memory_promote`. The approval call records the supplied approver. The benchmark uses the same `knowledgebase_search` query before and after simulated approval. |
| Artifacts | `artifact_put` uploads evidence. The example packet names the file. The wrapper supports `artifact_get` by hash, but the writer does not attach the returned hash to the packet. |
| Storage | Handoff uses Meko as its only context store. The tested local edition uses [SQLite with sqlite-vec](https://docs.mekodata.ai/concepts/what-is-meko/). We did not test a YugabyteDB or Postgres deployment. |

**What happens when two agents disagree?** Before uploading evidence or adding a packet, the [claim guard](../docs/claims.md) checks for an existing claim. A second sequential write for the same task was rejected and the audit event was acknowledged. If audit recording fails, the rejection still stands and the caller sees `audit_recorded=False`.

A legitimate correction follows a different path. It names the current packet and explains the change. Handoff writes a new memory and links it to the old one. After the export checks passed, the benchmark read back the original ID and compared its full text, then verified the new packet’s `supersedes` link. This lets a reviewer reconstruct why the fix changed.

## One export task, three ways to resume

**The handoff used 555 input tokens versus 1,708 for full history, 67.5% fewer. Both passed all six checks.** The cold start used the fewest tokens, 218 across two turns. It preserved self-export but missed the combined check for the decision rationale and task claim.

| Strategy | Agent B input tokens | Repeated questions | Duplicate dispatch attempts | Acceptance checks passed |
|---|---:|---:|---:|---:|
| Full history | 1,708 | 0 | 0 | 6/6 |
| Cold start with follow-up | 218 | 3 | 1 | 5/6 |
| Meko handoff | 555 | 0 | 0 | 6/6 |

We replayed the same synthetic task with a deterministic script. Missing facts trigger question and dispatch events. These counts describe the script’s behavior, including one attempted duplicate assignment. No second worker was actually launched. The script edits a temporary workspace and checks existing tests, cross-user denial, self-export, the admin path, a new regression test, and the rationale plus claim.

We counted the exact prompts sent to the scripted receiver across all turns with `tiktoken` and `cl100k_base`. The reduction is `(1,708 − 555) / 1,708`. Offline replay and local Meko produced the same table. We excluded CLI internals, used no server savings estimates and measured neither billing nor autonomous model performance. [Method and audit output](../docs/benchmark.md) · [Scenario](../handoff/benchmark_fixtures.py)

## Reproduce the evidence

Run from the repository root. The protocol and demo use the Python standard library. Install the tokenizer for the comparison and all **45/45 unit tests**. The first tokenizer run needs network access or a cached vocabulary.

```bash
python3 -m venv .venv
. .venv/bin/activate
python3 -m pip install tiktoken==0.14.0
python3 -m unittest discover -s tests -v
python3 -m handoff.benchmark --mode replay
```

For the live checks, use a disposable Linux environment with an [open-source Meko installation](https://docs.mekodata.ai/reference/meko/). Our run used Python 3.12.16 and Meko 1.20261215.0. Ensure `meko` is on `PATH` and at `~/.local/bin/meko`. Use a free loopback port 7777 and a fresh data directory. If the installer already started a server, use a separate test environment to avoid touching an existing instance.

```bash
export MEKO_HOME="$(mktemp -d)"
echo "$MEKO_HOME"
meko serve --port 7777
```

In a second shell, activate the same virtual environment and set `MEKO_HOME` to the absolute directory from the first shell. Wait for the context engine to report ready.

```bash
meko status
python3 -m handoff.demo
python3 -m handoff.benchmark --mode live
bash scripts/client_probe/check.sh
```

Look for `DEMO OK`, the table above and `CLIENT MCP OK`. The last command requires Linux, Python 3.11+, GNU `timeout`, and both CLIs on `PATH`. It connects them in temporary client homes. We tested Claude Code 2.1.337 and Codex CLI 0.174.0. Stop the foreground server with Ctrl+C after testing. Keep the data directory and client configuration out of source control.

## Operating limits

- **Inventory size.** The local API returns at most 20 entries per list. If either the active or promoted inventory is incomplete, Handoff refuses the write. We reproduced this with 21 active entries. Even unrelated tasks can be blocked.
- **Concurrency.** Checking and writing are separate operations. Serialize dispatch for each datapack and task when uniqueness matters. Direct MCP clients bypass the Python guard.
- **Approval.** A human must approve a real promotion. The demo simulates that role. The wrapper trusts the supplied identity and does not enforce an authorization boundary or verify a pending request.
- **Deployment.** We verified local open-source Meko only. Meko Cloud behavior, including any built-in learning review interface, remains unverified.
- **Generality.** The measurements cover one scripted task. A next test would have independent models tackle several unfamiliar tasks and report failures as well as successes.
