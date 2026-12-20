import argparse
import contextlib
import io
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from handoff import interop
from handoff.schema import Decision, HandoffPacket


def packet(task="interop-task"):
    return HandoffPacket(task_id=task, title="Example", claimed_by="agent-a",
                         next_steps=["Run the check"], forbidden=["Do not redispatch"],
                         decisions=[Decision("Use local", "No cloud needed")])


class TestInterop(unittest.TestCase):
    def test_loopback_only(self):
        for url in ("http://127.0.0.1:7777/mcp", "http://[::1]:7777/mcp"):
            self.assertEqual(interop.local_url(url), url)
        for url in ("http://example.com:7777/mcp", "http://localhost:7777/mcp",
                    "https://127.0.0.1:7777/mcp", "http://user@127.0.0.1:7777/mcp",
                    "http://127.0.0.1/mcp", "http://127.0.0.1:7777/mcp?token=x"):
            with self.subTest(url=url), self.assertRaises(argparse.ArgumentTypeError):
                interop.local_url(url)

    def test_send_and_receive_use_shared_datapack_and_preserve_reason(self):
        class Session:
            sent = None
            def __init__(self, agent_id, datapack_id, transport):
                self.agent, self.datapack = agent_id, datapack_id
                self.assertions = (agent_id, datapack_id)
            def write_handoff(self, value):
                self.__class__.sent = value
                return "m1"
            def read_task_handoff(self, query, task_id):
                return self.__class__.sent, "", {"secret": "not printed"}
        with tempfile.TemporaryDirectory() as tmp, patch.object(interop, "MekoTransport"), patch.object(interop, "AgentSession", Session):
            path = Path(tmp) / "packet.txt"
            path.write_text(packet().to_memory_text(), encoding="utf-8")
            out = io.StringIO()
            with contextlib.redirect_stdout(out):
                interop.main(["--datapack", "dp", "--agent", "a", "send", str(path)])
            self.assertEqual(json.loads(out.getvalue())["memory_id"], "m1")
            out = io.StringIO()
            with contextlib.redirect_stdout(out):
                interop.main(["--datapack", "dp", "--agent", "b", "receive", "interop-task"])
            received = HandoffPacket.from_memory_text(out.getvalue())
            self.assertEqual(received.decisions[0].reason, "No cloud needed")
            self.assertEqual(received.next_steps, ["Run the check"])
            self.assertNotIn("not printed", out.getvalue())
            with self.assertRaises(RuntimeError):
                interop.main(["--datapack", "dp", "--agent", "b", "receive", "different"])

    def test_invalid_packet_never_connects(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(interop, "MekoTransport") as transport:
            path = Path(tmp) / "invalid.txt"
            path.write_text("invalid", encoding="utf-8")
            with self.assertRaises(ValueError):
                interop.main(["--datapack", "dp", "--agent", "a", "send", str(path)])
            transport.assert_not_called()


if __name__ == "__main__":
    unittest.main()
