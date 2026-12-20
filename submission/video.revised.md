# Handoff — A decision survives a tool switch

**Revised shooting script · 04:30 · English captions · No narration**

The viewer should leave knowing what survived a tool switch, what the receiving script did with it, and how we measured the trade-off. Use the [English subtitle file](handoff.en.srt) for timing. The final 12 seconds are a silent end card.

## Recording plan

Record the actual outputs from [the reproduction steps](submission.revised.md#reproduce-the-evidence). Use the same take for paired IDs. Shorten IDs consistently for display. Cut waiting time only. Never type a fake agent response, animate a fabricated log or recast an automated approval as a human click.

| Persistent screen label | Source to capture | What it proves |
|---|---|---|
| Python protocol demo | `python3 -m handoff.demo` and [the packet source](../handoff/demo.py) | Export task, reason, pending request and correction. The two agent names here are Python sessions. |
| Real CLIs · Scripted calls · No model inference | `bash scripts/client_probe/check.sh` and [the reader](../scripts/client_probe/reader.py) | A fresh Codex process retrieves a packet written by Claude Code. The driver performs a separate uppercase task. This path bypasses the Python claim guard. |
| Python claim guard · Separate test | [Recorded live result](../docs/verification.md) and [duplicate-claim test](../tests/test_claim_guard.py) | A sequential duplicate was rejected and audited. The test uses a transport double. Mark any test footage accordingly. |
| Python workflow · Simulated reviewer | [Approval calls](../handoff/demo.py) and `python3 -m handoff.benchmark --mode live` | Use the benchmark for the identical before/after query. The standalone demo uses different query strings. |
| One scripted export task · No model inference | [Synthetic fixture](../handoff/benchmark_fixtures.py) and the live benchmark | Token counts and acceptance checks for the export scenario. No inference costs were measured. |

## Shot list and exact captions

Time runs continuously. A line break in the caption column is a hard subtitle break. Screen labels sit above the footage, outside the subtitle area.

| Time | Picture and edit | Burned-in caption |
|---|---|---|
| 00:00–00:05 | Open on the synthetic export fixture. Label the two users and show the same organization on both rows. | Alice can download Bob’s report. |
| 00:05–00:11 | Freeze on the existing self-export test. Highlight “own” only. | Block every export?<br>Alice would lose her own reports. |
| 00:11–00:17 | Cut from the test to a blank receiving pane. Label this opening “Illustration”. | Now switch coding agents.<br>Which decision must survive? |
| 00:17–00:23 | Title card “Handoff • Built on Meko”. Show a small packet between two tools. | Handoff saves the next step<br>and the reason behind it. |
| 00:23–00:29 | Switch to “Python protocol demo • Synthetic case”. Zoom the task ID and claimant in the export packet. | The task already has an owner. |
| 00:29–00:36 | Show the two forbidden changes in the source packet. Highlight one per line. | Keep self-export working.<br>Leave the admin path alone. |
| 00:36–00:43 | Move to next_steps and the reason in demo.py. Show the evidence filename in a separate callout. | Check who owns the report.<br>Then add a regression test. |
| 00:43–00:50 | Run the demo. Isolate the successful write and the receiving session’s reason check. | Meko stores the packet.<br>The decision travels with it. |
| 00:50–00:56 | Cut to a fresh frame. Change badge to “Real CLIs • Scripted calls • No model inference”. | Can a decision cross tools?<br>Let’s test the connection. |
| 00:56–01:03 | Show client_probe/live.py. Highlight the random input generator and the uppercase decision. Keep the badge. | A separate test uses random text.<br>The export needs capital letters. |
| 01:03–01:09 | Show the two connect commands in check.sh. Cut to the probe command in the terminal. | Both clients connect to local Meko. |
| 01:09–01:16 | Show “claude memory_add OK” and the exit status in actual output. Hide fixture request details. | Claude Code writes the packet<br>and exits. |
| 01:16–01:23 | Hold the same two short ID suffixes across the cut. Show the two values the driver passes. | A fresh Codex process starts with<br>just the datapack ID and task ID. |
| 01:23–01:29 | Show “codex context_search OK” and “export requires capitals”. | Codex retrieves the instruction<br>and the reason for it. |
| 01:29–01:36 | Show the fresh output and “CLIENT MCP OK”. Use an inset of the comparison in check.sh. | The script follows the instruction.<br>The output matches byte for byte. |
| 01:36–01:42 | Hold the result. Fade to a plain divider before returning to the export case. | The clients are real.<br>Scripts chose the tools. |
| 01:42–01:49 | Badge “Python claim guard • Separate test”. Show the original claim and attempted second claim in the test source. | Back to the report.<br>What if another agent claims it? |
| 01:49–01:56 | Show the recorded live result in docs/verification.md. Mark it “Recorded result”. Highlight audit_recorded=True. | The second claim was rejected.<br>Meko acknowledged the audit entry. |
| 01:56–02:02 | Show check → write as separate steps. An interleaving lane makes the race visible. | The check runs before the write.<br>Concurrent claims must be serialized. |
| 02:02–02:09 | Use the live overflow record. Show active 21, returned 20, write stopped. Do not imply 20 total across lists. | Only 20 entries fit on each list.<br>An incomplete list stops the write. |
| 02:09–02:15 | Badge “Python workflow • Simulated reviewer”. Return to the decision to preserve self-export. | What should the team learn? |
| 02:15–02:22 | Highlight PROMOTE-PENDING in the wrapper and the pending ID in the demo output. | An agent requests promotion.<br>The lesson is pending. |
| 02:22–02:29 | Show the simulated approve_promote call in demo.py. No approval UI or mouse click. | The workflow requires human approval.<br>This demo simulates the reviewer. |
| 02:29–02:36 | Show human_approved_promote from the live benchmark. Frame in_kb_before=False beside in_kb_after=True. | The same knowledge search now<br>finds the promoted lesson. |
| 02:36–02:42 | Keep “Simulated reviewer” on screen. Highlight the approver argument. | Approval is a team rule.<br>The wrapper trusts the reviewer ID. |
| 02:42–02:49 | Switch to “Correction • Python demo”. Show the first diagnosis and the corrected observation separately. | The first inspection missed a check. |
| 02:49–02:56 | Show the tenant comparison in the fixture. Return to Alice and Bob in the same organization. | It checks the organization.<br>It should also check the owner. |
| 02:56–03:03 | Zoom the correction’s design rationale in the packet (not a fixture log). Draw a link from the new packet to the old ID. | Packet rationale: tighten the check;<br>a second check would log twice. |
| 03:03–03:10 | Show correction_keeps_history in the live benchmark with old_preserved=True and supersedes_linked=True. | The old text still matches.<br>The new packet points back to it. |
| 03:10–03:17 | New badge “One scripted export task • No model inference”. Run the live benchmark. | How much context did Agent B need? |
| 03:17–03:24 | Show cl100k_base and the measured prompt totals. Add a small label “Excludes CLI internals”. | We counted Agent B’s prompt tokens<br>across every turn. |
| 03:24–03:31 | Show the event rules in benchmark.py. No extra worker actually starts. | The replay counts repeated questions<br>and duplicate dispatch attempts. |
| 03:31–03:38 | Reveal the complete comparison table below. Keep every row visible through 04:06. Highlight row 1. | Full history used 1,708 input tokens.<br>All six checks passed. |
| 03:38–03:45 | Highlight the two-turn cold-start row and its one duplicate dispatch attempt. | Cold start used 218 tokens.<br>Three repeats. One duplicate attempt. |
| 03:45–03:52 | Keep the 5/6 cell readable. Show “One combined check” beside the row. | It missed one combined check<br>for the decision reason and claim. |
| 03:52–03:59 | Highlight row 3 and both zero counts without obscuring the cold-start row. | Handoff used 555 tokens and passed 6/6.<br>No repeats or duplicate attempts. |
| 03:59–04:06 | Keep 1,708 and 555 in view. Label the comparison “Scripted prompts • No billing data”. | That’s 67.5% fewer input tokens<br>than full history in this replay. |
| 04:06–04:12 | Replace the chart with a compact evidence panel. Show “45/45 unit tests” and “DEMO OK” separately. | We tested local Meko.<br>Meko Cloud remains unverified. |
| 04:12–04:18 | Show the replay command on its own screen. Add “Install tiktoken first”. | Try the replay from the repository. |
| 04:18–04:30 | End card only. Hold the project name and verified public repository URL for 12 seconds. No captions or extra commands. | — |

## Comparison graphic · 03:31–04:06

**One export task · Fixed-script replay · Agent B prompt input only**  
Keep all three rows static. Highlight the active row with weight and a left rule. The counts include all turns, exclude CLI internals and use `cl100k_base`.

| Strategy | Input tokens | Repeated questions | Duplicate dispatch attempts | Checks passed |
|---|---:|---:|---:|---:|
| Full history | 1,708 | 0 | 0 | 6/6 |
| Cold start with follow-up | 218 | 3 | 1 | 5/6 |
| Meko handoff | 555 | 0 | 0 | 6/6 |

At 03:59, show **67.5% fewer input tokens vs. full history**. The cold start had the smallest input. Its one failed check combined the rationale and the task claim. Keep the cold-start row visible.

## Final frames and release checks

- **04:12–04:18** · `python3 -m handoff.benchmark --mode replay`
- **04:18–04:30** · **Handoff** plus **[VERIFIED PUBLIC REPOSITORY URL]**. This is an editing placeholder. Replace it with a working, signed-out-tested link before export. Do not publish the placeholder, private paths or a workflow repository link.
- Burn in [handoff.en.srt](handoff.en.srt). Use high-contrast type on an opaque band, two lines maximum, no more than 42 characters per line. Keep terminal output and the comparison above the band. Preview muted at phone size. Export a sidecar if the portal accepts it.
- Confirm runtime below five minutes. No speech or music is needed. Check every frame for tokens, account names, private paths and shell history. Show only synthetic data. Do not display the fixture’s mock API usage fields as measured tokens.
- Production responsibility stays with the assistant for capture, editing, captions and export. The entrant reviews the cut, approves it, uploads the video and submits the public repository link. This script and sidecar are preproduction assets.
