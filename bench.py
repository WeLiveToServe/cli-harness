#!/usr/bin/env python3
"""
bench: run the same small tasks through several harness + model combinations
on one of your own repos, and record pass/fail and wall time.

Each run gets a fresh detached git worktree of --repo at HEAD, so runs never
see each other's edits and your checkout is never touched. After the harness
exits, the task's "check" command runs in that worktree; exit code 0 = pass.

Example:
  python bench.py --repo ~/dev/sol-superior-website \\
      --tasks bench/tasks.example.json \\
      --combo opencode:flash --combo opencode:kimi --combo pi:flash \\
      --allow-psycho

Harnesses run non-interactively, so most need their permission prompts off
(--allow-psycho passes each wrapper's --psycho). Only do that inside a
container or VM, because the agent can run any command it likes.

Cost is not measured here; compare runs in your OpenRouter activity page or
`/session` in Pi. Results append to bench/results.jsonl.
"""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
import tempfile
import time
from dataclasses import asdict, dataclass
from pathlib import Path

HERE = Path(__file__).resolve().parent

# How each wrapper runs one prompt and exits.
HARNESSES: dict[str, dict] = {
    "opencode": {"script": "opencodeopen.py", "prompt_args": lambda p: ["run", p], "go": True},
    "pi": {"script": "piopen.py", "prompt_args": lambda p: ["--print", p], "go": True},
    "claude": {"script": "claudeopen.py", "prompt_args": lambda p: ["-p", p], "go": False},
    "codex": {"script": "codexopen.py", "prompt_args": lambda p: ["exec", "--skip-git-repo-check", p], "go": False},
}


@dataclass
class Task:
    id: str
    prompt: str
    check: str
    timeout: int = 900


@dataclass
class Combo:
    harness: str
    profile: str
    go: bool = False

    @property
    def label(self) -> str:
        return f"{self.harness}:{self.profile}" + (":go" if self.go else "")


@dataclass
class Result:
    task: str
    combo: str
    passed: bool
    harness_exit: int | None
    check_exit: int | None
    seconds: float
    timed_out: bool
    started_at: str


def parse_combo(raw: str) -> Combo:
    parts = raw.split(":")
    if len(parts) not in (2, 3) or (len(parts) == 3 and parts[2] != "go"):
        raise argparse.ArgumentTypeError(f"--combo must look like harness:profile or harness:profile:go, got {raw!r}")
    harness, profile = parts[0], parts[1]
    if harness not in HARNESSES:
        raise argparse.ArgumentTypeError(f"Unknown harness {harness!r}. Known: {', '.join(HARNESSES)}")
    go = len(parts) == 3
    if go and not HARNESSES[harness]["go"]:
        raise argparse.ArgumentTypeError(f"{harness} has no OpenCode Go mode.")
    return Combo(harness, profile, go)


def load_tasks(path: Path) -> list[Task]:
    payload = json.loads(path.read_text(encoding="utf-8"))
    items = payload["tasks"] if isinstance(payload, dict) else payload
    tasks = [Task(**item) for item in items]
    ids = [t.id for t in tasks]
    if len(ids) != len(set(ids)):
        raise SystemExit("Task ids must be unique.")
    return tasks


def build_harness_cmd(combo: Combo, prompt: str, allow_psycho: bool) -> list[str]:
    spec = HARNESSES[combo.harness]
    cmd = [sys.executable, str(HERE / spec["script"]), "--profile", combo.profile]
    if combo.go:
        cmd.append("--go")
    if allow_psycho:
        cmd.append("--psycho")
    return [*cmd, *spec["prompt_args"](prompt)]


def _git(repo: Path, *args: str) -> None:
    subprocess.run(["git", "-C", str(repo), *args], check=True, capture_output=True, text=True)


