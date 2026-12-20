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

from .schema import HandoffPacket


def _result_text(res: dict) -> str:
    try:
        return res["result"]["content"][0]["text"]
    except Exception:
        return json.dumps(res)


def _result_json(res: dict):
    text = _result_text(res)
    try:
        return json.loads(text)
    except Exception:
        return text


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
        return _result_json(self.transport(name, args, client=self.agent_id))

    def ensure_conversation(self) -> str:
        if not self.conversation_id:
            conv = self._call("conversation_create", {
                "session_id": self.session_id,
                "title": f"Handoff session {self.agent_id}"})
            self.conversation_id = conv.get("conversation_id") or conv.get("id")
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
        """Store packet as memory + decision trace; returns memory_id."""
        packet.validate()
        for filename, body in (evidence_files or {}).items():
            if isinstance(body, str):
                body = body.encode()
            self._call("artifact_put", {
                "filename": filename, "content_type": "text/markdown",
                "content_base64": base64.b64encode(body).decode()})
        mem = self._call("memory_add", {"text": packet.to_memory_text()})
        memory_id = _memory_id(mem)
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
        packet.supersedes = old_memory_id
        packet.correction_reason = reason
        return self.write_handoff(packet)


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
        return (mem.get("memory_id") or mem.get("id")
                or (mem.get("results") or [{}])[0].get("id"))
    return None
