import json
import subprocess as sp

from handoff import HandoffPacket

dp, task = json.load(open("run/location.json"))
p = sp.Popen(
    ["codex", "app-server"],
    cwd="run/client",
    text=True,
    stdin=sp.PIPE,
    stdout=sp.PIPE,
    stderr=open("run/codexerr", "w"),
)


def call(method, params, i):
    p.stdin.write(json.dumps(dict(method=method, id=i, params=params)) + "\n")
    p.stdin.flush()
    for line in p.stdout:
        obj = json.loads(line)
        if obj.get("id") == i:
            if "error" in obj:
                raise ValueError(str(obj["error"])[:160])
            return obj["result"]
    raise RuntimeError(method)


try:
    call(
        "initialize",
        dict(
            clientInfo=dict(name="cc_local", version="1.0"),
            capabilities=dict(experimentalApi=True),
        ),
        1,
    )
    p.stdin.write('{"method":"initialized"}\n')
    p.stdin.flush()
    tid = call(
        "thread/start",
        dict(ephemeral=True, approvalPolicy="never", sandbox="read-only"),
        2,
    )["thread"]["id"]

    def tool(name, args, i):
        r = call(
            "mcpServer/tool/call",
            dict(
                threadId=tid,
                server="meko",
                tool=name,
                arguments=dict(agent_id="codex:agent-b", datapack_id=dp, **args),
            ),
            i,
        )
        assert not r.get("isError"), name
        return json.loads(r["content"][0]["text"])

    c = tool(
        "conversation_create", dict(session_id="reader-" + task, title="Cold reader"), 3
    )
    q = tool(
        "context_search",
        dict(query=task, conversation_id=c.get("conversation_id") or c["id"]),
        4,
    )
    hits = [
        h for h in q["results"]["memory"] if "HANDOFF task=" + task + " " in h["memory"]
    ]
    assert len(hits) == 1
    packet = HandoffPacket.from_memory_text(hits[0]["memory"])
    assert packet.task_id == task and packet.claimed_by == "claude_code:agent-a"
    assert packet.decisions[0].reason == "export requires capitals"
    op, s = packet.next_steps[0].split()
    assert op == "uppercase"
    result = s.upper()
    open("run/result", "w").write(result)
    print(
        "codex context_search OK",
        dp,
        task,
        "reason",
        packet.decisions[0].reason,
        "output",
        result,
    )
finally:
    p.stdin.close()
    try:
        p.wait(3)
    except sp.TimeoutExpired:
        p.terminate()
        p.wait(3)
