# Demo script and fallback plan (#48)

A 5–7 minute walk-through: plan → dial → personalised order → cross-sell → read-back → OMS JSON → two exceptions. Everything runs from the console (`uvicorn gtt.api:app`, then http://127.0.0.1:8000/console, or the hosted link in the README).

## Before the demo (10 minutes)
1. `python -m gtt.presets`: all six surprise presets must show READY.
2. `pytest -q`: offline suite green.
3. Open the console and check the header's agent tag. **opencode** means the DeepSeek V4.1 Flash key is in `.env`; **rules** means no key.
4. Test voice once: tick **voice**, dial TEST-0003 at 15:30, and say "haan ji". Allow the browser mic when asked. With `SARVAM_API_KEY` set, the bar under the reply box says "voice: Sarvam STT/TTS" and shows per-turn latency.
5. Keep a second tab on the hosted rule-mode console as a backup.

## Script
| Time | What to do | What to point at |
|---|---|---|
| 0:00 | Show the **call queue**: why each retailer is due (reason codes, due ratio, window) | Planner: due ratio, calling window, DNC filtered out |
| 0:45 | Tick **voice**, dial **R003 Friends Provisions** (Hindi) at 15:30 | The agent speaks first and asks only for identity; the brief goes from *public* to *full* after "haan ji" |
| 1:30 | Say "Parachute ke 8 pack bhej dijiye" | The cart updates live; the quantity is checked against distributor stock |
| 2:15 | Accept the cross-sell ("haan, 4 de dijiye") | One cross-sell, chosen from the retailer's history and stock |
| 3:00 | "Bas itna hi", then "haan confirm" after the read-back | Read-back of every line and the total; confirm only after an explicit yes |
| 3:30 | **Orders** tab → Download JSON | The OMS record: order id, lines, value, confirmation evidence |
| 4:00 | Exception 1: preset **SS2** (out of stock) | The stock cap is stated and an alternative is offered; nothing is invented |
| 5:00 | Exception 2: preset **SS5** ("10 boxes" vs pieces), or tick **unclear audio** and say "50" | The quantity gate: the agent repeats the number and asks before adding (CS18) |
| 6:00 | **Events** tab and `docs/eval_report.md` | Callbacks, escalations, market insights; 31/31 scenarios, metrics, cost per call |

## Surprise presets (rehearse all six)
SS1 Hindi → English switch · SS2 out of stock · SS3 complaint about the last order · SS4 quantity change midway · SS5 boxes vs pieces · SS6 refuses, agrees to a callback. Each preset button shows its script card. Click a line to put it in the reply box, or read it aloud in voice mode.

## Fallback plan
| If this fails | Do this |
|---|---|
| DeepSeek / OpenCode is slow or down | The agent apologises, books a TECH_FAILURE callback and never confirms (D-47, #51). Restart with `GTT_LLM_PROVIDER=rules`: the same calls run on the rule engine, and all 31 cards pass |
| Sarvam STT/TTS fails | One retry per request; a TTS failure shows the reply as text; two STT failures end the call politely. Untick **voice** and type the retailer's side: the same agent and tools |
| Mic blocked or noisy room | Untick **voice**; use the script card lines (click to fill) |
| Browser has no speech recognition (Firefox) | Use Chrome or Edge, or type |
| Laptop or network down | Hosted console (rule mode, no keys) from another device; the recorded video as a last resort |
| A preset shows NOT READY | Its tooltip names the failed check (e.g. stock changed); dial anyway or pick another preset |

## Rehearsal record
- **Six surprise presets:** every CI run opens each preset in a real browser (Chromium), and the preset readiness checks run in `python -m gtt.presets`. The matching offline cards SS1–SS6 pass in rule mode and on DeepSeek (docs/eval_report.md, stability section).
- **Voice:** real Sarvam voice orders in Hindi → English, Tamil and Bengali (docs/language_coverage.md).
- **Clean checkout (2026-12-10):** fresh `gh repo clone`, new virtualenv, `pip install -e ".[dev]"`, `.env` from `.env.example` (no keys). Then data load, data quality, planner, presets (6 READY), 31 rule-mode scenarios, `pytest` (577 passed), and `uvicorn`: `/health` ok (agent rules), `/console` 200, `/voice/status` = browser speech. Every Quick start step works as written.

## Recording the video (needs a person)
Screen-record the script above with system audio on (OBS or the Xbox Game Bar, Win+Alt+R), then add the link to the README under "Demo".
