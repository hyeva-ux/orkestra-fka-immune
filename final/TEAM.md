# Orkestra · Four-hour demo plan

Three teammates can use several coding assistants in parallel. Read [AGENTS.md](AGENTS.md) for the ten-minute Git routine. Treat these as tasks anyone can take across the stack. Use open PRs and current issues for assignments.

## Landing page

Landing page illustrations loop automatically while visible. Under **How it works**, toggle manager approval in the onboarding illustration. Pending approval routes the request to a manager. Approval changes the proposed action to setting up access. The seven cards below illustrate the fictional claims demo. All landing page examples are simulated and start no jobs. **Try now** opens Teach for the fictional Harbourline demo.

## What to demonstrate

1. **Teach.** Show a clerk processing a fictional claim. The Watcher extracts steps and spoken rules from the walkthrough. Recognised Harbourline recordings go straight to Check using the saved claims walkthrough. For manual step review and the optional handbook link, choose the sample in Teach.
2. **Investigate.** The Explorer reads the insurer graph. Five detective seats propose explanations. Code tests each hypothesis on history. A Conductor can ask a model for the next move within fixed limits. Show the top guess and a rejected alternative.
3. **Try to break the rule.** Five testing seats propose unusual claims. The test harness uses a TuringDB draft, checks expected outcomes independently and retests repairs. Show a worked example such as a missing investigation end date. Show unresolved failures honestly.
4. **Decide.** The Reader verifies handbook quotations. The Questioner asks whether to enable the hold. Explain caught payments, missed cases, false holds and any remaining uncertainty. A person chooses. Only yes enables the new rule.
5. **Work.** After a separate start action, show a browser worker handling one claim and a second visual check if available. Process the remaining queue. Explain what was paid, returned or held. Show the audit and the dry-run comparison.

The design brief describes 17 agents. The implementation mixes model calls, deterministic code and conditional stages. Use the active event feed to describe a particular run. Only the open-investigation rule is connected to the demo desk's hold gate.

Check the top bar before presenting. Green **Live AI confirmed** means a vision model read the new recording or Orkestra scored a live model’s proposal for this check. Each check starts fresh. A configured model alone stays grey. Amber **Scripted mode** means the agents use prewritten replies while code checks the records. Blue **Local preview** means the investigation is simulated. If the bar says **Mode unknown**, verify the server before describing the run.

### Review a walkthrough

For a recording or upload, choose **Analyse recording** to send sampled frames and any audio. Check each action against its timestamped screenshot. The browser reads that image from the local video at the sampled time the Watcher linked to the step. A missing match or unavailable screenshot leaves the text editable. The built-in sample has no video.

Try editing a step, unchecking it and checking it again. Its wording and screenshot stay together when you move it with the arrows. **Add step** creates a manual step without a screenshot. Only the checked actions go to the server, in their displayed order.

On a live instance, record or upload a walkthrough of the Harbourline claims desk. When analysis recognises the desk, Check starts once with the saved claims workflow and resets the fictional queue. Even incomplete actions can identify the desk. The recorded steps stay unapproved and are never replayed. Unrecognised recordings open the editor. Choose **Run saved Harbourline example** there or after approving steps for reference. Only that explicit choice starts the saved workflow for an unmatched clip. The example uses its own steps and resets the fictional queue. Failed analyses keep the clip for retry. Choosing the sample manually still requires step approval and **Run Orkestra**.

Answer the hold question, choose **Put it to work**, then explicitly start work on a fictional claim or the queue. Check the receipt against the payment log. Answering the question alone never starts payments.

### Rehearse the Questioner

A waiting question shows a card and a Slack-style preview. Only an eligible OpenAI call plays the local chime and three short rings after an earlier interaction. Nothing goes to Slack. **Mute sound** silences the cues. Pickup still starts voice. **Stop voice** ends the session and leaves both choices available. **Decline** or Escape dismisses the call without answering. **Show call** reopens the private app’s card silently.

On the private app, **Pick up · Mic** starts OpenAI Realtime for an eligible live or scripted check. A scripted investigation stays labelled as scripted. Allow microphone access if the browser asks. **OpenAI Realtime · Connected** appears once the session opens. OpenAI automatically explains the check and risk, then asks about the proposed hold. When **Listening** appears, say only **yes** to enable the hold or **no** to leave it off. A verified answer applies immediately. A chime and receipt confirm the saved result. Start work separately.

Preview, staging and unavailable voice sessions show a silent **Text only** card. The explanation and both choices appear automatically. Choose on screen whenever voice is unavailable or unclear. If the card offers **Retry OpenAI mic**, check browser permission before trying again.

## Partner checks

