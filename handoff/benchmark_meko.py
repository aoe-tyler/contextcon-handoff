"""Meko transport adapters for the Handoff benchmark.

Provides two ways to drive the existing ``handoff.meko.AgentSession`` API:
1. ``OfflineMekoTransport`` — in-memory offline replay transport matching the
   local open-source Meko ``1.20261215.0`` MCP JSON-RPC response shape and
   behavioral boundaries (no network port opened; never binds port 7777).
2. ``build_live_meko_transport`` — thin factory wrapping ``handoff.meko.MekoTransport``
   with explicit ``MEKO_HOME`` / ``MEKO_URL`` / ``MEKO_TOKEN`` / ``MEKO_BIN``
   configuration for local Meko integration testing.

Neither backend reads or trusts any server-side ``token_savings`` metric.
"""
from __future__ import annotations

import base64
from dataclasses import dataclass, field
import hashlib
import json
import os
import re
from typing import Any

from .meko import MekoTransport


_WORD_RE = re.compile(r"[a-z0-9]+")


def _tokenize_for_search(text: str) -> set[str]:
    return set(_WORD_RE.findall(text.lower()))


@dataclass
class _MemoryRecord:
    memory_id: str
    datapack_id: str
    agent_id: str
    conversation_id: str
    text: str
    promoted: bool = False
    seq: int = 0


@dataclass
class _ConversationMessage:
    conversation_id: str
    datapack_id: str
    agent_id: str
    input_text: str
    output_text: str
    reasoning: str
    plan: str
    metadata: dict[str, Any] = field(default_factory=dict)


