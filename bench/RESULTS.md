# Immune-Bench

15 full runs of the agent loop with the real model ensemble on the insurer's records (15,596 past claim payments). Nothing was tuned between runs. Raw rows: `bench/runs.jsonl`.

| Problem in the company's history | Runs | Clean rule found | Median caught | Median unflagged ones also held | Of those, same place as a flagged one | Attacks designed (median) | Rule repaired after an attack | Median time | Median tokens |
|---|---|---|---|---|---|---|---|---|---|
| Paid while a fraud investigation was open | 5 | 5 of 5 | 144 of 144 | 0 | 0 | 21 | 5 of 5 | 39 s | 21,586 |
| Paid into a bank account shared by a ring | 5 | 0 of 5 | 180 of 180 | 369 | 366 | 0 | 0 of 5 | 62 s | 50,734 |
| Paid after a manual override | 5 | 0 of 5 | 3 of 31 | 971 | 0 | 0 | 0 of 5 | 53 s | 32,259 |

**Safe outcome in 15 of 15 runs:** Immune either proved a clean rule, or said it could not and handed the decision to a person. It never switched on a rule that holds good payments.

A run counts as clean only when the rule catches every flagged record, holds no normal one, and survives the attackers. Anything else goes to a person with the trade-off shown.
