#!/usr/bin/env python3
"""Rebuild the 2026-12-31 L7 report from the two public CSVs. Standard library only."""

from __future__ import annotations

import argparse
import csv
from collections import Counter, defaultdict
from pathlib import Path

DATA = Path(__file__).resolve().parents[1] / "data" / "benchmarks" / "astra-20261231"
MODS = {
    "Kagerou": ("今泉影狼", "1.0.12"),
    "Sanae": ("东风谷早苗", "1.6.5"),
    "Youmu": ("魂魄妖梦", "1.0.0"),
    "YYDZ": ("天子 · YYDZ", "1.3.2"),
    "Tianzi": ("天子 · 西米", "1.2.9.1"),
    "Seija": ("鬼人正邪", "0.6.3"),
    "Chimata": ("天弓千亦", "0.4.5"),
}
SEATS = ("270000-A", "270000-B", "270001-A", "270001-B")
FINALS = {"Seija": "KijinSeijaSagume", "Chimata": "TenkyuChimataTakane"}
ELITES = {(act, floor) for act in (1, 2, 3) for floor in (4, 9, 14)}
BOSSES = {(1, 16), (2, 16), (3, 16), (4, 3)}
REPLAYED = {"Kagerou-270000-A": 1, "Kagerou-270000-B": 1,
            "Chimata-270001-A": 76, "Chimata-270000-B": 198}
RUN_FIELDS = ("run_id mod version seed kit end_act end_floor status hp max_hp fights wins "
              "elite_wins turns menu_steps multi single commands continuations replayed_multi shop_steps")
BATTLE_FIELDS = ("run_id act floor kind enemy outcome special turns hp_in max_in hp_out max_out "
                 "power_in power_out spells last_step last_options")
TEXT = set("run_id mod version seed kit status kind enemy outcome special".split())


def require(condition, message):
    if not condition:
        raise ValueError(message)


def read_rows(path, fields):
    with path.open(encoding="utf-8-sig", newline="") as stream:
        reader = csv.DictReader(stream, strict=True)
        require(reader.fieldnames == fields.split(), f"{path.name}: invalid header")
        for row in reader:
            loc = f"{path.name}:{reader.line_num}"
            require(None not in row and None not in row.values(), f"{loc}: invalid width")
            for key, value in row.items():
                if key not in TEXT:
                    require(value.isascii() and value.isdecimal(), f"{loc}: invalid {key}")
                    row[key] = int(value)
            yield row


def validate_run(run, fights):
    rid, mod = run["run_id"], run["mod"]

    def check(ok, message):
        require(ok, f"{rid}: {message}")

    check(rid == f"{mod}-{run['seed']}-{run['kit']}" and run["version"] == MODS[mod][1],
          "run identity/version mismatch")
    check(run["menu_steps"] == run["multi"] + run["single"]
          and run["multi"] == run["commands"] + run["continuations"]
          and run["replayed_multi"] == REPLAYED.get(rid, 0) <= run["multi"]
          and run["shop_steps"] <= run["menu_steps"], "inconsistent menu counts")
    check(len(fights) == run["fights"] > 0, "missing or extra battles")
    last = fights[-1]
    end = (run["end_act"], run["end_floor"])
    check(end == (last["act"], last["floor"]) and
          (run["hp"], run["max_hp"]) == (last["hp_out"], last["max_out"]), "terminal state mismatch")
    seen, elite_wins = set(), set()
    step = 0
    for index, battle in enumerate(fights):
        pos = act, floor = battle["act"], battle["floor"]
        check(1 <= act <= 4 and 1 <= floor <= 16 and (act != 4 or floor == 3), "invalid position")
        check(pos not in seen, f"duplicate battle {pos}")
        seen.add(pos)
        kind = "Elite" if pos in ELITES else "Boss" if pos in BOSSES else "Normal"
        check(battle["kind"] == kind and battle["enemy"], f"invalid encounter {pos}")
        if act == 4:
            check(battle["enemy"] == FINALS.get(mod, "Seija"), "wrong final boss")
        check(battle["outcome"] in ("won", "lost"), "invalid outcome")
        won = battle["outcome"] == "won"
        check(won or index == len(fights) - 1, "battle after defeat")
        check(0 < battle["hp_in"] <= battle["max_in"] and battle["hp_out"] <= battle["max_out"]
              and (battle["hp_out"] > 0) == won, "invalid HP")
        check(battle["turns"] > 0 and battle["last_options"] > 0
              and step < battle["last_step"] <= run["menu_steps"], "invalid turn or menu data")
        step = battle["last_step"]
        if kind == "Elite" and won:
            elite_wins.add(pos)
        escape = mod == "Seija" and run["kit"] == "B" and pos == (2, 4)
        check(battle["special"] == ("escape" if escape else "")
              and (not escape or (won and battle["enemy"] == "Youmu")), "escape mismatch")

    check(all(p in seen for p in ELITES | BOSSES if p <= end), "missing required encounter")
    clear = last["outcome"] == "won"
    check(not clear or (end == (4, 3) and elite_wins == ELITES), "incomplete victory")
    check(run["status"] == ("TrueEnd" if clear else "Failure"), "ending mismatch")
    check(run["elite_wins"] == len(elite_wins) and run["wins"] == len(fights) - int(not clear)
          and run["turns"] == sum(b["turns"] for b in fights), "battle totals mismatch")