def run_one(repo: Path, task: Task, combo: Combo, allow_psycho: bool, log_dir: Path) -> Result:
    started_at = time.strftime("%Y-%m-%dT%H:%M:%S")
    with tempfile.TemporaryDirectory(prefix="bench-") as tmp:
        worktree = Path(tmp) / "wt"
        _git(repo, "worktree", "add", "--detach", str(worktree), "HEAD")
        log_path = log_dir / f"{task.id}__{combo.label.replace(':', '_')}__{started_at.replace(':', '')}.log"
        harness_exit: int | None = None
        check_exit: int | None = None
        timed_out = False
        t0 = time.monotonic()
        try:
            with log_path.open("w", encoding="utf-8") as log:
                try:
                    proc = subprocess.run(
                        build_harness_cmd(combo, task.prompt, allow_psycho),
                        cwd=worktree,
                        stdin=subprocess.DEVNULL,
                        stdout=log,
                        stderr=subprocess.STDOUT,
                        timeout=task.timeout,
                    )
                    harness_exit = proc.returncode
                except subprocess.TimeoutExpired:
                    timed_out = True
            seconds = round(time.monotonic() - t0, 1)
            if not timed_out:
                check = subprocess.run(task.check, cwd=worktree, shell=True, capture_output=True, text=True, timeout=600)
                check_exit = check.returncode
                with log_path.open("a", encoding="utf-8") as log:
                    log.write(f"\n--- check: {task.check} (exit {check_exit})\n{check.stdout}{check.stderr}")
        finally:
            _git(repo, "worktree", "remove", "--force", str(worktree))
    return Result(
        task=task.id,
        combo=combo.label,
        passed=(not timed_out and check_exit == 0),
        harness_exit=harness_exit,
        check_exit=check_exit,
        seconds=seconds,
        timed_out=timed_out,
        started_at=started_at,
    )


def summarize(results: list[Result]) -> str:
    by_combo: dict[str, list[Result]] = {}
    for r in results:
        by_combo.setdefault(r.combo, []).append(r)
    lines = [f"{'combo':<24} {'passed':>8} {'avg s':>8}"]
    for combo, rs in sorted(by_combo.items()):
        passed = sum(r.passed for r in rs)
        avg = sum(r.seconds for r in rs) / len(rs)
        lines.append(f"{combo:<24} {passed:>3}/{len(rs):<4} {avg:>8.1f}")
    return "\n".join(lines)


def main() -> int:
    parser = argparse.ArgumentParser(description="Run the same tasks through several harness/model combos.")
    parser.add_argument("--repo", required=True, type=Path, help="Git repo to run tasks against (left untouched).")
    parser.add_argument("--tasks", required=True, type=Path, help="JSON file with tasks (see bench/tasks.example.json).")
    parser.add_argument("--combo", action="append", type=parse_combo, required=True, help="harness:profile[:go]")
    parser.add_argument("--repeat", type=int, default=1, help="Runs per task and combo (default 1).")
    parser.add_argument("--allow-psycho", action="store_true", help="Pass --psycho so harnesses run unattended.")
    parser.add_argument("--results", type=Path, default=HERE / "bench" / "results.jsonl")
    parser.add_argument("--dry-run", action="store_true", help="Print the commands and exit.")
    args = parser.parse_args()

    repo = args.repo.expanduser().resolve()
    tasks = load_tasks(args.tasks)

    if args.dry_run:
        for task in tasks:
            for combo in args.combo:
                print(f"{task.id} {combo.label}: {' '.join(build_harness_cmd(combo, task.prompt, args.allow_psycho))}")
        return 0

    _git(repo, "rev-parse", "--git-dir")
    args.results.parent.mkdir(parents=True, exist_ok=True)
    log_dir = args.results.parent / "logs"
    log_dir.mkdir(parents=True, exist_ok=True)

    results: list[Result] = []
    for task in tasks:
        for combo in args.combo:
            for _ in range(args.repeat):
                print(f"[bench] {task.id} via {combo.label} ...", file=sys.stderr, flush=True)
                result = run_one(repo, task, combo, args.allow_psycho, log_dir)
                results.append(result)
                with args.results.open("a", encoding="utf-8") as fh:
                    fh.write(json.dumps({**asdict(result), "repo": str(repo)}) + "\n")
                state = "PASS" if result.passed else ("TIMEOUT" if result.timed_out else "FAIL")
                print(f"[bench]   {state} in {result.seconds}s", file=sys.stderr, flush=True)

    print(summarize(results))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
