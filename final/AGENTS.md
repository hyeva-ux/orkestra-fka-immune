# Orkestra · Instructions for every coding assistant

You are helping one of three teammates build a four-hour Orchestra hackathon demo. Several assistants may be working at once. Anyone can change UI, API, agent logic and tests together. Keep the demo runnable after each merge.

## Start every session here

1. Read the teammate's latest request. Check the remaining time in the team brief or active issue. The sprint clock belongs to the team and does not restart when a new assistant opens the repo.
2. Run `git status -sb`, `git fetch --prune origin` and `python3 scripts/context.py`. If offline, use local history and say the checkout may be behind. Inspect open PRs and issues with GitHub or `gh pr list` and `gh issue list` where available. Check any closer instructions in the files you touch.
3. Read [README.md](README.md) for setup and [TEAM.md](TEAM.md) for the demo sequence, partner fallbacks and time budget. Trace the affected code and tests before editing. Prefer the checked-out implementation for current behaviour. Check merged changes on the remote before relying on old notes.
4. State the outcome, likely files and a quick way to verify it. If no task is assigned, pick the smallest unclaimed gap in the demo. Avoid duplicating another branch's change. Each concurrent assistant needs its own clone or worktree and branch.

## What we are building

A claims clerk demonstrates a job. Orkestra finds a missing investigation check, tests it against historical records and difficult cases, explains the evidence, asks for a human decision and processes a fictional queue. The strongest demo moment is showing exactly why a previously payable claim is now held for review.

| Feature | Trace through the repo | Preserve |
| --- | --- | --- |
| Teach | `frontend/teach.html`, `frontend/assets/teach.js`, `backend/teach.py`, `orkestra/watcher.py` | Narrated upload or sample → editable steps → human confirmation. |
| Check | `frontend/assets/check.js`, `backend/check.py`, `orkestra/orchestra.py`, `orkestra/reader.py` | Detectives propose. Code scores. Test on drafts, repair, retest, verify quotes and explain uncertainty. |
| Work | `frontend/assets/work.js`, `backend/work.py`, `orkestra/screen.py`, `backend/payments.py` | A yes enables the hold check. A no keeps the original workflow. Starting work is separate. Audit the result. |

Use the corresponding feature CSS and FastAPI router. Keep shared edits small, particularly in `backend/runtime.py`, `backend/server.py`, `frontend/index.html`, `frontend/assets/app.js` and deployment files. If two features need a field, agree on a sample payload, add it compatibly and update both ends plus a test in one branch. Inspect event consumers before changing text, names or ordering. Some animations still parse conductor wording.

## Branches and deployment

- **`staging` is the integration branch.** Start task branches from `origin/staging`. Target `staging` explicitly when opening team PRs, for example `gh pr create --base staging --draft`. Rehearse offline or on the separately authenticated, simulated Modal staging services. The staging branch has no deployment secrets.
- **`main` is the release branch and GitHub default.** When the team authorises a release, open a PR from `staging` to `main`. Check the release diff, wait for Team checks and rehearse both decisions. A maintainer merges the reviewed PR with a merge commit. The automatic queue never promotes a release.
- **Deployment is separate.** Run [Deploy private demo to Modal](.github/workflows/deploy.yml) for production or [Deploy private staging to Modal](.github/workflows/deploy-staging.yml) for rehearsal only when explicitly authorised. Both require manual confirmation on the latest `main` with the protected `private-demo` environment. Staging requires independent QA and release-owner approval of the full current `origin/staging` SHA through the protected `ORKESTRA_APPROVED_STAGING_SHA` environment variable. Never run candidate code on the deployment runner, pass production runtime secrets to staging or deploy as part of a merge.

## Git rhythm during active work

- Use a short task branch such as `feat/policy-quote`. For a fresh task in a clean clone, run `git switch --no-track -c feat/policy-quote origin/staging` with a unique name. Resume the existing task branch when applicable. Do not switch out another session's checkout.
- **Commit and push each coherent, tested change immediately.** Aim for small checkpoints about every 5 minutes while actively coding. **Every 10 minutes of active coding**, and before handoff, check the time, fetch, pull in shared changes safely and push your checkpoint. Set a local reminder if supported. A short task can finish earlier. A branch push alone does not merge it.
  1. Fetch with `git fetch --prune origin`. Inspect `git status -sb`, `git diff`, `git diff --cached` and incoming changes. Stage only your paths or hunks. Test and commit a coherent checkpoint. Never package others' edits to make a timer.
  2. From a clean task branch, fast-forward from its own upstream with `git pull --ff-only` if it tracks the same task branch. Then merge the fetched base with `git merge --no-edit origin/staging`. Inspect conflicts with the other contributor. Preserve both intentions. Never force-push, hard-reset, discard edits or blindly pick a side.
  3. Recheck the affected flow and run `git diff --check`. Push reviewed commits with `git push -u origin HEAD` on your task branch. After each push, verify the SHA from `git ls-remote origin "refs/heads/$(git branch --show-current)"` matches `git rev-parse HEAD`. If dirty or blocked, fetch anyway, keep unfinished edits intact and report the missed sync, blocker and last verified remote SHA. Retry at the next safe checkpoint. No empty commits.
- Open small PRs to `staging` when authorised. Include the user-visible result, touched interfaces, checks and remaining risks. Merge working slices early. Keep main demo-ready. Never deploy, place calls or spend sponsor credits just because a clock elapsed.
- Ready team PRs into `staging` enter the [automatic merge queue](.github/workflows/merge.yml). Keep unfinished work in draft or apply the `hold` label. The queue tests each combination and may push a merge commit to the PR branch to preserve adjacent independent edits. Fetch before continuing. Resolve ambiguous conflicts with the contributor and push the fix. Workflow or merge helper edits need a maintainer merge.

## Checks and handoff

- Quick checks from the repo root with the virtual environment active: `python -m pytest -q tests/frontend tests/backend` and `node --test tests/frontend/*.test.cjs`. Run affected agent tests and the full suite when dependencies permit. Report skips separately.
- Run `python -m backend.preview` to rehearse with simulated events. Use separate instances on separate machines. A new run resets that instance's desk. For UI work inspect the actual browser when available, including empty, error and rejected states.
- Keep all public commits free of credentials, private recordings, real customer data and personal phone numbers. Never print secrets. Use the fictional Harbourline desk only. Do not claim a live sponsor result from a fallback, a historical benchmark or the preview.
- **Keep context current in the same change.** Update this guide only when durable conventions or entry points change. Update README for setup and TEAM for demo behaviour. Put transient progress, assignments and blockers in the relevant PR or issue. Run `python3 scripts/context.py --check` to catch stale paths. At handoff give the branch, latest commit, tests, what is simulated, any unpushed work and the next concrete action.
