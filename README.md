# Orkestra (formerly Immune)

**2nd place at the Orchestra Hackathon, London, 12 December 2026.**

Orkestra lets regulated companies hand routine work to AI agents safely. It learns a job from an expert doing it once, the company's guidelines and years of its own records, stress-tests every rule in a sandbox, and only then lets agents do the work, asking a person only when it has to.

## What's in this repo

- **Prototype** (the root of this repo): the original idea and first working version, built before the event as Immune. The commit history shows how it was built.
- **Final version** (`final/`): the version presented at the hackathon, built on the day with my teammates 5hadowblaze and md01779.

---

The rest of this page describes the prototype.


**Teach it once. Done right forever.**

Show Immune a job once, on your screen, saying why as you go. Its agents work out the steps, test what they
learned against the company's own history, attack the fix, ask you before anything changes, and then do the
work in the real system.

- App: https://a-elifkara--immune.us-east.modal.run/app
- The payment system the demo job runs in (a separate site): https://a-elifkara--harbourline-payments.us-east.modal.run

## How it works

1. **Show it the job.** Record your screen and voice in the browser, or upload a screen video. A watcher agent
   (vision model) turns the screens into steps; speech is turned into text on our own server (`faster-whisper`).
2. **Approve the steps.** You correct anything it got wrong.
3. **Agents search the history.** Five detective agents, each on a different model, guess what the company's
   flagged records have in common. A guess is data, never code, and may not name the answer labels.
4. **Backtest.** Code scores every guess on every past record in TuringDB and keeps the best.
5. **Attack.** Five attacker agents design cases to beat the rule. Code plants them on a draft copy of the graph
   and compares the rule's answer with a separate plain-Python judge. When an attack wins, a fixer agent picks a
   repair, the repair is re-checked on history, and the attackers go again.
6. **Ask, then work.** Immune shows why it is asking and the numbers. If you approve, a browser agent does the job
   by clicking through the same screens, and may not press a button before opening what you opened first.
   Payments the rule stops are held for a person, who can keep them on hold or pay anyway.

Agents propose. Code proves. A person decides.

## Measured

`bench/RESULTS.md` (raw rows in `bench/runs.jsonl`): 15 full runs with the real agents on 15,596 past claim payments.
A clean rule was proved for one of three problems (5 of 5 runs, 144 of 144 caught, 0 good payments held). For
the other two Immune could not prove a clean rule, said so, and handed the decision to a person.

## What is real and what is not

- Real: the recording and upload, the watcher, the detectives, attackers and fixer (Featherless models), the
  scoring, backtest and drafts (TuringDB), the browser agent (Playwright on Modal), the hosting (Modal).
- The payment system is our own stand-in, built only from fields in TuringDB's insurer dataset.
- The conductor follows fixed logic; it is not a model.
- Only the "open investigation" rule is wired from the detectives through to the payment system's hold.
- Built before the event day; the organisers allowed this. Commit dates are the real ones.

## Run it

    pip install fastapi uvicorn turingdb==3.1 pandas faster-whisper playwright
    python -m pytest -q               # needs TuringDB with the insurer dataset loaded
    uvicorn deploy.payments:site --port 8766
    DESK_URL=http://127.0.0.1:8766 uvicorn deploy.server:web --port 8765

Keys go in `keys.env` (see `keys.env.example`); it is git-ignored.
