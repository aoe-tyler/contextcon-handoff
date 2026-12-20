# Handoff claim guard

`AgentSession.write_handoff` checks the session's datapack before uploading
evidence, adding packet memory, or recording the decision trace. An existing
claim for the exact, case-sensitive `task_id` blocks a new handoff, including a
retry by the original claimant. Separate datapacks can use the same task ID.

A schema-valid `HANDOFF` packet records its task's claim. The guard also
recognizes a standalone reservation from a dispatcher when it is saved as a
datapack memory in this format:

```text
CLAIM {"task_id":"export-guard-fix","claimed_by":"claude_code:agent-a"}
```

A rejection raises `DuplicateClaimError` and records
`handoff.duplicate_dispatch_rejected` in the caller's conversation. Its metadata
carries the task ID, attempted claimant, existing claimant, and existing memory
ID when available. The audit turn carries no packet body or evidence. The guard
only checks protocol records in the memory lists. If the audit fails, the
exception still rejects the dispatch and exposes `audit_recorded=False`.

## Correcting a handoff

Pass the current packet's memory ID and a reason to `correct_handoff`. A caller
that sets `supersedes` and `correction_reason` on the packet directly goes
through the same check. The referenced packet must belong to the same task and
datapack, and it must be the head of the visible correction history. The new
agent can name themselves as claimant. The previous packets remain available
and the new one keeps its correction reason and decision reasons. Standalone
reservations cannot serve as correction targets.

Human-approved promotion still follows `request_promote` then `approve_promote`.
Local Meko moves promoted packets out of active search, so the guard also checks
the datapack's newest promoted memories. [Local Meko v1.20261215.0 MCP source](https://raw.githubusercontent.com/yugabyte/meko/meko-v1.20261215.0/src/meko/internal/mcp/memories.go)

## Search and concurrency

A positive `memory_search` match can reject a duplicate early. A ranked miss
never authorizes a write. The guard uses `memory_get_all` twice, once for active
and once for promoted memories. It checks all records against the exact task
ID. Meko 1.20261215.0 returns at most 20 entries per list and exposes no
page selector. When the reported total exceeds the returned count or an
inventory is malformed, the guard raises `MekoCallError` before uploading
evidence or publishing a packet. This means a busy datapack can block new
writes even for unrelated tasks. Use a small dedicated datapack per workflow.
Corrections require a complete, unambiguous chain.

The check and write are separate calls. Concurrent writers can both pass the
check, so callers needing strict uniqueness must serialize dispatch for each
datapack and task. The guard assumes trusted datapack writers. The duplicate
audit, artifact uploads, packet storage, and decision trace are separate calls
too. If an upload or packet write fails, earlier successful uploads can remain.
If the trace fails after the packet is saved, a later search can still find the
claim and reject a retry.

Run the offline suite from the worktree with `python -B -m unittest discover -s tests`.
