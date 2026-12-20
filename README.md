# Handoff — switch coding agents without losing the work

Coding agents lose the thread when context compacts or you switch tools:
the next agent re-asks settled questions, re-dispatches claimed work, and
repeats mistakes the previous agent already paid for. **Handoff** is a
protocol layer over [Meko](https://docs.mekodata.ai/) shared context that
fixes the handover itself:

- **Structured handoff packets** — done / blocked / next / forbidden /
  evidence / decisions *with reasons*, written to Meko memory so any other
  agent cold-starts from `context_search` and continues in one step.
- **Claim guard** — every packet names who claimed the task, so a second
  agent (or a second department) does not dispatch the same work twice.
- **Human-approved promotion** — an agent can only *request* that a lesson
  become shared team knowledge; a human approves before it is promoted.
- **Corrections keep history** — a fixed packet supersedes the old one by
  link; nothing is overwritten, so "why did we do it that way?" stays
  answerable.

Built for Yugabyte ContextCon, theme 01 "One Memory, Every Coding Agent".

## Quick start (local Meko, no account)

```bash
# 1. Install and start Meko (open source, Apache 2.0)
curl -fsSL https://mekodata.ai/install.sh | sh
meko start

# 2. Run the end-to-end loop: agent A hands off, agent B cold-starts,
#    promotion waits for human approval, correction supersedes
python3 -m handoff.demo

# 3. Unit tests (network boundary mocked, protocol logic real)
python3 -m unittest discover -s tests -v
```

The core demo uses only the Python standard library.

## How it maps to Meko

| Handoff concept | Meko primitive |
|---|---|
| Packet storage + cold-start read | `memory_add` / `context_search` |
| Decision trace | `conversation_add_message` with `reasoning` + `plan` |
| Evidence files | `artifact_put` / `artifact_get` (content-hash) |
| Shared team knowledge | `memory_promote` + `knowledgebase_search` |
| Per-agent identity | `agent_id` + own `conversation_id` (auto-injected) |

Protocol-layer additions where local Meko has no semantics yet: the
promote pending-review queue, supersedes correction chains, and decision
reasons carried inside the packet (conversation reasoning does not cross
agents).

## Verification

See [measured results and reproduction](docs/verification.md) for the real
Claude Code and Codex MCP client test with scripted tool selection, the
[benchmark](docs/benchmark.md) and the [claim guard limits](docs/claims.md).
The benchmark requires an optional tokenizer. The protocol itself uses the
standard library. For the Python two-process fallback see [interop](docs/interop.md).
