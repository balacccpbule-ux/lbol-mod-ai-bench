#!/usr/bin/env python3
"""Single-step CLI bridge for LLM agents piloting headless LBoL via desk/*.ask/.answer."""

from __future__ import annotations

import argparse
import ctypes
import json
import os
import re
import sys
import time
from pathlib import Path
from typing import Any

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
if hasattr(sys.stderr, "reconfigure"):
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")

SCORE_RE = re.compile(r"评分=(-?\d+(?:\.\d+)?)")
CARD_SLOT_RE = re.compile(r"^(\d+\.[^\s]+)")
TARGET_RE = re.compile(r"(→[^\s]+)")


def pid_alive(pid: int) -> bool:
    if pid <= 0:
        return False
    if os.name != "nt":
        try:
            os.kill(pid, 0)
            return True
        except OSError:
            return False
    PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
    STILL_ACTIVE = 259
    handle = ctypes.windll.kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
    if not handle:
        return False
    try:
        code = ctypes.c_ulong()
        if ctypes.windll.kernel32.GetExitCodeProcess(handle, ctypes.byref(code)):
            return code.value == STILL_ACTIVE
        return True
    finally:
        ctypes.windll.kernel32.CloseHandle(handle)


def parse_step(path: Path) -> int:
    m = re.search(r"-(\d+)\.ask$", path.name)
    return int(m.group(1)) if m else 0


def find_run_dir(worker_dir: Path, worker_id: str, subdir_override: str | None = None) -> Path:
    if subdir_override:
        return worker_dir / "out" / subdir_override / worker_id
    for cand in ("runs", "完整冒险"):
        p = worker_dir / "out" / cand / worker_id
        if p.exists():
            return p
    return worker_dir / "out" / "runs" / worker_id


def read_ask(path: Path) -> tuple[str, list[tuple[int, str]]]:
    lines = path.read_text(encoding="utf-8-sig").splitlines()
    if not lines:
        return "", []
    header = lines[0]
    options: list[tuple[int, str]] = []
    for ln in lines[1:]:
        if "\t" in ln:
            idx_s, txt = ln.split("\t", 1)
            if idx_s.strip().isdigit():
                options.append((int(idx_s.strip()), txt))
    return header, options


def compact_options(options: list[tuple[int, str]], max_shown: int = 70) -> tuple[list[tuple[int, str]], bool]:
    if len(options) <= max_shown + 10:
        return options, False

    def score_of(txt: str) -> float:
        m = SCORE_RE.search(txt)
        return float(m.group(1)) if m else -1e9

    selected: dict[int, str] = {}
    for idx, txt in options:
        if idx == 0 or txt.startswith("符卡") or txt.lower().startswith("spell"):
            selected[idx] = txt

    groups: dict[tuple[str, str], list[tuple[int, str, float]]] = {}
    scored: list[tuple[int, str, float]] = []
    for idx, txt in options:
        sc = score_of(txt)
        scored.append((idx, txt, sc))
        if idx in selected:
            continue
        ms = CARD_SLOT_RE.match(txt)
        mt = TARGET_RE.search(txt)
        key = (ms.group(1) if ms else txt[:24], mt.group(1) if mt else "")
        groups.setdefault(key, []).append((idx, txt, sc))

    for g_items in groups.values():
        for idx, txt, _ in sorted(g_items, key=lambda x: x[2], reverse=True)[:3]:
            selected[idx] = txt

    for idx, txt, _ in sorted(scored, key=lambda x: x[2], reverse=True)[:25]:
        selected[idx] = txt

    if len(selected) > max_shown:
        must = {idx: txt for idx, txt in selected.items() if idx == 0 or txt.startswith("符卡") or txt.lower().startswith("spell")}
        rest = [(idx, txt, score_of(txt)) for idx, txt in selected.items() if idx not in must]
        rest.sort(key=lambda x: x[2], reverse=True)
        for idx, txt, _ in rest[: max(0, max_shown - len(must))]:
            must[idx] = txt
        selected = must

    return sorted(selected.items(), key=lambda x: x[0]), True


def tail_file(path: Path, n: int = 35) -> str:
    if not path.exists():
        return f"(missing {path.name})"
    lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
    return "\n".join(lines[-n:])


def print_finished(worker_dir: Path, worker_id: str, run_dir: Path) -> None:
    res_file = worker_dir / "out" / "runtime-result.txt"
    prog_file = run_dir / "progress.tsv"
    err_file = run_dir / "errors.txt"
    tsv_files = list(run_dir.glob("*-*.tsv"))

    print("STATUS: FINISHED")
    if res_file.exists():
        print(f"RUNTIME_RESULT: {res_file.read_text(encoding='utf-8-sig').strip()}")
    if prog_file.exists():
        rows = [ln.strip() for ln in prog_file.read_text(encoding="utf-8-sig").splitlines() if ln.strip()]
        if rows:
            print("PROGRESS_HEADER: seed\tkit\tact\tfloor\tstatus\telites\tbattles\ttrue_boss\tbeat\thp")
            print(f"PROGRESS_ROW: {rows[-1]}")
    if err_file.exists():
        print(f"ERRORS_TXT:\n{err_file.read_text(encoding='utf-8', errors='replace').strip()[:1500]}")
    if tsv_files:
        lines = [ln for ln in tsv_files[0].read_text(encoding="utf-8", errors="replace").splitlines() if ln.strip()]
        for ln in [ln for ln in lines if "\tend\t" in ln or "\tlost\t" in ln or "\twon\t" in ln][-4:]:
            print(f"TRACE: {ln[:400]}")


