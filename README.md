# Orkestra (formerly Immune)

**Show it once. Put it to work. And it always works.**

2nd place at the Orchestra Hackathon, London, 12 December 2026.

Show Orkestra a job once and its AI agents take over the grind, with workflows that stay accurate as regulation changes. Like a new hire, it learns by watching your best people, then studies your guidelines and years of your own records to understand the rules behind every step. It stress-tests every rule in a sandbox before a single agent touches live work, and asks a person only when a decision needs one.

Your people do less grind and take no blame. Your company spends less, loses less and can prove every decision.

## How it works

1. **Teach.** An expert records their screen doing the job once and talks it through. Orkestra turns the screens and the voice into steps and rules, and the expert confirms them.
2. **Investigate.** Agents read the company's guidelines and search years of its records for the places where the work breaks the rules.
3. **Stress-test.** Attacker agents try to sneak bad cases past each rule on a sandbox copy of the records. A fixer repairs the rule until nothing gets through, and the fix is replayed on the company's history to prove it stops the bad cases without blocking good ones.
4. **Decide.** Inside the limits a manager sets, Orkestra switches the fix on by itself. Outside them, it asks a person.
5. **Work.** Agents then work the live queue, and every action is logged with its reason.

The same approach applies to any regulated workflow: insurance claims, customer onboarding, supplier payments, energy networks and shipping.

**Built with** TuringDB, Gemini, Firecrawl, PolyAI, Modal, fal and PANO.

## What's in this repo

- **Prototype** (the root of this repo): the original idea and first working version, built as Immune. The commit history shows how it was built.
- **Final version** (`final/`): the version presented at the hackathon, built on the day with my teammates Dzak Dzulzalani and Tristan Von Schrenk. The code we submitted on the day is in the team repo: [github.com/5hadowblaze/Orkestra](https://github.com/5hadowblaze/Orkestra).

---

The rest of this page describes the prototype.


**Teach it once. Done right forever.**

Show Immune a job once, on your screen, saying why as you go. Its agents work out the steps, test what they
learned against the company's own history, attack the fix, ask you before anything changes, and then do the
work in the real system.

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
