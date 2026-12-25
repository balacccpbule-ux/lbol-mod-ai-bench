#!/usr/bin/env python3
"""Deterministic fast-forward replayer for resuming paused headless LBoL runs."""

from __future__ import annotations

import argparse
import json
import os
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import desk_step

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
if hasattr(sys.stderr, "reconfigure"):
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")


def wait_for_pid(worker_dir: Path, timeout_s: float = 15.0) -> tuple[str, int]:
    proc_file = worker_dir / "process.json"
    deadline = time.monotonic() + timeout_s
    while time.monotonic() < deadline:
        if proc_file.exists():
            try:
                pinfo = json.loads(proc_file.read_text(encoding="utf-8-sig"))
                wid = str(pinfo.get("workerId", worker_dir.name))
                pid = int(pinfo.get("pid", 0))
                if pid > 0:
                    return wid, pid
            except Exception:
                pass
        time.sleep(0.2)
    raise TimeoutError(f"process.json with valid pid not found in {worker_dir} within {timeout_s:.1f}s")


def latest_deck_exhibits(run_dir: Path) -> tuple[str, str]:
    tsv_files = list(run_dir.glob("*-*.tsv"))
    if not tsv_files:
        return "", ""
    deck, exhibits = "", ""
    try:
        for ln in tsv_files[0].read_text(encoding="utf-8", errors="replace").splitlines():
            cols = ln.split("\t")
            if len(cols) >= 12 and cols[4] in ("node", "start"):
                deck = cols[10]
                exhibits = cols[11]
    except Exception:
        pass
    return deck, exhibits


def copy_replayed_decisions(source_dir: Path, worker_dir: Path, log_name: str = "agent_decisions.jsonl") -> int:
    src_log = source_dir / log_name
    if not src_log.exists():
        alt = source_dir / "helium_decisions.jsonl"
        src_log = alt if alt.exists() else src_log
    if not src_log.exists():
        return 0
    lines_out: list[str] = []
    for raw in src_log.read_text(encoding="utf-8", errors="replace").splitlines():
        raw = raw.strip()
        if not raw:
            continue
        try:
            obj = json.loads(raw)
            obj["replayed"] = True
            lines_out.append(json.dumps(obj, ensure_ascii=False))
        except Exception:
            lines_out.append(raw)
    (worker_dir / log_name).write_text("\n".join(lines_out) + ("\n" if lines_out else ""), encoding="utf-8")
    return len(lines_out)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--worker", required=True, help="Fresh target worker ID")
    ap.add_argument("--source", required=True, help="Paused source worker ID")
    ap.add_argument("--runs-root", type=Path, required=True, help="Root directory holding worker folders")
    ap.add_argument("--run-subdir", default=None)
    ap.add_argument("--boot-timeout", type=float, default=120.0)
    ap.add_argument("--step-timeout", type=float, default=60.0)
    args = ap.parse_args()

    runs_root = args.runs_root.resolve()
    worker_dir = runs_root / args.worker
    source_dir = runs_root / args.source
    src_run_dir = desk_step.find_run_dir(source_dir, args.source, args.run_subdir)
    src_desk = src_run_dir / "desk"
    if not src_desk.is_dir():
        print(f"STATUS: ERROR\nSource desk dir missing: {src_desk}")
        return 1

    src_answers: dict[str, tuple[int, str]] = {}
    src_asks: dict[str, Path] = {}
    for p in src_desk.glob("*.ask"):
        src_asks[p.stem] = p
    for p in src_desk.glob("*.answer"):
        raw = p.read_text(encoding="utf-8-sig")
        first = raw.splitlines()[0] if raw.splitlines() else ""
        parts = first.split("\t", 2)
        if len(parts) >= 2 and parts[1].isdigit():
            src_answers[p.stem] = (int(parts[1]), raw)

    wid, pid = wait_for_pid(worker_dir, timeout_s=15.0)
    run_dir = desk_step.find_run_dir(worker_dir, wid, args.run_subdir)
    desk_dir = run_dir / "desk"
    res_file = worker_dir / "out" / "runtime-result.txt"
    prog_file = run_dir / "progress.tsv"
    err_file = run_dir / "errors.txt"

    replayed = 0
    last_activity = time.monotonic()
    seen_first_ask = False

    while True:
        if desk_dir.exists():
            pending = sorted(
                (a for a in desk_dir.glob("*.ask") if not (desk_dir / f"{a.stem}.answer").exists()),
                key=desk_step.parse_step,
            )
            if pending:
                ask_path = pending[0]
                ticket = ask_path.stem
                seen_first_ask = True
                last_activity = time.monotonic()

                if ticket in src_answers:
                    pick, raw_answer = src_answers[ticket]
                    new_hdr, new_opts = desk_step.read_ask(ask_path)
                    old_ask_path = src_asks.get(ticket)
                    if old_ask_path is None:
                        print(f"STATUS: REPLAY_DIVERGED\nTICKET: {ticket}\nREASON: missing source .ask")
                        return 3
                    old_hdr, old_opts = desk_step.read_ask(old_ask_path)
                    if (
                        new_hdr.split("\t", 4)[:4] != old_hdr.split("\t", 4)[:4]
                        or len(new_opts) != len(old_opts)
                        or dict(new_opts).get(pick) != dict(old_opts).get(pick)
                    ):
                        print(f"STATUS: REPLAY_DIVERGED\nTICKET: {ticket}\nREPLAYED_BEFORE_DIVERGE: {replayed}")
                        return 3
                    tmp = desk_dir / f"{ticket}.answer.tmp"
                    tmp.write_text(raw_answer if raw_answer.endswith("\n") else raw_answer + "\n", encoding="utf-8")
                    os.replace(tmp, desk_dir / f"{ticket}.answer")
                    replayed += 1
                    continue

                pause_match = "NO_SOURCE_ASK"
                if ticket in src_asks:
                    new_hdr, new_opts = desk_step.read_ask(ask_path)
                    old_hdr, old_opts = desk_step.read_ask(src_asks[ticket])
                    pause_match = "EXACT" if (new_hdr == old_hdr and new_opts == old_opts) else "DIFF"
                copied = copy_replayed_decisions(source_dir, worker_dir)
                deck, exhibits = latest_deck_exhibits(run_dir)
                print("STATUS: REPLAY_COMPLETE")
                print(f"WORKER: {wid} | SOURCE: {args.source} | PID: {pid}")
                print(f"REPLAYED_STEPS: {replayed} | COPIED_DECISIONS: {copied} | PAUSE_MATCH: {pause_match}")
                print(f"DECK: {deck}\nEXHIBITS: {exhibits}")
                desk_step.print_ask(ask_path)
                return 0

        if res_file.exists() or err_file.exists() or (prog_file.exists() and prog_file.read_text(encoding="utf-8-sig").strip()):
            print(f"STATUS: EARLY_EXIT\nREPLAYED_STEPS: {replayed}")
            desk_step.print_finished(worker_dir, wid, run_dir)
            return 2

        if not desk_step.pid_alive(pid):
            print(f"STATUS: EARLY_EXIT\nREPLAYED_STEPS: {replayed}\nPID {pid} exited unexpectedly")
            return 2

        timeout = args.step_timeout if seen_first_ask else args.boot_timeout
        if time.monotonic() - last_activity > timeout:
            print(f"STATUS: EARLY_EXIT\nTimed out after {timeout:.1f}s")
            return 2
        time.sleep(0.02)


if __name__ == "__main__":
    raise SystemExit(main())
