# ContextCon verification on 2026-12-20

The source combined three local branches from baseline 485bf26, with claim guard
c21718e, benchmark b17afa3 and interop 419cc72. Integration added lookup support
to the offline transports. No real user data or paid model calls were used.

Linux x86-64, Python 3.12.16, Meko 1.20261215.0 (073f3bb), tiktoken 0.14.0,
Claude Code 2.1.337, Codex CLI 0.174.0. Meko ran in the foreground in an isolated
data directory on 127.0.0.1:7777. The scope had 65% of one CPU and 1500 MiB RAM.
No system service was installed.

## Reproduction

Start an isolated local Meko with an absolute MEKO_HOME. It must be reachable
on the default loopback port. Ensure meko is on PATH and in ~/.local/bin,
and install the optional benchmark tokenizer described in [benchmark.md](benchmark.md).
Use a disposable datapack for the real-mode interop check.

```sh
python3 -m unittest discover -s tests
python3 -m handoff.demo
python3 -m handoff.benchmark --mode live
python3 -m handoff.interop_check --mode real --datapack "$DATAPACK_ID"
bash scripts/client_probe/check.sh
```

All 45 unit tests passed, the demo printed DEMO OK, and the two independent
Python processes returned Assertion: PASS on real Meko. A separate live check
attempted to write task-4e17834b59bc under a second agent in the same datapack.
DuplicateClaimError was raised with audit_recorded=True. This check covers
sequential dispatch, not simultaneous writes. See [claims.md](claims.md).
A live overflow check on datapack d86232ef-691d-4823-8f1c-55f5b49d5891
confirmed a duplicate rejection with audit, then added 20 unrelated records.
With 21 active records the next write stopped on incomplete inventory.

## Real CLI transport check

The last command requires Linux, Python 3.11+, timeout, both CLIs and meko on PATH.
It creates disposable client homes. It calls meko agent connect claude and
meko agent connect codex and verifies both generated MCP URLs. The Claude Code
CLI sends memory_add through its actual MCP client. A loopback Messages API
fixture supplies the tool choice and payload. After Claude exits, a fresh Codex
app-server uses mcpServer/tool/call for conversation_create and context_search.
Its driver receives only the datapack ID and task ID. It parses the retrieved
decision reason and executes the retrieved uppercase instruction on a second,
independently random value. The shell compares the output to the writer's
expected value. The fixture directly exercises the MCP transport, so it does
not test the Python claim guard. The probe needs no model credentials.

Observed datapack 4ce336fe-261f-4cb8-80f5-9919ff56ca59, task case-6a66fbbff2fd,
reason "export requires capitals", output 5DA83CE1FA214DAA, CLIENT MCP OK.
The CLI processes and Meko are real. Neither a model choosing its own tools
nor autonomous code generation was tested. Each run creates a fresh datapack.

## Measured scripted replay

| Input strategy | cl100k_base tokens | Repeated questions | Duplicate dispatches | Checks passed |
|---|---:|---:|---:|---:|
| Full history | 1708 | 0 | 0 | 6/6 |
| Cold start with follow-up | 218 | 3 | 1 | 5/6 |
| Meko handoff | 555 | 0 | 0 | 6/6 |

Offline replay and live Meko returned the same measurements. The original 3/6 cold-start score was invalid. The corrected matcher recognizes
the user's instruction to block exports of other users' data. Only the combined
decision rationale and claim check fails. The correction check now verifies the
original ID and text after the update on both backends. The counts describe the
scripted prompts, excluding CLI internals. They are not billing data or
measurements of autonomous model behavior. Demo and replay use a simulated
human reviewer on synthetic data. Production promotion still requires a human.
