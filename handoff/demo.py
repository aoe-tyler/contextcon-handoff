#!/usr/bin/env python3
"""End-to-end loop against a local Meko (open-source, no account):

Agent A writes a handoff -> Agent B cold-starts and reads it -> B requests
promotion -> human approves -> shared knowledge is searchable -> a
correction supersedes the packet while history stays.

Usage:
  meko start                      # local Meko on 127.0.0.1:7777
  MEKO_HOME=<meko data dir> python3 -m handoff.demo
"""
import json
import os
import sys
import time

from .meko import AgentSession, MekoTransport
from .schema import HandoffPacket, Decision


def check(label, cond, detail=""):
    print(f"[{'PASS' if cond else 'FAIL'}] {label}" + (f" :: {detail}" if detail else ""))
    if not cond:
        sys.exit(1)


def main():
    meko_home = os.environ.get("MEKO_HOME")
    transport = MekoTransport(meko_home=meko_home)
    stamp = time.strftime("%Y%m%d%H%M%S")
    datapack = f"handoff-demo-{stamp}"
    print(f"datapack={datapack}")

    # --- Agent A: work, hit a pitfall, hand off before context runs out ---
    a = AgentSession.open_datapack("claude_code:agent-a", datapack, transport,
                                   session_id=f"demo-a-{stamp}")
    packet = HandoffPacket(
        task_id="export-guard-fix",
        title="Fix missing owner check on export endpoint",
        claimed_by="claude_code:agent-a",
        done=["Confirmed export endpoint lacks owner check",
              "Sibling list endpoint enforces role (verified by code read)"],
        blocked=["Context window nearly full; handing off"],
        next_steps=["Add owner-scope check to export endpoint",
                    "Add cross-user export regression test"],
        forbidden=["Do not blanket-deny: breaks legit self-export",
                   "Do not touch admin export path",
                   "Do not re-dispatch: task already claimed"],
        evidence=["artifact:export-guard-evidence.md"],
        decisions=[Decision(
            decision="owner-scope check, not blanket deny",
            reason="Subscribers can already export their own data via UI; "
                   "the gap is only other users' exports")],
    )
    memory_id = a.write_handoff(packet, evidence_files={
        "export-guard-evidence.md":
            "# Evidence\n- export endpoint: no owner check\n"
            "- sibling endpoint: role check present\n"})
    check("A wrote handoff packet", bool(memory_id), f"memory_id={memory_id}")

    # --- Agent B: cold start, one instruction: "continue" ---
    b = AgentSession("codex:agent-b", a.datapack_id, transport,
                     session_id=f"demo-b-{stamp}")
    got, raw = b.read_handoff(
        "export guard fix handoff: done, blocked, next, forbidden, why?")
    check("B cold-start read the packet", got is not None)
    check("B sees next steps", got.next_steps == packet.next_steps,
          json.dumps(got.next_steps))
    check("B sees forbidden zone", any("blanket-deny" in f for f in got.forbidden))
    check("B sees decision reason (reasoning crossed via packet)",
          "own data via UI" in got.decisions[0].reason)
    check("B sees claim (no duplicate dispatch)",
          got.claimed_by == "claude_code:agent-a")

    # --- Promote: pending queue first, human approves, then shared ---
    pending_id = b.request_promote(
        memory_id, reason="owner-scope lesson applies to every export-like endpoint")
    check("B queued promote for human review (not promoted yet)",
          bool(pending_id), f"pending_memory={pending_id}")
    before = b.search_knowledge("owner-scope export blanket deny")
    print("knowledge before approval:", json.dumps(before)[:300])

    human = AgentSession("human:tyler", a.datapack_id, transport,
                         session_id=f"demo-human-{stamp}")
    human.approve_promote(memory_id, approver="human:tyler")
    after = b.search_knowledge("owner-scope export endpoint handoff forbidden")
    after_text = json.dumps(after)
    check("shared knowledge searchable after approval",
          "export" in after_text.lower(), after_text[:300])

    # --- Correction: supersedes link, history kept ---
    fixed = HandoffPacket(
        task_id="export-guard-fix",
        title="Fix missing owner check on export endpoint (corrected)",
        claimed_by="codex:agent-b",
        done=["Corrected: a wrapper check exists but scopes to tenant, not owner"],
        next_steps=["Tighten wrapper scope from tenant to owner",
                    "Cross-user regression test"],
        forbidden=packet.forbidden,
        evidence=packet.evidence,
        decisions=[Decision(
            decision="tighten existing wrapper instead of adding new check",
            reason="Wrapper already runs on every export; adding a second "
                   "check would double-log and drift")],
    )
    new_id = b.correct_handoff(memory_id, fixed,
                               reason="first read missed the wrapper")
    check("correction written as new packet", bool(new_id) and new_id != memory_id,
          f"old={memory_id} new={new_id}")
    got2, _ = b.read_handoff("export guard fix corrected wrapper tenant owner")
    check("B reads corrected packet with supersedes link",
          got2 is not None and got2.supersedes == memory_id,
          f"supersedes={got2.supersedes if got2 else None}")

    print(json.dumps({"datapack": datapack, "datapack_id": a.datapack_id,
                      "memory_id": memory_id, "pending_id": pending_id,
                      "corrected_memory_id": new_id}, indent=1))
    print("DEMO OK: write -> cold-start read -> pending -> approve -> "
          "shared search -> supersedes correction")


if __name__ == "__main__":
    main()
