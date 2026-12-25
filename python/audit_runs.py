#!/usr/bin/env python3
"""Generic run auditor for headless LBoL mod playtest workers.

Computes completion/win/TrueEnd rates, average total floor, death-enemy distribution,
action-level Spellcard & Card Removal audit, heuristic agreement %, and reasoning telemetry.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from collections import Counter
from pathlib import Path
from typing import Any

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

sys.path.insert(0, str(Path(__file__).resolve().parent))
import desk_step  # noqa: E402

SCORE_RE = re.compile(r"评分=(-?\d+(?:\.\d+)?)")
WIN_STATUSES = {"TrueEnd", "NormalEnd", "Victory"}
TERMINAL_VALID = {"TrueEnd", "NormalEnd", "Victory", "Failure"}


def read_text(path: Path) -> str:
    raw = path.read_bytes()
    if raw.startswith((b"\xff\xfe", b"\xfe\xff")):
        return raw.decode("utf-16")
    return raw.decode("utf-8-sig", errors="replace")


def load_progress_map(progress_tsv: Path | None) -> dict[tuple[str, str], dict[str, Any]]:
    if not progress_tsv or not progress_tsv.exists():
        return {}
    out: dict[tuple[str, str], dict[str, Any]] = {}
    for ln in read_text(progress_tsv).splitlines():
        c = ln.strip().split("\t")
        if len(c) >= 10:
            act, floor = int(c[2]), int(c[3])
            out[(c[0], c[1])] = {
                "act": act, "floor": floor, "total_floor": (act - 1) * 16 + floor,
                "status": c[4], "elites": int(c[5]), "battles": int(c[6]),
                "true_boss": c[7] == "True", "beat": c[8] == "True", "hp": int(c[9]),
            }
    return out


def audit_worker(wdir: Path, expected_sha: str = "") -> dict[str, Any]:
    pinfo = json.loads(read_text(wdir / "process.json")) if (wdir / "process.json").exists() else {}
    wid = pinfo.get("workerId", wdir.name)
    seed, kit = str(pinfo.get("seed", "")), str(pinfo.get("kit", ""))
    run_dir = desk_step.find_run_dir(wdir, wid)
    desk_dir = run_dir / "desk"
    res_file = wdir / "out" / "runtime-result.txt"
    env_file = wdir / "out" / "runtime-environment.json"
    prog_file = run_dir / "progress.tsv"

    res_txt = read_text(res_file).strip() if res_file.exists() else "MISSING"
    env = json.loads(read_text(env_file)) if env_file.exists() else {}
    mod_sha = str(env.get("modSha256", "")).lower()

    prog = None
    if prog_file.exists() and read_text(prog_file).strip():
        c = read_text(prog_file).strip().splitlines()[-1].split("\t")
        if len(c) >= 10:
            act, floor = int(c[2]), int(c[3])
            prog = {
                "act": act, "floor": floor, "total_floor": (act - 1) * 16 + floor,
                "status": c[4], "elites": int(c[5]), "battles": int(c[6]),
                "true_boss": c[7] == "True", "beat": c[8] == "True", "hp": int(c[9]),
            }

    last_enemy = ""
    tsvs = list(run_dir.glob("*-*.tsv"))
    if tsvs:
        for ln in read_text(tsvs[0]).splitlines()[1:]:
            c = ln.split("\t")
            if len(c) >= 6 and c[4] in ("fight", "battle", "enemy"):
                last_enemy = c[5]

    dec_log = wdir / "llm_decisions.jsonl"
    if not dec_log.exists():
        for alt in ("qwen4_decisions.jsonl", "agent_decisions.jsonl", "helium_decisions.jsonl"):
            if (wdir / alt).exists():
                dec_log = wdir / alt
                break

    eff_dist: Counter[str] = Counter()
    rchars: list[int] = []
    lats: list[float] = []
    dec_count = retries = fallbacks = sc_total = sc_early = top_checked = top_matched = 0
    if dec_log.exists():
        for ln in read_text(dec_log).splitlines():
            if not ln.strip():
                continue
            try:
                r = json.loads(ln)
            except json.JSONDecodeError:
                continue
            dec_count += 1
            eff_dist[str(r.get("reasoning_effort", "unknown"))] += 1
            if r.get("retry_used"):
                retries += 1
            if r.get("fallback_used"):
                fallbacks += 1
            if float(r.get("latency_s", 0.0)) > 0:
                lats.append(float(r["latency_s"]))
            if r.get("thinking_used"):
                rchars.append(int(r.get("reasoning_chars", 0)))
            ap = desk_dir / f"{r.get('ticket', '')}.ask"
            if ap.exists():
                alines = read_text(ap).splitlines()
                hdr = alines[0].split("\t") if alines else []
                scored = []
                chosen_txt = ""
                for oln in alines[1:]:
                    if "\t" in oln:
                        i_s, txt = oln.split("\t", 1)
                        if i_s.isdigit():
                            if int(i_s) == int(r.get("pick", -1)):
                                chosen_txt = txt
                            m = SCORE_RE.search(txt)
                            if m:
                                scored.append((int(i_s), float(m.group(1))))
                if chosen_txt.startswith("符卡") or chosen_txt.lower().startswith("spell"):
                    sc_total += 1
                    if len(hdr) >= 4 and hdr[2] == "1" and hdr[3].isdigit() and int(hdr[3]) <= 4:
                        sc_early += 1
                if len(scored) >= 2:
                    top_checked += 1
                    best_s = max(s for _, s in scored)
                    if int(r.get("pick", -1)) in {i for i, s in scored if s == best_s}:
                        top_matched += 1

    valid = bool(prog and prog["status"] in TERMINAL_VALID and res_txt.startswith("PASS:"))
    return {
        "worker_id": wid, "seed": seed, "kit": kit, "valid": valid,
        "sha_ok": (mod_sha == expected_sha.lower()) if expected_sha else True,
        "progress": prog, "last_enemy": last_enemy,
        "dec_count": dec_count, "retries": retries, "fallbacks": fallbacks,
        "eff_dist": dict(eff_dist),
        "avg_rchars": round(sum(rchars) / len(rchars), 1) if rchars else 0.0,
        "mean_lat": round(sum(lats) / len(lats), 2) if lats else 0.0,
        "spellcard_total": sc_total, "spellcard_a1f1_4": sc_early,
        "top_checked": top_checked, "top_matched": top_matched,
    }


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--runs-root", type=Path, required=True)
    ap.add_argument("--prefix", required=True)
    ap.add_argument("--expected-sha", default="")
    ap.add_argument("--baseline-progress-tsv", type=Path, default=None)
    ap.add_argument("--out-json", type=Path, default=None)
    args = ap.parse_args()

    dirs = sorted(d for d in args.runs_root.iterdir() if d.is_dir() and d.name.startswith(f"{args.prefix}_"))
    if not dirs:
        print(f"No {args.prefix}_* worker dirs found in {args.runs_root}")
        return 1
    base_map = load_progress_map(args.baseline_progress_tsv)
    workers = [audit_worker(d, args.expected_sha) for d in dirs]
    valid = [w for w in workers if w["valid"] and w["progress"]]
    wins = sum(1 for w in valid if w["progress"]["status"] in WIN_STATUSES)
    avg_floor = round(sum(w["progress"]["total_floor"] for w in valid) / len(valid), 2) if valid else 0.0
    deaths = Counter(w["last_enemy"] for w in valid if w["progress"]["status"] == "Failure" and w["last_enemy"])
    top_c = sum(w["top_checked"] for w in valid)
    top_m = sum(w["top_matched"] for w in valid)

    summary = {
        "prefix": args.prefix,
        "total_runs": len(workers),
        "valid_runs": len(valid),
        "wins": wins,
        "avg_floor": avg_floor,
        "death_enemies": dict(deaths.most_common()),
        "heuristic_agree_pct": round(100.0 * top_m / top_c, 1) if top_c else 0.0,
        "spellcard_a1f1_4_total": sum(w["spellcard_a1f1_4"] for w in valid),
        "baseline_paired_avg_floor": (
            round(
                sum(base_map[(w["seed"], w["kit"])]["total_floor"] for w in valid if (w["seed"], w["kit"]) in base_map)
                / max(1, sum(1 for w in valid if (w["seed"], w["kit"]) in base_map)),
                2,
            )
            if base_map else None
        ),
        "workers": workers,
    }
    print(json.dumps({k: v for k, v in summary.items() if k != "workers"}, indent=2, ensure_ascii=False))
    if args.out_json:
        args.out_json.parent.mkdir(parents=True, exist_ok=True)
        args.out_json.write_text(json.dumps(summary, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
