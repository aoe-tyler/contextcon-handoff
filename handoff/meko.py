"""Meko MCP wrapper implementing the Handoff protocol layer.

Wraps the gaps found in the local probe:
1. Every Meko tool call needs the caller's own ``conversation_id`` ->
   AgentSession creates/owns one conversation and injects it (plus
   ``agent_id`` and ``datapack_id``) into every call.
2. ``memory_promote`` has no approval flow locally -> request_promote only
   writes a PROMOTE-PENDING marker memory; a human approves, then
   approve_promote performs the real promote and records PROMOTE-APPROVED.
3. Memory update erases history -> correct_handoff writes a new packet with
   a ``supersedes`` link and never deletes/updates the old memory.
"""
from __future__ import annotations

import base64
import json
import os
import subprocess
import urllib.request
from collections.abc import Iterator
from dataclasses import replace

from .claims import (
    Claim,
    DuplicateClaimError,
    matching_claim,
    validate_correction_fields,
    validate_correction_target,
)
from .schema import HandoffPacket


class MekoCallError(RuntimeError):
    """Meko reported an error or returned an unexpected reply."""


def _result_json(name: str, res: dict):
    if not isinstance(res, dict) or res.get("error") is not None:
        raise MekoCallError(f"{name}: invalid or failed JSON-RPC reply")
    result = res.get("result")
    if not isinstance(result, dict) or result.get("isError"):
        raise MekoCallError(f"{name}: invalid or failed MCP tool reply")

    payload = None
    content = result.get("content", [])
    if not isinstance(content, list):
        raise MekoCallError(f"{name}: invalid MCP content")
    for block in content:
        if isinstance(block, dict) and isinstance(block.get("text"), str):
            payload = block["text"]
            break
    if payload is None:
        structured = result.get("structuredContent")
        if not isinstance(structured, dict) or "result" not in structured:
            raise MekoCallError(f"{name}: missing MCP tool result")
        payload = structured["result"]
    if isinstance(payload, str):
        try:
            payload = json.loads(payload)
        except ValueError:
            pass

    if payload == {} and res.get("jsonrpc") == "2.0":
        raise MekoCallError(f"{name}: empty tool result")

    # Datapack creation can fall back to looking up an existing name.
    if isinstance(payload, dict) and payload.get("error"):
        if name != "datapack_create" or payload["error"] != "CONFLICT":
            raise MekoCallError(f"{name}: Meko returned a tool error")
    elif isinstance(payload, str) and payload.lstrip().lower().startswith("error:"):
        raise MekoCallError(f"{name}: Meko returned a tool error")
    return payload


class MekoTransport:
    """JSON-RPC over HTTP to a local (or cloud) Meko MCP endpoint."""

    def __init__(self, url: str = "http://127.0.0.1:7777/mcp",
                 token: str | None = None, meko_home: str | None = None,
                 meko_bin: str = "~/.local/bin/meko"):
        self.url = url
        self._id = 0
        if token is None:
            token = os.environ.get("MEKO_TOKEN")
        if token is None:
            env = {**os.environ}
            if meko_home:
                env["MEKO_HOME"] = meko_home
            token = subprocess.check_output(
                [os.path.expanduser(meko_bin), "token"], env=env, text=True).strip()
        self.token = token

    def __call__(self, name: str, args: dict, client: str = "handoff") -> dict:
        self._id += 1
        body = json.dumps({"jsonrpc": "2.0", "id": self._id, "method": "tools/call",
                           "params": {"name": name, "arguments": args}}).encode()
        req = urllib.request.Request(self.url, data=body, headers={
            "Authorization": f"Bearer {self.token}",
            "Content-Type": "application/json",
            "Accept": "application/json, text/event-stream",
            "User-Agent": client,
        })
        with urllib.request.urlopen(req, timeout=60) as r:
            raw = r.read().decode()
        for line in raw.splitlines():
            if line.startswith("data:"):
                return json.loads(line[5:].strip())
        return json.loads(raw)


