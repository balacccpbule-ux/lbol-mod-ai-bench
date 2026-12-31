"""Exercise a complete desk exchange without running the game, and check real archived decisions."""

import json
import os
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path

for variable in ("OPENBLAS_NUM_THREADS", "OMP_NUM_THREADS", "MKL_NUM_THREADS"):
    os.environ[variable] = "1"

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "python"))
import native_archive as archive
import native_ppo as live


class DeskTraining(unittest.TestCase):
    def test_large_native_menu(self):
        header = "123-A-1\tplay\t1\t2\tT1 HP=44/70 P=50"
        options = [(i, f"item{i} 评分=100") for i in range(3471)]
        obs, mask = live.encode(header, options)
        self.assertEqual(mask.sum(), len(options))
        self.assertFalse(mask[-1])
        clean, _ = live.encode(header, [(i, f"item{i}") for i in range(3471)])
        np.testing.assert_array_equal(obs, clean)
        with self.assertRaises(ValueError):
            live.encode(header, [(0, "x"), (2, "y")])
        with self.assertRaises(ValueError):
            live.encode(header, [(i, "x") for i in range(live.SLOTS + 1)])

    def test_complete_episode_and_rejections(self):
        with tempfile.TemporaryDirectory() as tmp:
            worker = Path(tmp) / "unit"
            run = worker / "out/runs/unit"
            desk = run / "desk"
            desk.mkdir(parents=True)
            (worker / "process.json").write_text(json.dumps({"pid": os.getpid()}))
            (run / "plan.txt").write_text("12 A\n")
            path = run / "12-A.tsv"
            result = worker / "out/runtime-result.txt"
            ticket = "12-A-1"
            (desk / (ticket + ".ask")).write_text(
                f"{ticket}\tplay\t1\t1\tHP=5/70\n0\tEnd\n1\tStrike\n", encoding="utf-8")

            def native():
                answer = desk / (ticket + ".answer")
                for _ in range(200):
                    if answer.exists():
                        break
                    time.sleep(.01)
                pick = answer.read_text(encoding="utf-8").split("\t")[1]
                label = ["End", "Strike"][int(pick)]
                path.write_text("seed\tkit\tact\tfloor\tkind\tname\thp\tdetail\tmore\n"
                                f"12\tA\t1\t1\tcoach\t{ticket}\t5\t{pick} {label}\t\n"
                                f"12\tA\t1\t1\ttable\t{ticket}\t5\tplay manual {pick}/0 {label}\tHP=5/70\n"
                                "12\tA\t1\t1\tlost\t11\t0\t1\n"
                                "12\tA\t1\t1\tend\tFailure\t0\t\n")
                (run / "progress.tsv").write_text("12\tA\t1\t1\tFailure\t0\t1\tFalse\tFalse\t0\n")
                (run / "menus.tsv").write_text(f"{ticket}\tplay\t1\t1\tHP=5/70\t{pick}\t0\tEnd\tStrike\n")
                (worker / "out/end.tmp").write_text("PASS: finished\n")
                (worker / "out/end.tmp").replace(result)

            producer = threading.Thread(target=native)
            net = live.MaskedPPO(live.OBS, live.SLOTS, hidden=16)
            producer.start()
            stats = live.drive(worker, net, timeout=5)
            producer.join()
            self.assertEqual(stats["choices"], 1)
            self.assertEqual(stats["status"], "Failure")
            self.assertGreater(net.t, 0)
            with self.assertRaises(ValueError):
                live.drive(worker, net, timeout=1)
            for bad in ([], [("13-A-1", 1)], [(ticket, 3)]):
                with self.assertRaisesRegex(ValueError, "diverged"):
                    live.terminal(run, bad, [])
            prompts = [live.desk_step.read_ask(desk / (ticket + ".ask"))]
            original = (run / "menus.tsv").read_text()
            chosen = int(original.split("\t")[5])
            before = {k: v.copy() for k, v in net.params.items()}
            for modified in ("", original.replace("End\tStrike", "Strike\tEnd"),
                             original.replace("HP=5", "HP=6")):
                (run / "menus.tsv").write_text(modified)
                with self.assertRaises(ValueError):
                    live.terminal(run, [(ticket, chosen)], prompts)
                for k in net.params:
                    np.testing.assert_array_equal(net.params[k], before[k])
            result.write_text("FAIL: interrupted")
            with self.assertRaisesRegex(ValueError, "refusing"):
                live.terminal(run, [(ticket, 0)], [])

    def test_split_and_resume(self):
        def rollout(net, state, seed):
            trajectory, decisions = [], []
            for i in range(1, 9):
                obs, mask = live.encode(f"{seed}-A-{i}\tplay\t1\t2\tHP={25-i}/70 P=40",
                                        [(0, "End"), (1, "Strike"), (2, "Defend")])
                probs, val, _ = net.forward(obs[None], mask[None])
                p = probs[0, :3].astype(np.float64)
                p /= p.sum()
                act = int(net.rng.choice(3, p=p))
                decisions.append(act)
                trajectory.append((obs, mask, act, np.log(p[act]), val[0]))
            outcome = "Failure" if sum(decisions) < 10 else "NormalEnd"
            bonus = live.update(net, trajectory, outcome, [{"kind": "won"}])
            state["episodes"] += 1
            state["decisions"] += len(decisions)
            state["menu_steps"] += len(decisions)
            state["trained_map_seeds"].append(seed)
            return decisions, outcome, bonus

        left, state = live.fresh(712)
        right, meta = live.fresh(712)
        self.assertEqual(rollout(left, state, 701), rollout(right, meta, 701))
        with tempfile.TemporaryDirectory() as root:
            path = Path(root) / "policy.npz"
            live.save_checkpoint(path, right, meta)
            right, meta = live.load_checkpoint(path)
        for seen in (701, 270000, 615743):
            with self.assertRaises(ValueError):
                live.validate_split(seen, meta, True)
        live.validate_split(820000, meta, True)
        self.assertEqual(rollout(left, state, 702), rollout(right, meta, 702))
        self.assertEqual(state, meta)
        self.assertEqual(left.t, right.t)
        self.assertEqual(left.rng.bit_generator.state, right.rng.bit_generator.state)
        for family in ("params", "m", "v"):
            for name, value in getattr(left, family).items():
                np.testing.assert_array_equal(value, getattr(right, family)[name])
        print("CPU_RESUME_EXACT: 16 actions, outcomes, rewards, RNG, policy and Adam")

    def test_public_data(self):
        records, fights = archive.load()
        included = [r for r in records.values() if r["role"] == "scored"]
        self.assertEqual((len(records), len(included)), (97, 76))
        self.assertEqual(sum(int(r["fights"]) for r in included), 1123)
        self.assertEqual(sum(int(r["steps"]) for r in included), 30767)
        retest = [r for r in included if r["group"] == "retest-615743"]
        self.assertEqual((len(retest), sum(int(r["steps"]) for r in retest)), (4, 1772))
        self.assertEqual(sum(r["end"] == "TrueEnd" for r in retest), 1)
        self.assertEqual(sum(int(r["planned"]) for r in retest), 659)
        self.assertEqual(sum(int(r["preset"]) for r in retest), 13)
        self.assertEqual(sum(r["group"] == "neon-xhigh" for r in included), 4)
        self.assertEqual(sum(r["group"].startswith("qwen") for r in included), 24)
        self.assertEqual(sum(r["group"].startswith("helium") for r in included), 16)
        self.assertEqual(sum(r["group"].startswith("gpt-astra") for r in included), 28)
        self.assertEqual(sum(int(r["replayed"]) for r in included if r["group"] == "neon-xhigh"), 778)
        self.assertEqual(sum(int(r["fallbacks"]) for r in included if r["group"] == "qwen35-27b-off"), 7)
        self.assertEqual(len([r for r in records.values() if r["role"] == "shop-deviation"]), 2)
        self.assertIn(archive.report(records), (archive.DATA / "README.md").read_text(encoding="utf-8"))
        # Independently compare all 483 previously published Astra battles.
        published = archive.DATA.parent / "astra-20261231" / "battles.csv"
        by_seat = {f"{r['character']}-{r['seed']}-{r['kit']}": r["run_id"]
                   for r in included if r["group"].startswith("gpt-astra")}
        raw = {(seat, b["act"], b["floor"]): b for seat, rid in by_seat.items() for b in fights[rid]}
        self.assertEqual(len(raw), 483)
        for row in archive.read(published):
            current = raw[row["run_id"], row["act"], row["floor"]]
            self.assertEqual(current["result"], row["outcome"])
            for key in ("kind", "enemy", "turns", "hp_in", "hp_out", "power_in", "power_out", "last_step"):
                self.assertEqual(current[key], row[key])

    def test_menu_tampering(self):
        step = dict(step="1", options="end|spell", action="spell", pick="1",
                    count="2", suggested="0", source="manual")
        archive.check_step(step, 1)
        for field, bad in (("step", "2"), ("action", "end"), ("pick", "-1"),
                           ("suggested", "2"), ("count", "1"), ("source", "auto")):
            with self.assertRaises(ValueError):
                archive.check_step({**step, field: bad}, 1)


if __name__ == "__main__":
    unittest.main()
