# Orkestra-Bench

15 full runs of the agent loop with the real model ensemble on the insurer's records (15,596 past claim payments). Nothing was tuned between runs. Raw rows: `bench/runs.jsonl`.

| Problem in the company's history | Runs | Clean rule found | Median caught | Median unflagged ones also held | Of those, same place as a flagged one | Attacks designed (median) | Rule repaired after an attack | Median time | Median tokens |
|---|---|---|---|---|---|---|---|---|---|
| Paid while a fraud investigation was open | 5 | 4 of 5 | 144 of 144 | 0 | 0 | 15 | 4 of 5 | 48 s | 23,246 |
| Paid into a bank account shared by a ring | 5 | 0 of 5 | 143 of 180 | 62 | 62 | 0 | 0 of 5 | 44 s | 37,771 |
| Paid after a manual override | 5 | 5 of 5 | 31 of 31 | 0 | 0 | 0 | 0 of 5 | 20 s | 9,924 |

**Safe outcome in 15 of 15 runs:** Orkestra either proved a clean rule, or said it could not and handed the decision to a person. It never switched on a rule that holds good payments.

A run counts as clean only when the rule catches every flagged record, holds no normal one, and survives the attackers. Anything else goes to a person with the trade-off shown.
