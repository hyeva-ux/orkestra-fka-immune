# Immune

An orchestra of AI agents that learns a job by watching it done once, then makes sure it is right
before doing it: it tests what it learned on the company's own history, attacks it, and comes back
to the expert with questions.

Agents propose. Code proves. The human decides.

Built on TuringDB's Orchestra datasets. Work started Friday 11 December 2026, the day before the
Orchestra Hackathon; the organisers allowed building ahead.

## Run it

```bash
# TuringDB with the insurer loaded (from turing-db/orchestra-datasets)
python scripts/load_graphs.py insurance_claims

pip install -e ".[dev]"
python -m immune.orchestra procedures/pay_claim.json f_hold          # scripted stand-in model
python -m immune.orchestra procedures/pay_claim.json f_hold --live   # real model, needs keys.env
pytest -q                                                             # 108 tests
```

## The orchestra

| Role | Seats | Does |
|---|---|---|
| Conductor | 1 | Decides who plays next, when to stop, when to go to the human |
| Watcher | 1 | Turns a recording of the job into steps |
| Explorer | 1 | Finds the past records and the ones later flagged |
| Detectives | 5, in parallel | Guess what the flagged records have in common |
| Fixer | 1 | Turns the best guess into a rule |
| Attackers | 5, in parallel | Plant bad and clean look-alikes on a draft copy to beat the rule |
| Questioner | 1 | Asks the expert, with the numbers |
| Worker | 1 | Does the job as approved |

Everything is posted to one shared board (`immune/board.py`), which is also the dashboard's feed.
Code, not an agent, does all scoring: `discover.score_guess`, `backtest.backtest`, `redteam.run`.

## Measured on the insurer (15,596 past payments)

| Failure | Result |
|---|---|
| Payments released during an open fraud investigation (144, $219,982) | Rule learned from outcomes alone. Backtest: 144 of 144 stopped, 0 of 15,452 normal held. 100 planted attack cases, rule held on all |
| Payments to bank accounts shared by many claimants (180, $156,926) | No clean rule. Best version stops 180 and wrongly holds 369. Sent to a person with the trade-off |

## Honest limits, as of Friday evening

- The model behind the agents is a scripted stand-in. Its guesses were written by a person who knew
  the answers. It proves the hand-offs and the scoring, not a model's judgment.
- The conductor follows fixed logic. The attackers plant random batches from four case types.
  The fixer cannot yet tighten a rule after losing a round.
- The job's steps are typed by hand: the recording step is not built. No worker, no voice, no dashboard.
- One company of five. The insurer labels its own failed records; the other four do not.
- The data is synthetic and clean, so perfect scores come easier than they would in a real firm.