class AgentSession:
    """One coding-agent identity talking to one Meko datapack."""

    def __init__(self, agent_id: str, datapack_id: str, transport,
                 conversation_id: str | None = None, session_id: str | None = None):
        self.agent_id = agent_id
        self.datapack_id = datapack_id
        self.transport = transport
        self.conversation_id = conversation_id
        self.session_id = session_id or f"handoff-{agent_id}"

    # -- plumbing ---------------------------------------------------------
    def _call(self, name: str, args: dict | None = None):
        args = dict(args or {})
        if name != "conversation_create":
            self.ensure_conversation()
            args.setdefault("conversation_id", self.conversation_id)
        args.setdefault("agent_id", self.agent_id)
        if self.datapack_id:
            args.setdefault("datapack_id", self.datapack_id)
        return _result_json(name, self.transport(name, args, client=self.agent_id))

    def ensure_conversation(self) -> str:
        if not self.conversation_id:
            conv = self._call("conversation_create", {
                "session_id": self.session_id,
                "title": f"Handoff session {self.agent_id}"})
            if isinstance(conv, dict):
                self.conversation_id = conv.get("conversation_id") or conv.get("id")
            if not self.conversation_id:
                raise MekoCallError("conversation_create: missing conversation ID")
        return self.conversation_id

    @classmethod
    def open_datapack(cls, agent_id: str, datapack_name: str, transport,
                      session_id: str | None = None) -> "AgentSession":
        """Create the datapack if needed (boot conversation first), then bind."""
        boot = cls(agent_id, "", transport, session_id=(session_id or "boot"))
        boot.ensure_conversation()
        dp = boot._call("datapack_create", {"name": datapack_name})
        dpid = dp.get("datapack_id") or dp.get("id") if isinstance(dp, dict) else None
        if not dpid:
            lst = boot._call("datapack_list")
            if isinstance(lst, dict):
                lst = lst.get("data") or lst.get("datapacks") or []
            for d in lst:
                if d.get("datapack_name") == datapack_name or d.get("name") == datapack_name:
                    dpid = d["datapack_id"]
        if not dpid:
            raise RuntimeError(f"could not create/find datapack {datapack_name}: {dp}")
        return cls(agent_id, dpid, transport, session_id=session_id)

    # -- handoff write/read ----------------------------------------------
    def write_handoff(self, packet: HandoffPacket,
                      evidence_files: dict | None = None) -> str:
        """Check the datapack for conflicts, then store the packet and trace."""
        if not self.datapack_id:
            raise ValueError("A handoff write requires a bound datapack")
        text = packet.to_memory_text()
        claims = self._find_claims(packet.task_id)
        if packet.supersedes is not None or packet.correction_reason is not None:
            target = validate_correction_fields(packet.supersedes, packet.correction_reason)
            validate_correction_target(target, claims)
        else:
            existing = next(claims, None)
            if existing is not None:
                self._reject_duplicate(packet, existing)

        for filename, body in (evidence_files or {}).items():
            if isinstance(body, str):
                body = body.encode()
            self._call("artifact_put", {
                "filename": filename, "content_type": "text/markdown",
                "content_base64": base64.b64encode(body).decode()})
        mem = self._call("memory_add", {"text": text})
        memory_id = _memory_id(mem)
        if not memory_id:
            raise MekoCallError("memory_add: missing handoff memory ID")
        reasoning = "; ".join(f"{d.decision} BECAUSE {d.reason}"
                              for d in packet.decisions) or packet.title
        self._call("conversation_add_message", {
            "input": f"Handoff for {packet.task_id}",
            "output": f"Wrote handoff packet memory={memory_id}; "
                      f"next: {'; '.join(packet.next_steps)}",
            "reasoning": reasoning,
            "plan": "\n".join(f"{i+1}) {s}" for i, s in enumerate(packet.next_steps)),
            "metadata": {"task_id": packet.task_id, "memory_id": memory_id,
                         "claimed_by": packet.claimed_by}})
        return memory_id

    def _find_claims(self, task_id: str) -> Iterator[Claim]:
        # A ranked hit can prove a conflict. Absence needs complete inventories.
        result = self._call("memory_search", {"query": f"HANDOFF task={task_id}", "limit": 50})
        for row in _memory_rows(result, "results", "memory_search"):
            claim = matching_claim(row, task_id, self.datapack_id)
            if claim is not None:
                yield claim
        for promoted in (False, True):
            for row in self.inventory(promoted=promoted):
                claim = matching_claim(row, task_id, self.datapack_id)
                if claim is not None:
                    yield claim

    def inventory(self, *, promoted: bool) -> list[dict]:
        """Local Meko exposes only the newest page. Never infer absence from it."""
        key = "promoted_memories" if promoted else "memories"
        result = self._call("memory_get_all", {"promoted": promoted})
        rows = _memory_rows(result, key, "memory_get_all")
        total = result.get("total")
        if (type(total) is not int or total != len(rows)
                or result.get("page", 1) != 1 or result.get("total_pages", 1) > 1):
            raise MekoCallError(f"Incomplete {key} inventory; dispatch blocked")
        ids = set()
        for row in rows:
            mid = row.get("id")
            if (not isinstance(mid, str) or not mid or mid in ids
                    or not isinstance(row.get("data"), str)
                    or row.get("datapack_id", self.datapack_id) != self.datapack_id):
                raise MekoCallError(f"Unverifiable {key} inventory; dispatch blocked")
            ids.add(mid)
        return rows

    def read_task_handoff(self, query: str, task_id: str) -> tuple[HandoffPacket, str, dict]:
        """Return the exact task's unique chain head and the text used to parse it."""
        search = self._call("context_search", {"query": query})
        candidates = {}
        for hit in _iter_hits(search):
            claim = matching_claim(hit, task_id, self.datapack_id)
            if claim and claim.packet and claim.memory_id:
                candidates[claim.memory_id] = (claim.packet, hit.get("memory") or
                                               hit.get("data") or hit.get("text"))
        claims = [c for promoted in (False, True) for row in self.inventory(promoted=promoted)
                  if (c := matching_claim(row, task_id, self.datapack_id)) and c.packet]
        heads = {c.memory_id for c in claims} - {c.packet.supersedes for c in claims}
        if len(heads) != 1:
            raise MekoCallError("Missing or ambiguous task history")
        head = heads.pop()
        validate_correction_target(head, claims)
        selected = candidates.get(head)
        if not selected or not any(c.memory_id == head and c.packet == selected[0] for c in claims):
            raise MekoCallError("Current task packet missing from search")
        return selected[0], selected[1], search

    def _reject_duplicate(self, packet: HandoffPacket, claim: Claim) -> None:
        try:
            audit = self._call("conversation_add_message", {
                "input": "Handoff dispatch attempted",
                "output": "Duplicate task claim rejected",
                "metadata": {"event": "handoff.duplicate_dispatch_rejected",
                             "task_id": packet.task_id,
                             "attempted_claimed_by": packet.claimed_by,
                             "existing_claimed_by": claim.claimed_by,
                             "existing_memory_id": claim.memory_id}})
            if audit != {} and (not isinstance(audit, dict) or audit.get("status") != "accepted"):
                raise MekoCallError("conversation_add_message: missing audit acknowledgement")
        except Exception:
            raise DuplicateClaimError(packet.task_id, audit_recorded=False) from None
        raise DuplicateClaimError(packet.task_id, audit_recorded=True)

    def read_handoff(self, query: str) -> tuple[HandoffPacket | None, dict]:
        """Cold-start read: context_search, parse the first handoff packet."""
        search = self._call("context_search", {"query": query})
        packet = None
        for hit in _iter_hits(search):
            text = hit.get("memory") or hit.get("text") or hit.get("content") or ""
            if "HANDOFF task=" in text:
                try:
                    packet = HandoffPacket.from_memory_text(text)
                    break
                except Exception:
                    continue
        return packet, search if isinstance(search, dict) else {"raw": search}

    def get_artifact(self, content_hash: str):
        got = self._call("artifact_get", {"content_hash": content_hash})
        if isinstance(got, dict) and got.get("content_base64"):
            got = {**got, "content_base64":
                   base64.b64decode(got["content_base64"]).decode(errors="replace")}
        return got

    # -- promote approval queue (protocol layer) --------------------------
    def request_promote(self, memory_id: str, reason: str) -> str:
        """Queue a promote for human review; does NOT promote yet."""
        mem = self._call("memory_add", {"text":
            f"PROMOTE-PENDING memory={memory_id} requested_by={self.agent_id} "
            f"reason: {reason}. A human must approve before this becomes "
            f"shared team knowledge."})
        return _memory_id(mem)

    def list_pending_promotes(self) -> dict:
        return self._call("memory_search", {"query": "PROMOTE-PENDING"})

    def approve_promote(self, memory_id: str, approver: str):
        """Human approval: perform the real promote and record who approved."""
        result = self._call("memory_promote", {"memory_ids": [memory_id]})
        self._call("memory_add", {"text":
            f"PROMOTE-APPROVED memory={memory_id} approved_by={approver}. "
            f"The handoff is now shared team knowledge."})
        return result

    def search_knowledge(self, query: str):
        return self._call("knowledgebase_search", {"query": query})

    # -- correction with history ------------------------------------------
    def correct_handoff(self, old_memory_id: str, packet: HandoffPacket,
                        reason: str) -> str:
        """Write a corrected packet linked via supersedes; old one stays."""
        validate_correction_fields(old_memory_id, reason)
        corrected = replace(packet, supersedes=old_memory_id, correction_reason=reason)
        memory_id = self.write_handoff(corrected)
        packet.supersedes = old_memory_id
        packet.correction_reason = reason
        return memory_id


def _memory_rows(payload, key: str, tool: str) -> list[dict]:
    rows = payload.get(key) if isinstance(payload, dict) else None
    if not isinstance(rows, list) or any(not isinstance(row, dict) for row in rows):
        raise MekoCallError(f"{tool}: invalid memory list")
    return rows


def _iter_hits(node):
    """Yield every dict in a search payload, any nesting (real Meko shape:
    {"results": {"memory": [{...}], "conversation": {"hits": [{...}]}}})."""
    if isinstance(node, dict):
        yield node
        for val in node.values():
            yield from _iter_hits(val)
    elif isinstance(node, list):
        for item in node:
            yield from _iter_hits(item)


def _memory_id(mem):
    if isinstance(mem, dict):
        memory_id = mem.get("memory_id") or mem.get("id")
        if not memory_id:
            rows = mem.get("results")
            if isinstance(rows, list) and rows and isinstance(rows[0], dict):
                memory_id = rows[0].get("id")
        if isinstance(memory_id, str) and memory_id.strip():
            return memory_id
    return None
