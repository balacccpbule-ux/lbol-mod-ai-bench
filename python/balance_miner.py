#!/usr/bin/env python3
"""Card balance miner across headless LBoL playtest TSV traces.

Computes per-card offered/picked/pick%/winrate-delta, Act clear curves, death hotspots,
and deck sizes for any LBoL character mod.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

sys.path.insert(0, str(Path(__file__).resolve().parent))
import desk_step  # noqa: E402

TERMINAL_VALID = {"TrueEnd", "NormalEnd", "Victory", "Failure"}
WIN_STATUSES = {"TrueEnd", "NormalEnd", "Victory"}


def read_text(path: Path) -> str:
    raw = path.read_bytes()
    if raw.startswith((b"\xff\xfe", b"\xfe\xff")):
        return raw.decode("utf-16")
    return raw.decode("utf-8-sig", errors="replace")


def load_card_names(cards_yaml: Path | None) -> dict[str, str]:
    if not cards_yaml or not cards_yaml.exists():
        return {}
    names: dict[str, str] = {}
    cur_id = None
    for ln in read_text(cards_yaml).splitlines():
        if re.match(r"^[A-Za-z0-9_]+:\s*$", ln):
            cur_id = ln.split(":", 1)[0].strip()
        elif cur_id and re.match(r"^\s+Name:\s*", ln):
            names[cur_id] = ln.split(":", 1)[1].strip().strip('"').strip("'")
            cur_id = None
    return names


def strip_plus(cid: str) -> str:
    return cid[:-1] if cid.endswith("+") else cid


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--runs-root", type=Path, required=True)
    ap.add_argument("--prefixes", default="HS_,HS2_,HS2R_,HS3_,Q4_,Q4T_", help="Comma-separated worker prefixes")
    ap.add_argument("--cards-yaml", type=Path, default=None, help="Optional Localization/CardsZhHans.yaml for names")
    ap.add_argument("--out-json", type=Path, required=True)
    args = ap.parse_args()

    prefixes = tuple(x.strip() for x in args.prefixes.split(",") if x.strip())
    names = load_card_names(args.cards_yaml)

    offered: Counter[str] = Counter()
    picked: Counter[str] = Counter()
    picked_runs: Counter[str] = Counter()
    picked_wins: Counter[str] = Counter()
    deaths: Counter[str] = Counter()
    act_counts: dict[str, int] = defaultdict(int)
    valid_runs = wins = 0

    for d in sorted(p for p in args.runs_root.iterdir() if p.is_dir() and p.name.startswith(prefixes)):
        pinfo = json.loads(read_text(d / "process.json")) if (d / "process.json").exists() else {}
        wid = pinfo.get("workerId", d.name)
        run_dir = desk_step.find_run_dir(d, wid)
        prog_p = run_dir / "progress.tsv"
        if not prog_p.exists() or not read_text(prog_p).strip():
            continue
        pc = read_text(prog_p).strip().splitlines()[-1].split("\t")
        if len(pc) < 10 or pc[4] not in TERMINAL_VALID:
            continue
        valid_runs += 1
        act, status = int(pc[2]), pc[4]
        won = status in WIN_STATUSES
        if won:
            wins += 1
        if act >= 2 or won:
            act_counts["clear_act1"] += 1
        if act >= 3 or won:
            act_counts["clear_act2"] += 1
        if status == "TrueEnd":
            act_counts["true_end"] += 1

        tsvs = list(run_dir.glob("*-*.tsv"))
        ep_picked: set[str] = set()
        last_enemy = ""
        if tsvs:
            for ln in read_text(tsvs[0]).splitlines()[1:]:
                c = ln.split("\t")
                if len(c) >= 6 and c[4] in ("fight", "battle", "enemy"):
                    last_enemy = c[5]
                if len(c) >= 12 and c[4] == "choose" and c[5].startswith("reward"):
                    for m in re.finditer(r"\b([A-Z][A-Za-z0-9_]{2,})\b", c[11]):
                        offered[strip_plus(m.group(1))] += 1
                    m_pick = re.search(r"\b([A-Z][A-Za-z0-9_]{2,})\b", c[10])
                    if m_pick:
                        cid = strip_plus(m_pick.group(1))
                        picked[cid] += 1
                        ep_picked.add(cid)
        if not won and last_enemy:
            deaths[last_enemy] += 1
        for cid in ep_picked:
            picked_runs[cid] += 1
            if won:
                picked_wins[cid] += 1

    base_wr = (100.0 * wins / valid_runs) if valid_runs else 0.0
    cards = []
    for cid in sorted(set(offered) | set(picked)):
        off, pk, pr = offered[cid], picked[cid], picked_runs[cid]
        pk_wr = (100.0 * picked_wins[cid] / pr) if pr else 0.0
        cards.append({
            "card_id": cid,
            "name": names.get(cid, cid),
            "offered": off,
            "picked": pk,
            "pick_rate_pct": round(100.0 * pk / off, 1) if off else 0.0,
            "pick_winrate_pct": round(pk_wr, 1),
            "winrate_delta_pct": round(pk_wr - base_wr, 1) if pr else 0.0,
        })
    cards.sort(key=lambda x: (-x["winrate_delta_pct"], -x["pick_rate_pct"]))

    out = {
        "valid_runs": valid_runs,
        "wins": wins,
        "winrate_pct": round(base_wr, 2),
        "act_funnel": dict(act_counts),
        "death_hotspots": dict(deaths.most_common(15)),
        "cards": cards,
    }
    args.out_json.parent.mkdir(parents=True, exist_ok=True)
    args.out_json.write_text(json.dumps(out, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    print(f"MINED valid_runs={valid_runs} wins={wins} ({base_wr:.1f}%) cards={len(cards)} -> {args.out_json}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
