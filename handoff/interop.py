"""Local-only command line bridge for existing Handoff packets and Meko.

The token is obtained by the existing MekoTransport from MEKO_TOKEN or the
explicit binary; neither token nor transport responses are printed.
"""
from __future__ import annotations

import argparse
import ipaddress
import json
from pathlib import Path
from urllib.parse import urlsplit

from .meko import AgentSession, MekoTransport
from .schema import HandoffPacket


def local_url(value: str) -> str:
    parts = urlsplit(value)
    try:
        address = ipaddress.ip_address(parts.hostname or "")
        port = parts.port
    except ValueError as exc:
        raise argparse.ArgumentTypeError("endpoint must use a numeric loopback address") from exc
    if (parts.scheme != "http" or not address.is_loopback or parts.username is not None
            or parts.password is not None or parts.query or parts.fragment or port is None):
        raise argparse.ArgumentTypeError("endpoint must be HTTP on a numeric loopback address with a port")
    return value


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--url", type=local_url, default="http://127.0.0.1:7777/mcp")
    parser.add_argument("--meko-bin", default="~/.local/bin/meko")
    parser.add_argument("--meko-home")
    parser.add_argument("--datapack", required=True, help="existing shared datapack ID")
    parser.add_argument("--agent", required=True)
    commands = parser.add_subparsers(dest="command", required=True)
    send = commands.add_parser("send", help="publish a rendered Handoff packet")
    send.add_argument("packet", type=Path)
    receive = commands.add_parser("receive", help="search and validate a task packet")
    receive.add_argument("task_id", help="exact task ID expected in the result")
    args = parser.parse_args(argv)

    # Validate input before contacting Meko.
    packet = HandoffPacket.from_memory_text(args.packet.read_text(encoding="utf-8")) if args.command == "send" else None
    transport = MekoTransport(url=args.url, meko_home=args.meko_home, meko_bin=args.meko_bin)
    session = AgentSession(args.agent, args.datapack, transport)
    if packet is not None:
        memory_id = session.write_handoff(packet)
        if not memory_id:
            raise RuntimeError("Meko did not return a memory ID; publication is unconfirmed")
        print(json.dumps({"memory_id": memory_id, "task_id": packet.task_id}, ensure_ascii=False))
    else:
        packet, _, _ = session.read_task_handoff(args.task_id, args.task_id)
        if packet is None or packet.task_id != args.task_id:
            raise RuntimeError("no matching handoff returned; do not continue from an unrelated task")
        print(packet.to_memory_text())


if __name__ == "__main__":
    main()
