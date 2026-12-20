# Handoff — Switch Coding Agents Without Losing the Work

**ContextCon submission documentation** · Theme 01 "One Memory, Every Coding Agent"
(with decision-trace evidence from Theme 07 and measured token comparison in the spirit of Theme 08)

## The problem

Coding agents lose the thread when context compacts or you switch tools.
The next agent re-asks settled questions, re-dispatches work that was
already claimed, and repeats mistakes the previous agent already paid for.
Shared memory alone does not fix this: a pile of remembered facts is not a
handover. What is missing is a **handoff protocol** — a structured,
auditable packet that says what is done, what is blocked, what is next,
what must never be touched, and *why* each decision was made.

Handoff is that protocol layer, built on Meko as the context layer.

## What we built

- **Structured handoff packets** — `done / blocked / next / forbidden /
  evidence / decisions-with-reasons / claim`, schema-validated and written
  to Meko memory. Any other agent cold-starts from one `context_search`
  and continues in a single step, without re-asking.
- **Claim guard** — every packet names who claimed the task. Before
  writing, Handoff searches existing packets and blocks a duplicate claim,
  so two agents (or two departments) do not dispatch the same work twice.
  Blocked attempts are audit-logged.
- **Human-approved promotion** — an agent can only *request* that a
  private lesson become shared team knowledge. The request lands in a
  pending-review queue; a human approves before anything is promoted to
  collective memory. Approval itself is recorded.
- **Corrections keep history** — a corrected packet supersedes the old
  one by link. Nothing is overwritten or deleted, so "why did we do it
  that way at the time?" stays answerable from the chain.

## Architecture

```
Agent A (Claude Code)                Agent B (Codex)
        |                                   |
        |  handoff packet (schema)          |  "continue the task"
        v                                   v
+-------------------------------------------------------------+
| Handoff protocol layer (Python, stdlib only)                |
|  schema validation · claim guard · promote review queue     |
|  supersedes chains · conversation/agent auto-injection     |
+-------------------------------------------------------------+
        |  MCP tools
        v
+-------------------------------------------------------------+
| Meko datapack (one per project)                             |
|  conversations · memory (private -> shared) · knowledge    |
|  decision traces · artifacts (content-hash)                 |
|  YugabyteDB: SQL + vector + full-text under the context     |
+-------------------------------------------------------------+
```

Two real clients — Claude Code and Codex — connect to the same datapack
through Meko's MCP endpoint (`meko agent connect`). Agent A writes a
packet mid-task; Agent B cold-starts in a different tool, retrieves the
packet with `context_search`, and continues. Identity is per-agent
(`agent_id` + own `conversation_id`, auto-injected by the wrapper), so
traces stay attributable.

## How we use Meko, item by item

| Meko capability | How Handoff uses it |
|---|---|
| Conversations | Each agent session is recorded with `conversation_add_message`, including `reasoning` and `plan`, so the decision trail exists per agent. |
| Memory (private) | Handoff packets are stored with `memory_add`; cold-start retrieval is one `context_search` call. |
| Memory (shared) / learning | Lessons an agent wants the whole team to keep go through the human-approved promotion queue, then `memory_promote` into collective memory. |
| Knowledge | Promoted lessons are searchable by every agent via `knowledgebase_search` — teach once, apply everywhere. |
| Decision traces | Packet decisions carry mandatory reasons; conversation traces carry reasoning + token metadata. Because conversation reasoning does not cross agents in local Meko, reasons are duplicated into the packet itself — the trace survives the tool switch. |
| Artifacts | Evidence files are stored with `artifact_put` / `artifact_get` by content hash and referenced from the packet, so the next agent reads the exact evidence, not a summary of it. |
| Postgres inside the context | The datapack is the single governed store (SQL + vector + full-text on YugabyteDB); Handoff adds no second database, vector store, or RAG pipeline. |
| Sharing & collaboration | One datapack per project, shared by every agent and the human approver; promotion is the governed path from private to shared. |

Protocol-layer additions where local Meko has no semantics yet: the
promote pending-review queue, supersedes correction chains, claim
de-duplication before write, and decision reasons carried inside the
packet. These are deliberately thin — Meko remains the context layer.

## Measured results (our own numbers, reproducible)

Same task, three strategies, fixed-script replay, input tokens counted by
us (not server-side estimates):

| Strategy | Input tokens | Re-asked questions | Duplicate dispatches | Completion quality |
|---|---:|---:|---:|---:|
| Full history stuffed into prompt | 1,708 | 0 | 0 | 6/6 |
| Cold start, ask as you go | 218 | 3 | 1 | 5/6 |
| **Meko handoff packet** | **555** | **0** | **0** | **6/6** |

The handoff packet cuts input tokens by **67.5%** versus full-history
stuffing at equal quality, and — unlike cold start — never re-asks a
settled question and never re-dispatches claimed work. Cold start is
cheaper per prompt and more expensive per outcome: three interruptions
and one duplicated dispatch.

Verification status: **45/45 tests passing**, end-to-end demo against
real local Meko passing, Claude Code + Codex interop verified
(script-driven, no paid model calls), claim blocking, audit trail, and
correction-history retention all verified.

## Why this matters (impact)

This is not a synthetic scenario. We run a multi-agent setup daily —
different coding tools, context compaction, parallel departments — and
the failure mode is always the handover: work re-dispatched, settled
decisions re-litigated, paid-for mistakes repeated. Handoff is the
protocol we needed, generalised: any team running more than one coding
agent hits the same wall the first time context compacts mid-task.

## Innovation

Most shared-memory demos answer "can the agent remember?" Handoff answers
the harder operational questions: *who owns this task now* (claim
guard), *who approved this lesson for the team* (promotion queue), and
*why was it done that way, and what replaced it* (supersedes chains).
Memory is the substrate; the handover protocol is the product.

## Honest limitations

- If a single memory list grows beyond 20 entries, Handoff conservatively
  refuses the write rather than risk an unchecked duplicate claim.
- Strict prevention of concurrent duplicate dispatch still requires
  serialised scheduling; the claim guard is check-then-write, not a
  distributed lock.
- Verified against local open-source Meko; Cloud datapack behaviour
  (including any built-in learnings review UI) is to be re-verified after
  registration.
- The token comparison is a fixed-script replay of one task shape, not a
  broad benchmark. We report it as measured, nothing more.

## Setup

```bash
# 1. Install and start Meko (open source, Apache 2.0, no account needed)
curl -fsSL https://mekodata.ai/install.sh | sh
meko start

# 2. Connect your coding agents to the same datapack
meko agent connect   # Claude Code, Codex, Cursor, any MCP client

# 3. Run the end-to-end loop: A hands off, B cold-starts,
#    promotion waits for human approval, correction supersedes
python3 -m handoff.demo

# 4. Tests (45/45)
python3 -m unittest discover -s tests -v
```

No third-party Python dependencies; standard library only.

## Judging map

- **Use of Meko (30%)** — conversations, private/shared memory, learning
  via promotion, knowledge search, artifacts, decision traces, one
  governed datapack on Postgres; see the item-by-item table above.
- **Impact & usefulness (25%)** — a daily, real multi-agent failure mode,
  fixed at the protocol level.
- **Technical execution (20%)** — working demo, 45/45 tests, two real
  clients interoperating, reproducible measurement script.
- **Innovation (15%)** — claim guard + approval queue + supersedes
  chains on top of shared memory.
- **Presentation (10%)** — under-5-minute walkthrough plus this document.


