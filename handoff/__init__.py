"""Handoff: switch coding agents without losing the work.

Protocol layer over Meko (shared context/memory): structured handoff
packets, human-approved promotion to shared knowledge, and corrections
that keep history via supersedes links.
"""
from .schema import HandoffPacket, Decision, ValidationError
from .meko import AgentSession, MekoTransport

__all__ = ["HandoffPacket", "Decision", "ValidationError",
           "AgentSession", "MekoTransport"]
