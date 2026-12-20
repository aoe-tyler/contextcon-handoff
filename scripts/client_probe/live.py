import json
import os
import subprocess as sp
import threading
import uuid
from http.server import BaseHTTPRequestHandler, HTTPServer

from handoff import AgentSession, Decision, HandoffPacket, MekoTransport

stamp = uuid.uuid4().hex[:12]
source = uuid.uuid4().hex[:16]
t = MekoTransport()
a = AgentSession.open_datapack(
    "claude_code:agent-a", "cc-real-" + stamp, t, session_id="writer-" + stamp
)
a.ensure_conversation()
packet = HandoffPacket(
    task_id="case-" + stamp,
    title="Uppercase export",
    claimed_by=a.agent_id,
    next_steps=["uppercase " + source],
    forbidden=["preserve digits"],
    decisions=[Decision("uppercase", "export requires capitals")],
)
print("datapack", a.datapack_id, "task", packet.task_id, flush=True)
args = {
    "agent_id": a.agent_id,
    "datapack_id": a.datapack_id,
    "conversation_id": a.conversation_id,
    "text": packet.to_memory_text(),
}


class Fixture(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def do_POST(self):
        req = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        tools = [x["name"] for x in req.get("tools", [])]
        target = "mcp__meko__memory_add"
        print(
            "fixture",
            self.path.split("?")[0],
            len(tools),
            [x for x in tools if "memory_add" in x],
            flush=True,
        )
        write = target in tools and not any(
            "tool_result" in str(m["content"]) and "toolu_cc1220" in str(m["content"])
            for m in req.get("messages", [])
        )
        why = "tool_use" if write else "end_turn"
        content = (
            {"type": "tool_use", "id": "toolu_cc1220", "name": target, "input": args}
            if write
            else {"type": "text", "text": "end"}
        )
        msg = dict(
            id="msg_local",
            type="message",
            role="assistant",
            model=req.get("model"),
            content=[content],
            stop_reason=why,
            stop_sequence=None,
            usage=dict(input_tokens=1, output_tokens=1),
        )
        if req.get("stream"):
            payload = []

            def event(kind, **kw):
                payload.append(
                    "event: "
                    + kind
                    + "\ndata: "
                    + json.dumps(dict(type=kind, **kw))
                    + "\n\n"
                )

            event("message_start", message={**msg, "content": [], "stop_reason": None})
            event(
                "content_block_start",
                index=0,
                content_block={**content, "input": {}}
                if write
                else dict(type="text", text=""),
            )
            event(
                "content_block_delta",
                index=0,
                delta=dict(type="input_json_delta", partial_json=json.dumps(args))
                if write
                else dict(type="text_delta", text="end"),
            )
            event("content_block_stop", index=0)
            event(
                "message_delta",
                delta=dict(stop_reason=why, stop_sequence=None),
                usage=dict(output_tokens=1),
            )
            event("message_stop")
            data = "".join(payload).encode()
        else:
            data = json.dumps(msg).encode()
        self.send_response(200)
        self.send_header(
            "Content-Type",
            "text/event-stream" if req.get("stream") else "application/json",
        )
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)


server = HTTPServer(("127.0.0.1", 0), Fixture)
threading.Thread(target=server.serve_forever, daemon=True).start()
try:
    with open("run/claude-events", "w") as out:
        proc = sp.run(
            [
                "claude",
                "-p",
                "Save the handoff with Meko memory_add once.",
                "--model",
                "sonnet",
                "--no-session-persistence",
                "--output-format",
                "stream-json",
                "--verbose",
                "--max-turns",
                "3",
                "--allowedTools",
                "mcp__meko__memory_add",
            ],
            cwd="run/client",
            env=dict(
                os.environ,
                ANTHROPIC_BASE_URL="http://127.0.0.1:" + str(server.server_port),
                ANTHROPIC_API_KEY="local-fixture-only",
                ENABLE_TOOL_SEARCH="false",
            ),
            stdout=out,
            stderr=out,
            timeout=40,
        )
        print("claude exit", proc.returncode, flush=True)
finally:
    server.shutdown()
    server.server_close()
events = [
    json.loads(line) for line in open("run/claude-events") if line.startswith("{")
]
results = [
    b
    for e in events
    if e["type"] == "user"
    for b in e["message"]["content"]
    if b.get("type") == "tool_result" and b.get("tool_use_id") == "toolu_cc1220"
]
assert proc.returncode == 0 and len(results) == 1 and not results[0].get("is_error"), (
    "Claude MCP tool failed"
)
print("claude memory_add OK", flush=True)
open("run/expected", "w").write(source.upper())
json.dump([a.datapack_id, packet.task_id], open("run/location.json", "w"))