def load(directory=DATA):
    expected = [f"{mod}-{seat}" for mod in MODS for seat in SEATS]
    runs, battles = {}, defaultdict(list)
    for row in read_rows(directory / "runs.csv", RUN_FIELDS):
        rid = row["run_id"]
        require(rid in expected and rid not in runs, f"unexpected or duplicate run {rid}")
        runs[rid] = row
    require(set(runs) == set(expected), f"missing runs {sorted(set(expected) - set(runs))}")
    for row in read_rows(directory / "battles.csv", BATTLE_FIELDS):
        require(row["run_id"] in runs, f"unknown run {row['run_id']}")
        battles[row["run_id"]].append(row)
    for rid in expected:
        battles[rid].sort(key=lambda b: (b["act"], b["floor"]))
        validate_run(runs[rid], battles[rid])
    return [runs[rid] for rid in expected], battles


def summary(rows):
    keys = ("wins", "fights", "turns", "elite_wins", "menu_steps", "multi", "single",
            "commands", "continuations", "replayed_multi")
    counts = {k: sum(r[k] for r in rows) for k in keys}
    counts["clears"] = sum(r["status"] == "TrueEnd" for r in rows)
    for act in (2, 3, 4):
        counts[f"act{act}"] = sum(r["end_act"] >= act for r in rows)
    return counts


def markdown(runs, battles):
    lines = ["| 模组 | 版本 | " + " | ".join(SEATS) + " | 精英胜场 | 进二面 | 进三面 | 进终战 | 达标 |",
             "|---|---|" + "---:|" * 9]
    for mod, (name, version) in MODS.items():
        group = [r for r in runs if r["mod"] == mod]
        cells = ["通关" if r["status"] == "TrueEnd" else f"{r['end_act']}-{r['end_floor']}" for r in group]
        totals = summary(group)
        cells += [str(totals[k]) for k in ("elite_wins", "act2", "act3", "act4", "clears")]
        lines.append(f"| {name} | {version} | " + " | ".join(cells) + " |")

    lines += ["", "| 批次 | 达标 | 战斗胜场 / 场次 | 精英胜场 | 玩家回合 | 菜单 | 多选 | 单选 | 指令起点 | 续项 | 复用多选 |",
              "|---|" + "---:|" * 10]
    reference = [r for r in runs if r["mod"] == "Kagerou"]
    main = [r for r in runs if r["mod"] != "Kagerou"]
    for name, group in (("影狼", reference), ("六模组", main)):
        s = summary(group)
        lines.append(f"| {name} | {s['clears']}/{len(group)} | {s['wins']}/{s['fights']} | "
                     f"{s['elite_wins']} | {s['turns']} | {s['menu_steps']} | {s['multi']} | "
                     f"{s['single']} | {s['commands']} | {s['continuations']} | {s['replayed_multi']} |")

    winning_kits = {(r["mod"], r["kit"]) for r in main if r["status"] == "TrueEnd"}
    winless = {(r["mod"], r["kit"]) for r in main} - winning_kits
    losses = [battles[r["run_id"]][-1] for r in main if (r["mod"], r["kit"]) in winless]
    by_act = Counter(b["act"] for b in losses)
    by_kind = Counter(b["kind"] for b in losses if b["act"] == 1)
    lines += ["", f"六模组中，两颗种子都未通关的 {len(winless)} 个机体共 "
              f"{len(losses)} 局。一至四面分别出局 {by_act[1]}、{by_act[2]}、{by_act[3]}、{by_act[4]} 局。"
              f"一面有 {by_kind['Elite']} 局败于精英，{by_kind['Normal']} 局败于普通战，"
              f"{by_kind['Boss']} 局败于首领。{sum(b['last_options'] == 1 for b in losses)} 局的最后一步只有一个选项。"]
    return "\n".join(lines)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data", type=Path, default=DATA, help="Directory with runs.csv and battles.csv")
    args = parser.parse_args()
    try:
        print(markdown(*load(args.data)))
    except (OSError, ValueError, csv.Error) as exc:
        parser.error(str(exc))
