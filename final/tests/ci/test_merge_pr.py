"""Exercise real merges and an isolated local remote. Stub only the GitHub API."""
import json
from pathlib import Path
import subprocess

import pytest

from scripts import merge_pr as queue


def git(*args):
    return queue.git(*args).decode().strip()


@pytest.fixture
def repo(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    git("init", "-q", "-b", "staging")
    git("config", "user.name", "Test")
    git("config", "user.email", "test@example.org")
    git("config", "commit.gpgsign", "false")
    file = Path("two edits.txt")
    file.write_text("a\nb\nc\nd\n")
    git("add", file)
    git("commit", "-qm", "start")
    git("branch", "task")
    file.write_text("A\nb\nc\nd\n")
    git("commit", "-qam", "staging")
    git("switch", "-q", "task")
    return file


def finish_task(file, content):
    if content is None:
        file.unlink()
    else:
        file.write_text(content)
    git("commit", "-qam", "task")
    git("switch", "-q", "staging")
    return git("rev-parse", "staging"), git("rev-parse", "task")


@pytest.mark.parametrize("edit,expected,repair", [
    ("a\nb\nc\nD\n", "A\nb\nc\nD", False),
    ("a\nB\nc\nd\n", "A\nB\nc\nd", True),
])
def test_combines_both_without_touching_publisher(repo, edit, expected, repair):
    base, head = finish_task(repo, edit)
    tree, repaired = queue.combine(base, head)
    assert repaired == repair
    assert git("show", f"{tree}:{repo}") == expected
    assert git("status", "--porcelain") == ""


@pytest.mark.parametrize("edit", ["X\nb\nc\nd\n", "a\nextra\nb\nc\nd\n", None, "a\nB\0\nc\nd\n"])
def test_ambiguous_conflicts_stop(repo, edit):
    with pytest.raises(SystemExit, match="manually"):
        queue.combine(*finish_task(repo, edit))
    assert git("status", "--porcelain") == ""


@pytest.mark.parametrize("change", [
    {"isDraft": True}, {"isCrossRepository": True}, {"state": "CLOSED"},
    {"baseRefName": "main"}, {"headRefName": "main"}, {"headRefName": "staging"},
    {"baseRefName": "other"}, {"labels": [{"name": "Hold"}]},
    {"reviewDecision": "REVIEW_REQUIRED"}, {"latestReviews": [{"state": "CHANGES_REQUESTED"}]},
])
def test_ineligible_pr(monkeypatch, change):
    pr = dict(state="OPEN", isDraft=False, isCrossRepository=False, baseRefName="staging",
              headRefName="task", labels=[], latestReviews=[], reviewDecision="")
    monkeypatch.setattr(subprocess, "check_output", lambda args: json.dumps(pr | change))
    with pytest.raises(SystemExit, match="not ready"):
        queue.read_pr(2)


def test_failed_checks_block_merge(monkeypatch):
    monkeypatch.setattr(subprocess, "check_output", lambda args: '[{"conclusion":"FAILURE"}]')
    with pytest.raises(SystemExit, match="FAILURE"):
        queue.wait_for_checks(2)


def test_publish_only_tested_resolution(repo, monkeypatch):
    base, head = finish_task(repo, "a\nB\nc\nd\n")
    git("init", "-q", "--bare", "remote.git")
    git("remote", "add", "origin", "remote.git")
    git("push", "-q", "origin", "task")
    monkeypatch.setenv("PR", "2")
    monkeypatch.setenv("GITHUB_OUTPUT", "output")
    monkeypatch.setattr(queue.time, "sleep", lambda _: None)
    monkeypatch.setattr(queue, "wait_for_checks", lambda _: None)
    monkeypatch.setattr(queue, "read_pr", lambda _: {
        "baseTip": base, "headRefOid": git("rev-parse", "origin/task"), "headRefName": "task",
    })
    queue.main(False)
    assert repo.read_text() == "A\nB\nc\nd\n"
    candidate = Path("output").read_text().strip().split("=")[1]
    git("restore", "--source", "HEAD", "--staged", "--worktree", "--", repo)
    monkeypatch.setenv("TESTED", "stale")
    with pytest.raises(SystemExit, match="changed"):
        queue.main(True)
    assert git("rev-parse", "origin/task") == head

    run = subprocess.check_output
    calls = []

    def api(args, **kwargs):
        if args[0] == "gh":
            calls.append(args)
            return '{"merged":true,"sha":"result"}'
        return run(args, **kwargs)

    monkeypatch.setattr(subprocess, "check_output", api)
    monkeypatch.setenv("TESTED", candidate)
    queue.main(True)
    assert git("rev-parse", "origin/task^1") == head
    assert git("rev-parse", "origin/task^2") == base
    assert git("rev-parse", "origin/task^{tree}") == candidate.split(":")[2]
    assert len(calls) == 1 and calls[0][-1] == "sha=" + git("rev-parse", "origin/task")


@pytest.mark.parametrize("permission", ["admin", "maintain", "write", "triage", "read", "none"])
def test_same_repo_still_requires_writer(monkeypatch, permission):
    pr = dict(state="OPEN", isDraft=False, isCrossRepository=False, baseRefName="staging",
              headRefName="task", labels=[], latestReviews=[], reviewDecision="",
              author={"login": "teammate"})

    def api(args):
        if args[:3] == ["gh", "pr", "view"]:
            return json.dumps(pr)
        if args[2].endswith("/git/ref/heads/staging"):
            return b"a" * 40 + b"\n"
        assert args[2].endswith("/collaborators/teammate/permission")
        return permission.encode() + b"\n"

    monkeypatch.setattr(subprocess, "check_output", api)
    if permission in ("admin", "maintain", "write"):
        assert queue.read_pr(2) == pr | {"baseTip": "a" * 40}
    else:
        with pytest.raises(SystemExit, match="writers"):
            queue.read_pr(2)


def test_waits_for_all_workflows_and_legacy_statuses(monkeypatch):
    replies = iter([
        '[{"conclusion":""},{"state":"SUCCESS"}]',
        '[{"conclusion":"SUCCESS"},{"state":"PENDING"}]',
        '[{"conclusion":"SUCCESS"},{"state":"SUCCESS"}]',
    ])
    waits = []
    monkeypatch.setattr(subprocess, "check_output", lambda args: next(replies))
    monkeypatch.setattr(queue.time, "sleep", waits.append)
    queue.wait_for_checks(2)
    assert len(waits) == 2


@pytest.mark.parametrize("path", [".github/workflows/change.yml", "scripts/merge_pr.py"])
def test_automation_edits_need_maintainer_even_when_clean(repo, monkeypatch, path):
    protected = Path(path)
    protected.parent.mkdir(parents=True)
    protected.write_text("modified automation\n")
    git("add", protected)
    base, head = finish_task(repo, "a\nb\nc\nD\n")
    monkeypatch.setenv("PR", "2")
    monkeypatch.setattr(queue, "read_pr", lambda _: {"baseTip": base, "headRefOid": head})
    with pytest.raises(SystemExit, match="maintainer"):
        queue.main(False)
    assert not protected.exists()
    assert git("status", "--porcelain") == ""


@pytest.mark.parametrize("changed", ["baseTip", "headRefOid"])
def test_late_push_stops_before_merge_request(repo, monkeypatch, changed):
    base, head = finish_task(repo, "a\nb\nc\nD\n")
    tree, _ = queue.combine(base, head)
    pr = {"baseTip": base, "headRefOid": head}
    snapshots = iter([pr, pr | {changed: "f" * 40}])
    monkeypatch.setenv("PR", "2")
    monkeypatch.setenv("TESTED", f"{base}:{head}:{tree}")
    monkeypatch.setattr(queue, "wait_for_checks", lambda _: None)
    monkeypatch.setattr(queue, "read_pr", lambda _: next(snapshots))
    with pytest.raises(SystemExit, match="moved"):
        queue.main(True)
    assert git("status", "--porcelain") == ""
