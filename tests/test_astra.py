"""Regression and rejection tests for the published L7 snapshot."""

import csv
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "python"))

import astra_report as report


class AstraSnapshot(unittest.TestCase):
    def test_reference_and_main_are_separate(self):
        runs, battles = report.load()
        reference = [r for r in runs if r["mod"] == "Kagerou"]
        main = [r for r in runs if r["mod"] != "Kagerou"]
        self.assertEqual((len(reference), len(main)), (4, 24))
        self.assertEqual(report.summary(reference), dict(
            wins=111, fights=111, turns=239, elite_wins=36, menu_steps=2344, multi=2003,
            single=341, commands=1416, continuations=587, replayed_multi=2,
            clears=4, act2=4, act3=4, act4=4))
        self.assertEqual(report.summary(main), dict(
            wins=352, fights=372, turns=1628, elite_wins=118, menu_steps=9969, multi=8379,
            single=1590, commands=5459, continuations=2920, replayed_multi=274,
            clears=4, act2=13, act3=12, act4=9))
        self.assertEqual({r["run_id"] for r in main if r["status"] == "TrueEnd"},
                         {"Tianzi-270000-B", "Tianzi-270001-A", "Seija-270000-B", "Seija-270001-A"})
        self.assertEqual(sum(b["special"] == "escape" for rows in battles.values() for b in rows), 2)

    def test_published_tables(self):
        document = ROOT / "docs" / "benchmarks" / "astra-20261231.md"
        self.assertIn(report.markdown(*report.load()), document.read_text(encoding="utf-8"))

    def test_reject_invalid_data(self):
        cases = [
            ("runs", "Chimata-270001-A", "duplicate", "duplicate run"),
            ("runs", "Chimata-270000-B", "remove", "missing runs"),
            ("runs", "Chimata-270001-A", {"status": "TrueEnd"}, "ending mismatch"),
            ("runs", "Kagerou-270000-A", {"replayed_multi": 0}, "menu counts"),
            ("runs", "Sanae-270000-A", {"commands": 592}, "menu counts"),
            ("runs", "Youmu-270001-A", {"elite_wins": 3}, "battle totals"),
            ("runs", "YYDZ-270000-A", {"turns": -1}, "invalid turns"),
            ("battles", "Seija-270001-A", {"enemy": "Seija"}, "wrong final boss"),
            ("battles", "Chimata-270001-A", {"enemy": "Seija"}, "wrong final boss"),
            ("battles", "Kagerou-270000-B", {"turns": 100}, "battle totals"),
            ("battles", "Tianzi-270000-B", "remove", "missing or extra battles"),
            ("battles", "Tianzi-270001-A", {"run_id": "unknown"}, "unknown run"),
            ("battles", "Seija-270001-B", {"special": "escape"}, "escape mismatch"),
        ]
        with tempfile.TemporaryDirectory() as tmp:
            for table, rid, change, message in cases:
                with self.subTest(run=rid, change=change):
                    for filename in ("runs.csv", "battles.csv"):
                        source = report.DATA / filename
                        target = Path(tmp) / filename
                        if source.stem != table:
                            target.write_bytes(source.read_bytes())
                            continue
                        with source.open(encoding="utf-8", newline="") as stream:
                            rows = list(csv.DictReader(stream))
                        row = next(r for r in reversed(rows) if r["run_id"] == rid)
                        if change == "duplicate":
                            rows.append(row)
                        elif change == "remove":
                            rows.remove(row)
                        else:
                            row.update(change)
                        with target.open("w", encoding="utf-8", newline="") as stream:
                            writer = csv.DictWriter(stream, fieldnames=rows[0].keys())
                            writer.writeheader()
                            writer.writerows(rows)
                    with self.assertRaisesRegex(ValueError, message):
                        report.load(Path(tmp))


if __name__ == "__main__":
    unittest.main()
