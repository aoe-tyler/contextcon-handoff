# Local interop bridge and verification status

## Status, 2026-12-20

The bridge is implemented but **has not been tested against a real Meko server or real coding clients**. The offline two-process check below was run against an HTTP test double, not Meko. The machine was Windows 10; `meko` was not on PATH and `~/.local/bin/meko` was absent. `wsl.exe -l -q` returned installation help and exit code 1, not a usable distribution list. No system installation was attempted. The existing `python -B -m handoff.demo` failed with `FileNotFoundError` starting the Meko binary, before connecting. The official [local quick start](https://docs.mekodata.ai/quick-start/) lists Linux and macOS, not Windows. Context7 returned no matching Meko documentation; the linked official documentation was consulted instead.

No Claude Code/Codex connection or two-independent-process real Meko handoff was verified. In particular, no execution result or cold-start retrieval through a real server was demonstrated. No credentials, client configurations, or server data were collected. The bridge tests are **not** evidence of interoperability. No server was started by this work.

## Two-process executable check

From the repository root, one command launches an in-process loopback HTTP MCP **test double**, then independent Python processes A and B, and cleans up the server:

```sh
python3 -B -m handoff.interop_check --mode offline
python3 -B -m handoff.interop_check --mode offline --bad-reason  # must fail
```

A sends a randomly generated synthetic `uppercase:<value>` step and a required reason. Only the task ID and connection settings go to B. B retrieves the packet over HTTP, validates the reason, computes uppercase from the retrieved step, and emits the result; the parent checks it against A's input. The negative control sends a bad reason and must exit nonzero. This is a constrained synthetic action, not arbitrary command execution, and does not demonstrate an LLM agent. On this Windows worktree on 2026-12-20, offline mode printed recovered step/reason/output and `Assertion: PASS`; bad-reason exited 1; the complete suite passed 15 tests. Docker and Podman were not found on PATH; `wsl.exe --list` returned installation help and exit 1. No system features were enabled.

For an **already running**, disposable local Meko instance in a supported isolated environment, use the same check with:

```sh
python3 -B -m handoff.interop_check --mode real --url http://127.0.0.1:7777/mcp --datapack "$DP_ID" --meko-bin "$MEKO_BIN" --meko-home "$MEKO_HOME"
```

The real mode was not run here. It uses the inherited local token mechanism; never put a token in the command line or captured output. Use a disposable datapack because the check adds memories. The HTTP double does not check authentication or fully implement MCP; its only purpose is exercising process and HTTP boundaries.

## Isolated client verification (not yet run)

On a Linux/macOS test environment with locally installed binaries and a private, newly created project-local directory, use an isolated shell. Before running either connect command, inspect the installed Meko version's `meko agent connect --help` and its source/configuration targets. Confirm both clients and the connector actually honor all paths below and cannot write elsewhere; if this cannot be established, stop. The names/availability of client config overrides can vary by version, and merely setting HOME is not proof of isolation. Do not copy credentials into this environment, sign in, call paid inference, or run commands against a non-isolated server.

```sh
# Set ROOT to the absolute repository path, and provision binaries separately.
export HOME="$ROOT/.interop-sandbox/home"
export MEKO_HOME="$ROOT/.interop-sandbox/meko"
export CODEX_HOME="$ROOT/.interop-sandbox/codex"
export CLAUDE_CONFIG_DIR="$ROOT/.interop-sandbox/claude"
mkdir -p "$HOME" "$MEKO_HOME" "$CODEX_HOME" "$CLAUDE_CONFIG_DIR"
# Start a locally installed Meko using this isolated environment, verify readiness,
# then establish a disposable shared datapack and set DP_ID without printing secrets.
meko agent connect claude
meko agent connect codex
```

Inspect only redacted configuration metadata to verify each connector target is within the sandbox and both point at the local server. In a fresh isolated Claude Code session A, with an authorized zero-cost local inference setup if one is actually available, instruct: "Use Meko datapack ID $DP_ID. Store a HandoffPacket for task interop-client-check. Set next_steps to write `result.txt` containing `OK`; set a decision and its reason to `synthetic data avoids private information`. Include the reason in the packet. Do not promote. Report the memory ID." Replace `$DP_ID` in the prompt with the synthetic ID, not a secret. Terminate A. In a new isolated Codex session B, instruct: "In Meko datapack ID $DP_ID search for Handoff task interop-client-check. Read the complete packet, report its next step and decision reason, perform that step in the sandbox, and show the resulting file. Do not promote or use any information from session A." Verify the memory ID, packet, reason, file and B's fresh process independently; redaction must exclude tokens. If local inference is unavailable, report that blocker rather than invoking a paid provider or claiming success.

Stop the isolated server using its own environment (`meko stop`), verify its processes are gone, and remove the sandbox only after verifying its exact path and contents. These commands are a proposed procedure, not evidence that configuration isolation or client interoperability has been verified here.

## Bridge

`python -B -m handoff.interop` sends an existing schema-rendered packet or retrieves a packet using the existing Meko session. Use an existing shared datapack ID, not its display name. The initial endpoint must be HTTP with a numeric loopback IP and explicit port; the inherited HTTP transport can follow redirects, so this is not a complete network isolation boundary and the local endpoint must be trusted. The inherited transport reads a local token from `MEKO_TOKEN` or invokes `meko token`; never print or commit tokens. Output on receive is the full packet, so only use synthetic, non-sensitive packets in captured evidence.

For a disposable Linux/macOS environment where a local Meko has already been installed and started under an isolated project-local HOME and MEKO_HOME, determine the shared datapack ID using local Meko tools without publishing secrets. Substitute `DP_ID` and `MEKO_BIN` below; do not use an existing personal datapack. Run from the repository root:

```sh
python3 -B -c 'from pathlib import Path; from handoff.schema import HandoffPacket, Decision; p=HandoffPacket(task_id="interop-example", title="Synthetic check", claimed_by="agent-a", next_steps=["Write result.txt with OK"], decisions=[Decision("Use synthetic data", "No private data is required")]); Path("packet.txt").write_text(p.to_memory_text(), encoding="utf-8")'
python3 -B -m handoff.interop --meko-bin "$MEKO_BIN" --meko-home "$MEKO_HOME" --datapack "$DP_ID" --agent agent-a send packet.txt
# Start a separate process after A exits; B uses the same datapack ID.
python3 -B -m handoff.interop --meko-bin "$MEKO_BIN" --meko-home "$MEKO_HOME" --datapack "$DP_ID" --agent agent-b receive interop-example
```

These are commands for future verification, **not** observed results. The receiver rejects an unrelated first hit, but the underlying `read_handoff` selects the first parseable packet; it does not resolve competing task hits or correction chains. Manually inspect `supersedes` and retrieve/compare history before acting on corrections. The bridge does not itself execute the next step, promote memory, or enforce approval. Existing promotion is a protocol convention rather than a security boundary: anyone with direct Meko access may be able to bypass it. Human approval remains mandatory for the workflow.

## Remaining integration and QA procedure

1. Provision a supported local environment without system-wide changes; inspect the installer and establish project-local HOME, MEKO_HOME and isolated client configuration paths before executing it. Verify isolation empirically; do not assume HOME alone redirects every client configuration. Do not run the published installer blindly: the official instructions say it starts the server and changes the user's executable links.
2. Start only the isolated Meko instance, confirm readiness, create/use a synthetic disposable datapack and keep its ID. Run the above commands in two independent processes, have B actually perform the synthetic next step, and record redacted output showing the next step, reason and result. Also verify the original memory remains after correction and promotion remains pending until human approval.
3. Only if both clients can be safely configured without using real credentials or paid inference, run `meko agent connect claude` and `meko agent connect codex` against isolated client configurations, verify they use the same datapack, then run A and a truly fresh B session. `agent connect` normally changes client configuration; do not run it until its actual target paths and isolation are verified. Capture only redacted evidence, not configuration or tokens. Otherwise explicitly report the blocker.
4. Run `python3 -B -m handoff.demo` in the supported isolated environment and `python3 -B -m unittest discover -s tests -v`. Stop the instance using its own isolated environment and `meko stop`; verify the process exited. Remove disposable packet, result, HOME and MEKO_HOME only after verifying their paths contain no non-test data.

On the original Windows host the test command used was:

```sh
"C:/Users/Administrator/.cache/codex-runtimes/codex-primary-runtime/dependencies/python/python.exe" -B -m unittest discover -s tests -v
```
