# Orkestra

**Teach a job once. Check it against history. Decide what changes.**

A claims clerk demonstrates a payment. Orkestra learns the steps, tests a missing investigation check against past payments, looks for counterexamples and asks the clerk whether to enable it. The mock payment desk shows what was paid, returned or held for review.

Built for the [Orchestra hackathon](https://luma.com/qga6hf4t). The insurer and claims come from the fictional [TuringDB Orchestra datasets](https://github.com/turing-db/orchestra-datasets). This project builds on the team's pre-event template and benchmark runs.

[AI coding instructions](AGENTS.md) · [Team demo plan](TEAM.md) · [Historical benchmarks](bench/RESULTS.md)

## Live demo

All three sites require sign-in.

- **[Start here with Orkestra](https://dzakwan1844--orkestra.us-east.modal.run/app)**
- [Fictional Harbourline payment desk](https://dzakwan1844--harbourline-payments.us-east.modal.run/)
- [Claims handbook](https://dzakwan1844--harbourline-docs.us-east.modal.run/d/claims-and-payments-handbook)

## Local preview

From the repository root with Python 3.12 installed, run these commands.

```sh
python3.12 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements-preview.txt
python -m backend.preview
```

Open [Orkestra](http://127.0.0.1:8765/app) and choose **Try now → Use sample walkthrough**. Confirm the steps, run the check, choose which workflow to use, then explicitly start work. Preview uses saved steps, simulated agent events and the bundled 24-claim desk. It ignores live credentials. Each new run resets the local queue and log.

## Live agent setup

Use a separate environment for live runs. Start with the preview dependencies above. Install the graph and model dependencies and the browser.

```sh
python -m pip install turingdb==3.1 pandas faster-whisper playwright
python -m playwright install chromium
cp -n keys.env.example keys.env
```

Set only `GEMINI_API_KEY` in the ignored `keys.env` file or server environment to use [Gemini 3.1 Flash-Lite](https://ai.google.dev/gemini-api/docs/models/gemini-3.1-flash-lite) directly. The Watcher sends sampled screenshots and narration, the investigators send fictional case data and the worker sends claim details. Use only fictional examples. The app uses [Google's Chat Completions endpoint](https://ai.google.dev/gemini-api/docs/openai) and the same model for all roles by default.

For a different compatible service, leave `GEMINI_API_KEY` blank and set both `ORKESTRA_MODEL_URL` and `ORKESTRA_MODEL_KEY`. Use a trusted HTTPS base URL including any version prefix. Orkestra appends `/chat/completions`. HTTP is supported on loopback only. Mixing provider credentials disables live requests and blocks private deployment.

Environment values override the file. Locally, `ORKESTRA_MODEL_NAME` overrides the shared model ID. A custom service without a model ID uses its own default. Set `ORKESTRA_WATCHER_MODEL` for image inputs, `ORKESTRA_WORKER_MODEL` for claims or `ORKESTRA_MODELS` for a comma-separated rotation across detective seats.

Without a configured model, the saved walkthrough and scripted investigation remain available. New recordings and live queue work are disabled. For a simulated end-to-end run without a graph, use the local preview.

Optional `FAL_KEY` enables transcription of uploaded audio. Optional `FIRECRAWL_API_KEY` enables retrieval of an HTTPS handbook. Use only sample material suitable for those providers.

Load the `insurance_claims` graph using the TuringDB dataset instructions, or set `ORKESTRA_DATASETS` to the absolute path of the dataset checkout for local startup. Stop the preview, then run each command in its own terminal with the environment activated.

```sh
python -m uvicorn backend.payments:site --port 8766
DESK_URL=http://127.0.0.1:8766 python -m uvicorn backend.server:web --port 8765
python -m uvicorn backend.docs:docs --port 8767
```

Check [status](http://127.0.0.1:8765/api/status) and [the mock desk](http://127.0.0.1:8766/). A configured key is not proof that a model call succeeded. Scripted mode outside preview still needs the graph. The local handbook is for inspection. Give Firecrawl a reachable HTTPS copy of the sample handbook.

## Private Modal demo

The Modal entry points wrap Orkestra, Harbourline Payments and the handbook in [team authentication](backend/demo_auth.py). Use HTTPS and sign in as `demo` with the team's shared `DEMO_PASSWORD`. Each site may ask separately. Use a fresh browser profile for the presentation and close it afterwards. Anyone with the password can access the same queue and start runs that consume provider credits.

Use a password manager to generate a unique 32-character password. The server accepts 20–128 printable ASCII characters without spaces and refuses to start without a valid password. Store it in the GitHub `private-demo` environment alongside `MODAL_TOKEN_ID` and `MODAL_TOKEN_SECRET`. Add `GEMINI_API_KEY` as an environment secret for Gemini and leave the custom model pair unset. Leaving all three model settings blank selects scripted mode and disables phone requests. Add `FAL_KEY` and `FIRECRAWL_API_KEY` only for the optional integrations. Keep repository-level `DESK_URL` unset. The manual main workflow supplies `orkestra-keys` to the app. The desk and handbook use a separate `orkestra-demo-auth` secret containing only `DEMO_PASSWORD`.

The deployment reads the team's exact HTTPS desk origin from Modal. It accepts `--harbourline-payments.us-east.modal.run` and the original `--harbourline-payments.modal.run` suffix. For the matching private handbook URL, the Reader uses the bundled copy. Only supply external links that can be shared with Firecrawl. The team password stays out of the model inputs and the handbook request. The local preview and local Uvicorn commands above are for loopback use only.

## Private Modal staging

This rehearsal uses **Staging preview** with a saved walkthrough, simulated investigation and separate fictional payment queue. The app, payment desk and handbook have fixed Modal app names and URL labels of `orkestra-staging`, `harbourline-payments-staging` and `harbourline-docs-staging`. Only the existing deployment token pair is shared by the two trusted deployment jobs. Each staging container receives just the staging password. Live recording analysis, graph queries, provider searches, browser automation and phone calls are disabled. Modal hosting can still incur compute costs.

1. Keep the GitHub environment `private-demo` restricted to `main`. Add a unique random `STAGING_DEMO_PASSWORD` there using the password requirements above. Never reuse the live team password. Leave the production secrets unchanged.
2. A maintainer first releases the reviewed workflow and authentication files to `main` through the normal release PR. Review the candidate from `git fetch --prune origin` and `git diff origin/main...origin/staging`. Copy the full commit ID from `git rev-parse origin/staging`.
3. After independent QA of that exact commit, the release owner sets the **environment variable** `ORKESTRA_APPROVED_STAGING_SHA` in `private-demo` to the full lowercase SHA. Reserve this variable for that environment alone. An organisation or repository variable of the same name blocks deployment. Review and approve each new tip separately. Clear the environment variable to revoke approval before the next dispatch. Only the release owner should manage approval. Anyone with environment administration rights can change it.
4. With explicit authorisation, use **Actions → Deploy private staging to Modal → Run workflow** on **main**, enter that exact staging SHA and confirm the queue replacement. [The workflow](.github/workflows/deploy-staging.yml) tests the candidate on a separate runner. The protected job checks the approved SHA and both branch tips again before passing credentials, packages only the four runtime directories using main's deployment code and refuses changed authentication files or symlinks.
5. Use the verified HTTPS origins printed by the completed job. Open `/app`, the desk root and `/d/claims-and-payments-handbook` on their respective hosts. Sign in as `demo` with the staging password. Verify that a signed-out browser gets a login prompt. Follow [the rehearsal](TEAM.md#rehearse-on-private-staging). Each new check resets staging only.

The job verifies private reads, the desk's form policy, the displayed mode and the 24-claim queue through both services. It never submits a claim. The three services update in sequence. If a step fails, pause rehearsal and rerun with a newly verified current SHA after fixing the cause. For offline checks install `modal==1.7.0` in the preview environment and run `python -m scripts.ci_staging_preflight`.

## Optional PolyAI question call

The separate phone API supports one explanatory call to a fixed team phone. The decision page never invokes this API. Its only voice provider is OpenAI. The [Agents API](https://docs.poly.ai/api-reference/agents/endpoint/outbound-calls/trigger-outbound-call) must be enabled for your agent. Confirm outbound access, an assigned caller number, recipient consent and available credits with the team before enabling this. Use a workspace key with access to the chosen agent. A Model API key alone is insufficient.

| Server setting | Purpose |
| --- | --- |
| `POLY_API_KEY` | Workspace credential for the Agents API |
| `POLY_REGION` | Workspace host prefix, one of `studio`, `uk`, `eu` or `us` |
| `POLY_AGENT_ID` | Dialog Studio agent or project ID |
| `POLY_ENVIRONMENT` | Explicitly select `sandbox`, `pre-release` or `live`. Any call may reach a real phone. |
| `POLY_DEMO_NUMBER` | One consenting team recipient in E.164 format. Store as a secret. |
| `POLY_CALLS_ENABLED` | Leave unset to disable. Set to `1` only after verifying the setup. |

Use GitHub **environment secrets** in `private-demo` for all six settings. The confirmed manual deployment forwards them to the app and clears removed settings. Passing just the key leaves calling disabled. Enabling with incomplete or invalid settings stops deployment before any Modal changes.

To check the original key locally, run `python -m scripts.check_polyai_access` in the activated preview environment. Supply the region, prefixed workspace ID and agent ID from Studio. Enter the key only at the hidden prompt. The script makes one [list agents](https://docs.poly.ai/api-reference/agents/endpoint/agents/list-agents) request and checks for the matching workspace and agent. It cannot compare against GitHub's stored value or confirm telephony access.

Configure the agent to read `orkestra_question` from the call metadata for `orkestra_run`, explain the proposed hold and direct the listener back to the app to decide. Use fictional inputs only. No transcript, recording or phone response is processed by Orkestra. A queued request does not confirm delivery. If a call times out, continue on screen and check the provider dashboard before any further attempt.

### Optional OpenAI voice clarification

Voice is off by default. The private HTTPS app needs a server-only `OPENAI_API_KEY` with access to `gpt-realtime-2.1` and `gpt-4o-mini-transcribe`, and `ORKESTRA_REALTIME_ENABLED=1`. Leave the flag unset to disable it. A private investigation can use live or scripted replies. A scripted check stays labelled as scripted even when OpenAI voices its question. Local preview and staging show the question and both choices immediately without requesting microphone access.

Set both as GitHub **environment secrets** in `private-demo`, then run the confirmed [main deployment](.github/workflows/deploy.yml). Only the Orkestra app receives them through `orkestra-keys`. Staging, payments, the handbook and browser assets receive neither.

To disable voice, remove the flag or set it to `0` and redeploy. The [deployment script](scripts/ci_deploy_private.py) clears both app settings even if the key remains in GitHub. An invalid flag or an enabled flag with a missing or malformed key stops deployment before Modal changes. The previous deployment remains unchanged.

On an eligible incoming call, **Pick up · Mic** starts one OpenAI [WebRTC exchange](https://developers.openai.com/api/docs/guides/voice-webrtc?voice-api=realtime). Allow microphone access if the browser asks. **OpenAI Realtime · Connected** confirms the session opened. **Show call** reopens the card silently. After pickup, OpenAI speaks the context and question automatically, then listens. Muting the ringtone leaves pickup available. When voice is unavailable, the card shows the question and both choices immediately.

OpenAI reads a short server-selected script about the check, payment risk and proposed hold. No claim details, recording, walkthrough text or handbook content goes to the voice model. The microphone track stays muted through the question. When **Listening** appears, the browser sends reply audio directly to OpenAI for five seconds. Say only **yes** to enable the hold or **no** to leave it off.

A verified reply applies immediately to the current waiting question. A chime and receipt confirm the result after the server accepts it. Starting work remains separate. The app records the decision and source without storing reply audio or the transcript on its server.

If the question or reply cannot be verified, choose on screen. **Retry OpenAI mic** appears only if voice remains available, for example after you denied browser permission and before the server attempted a session. Completion, cancellation and timeouts close the connection. The server permits one session attempt per question and one per minute per instance, including failures.

## Checks

GitHub Actions runs the checks in [.github/workflows/checks.yml](.github/workflows/checks.yml).

```sh
python3 scripts/context.py --check
python -m pytest -q tests/frontend tests/backend
node --test tests/frontend/*.test.cjs
```

With the CI browser and Modal dependencies installed, run `python -m scripts.ci_private_preflight` and `python -m scripts.ci_polyai_journey` to exercise authentication and the simulated phone flow offline.

For graph-backed checks, use the live setup and run `python -m pytest -q -rs`. See [TEAM.md](TEAM.md) for sponsor verification and the difference between benchmark and preview numbers.

This is a single-session hackathon demo with in-memory state and a simulated payment system. Use only a team-controlled instance. Do not connect it to real payments or real customer records.

## Team branches

`main` is the default and trusted deployment branch. Use `staging` to combine changes and rehearse locally or on the private staging services. Both branches run Team checks. Pushing or merging does not deploy anything.

Start a task with `git fetch origin` and `git switch --no-track -c feat/my-task origin/staging`. Use a unique branch name. Push it with `git push -u origin HEAD` and open a PR with `gh pr create --base staging --draft`.

To release, review a PR from `staging` to `main`, check both preview decisions and wait for Team checks. A maintainer merges it with a merge commit. Deployment requires a separate confirmed manual workflow run on the latest `main`.

### Automatic PR merges into staging

Team members with write access can queue a PR from a task branch in this repository. The [merge workflow](.github/workflows/merge.yml) queues ready PRs one at a time. Keep work in draft or add the `hold` label to pause. Mark it ready or remove the label to queue it again. Forks, changes to workflows or the merge helper, and outstanding requests for changes need human review.

GitHub skips ordinary PR events when a branch already conflicts. A scheduled scan looks for new or updated conflicts every ten minutes. Use **Run workflow** to queue one immediately.

The queue runs Python and Node tests against the combined files and waits for existing PR checks. For adjacent line replacements it can push a merge commit to the source branch preserving both edits. Fetch before continuing work. For competing edits, agree on the result with the other author, merge `origin/staging` into the PR branch and push the resolution. To retry after a check or review clears, choose **Actions → Merge team PR → Run workflow**, select `staging` and enter the PR number.

The built-in Actions token merges the PR. Its push does not trigger the separate deployment workflow. No personal token or sponsor credentials are required.