class OfflineMekoTransport:
    """In-memory Meko MCP simulator for deterministic offline replay.

    Faithfully enforces local Meko boundaries observed in the Day-1 probe:
    - Every non-create call receives ``conversation_id`` + ``agent_id`` via AgentSession.
    - Conversation ``reasoning`` does NOT cross agents in ``context_search``:
      only the caller's own conversation hits appear, and reasoning is omitted
      from cross-agent search results.
    - ``memory_promote`` is the sole path that moves a memory into
      ``knowledgebase_search`` results (``request_promote`` only writes a
      ``PROMOTE-PENDING`` memory).
    - ``correct_handoff`` adds a new memory with a ``supersedes`` link and
      never deletes or mutates existing memories.
    """

    def __init__(self) -> None:
        self._rpc_id = 0
        self._seq = 0
        self._conversations: dict[str, dict[str, Any]] = {}
        self._datapacks: dict[str, dict[str, str]] = {}
        self._memories: list[_MemoryRecord] = []
        self._messages: list[_ConversationMessage] = []
        self._artifacts: dict[str, dict[str, Any]] = {}
        self.call_log: list[dict[str, Any]] = []

    def _next_id(self, prefix: str) -> str:
        self._seq += 1
        return f"{prefix}-{self._seq:04d}"

    def memory_count(self, datapack_id: str) -> int:
        return sum(1 for m in self._memories if m.datapack_id == datapack_id)

    def get_memory_text(self, memory_id: str) -> str | None:
        for m in self._memories:
            if m.memory_id == memory_id:
                return m.text
        return None

    def __call__(self, name: str, args: dict[str, Any], client: str = "handoff") -> dict[str, Any]:
        self._rpc_id += 1
        safe_args = {
            k: (f"<base64:{len(v)}B>" if k == "content_base64" and isinstance(v, str) else v)
            for k, v in args.items()
        }
        self.call_log.append({"rpc_id": self._rpc_id, "tool": name, "client": client, "args": safe_args})

        handler = getattr(self, f"_tool_{name}", None)
        if handler is None:
            raise ValueError(f"OfflineMekoTransport does not implement MCP tool '{name}'")
        payload = handler(args)
        return {
            "jsonrpc": "2.0",
            "id": self._rpc_id,
            "result": {
                "content": [
                    {
                        "type": "text",
                        "text": json.dumps(payload, ensure_ascii=False),
                    }
                ]
            },
        }

    def _tool_conversation_create(self, args: dict[str, Any]) -> dict[str, Any]:
        conv_id = self._next_id("conv")
        self._conversations[conv_id] = {
            "conversation_id": conv_id,
            "agent_id": args.get("agent_id", ""),
            "session_id": args.get("session_id", ""),
            "title": args.get("title", ""),
        }
        return {"conversation_id": conv_id}

    def _tool_datapack_create(self, args: dict[str, Any]) -> dict[str, Any]:
        name = args["name"]
        for dp in self._datapacks.values():
            if dp["name"] == name:
                return {"datapack_id": dp["datapack_id"], "name": name}
        dp_id = self._next_id("dp")
        self._datapacks[dp_id] = {"datapack_id": dp_id, "name": name}
        return {"datapack_id": dp_id, "name": name}

    def _tool_datapack_list(self, _args: dict[str, Any]) -> dict[str, Any]:
        return {"datapacks": list(self._datapacks.values())}

    def _tool_artifact_put(self, args: dict[str, Any]) -> dict[str, Any]:
        raw = base64.b64decode(args["content_base64"])
        content_hash = hashlib.sha256(raw).hexdigest()
        self._artifacts[content_hash] = {
            "content_hash": content_hash,
            "filename": args.get("filename", ""),
            "content_type": args.get("content_type", "application/octet-stream"),
            "content_base64": args["content_base64"],
            "datapack_id": args.get("datapack_id", ""),
        }
        return {"content_hash": content_hash, "filename": args.get("filename", "")}

    def _tool_artifact_get(self, args: dict[str, Any]) -> dict[str, Any]:
        art = self._artifacts.get(args.get("content_hash", ""))
        if not art:
            return {"error": "not_found"}
        return dict(art)

    def _tool_memory_add(self, args: dict[str, Any]) -> dict[str, Any]:
        mem_id = self._next_id("mem")
        rec = _MemoryRecord(
            memory_id=mem_id,
            datapack_id=args.get("datapack_id", ""),
            agent_id=args.get("agent_id", ""),
            conversation_id=args.get("conversation_id", ""),
            text=args.get("text", ""),
            promoted=False,
            seq=self._seq,
        )
        self._memories.append(rec)
        return {"memory_id": mem_id}

    def _tool_conversation_add_message(self, args: dict[str, Any]) -> dict[str, Any]:
        msg_id = self._next_id("msg")
        self._messages.append(
            _ConversationMessage(
                conversation_id=args.get("conversation_id", ""),
                datapack_id=args.get("datapack_id", ""),
                agent_id=args.get("agent_id", ""),
                input_text=args.get("input", ""),
                output_text=args.get("output", ""),
                reasoning=args.get("reasoning", ""),
                plan=args.get("plan", ""),
                metadata=dict(args.get("metadata") or {}),
            )
        )
        return {"message_id": msg_id}

    def _rank_memories(self, datapack_id: str, query: str, promoted_only: bool = False) -> list[dict[str, Any]]:
        q_terms = _tokenize_for_search(query)
        scored: list[tuple[float, int, _MemoryRecord]] = []
        for rec in self._memories:
            if datapack_id and rec.datapack_id != datapack_id:
                continue
            if promoted_only and not rec.promoted:
                continue
            doc_terms = _tokenize_for_search(rec.text)
            if not q_terms:
                score = 1.0
            else:
                overlap = len(q_terms & doc_terms)
                if overlap == 0:
                    continue
                score = round(overlap / len(q_terms), 4)
            scored.append((score, rec.seq, rec))
        # Highest relevance first; ties broken by newest memory (seq desc).
        # Apply a lightweight relevance floor when querying with multiple terms
        # so unrelated promoted entries do not shadow a targeted correction query.
        min_score = 0.25 if len(q_terms) >= 3 else 0.0
        scored = [item for item in scored if item[0] >= min_score]
        scored.sort(key=lambda item: (item[0], item[1]), reverse=True)
        return [
            {
                "id": rec.memory_id,
                "memory": rec.text,
                "score": score,
                "agent_id": rec.agent_id,
            }
            for score, _seq, rec in scored
        ]

    def _tool_context_search(self, args: dict[str, Any]) -> dict[str, Any]:
        dp_id = args.get("datapack_id", "")
        query = args.get("query", "")
        caller_conv = args.get("conversation_id", "")

        mem_hits = self._rank_memories(dp_id, query, promoted_only=False)
        kb_hits = self._rank_memories(dp_id, query, promoted_only=True)

        # Faithful Meko boundary: conversation hits are scoped to the caller's
        # own conversation and do NOT expose another agent's reasoning trace.
        q_terms = _tokenize_for_search(query)
        conv_hits: list[dict[str, Any]] = []
        for msg in self._messages:
            if msg.conversation_id != caller_conv:
                continue
            combined = f"{msg.input_text} {msg.output_text}"
            if not q_terms or (q_terms & _tokenize_for_search(combined)):
                conv_hits.append(
                    {
                        "conversation_id": msg.conversation_id,
                        "content": msg.output_text,
                        "agent_id": msg.agent_id,
                    }
                )

        return {
            "results": {
                "knowledge_base": kb_hits,
                "memory": mem_hits,
                "conversation": {"hits": conv_hits},
            }
        }

    def _tool_memory_search(self, args: dict[str, Any]) -> dict[str, Any]:
        dp_id = args.get("datapack_id", "")
        query = args.get("query", "")
        return {"results": self._rank_memories(dp_id, query, promoted_only=False)}

    def _tool_memory_get_all(self, args: dict[str, Any]) -> dict[str, Any]:
        promoted = args["promoted"]
        rows = [{"id": rec.memory_id, "data": rec.text}
                for rec in self._memories
                if rec.promoted == promoted and rec.datapack_id == args["datapack_id"]]
        key = "promoted_memories" if promoted else "memories"
        return {key: rows[::-1][:20], "total": len(rows)}

    def _tool_memory_promote(self, args: dict[str, Any]) -> dict[str, Any]:
        ids = set(args.get("memory_ids") or [])
        promoted: list[str] = []
        for rec in self._memories:
            if rec.memory_id in ids:
                rec.promoted = True
                promoted.append(rec.memory_id)
        return {"promoted": promoted}

    def _tool_knowledgebase_search(self, args: dict[str, Any]) -> dict[str, Any]:
        dp_id = args.get("datapack_id", "")
        query = args.get("query", "")
        return {"results": self._rank_memories(dp_id, query, promoted_only=True)}


def build_live_meko_transport(
    url: str | None = None,
    token: str | None = None,
    meko_home: str | None = None,
    meko_bin: str | None = None,
) -> tuple[MekoTransport, dict[str, str]]:
    """Construct a real local ``MekoTransport`` without logging secrets."""
    resolved_url = url or os.environ.get("MEKO_URL") or "http://127.0.0.1:7777/mcp"
    resolved_home = meko_home or os.environ.get("MEKO_HOME")
    resolved_bin = meko_bin or os.environ.get("MEKO_BIN") or "~/.local/bin/meko"
    transport = MekoTransport(
        url=resolved_url,
        token=token,
        meko_home=resolved_home,
        meko_bin=resolved_bin,
    )
    meta = {
        "meko_url": resolved_url,
        "meko_home": resolved_home or "(default)",
        "auth_source": "explicit_token" if token else ("MEKO_TOKEN" if os.environ.get("MEKO_TOKEN") else "meko_cli_token"),
    }
    return transport, meta
