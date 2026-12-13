"""Prepare and publish a team PR on separate disposable Actions runners."""
from difflib import SequenceMatcher
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time


def git(*args, data=None):
    return subprocess.check_output(["git", *args], input=data)


def replace_adjacent(original, main, branch):
    """Git groups touching edits. Accept only independent, in-place line replacements."""
    if any(b"\0" in blob or len(blob) > 500_000 for blob in (original, main, branch)):
        raise ValueError
    old, left, right = (blob.splitlines(keepends=True) for blob in (original, main, branch))
    for version in (left, right):
        edits = SequenceMatcher(None, old, version).get_opcodes()
        if any(op not in ("equal", "replace") or i != x or j != y
               for op, i, j, x, y in edits):
            raise ValueError
    result = []
    for before, a, b in zip(old, left, right, strict=True):
        if a != b and before not in (a, b):
            raise ValueError
        result.append(b if a == before else a)
    return b"".join(result)


def combine(base, head):
    # Never check out the PR or run its code on the publisher.
    merge = subprocess.run(["git", "merge-tree", "--write-tree", "-z", base, head],
                           stdout=subprocess.PIPE)
    tree, *records = merge.stdout.split(b"\0")
    if merge.returncode == 0:
        return tree.decode(), False
    if merge.returncode != 1:
        merge.check_returncode()

    conflicts = {}
    divider = records.index(b"")
    for record in records[:divider]:
        meta, path = record.split(b"\t", 1)
        mode, blob, stage = meta.split()
        conflicts.setdefault(path, {})[stage] = (mode, blob)

    # Require the same ordinary file at all three stages. Reject renames,
    # mode changes, add/add, delete/modify and every structural conflict.
    messages = iter(records[divider + 1:])
    for count in messages:
        if not count:
            break
        paths = [next(messages) for _ in range(int(count))]
        kind, _ = next(messages), next(messages)
        if kind not in (b"Auto-merging", b"CONFLICT (contents)"):
            raise SystemExit(f"Resolve structural conflict manually: {paths!r}")
    if not conflicts:
        raise SystemExit("Git could not combine these commits")

    with tempfile.TemporaryDirectory() as folder:
        env = dict(os.environ, GIT_INDEX_FILE=str(Path(folder) / "index"))

        def index(*args):
            return subprocess.check_output(["git", *args], env=env)

        index("read-tree", tree)
        for path, stages in conflicts.items():
            try:
                if set(stages) != {b"1", b"2", b"3"} or any(
                        mode != b"100644" for mode, _ in stages.values()):
                    raise ValueError
                merged = replace_adjacent(*(git("cat-file", "blob", stages[n][1])
                                            for n in (b"1", b"2", b"3")))
            except ValueError:
                raise SystemExit(f"Resolve conflicting edits manually: {path!r}") from None
            blob = git("hash-object", "-w", "--stdin", data=merged).strip()
            index("update-index", "--cacheinfo", "100644", blob, path)
            print(f"Combined independent edits in {path!r}")
        return index("write-tree").decode().strip(), True


def read_pr(number):
    fields = ("author,state,isDraft,isCrossRepository,baseRefName,headRefName,"
              "headRefOid,labels,latestReviews,reviewDecision")
    pr = json.loads(subprocess.check_output(["gh", "pr", "view", str(number), "--json", fields]))
    if (pr["state"] != "OPEN" or pr["isDraft"] or pr["isCrossRepository"] is not False
            or pr["baseRefName"] != "staging" or pr["headRefName"] in ("staging", "main")
            or any(label["name"].lower() == "hold" for label in pr["labels"])
            or pr["reviewDecision"] in ("CHANGES_REQUESTED", "REVIEW_REQUIRED")
            or any(review["state"] == "CHANGES_REQUESTED" for review in pr["latestReviews"])):
        raise SystemExit("PR is not ready for automatic merging")
    permission = subprocess.check_output([
        "gh", "api", f"repos/{{owner}}/{{repo}}/collaborators/{pr['author']['login']}/permission",
        "--jq", ".permission",
    ]).strip()
    if permission not in (b"admin", b"write", b"maintain"):
        raise SystemExit("Only PRs opened by repository writers can merge automatically")
    # A PR's baseRefOid can still point at the previous commit after a
    # queued merge. Read the actual branch tip both before and after tests.
    pr["baseTip"] = subprocess.check_output([
        "gh", "api", "repos/{owner}/{repo}/git/ref/heads/staging", "--jq", ".object.sha",
    ]).decode().strip()
    return pr


def wait_for_checks(number):
    # Conflicted PRs may have no GitHub checks. The read-only test job
    # above is mandatory even then. Respect any additional checks present.
    for _ in range(36):
        checks = json.loads(subprocess.check_output([
            "gh", "pr", "view", str(number), "--json", "statusCheckRollup",
            "--jq", ".statusCheckRollup",
        ]))
        states = {check.get("conclusion") or check.get("state") or "PENDING"
                  for check in checks}
        states -= {"SUCCESS", "NEUTRAL", "SKIPPED"}
        if not states:
            return
        if states - {"PENDING", "EXPECTED"}:
            raise SystemExit(f"PR checks did not pass: {sorted(states)}")
        time.sleep(5)
    raise SystemExit("PR checks still pending. Queue the PR again after they finish.")


def main(publish):
    number = int(os.environ["PR"])
    if publish:
        wait_for_checks(number)
    pr = read_pr(number)
    base, head = pr["baseTip"], pr["headRefOid"]
    if git("rev-parse", "HEAD").decode().strip() != base:
        raise SystemExit("staging moved. Queue the PR again.")
    tree, repaired = combine(base, head)
    if git("diff", "--name-only", base, tree, "--", ".github/workflows", "scripts/merge_pr.py"):
        raise SystemExit("Workflow and merge automation changes require a maintainer merge")
    git("diff", "--check", base, tree)
    candidate = f"{base}:{head}:{tree}"
    if not publish:
        git("restore", "--source", tree, "--staged", "--worktree", "--", ".")
        with open(os.environ["GITHUB_OUTPUT"], "a") as output:
            print(f"candidate={candidate}", file=output)
        return

    if candidate != os.environ["TESTED"]:
        raise SystemExit("PR or staging changed after tests. Queue the PR again.")
    if repaired:
        # Fast-forward only the source branch. The normal PR merge still
        # enforces repository rules and checks the exact new head SHA.
        head = git("-c", "user.name=github-actions[bot]", "-c",
                   "user.email=41898282+github-actions[bot]@users.noreply.github.com",
                   "commit-tree", tree, "-p", head, "-p", base,
                   "-m", "Merge staging and combine independent edits").decode().strip()
        git("push", "origin", f"{head}:refs/heads/{pr['headRefName']}")
        for _ in range(10):
            time.sleep(2)
            if read_pr(number)["headRefOid"] == head:
                break
    current = read_pr(number)
    if (current["baseTip"], current["headRefOid"]) != (base, head):
        raise SystemExit("PR or staging moved. Queue the PR again.")
    result = json.loads(subprocess.check_output([
        "gh", "api", "--method", "PUT", f"repos/{{owner}}/{{repo}}/pulls/{number}/merge",
        "-f", "merge_method=merge", "-f", f"sha={head}",
    ]))
    if not result["merged"]:
        raise SystemExit("GitHub declined the merge")
    print(f"Merged #{number} at {result['sha']}")


if __name__ == "__main__":
    main(sys.argv[1:] == ["--publish"])