| Partner | Job | Evidence and fallback |
| --- | --- | --- |
| TuringDB | Linked history, scoring and draft tests | Confirm the insurer graph and actual run events. Preview uses simulated events. |
| Modal | Host app, browser, sample documents and payment service | Check your own deployment and desk URL. Local rehearsal works without Modal. |
| fal | Transcribe narrated video uploads | Check `learned.transcribed_by`. Local Whisper can take over. Live recording uses the browser. |
| Firecrawl | Search for UK regulations on request or retrieve an external HTTPS handbook | Check the provider activity for each search and page read. For a handbook, compare the written event’s `via` field with the verified quotes. The private handbook uses the bundled copy. |
| PolyAI | Separate [phone API](README.md#optional-polyai-question-call) | The decision page never requests a phone call. Offline CI tests the API with a mock provider. |
| OpenAI Realtime | Optional spoken hold question in the private app | [Enable voice](README.md#optional-openai-voice-clarification) only for a consenting presenter. Use a quiet room. A clear, verified yes or no applies without another click. The app asks for a manual choice if verification fails. |
| Brox and VASA PANO | Optional product feedback and design references | Use during development if helpful. Keep both out of the critical demo path. |

The live demo uses Gemini 3.1 Flash-Lite directly with `GEMINI_API_KEY`. Five detective seats share one model. In a live rehearsal, verify that the Watcher reads the fictional frames, detective replies arrive within the 12-second round and the worker explains its decision. A configured key alone proves none of these. If quota or access blocks a run, use the offline preview and identify it as simulated.

The [activity feed](orkestra/activity.py) at `GET /api/activity` shows recent attempts and outcomes separately from the animated board. The audit includes the same summaries. A successful page read confirms retrieval only. Check the displayed passage and its exceptions before presenting it. Regulations are advisory and do not change the payment rule. Each Check keeps up to 48 events from its walkthrough and lookups plus 128 current run events. A new walkthrough replaces both when accepted.

## Four hours from the actual team kickoff

| Elapsed | Target |
| --- | --- |
| 0–15 min | Rehearse once from a shared baseline. Check live keys, graph and warm-up time. Agree on one example claim. |
| 15–60 min | Work in parallel on capture, verified evidence and human review. A fourth assistant can test the complete path, deployment and fallback in a separate checkout. Merge the first working slices. |
| 60–150 min | Prove live paths, prioritising a verified handbook quote, one tested repair and a visible worker decision. Drop phone calls if access is blocked after 15 minutes. |
| 150–195 min | Stop adding providers. Pair on failures, check the audit and record a fallback demo. |
| 195–240 min | Freeze the demo commit, rehearse twice and submit with time to spare. |

## Rehearse the private demo

Use one presenter at a time. In a fresh browser profile, sign in as `demo` on the app, payment desk and handbook before recording or sharing your screen. Check that a separate signed-out browser cannot open the queue. The team's private handbook link uses the bundled text. Verify the live model and graph with a rehearsal before presenting. Keep the local preview available offline.

## Rehearse on private staging

Use the three verified staging URLs from the [staging workflow](.github/workflows/deploy-staging.yml) and the separate staging password. Look for **Staging preview** on the app and **Staging** on both Harbourline sites. The saved walkthrough, both decisions and the isolated 24-claim queue work as in local preview. Starting a check resets the shared staging desk. The handbook is viewable. Investigation events are simulated and do not retrieve the page. Keep one presenter at a time and avoid leaving a run idle because containers can restart.

## Rehearse locally

From [setup](README.md) run `python -m backend.preview`. Open the [start](http://127.0.0.1:8765/app), [Teach](http://127.0.0.1:8765/app?start=teach), [Check](http://127.0.0.1:8765/app?start=check) or [Work](http://127.0.0.1:8765/app?start=work) view. Check and Work start a simulated run and reset that instance's queue. Work stops at the question. Run one session per instance. Preview does not place calls or use live models.

Hold **Try now** for 0.7 seconds to open the sample walkthrough. A click, tap or short Enter or Space press opens Teach, where **Use sample walkthrough** remains available. Holding Enter or Space also opens the sample.

Confirm the steps → Run Orkestra → Approve the rule → Put it to work → work the queue. A bar at the bottom of the screen keeps the current step’s button in reach. It never answers the question: it only scrolls to it. The sidebar's Workspace group opens two read-only pages at any time: Agents (`/agents`) shows reported attempts, outcomes and skipped steps for the current walkthrough, with a separate count of board messages, and Claims system (`/claims`) shows what the separate Harbourline desk has recorded. The partner marks in `frontend/assets/logos` are simplified stand-ins: replace them with official logo files of the same name if the partner allows it. On a fresh run, repeat with **Keep the job as taught**.

| Scenario | Paid | Sent back | Held | Incorrect payments |
| --- | ---: | ---: | ---: | ---: |
| Preview, hold enabled | 17 | 5 | 2 | 0 |
| Preview, original taught workflow | 19 | 5 | 0 | 2 |
| Basic replay bot, dry-run comparison | 24 | 0 | 0 | 7 |

These are the bundled queue's expected results. The replay bot only repeats recorded clicks, so it ignores approval status, unlike the taught workflow. The preview uses 100 simulated history records. Never present them as a live backtest.

**Historical evidence.** In the supplied [raw runs](bench/runs.jsonl) for the investigation rule, all five caught 144 of 144 flagged payments with zero false holds among 15,452 others. Four of five also passed the stress tests. One had two unresolved counterexamples. These are pre-event benchmarks, not a claim about the current build. Consult [the results](bench/RESULTS.md) and report any fresh run separately.