def print_ask(ask_path: Path) -> None:
    header, options = read_ask(ask_path)
    parts = header.split("\t", 4)
    ticket = parts[0] if len(parts) > 0 else ask_path.stem
    category = parts[1] if len(parts) > 1 else ""
    act = parts[2] if len(parts) > 2 else ""
    floor = parts[3] if len(parts) > 3 else ""
    board = parts[4] if len(parts) > 4 else ""
    shown, compacted = compact_options(options)
    print("STATUS: ASK")
    print(f"TICKET: {ticket}")
    print(f"STEP: {parse_step(ask_path)}")
    print(f"CATEGORY: {category} | ACT: {act} | FLOOR: {floor}")
    print(f"OPTIONS_COUNT: {len(options)} (shown={len(shown)}{', COMPACTED' if compacted else ''})")
    print(f"BOARD: {board}")
    print("OPTIONS:")
    for idx, txt in shown:
        print(f"  {idx}\t{txt}")


def submit_answer(worker_dir: Path, desk_dir: Path, ticket: str, pick: int, reason: str, log_name: str = "agent_decisions.jsonl") -> None:
    ask_path = desk_dir / f"{ticket}.ask"
    ans_path = desk_dir / f"{ticket}.answer"
    if not ask_path.exists():
        raise FileNotFoundError(f"Ask file missing: {ask_path}")
    if ans_path.exists():
        print(f"WARN: already answered {ticket}, skipping overwrite", file=sys.stderr)
        return
    _, options = read_ask(ask_path)
    valid_ids = {i for i, _ in options}
    if pick not in valid_ids:
        raise ValueError(f"Invalid pick={pick} for {ticket}; valid ids={sorted(valid_ids)[:20]}")
    clean_reason = re.sub(r"[\t\r\n]+", " ", reason).strip() or "choice"
    tmp = desk_dir / f"{ticket}.answer.tmp"
    tmp.write_text(f"{ticket}\t{pick}\t{clean_reason}\n", encoding="utf-8")
    os.replace(tmp, ans_path)

    now = time.time()
    rec: dict[str, Any] = {
        "ticket": ticket,
        "pick": pick,
        "options_count": len(options),
        "reason": clean_reason,
        "ask_age_s": round(max(0.0, now - ask_path.stat().st_mtime), 3),
        "answered_at": round(now, 3),
    }
    with (worker_dir / log_name).open("a", encoding="utf-8") as f:
        f.write(json.dumps(rec, ensure_ascii=False) + "\n")


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--worker-dir", type=Path, required=True)
    ap.add_argument("--run-subdir", default=None, help="Optional subdir under out/ (auto-detects 'runs')")
    ap.add_argument("--ticket", type=str, default=None)
    ap.add_argument("--pick", type=int, default=None)
    ap.add_argument("--reason", type=str, default="")
    ap.add_argument("--wait", type=float, default=60.0)
    args = ap.parse_args()

    worker_dir = args.worker_dir.resolve()
    worker_id = worker_dir.name
    proc_file = worker_dir / "process.json"
    pid = 0
    if proc_file.exists():
        pinfo = json.loads(proc_file.read_text(encoding="utf-8-sig"))
        worker_id = pinfo.get("workerId", worker_id)
        pid = int(pinfo.get("pid", 0))

    run_dir = find_run_dir(worker_dir, worker_id, args.run_subdir)
    desk_dir = run_dir / "desk"

    if args.ticket is not None:
        if args.pick is None:
            ap.error("--pick is required when --ticket is provided")
        submit_answer(worker_dir, desk_dir, args.ticket.strip(), args.pick, args.reason)

    deadline = time.monotonic() + max(0.5, args.wait)
    res_file = worker_dir / "out" / "runtime-result.txt"
    prog_file = run_dir / "progress.tsv"
    err_file = run_dir / "errors.txt"

    while True:
        if desk_dir.exists():
            asks = sorted(desk_dir.glob("*.ask"), key=parse_step)
            pending = [a for a in asks if not (desk_dir / f"{a.stem}.answer").exists()]
            if pending:
                print_ask(pending[0])
                return 0
        if res_file.exists() or err_file.exists() or (prog_file.exists() and prog_file.read_text(encoding="utf-8-sig").strip()):
            print_finished(worker_dir, worker_id, run_dir)
            return 0
        if pid > 0 and not pid_alive(pid):
            print("STATUS: CRASHED")
            print(f"PID {pid} exited without runtime-result.txt")
            print("--- unity.log tail ---")
            print(tail_file(worker_dir / "unity.log", 25))
            print("--- BepInEx LogOutput.log tail ---")
            print(tail_file(worker_dir / "BepInEx" / "LogOutput.log", 25))
            return 2
        if time.monotonic() >= deadline:
            print("STATUS: WAITING")
            print(f"No new ask or result within {args.wait:.1f}s (pid={pid}, alive={pid_alive(pid)})")
            return 3
        time.sleep(0.1)


if __name__ == "__main__":
    raise SystemExit(main())
