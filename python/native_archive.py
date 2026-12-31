#!/usr/bin/env python3
"""Audit the public native L7 records and rebuild the score table without the game."""

import argparse
import csv
import re
from collections import Counter, defaultdict
from pathlib import Path

# Some real hands expand into thousands of legal target and payment combinations.
csv.field_size_limit(max(csv.field_size_limit(), 1024 * 1024))

DATA = Path(__file__).resolve().parents[1] / "data" / "benchmarks" / "native-l7"
GROUPS = {
    "qwen4-35b-off": "Qwen4-35B · off",
    "qwen4-35b-high": "Qwen4-35B · high",
    "qwen35-27b-off": "Qwen3.5-27B · off",
    "helium-medium": "Gemini Helium · Medium",
    "helium-xhigh": "Gemini Helium · XHigh",
    "neon-xhigh": "Gemini Neon · XHigh",
    "gpt-astra-wolf": "GPT-6.3 Astra Max · 影狼",
    "gpt-astra-six": "GPT-6.3 Astra Max · 六模组",
    "retest-615743": "换种子复测 · 615743",
}
ROLES = {"scored", "technical", "snapshot", "restart-source", "shop-deviation", "preflight", "smoke", "in-progress"}


def require(condition, message):
    if not condition:
        raise ValueError(message)


def read(path):
    with path.open(encoding="utf-8-sig", newline="") as fp:
        reader = csv.DictReader(fp, strict=True)
        for row in reader:
            require(None not in row and None not in row.values(), f"{path.name}:{reader.line_num}: bad width")
            yield row


def check_step(row, expected):
    options = row["options"].split("|")
    pick, count = int(row["pick"]), int(row["count"])
    require(int(row["step"]) == expected and len(options) == count, "menu sequence/count")
    require(0 <= pick < count and 0 <= int(row["suggested"]) < count, "invalid menu index")
    require(row["action"] == options[pick], "selected action mismatch")
    require(row["source"] in ("manual", "auto", "fallback", "replay", "model", "direct", "planned", "preset")
            and (row["source"] == "auto") == (count == 1), "invalid source")


def load(root=DATA):
    runs, battles = {}, defaultdict(list)
    for row in read(root / "runs.csv"):
        rid = row["run_id"]
        require(re.fullmatch("[A-Za-z0-9_]+", rid) and rid not in runs, f"invalid/duplicate ID {rid}")
        require(row["role"] in ROLES, f"{rid}: unknown role")
        runs[rid] = row
    for row in read(root / "battles.csv"):
        rid = row["run_id"]
        require(rid in runs and row["result"] in ("won", "lost"), f"invalid battle {rid}")
        require(int(row["battle"]) == len(battles[rid]) + 1, f"{rid}: battle sequence")
        if row["first_step"] or row["last_step"]:
            require(1 <= int(row["first_step"]) <= int(row["last_step"]) <= int(runs[rid]["steps"]),
                    f"{rid}: battle step range")
        battles[rid].append(row)

    files = {f.stem for f in (root / "steps").glob("*.csv")}
    require(files == {k for k, r in runs.items() if int(r["steps"])}, "missing or extra step files")
    seen = set()
    for rid, r in runs.items():
        seq = battles[rid]
        role = r["role"]
        if role == "scored":
            seat = tuple(r[k] for k in ("group", "character", "seed", "kit"))
            require(seat not in seen and r["group"] in GROUPS, f"{rid}: duplicate or unknown seat")
            seen.add(seat)
            require(seq and r["end"] in ("Failure", "TrueEnd", "NormalEnd"), f"{rid}: incomplete")
            require(all(x["result"] == "won" for x in seq[:-1]) and
                    (seq[-1]["result"] == "lost") == (r["end"] == "Failure"), f"{rid}: terminal battle")
            if r["end"] == "TrueEnd":
                require(seq[-1]["act"] == "4" and seq[-1]["kind"] == "Boss", f"{rid}: missing final")
        if role in ("restart-source", "shop-deviation"):
            target = runs.get(r["continued_by"])
            require(target and target["role"] == "scored" and all(
                target[k] == r[k] for k in ("group", "version", "character", "kit", "seed")
            ), f"{rid}: incorrect continuation")
        else:
            require(not r["continued_by"], f"{rid}: unexpected continuation")
        counts = Counter()
        if rid in files:
            for i, step in enumerate(read(root / "steps" / (rid + ".csv")), 1):
                check_step(step, i)
                counts[step["source"]] += 1
        totals = dict(fights=len(seq), wins=sum(b["result"] == "won" for b in seq),
                      elite_wins=sum(b["kind"] == "Elite" and b["result"] == "won" for b in seq),
                      turns=sum(int(b["turns"]) for b in seq), steps=sum(counts.values()),
                      multi=sum(counts.values()) - counts["auto"],
                      replayed=counts["replay"], planned=counts["planned"], preset=counts["preset"], fallbacks=counts["fallback"])
        for k, v in totals.items():
            require(v == int(r[k]), f"{rid}: {k} mismatch")
    return runs, battles


def report(runs):
    lines = ["| 批次 | 计分局 | 真结局 | 普通结局 | 战败 | 战斗 | 玩家回合 | 菜单步骤 | 多选 | 复用多选 | 回退 |",
             "|---|" + "---:|" * 10]
    for group, name in GROUPS.items():
        sample = [r for r in runs.values() if r["group"] == group and r["role"] == "scored"]
        ends = Counter(r["end"] for r in sample)
        fields = [len(sample), ends["TrueEnd"], ends["NormalEnd"], ends["Failure"]]
        for k in ("fights", "turns", "steps", "multi", "replayed", "fallbacks"):
            fields.append(sum(int(r[k]) for r in sample))
        lines.append(f"| {name} | " + " | ".join(map(str, fields)) + " |")
    return "\n".join(lines)


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--data", type=Path, default=DATA)
    ap.add_argument("--run", help="Run ID, for example N11R_270001_A")
    ap.add_argument("--step", type=int, help="One-based menu number within the selected run")
    args = ap.parse_args()
    try:
        records, logs = load(args.data)
        if args.run:
            if args.run not in records:
                ap.error("unknown run")
            print(records[args.run])
            if args.step is None:
                for encounter in logs[args.run]:
                    print(encounter)
            else:
                require(1 <= args.step <= int(records[args.run]["steps"]), "step outside run")
                print(next(x for x in read(args.data / "steps" / (args.run + ".csv"))
                           if int(x["step"]) == args.step))
        elif args.step is not None:
            ap.error("--step requires --run")
        else:
            print(report(records))
    except (OSError, ValueError, KeyError, csv.Error) as exc:
        ap.error(str(exc))
