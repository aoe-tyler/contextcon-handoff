# Handoff — Demo Video Script (no narration, subtitles only)

Target length **4:30** (limit: under 5 minutes). No voiceover: the story
is told by screen action + burned-in English subtitles / on-screen text.
Every number shown is our measured result; no vendor figures.

Recording split: **assistant records all screen segments** (terminal,
Claude Code, Codex, demo runs, charts) and edits subtitles/timing;
**user only reviews the cut and uploads / submits**. No voice recording
needed from anyone.

## Storyboard

| Time | Screen | Subtitle / on-screen text | Action |
|---|---|---|---|
| 0:00–0:15 | Title card, then a coding agent mid-task; context-compaction notice flashes | "Your coding agent just lost its context. Again." | Cold open on the failure, no logo yet. |
| 0:15–0:35 | Split screen: new agent re-asks a settled question; same task dispatched twice | "The next agent re-asks. Re-dispatches. Repeats the mistake you already paid for." | Quick montage of the three failure modes, each stamped with a red ✗. |
| 0:35–0:50 | Title: **Handoff** over a datapack diagram | "Handoff — a handover protocol on Meko shared context. Switch agents. Lose nothing." | Logo + one-line claim. |
| 0:50–1:35 | **Step 1** — Claude Code (Agent A) fixing a bug, hits a trap, writes a handoff packet; packet fields highlight one by one | "Agent A writes a structured packet: done · blocked · next · forbidden · evidence · decisions with reasons." / "Stored in Meko memory. Evidence as artifacts. Reasoning as a decision trace." | Real terminal recording; packet JSON/text zooms in; forbidden zone highlighted last. |
| 1:35–2:25 | **Step 2** — hard cut to Codex (Agent B), empty context; one prompt typed: "Continue the task." B runs `context_search`, packet appears, B resumes at the exact next step | "Different tool. Cold start. One instruction: continue." / "One context_search. It knows where things stand, what is blocked, and what never to touch." | Show B *not* asking anything; cursor lands on the next action from the packet. |
| 2:25–2:50 | Claim guard beat: a second agent tries to claim the same task, blocked; audit log line appears | "Already claimed? Blocked — and logged. No duplicate dispatch." | Red BLOCKED stamp, then audit entry. |
| 2:50–3:30 | **Step 3** — B requests promotion of a lesson; pending-review queue; human clicks Approve; lesson appears in shared knowledge; another agent finds it via `knowledgebase_search` | "Agents propose. Humans approve. Only then does a lesson become shared team knowledge." | Before approval: search returns nothing. After: hit. Keep both shots. |
| 3:30–3:55 | Correction beat: wrong packet corrected, supersedes link drawn, old packet still readable | "Corrections supersede — never overwrite. 'Why did we do it that way?' stays answerable." | Chain diagram animates old → new. |
| 3:55–4:20 | **Step 4** — measured comparison chart builds row by row | "Measured, same task: full history 1,708 tokens. Cold start: 3 re-asks, 1 duplicate. Meko handoff: 555 tokens, zero re-asks, zero duplicates, same quality." / "67.5% fewer input tokens — our numbers, reproducible from the repo." | Chart from submission doc; 555 and 67.5% highlighted. |
| 4:20–4:30 | End card: repo URL + setup commands | "Handoff. One memory, every coding agent. Try it: [repo URL]" | Hold 3s on URL; fade. |

Total ≈ 4:30, leaving 30s of headroom under the 5-minute limit.

## Production notes

- **Subtitles**: burned-in, large sans-serif, bottom third, max two lines
  per card; also upload an `.srt` sidecar if the platform accepts it.
  Subtitle text above is final wording — keep numbers identical to the
  submission document (555 / 1,708 / 67.5% / 0 / 0 / 6/6).
- **Screen capture**: assistant records locally (terminal + both clients
  against local Meko); speed up typing 2×, never speed up result screens.
  Zoom packet fields and search results; judges watch small.
- **Seed data**: use the real demo packet from `handoff.demo`; the trap
  in Step 1 should be a concrete, readable example (e.g. "channel name
  differs per environment — do not rename"), not lorem ipsum.
- **Music**: optional, low-volume instrumental only; the video must work
  muted, since there is no narration.
- **Before upload**: verify runtime < 5:00, URL card readable, no
  credentials or private paths visible in any frame.

## Division of labour

- Assistant: record all segments, build chart/end card, burn subtitles,
  edit to time, export final file + `.srt`.
- User: watch the cut, approve, upload video and submit with repo link.