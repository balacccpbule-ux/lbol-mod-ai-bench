"""Generic Full-Run Roguelike RL analytics, report formatter, and built-in ToyFullRunEnv.

100% project-agnostic. Any Roguelike deckbuilder adapter returning Full-Run fields
from env.metrics() gets automatic Act survival curves, death hotspot distribution,
SpireLogs-style per-card Pick Rate & Pick Winrate Delta, and Upgrade Priority stats.
"""

from __future__ import annotations

import random
from collections import Counter
from typing import Any, Dict, List, Optional, Tuple

import numpy as np


def aggregate_fullrun_analytics(rows: List[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
    """Aggregate Full-Run Roguelike metrics if rows contain full-run telemetry."""
    if not rows:
        return None
    fullrun_keys = ("act_reached", "offered_cards", "picked_cards", "death_stage", "upgraded_cards")
    if not any(any(k in r for k in fullrun_keys) for r in rows):
        return None

    n = len(rows)
    wins = sum(1 for r in rows if r.get("won", False))
    clear_rate = wins / float(n) * 100.0

    act1_clear = sum(1 for r in rows if r.get("won", False) or int(r.get("act_reached", 1)) >= 2) / float(n) * 100.0
    act2_clear = sum(1 for r in rows if r.get("won", False) or int(r.get("act_reached", 1)) >= 3) / float(n) * 100.0

    deaths = Counter()
    offered = Counter()
    picked = Counter()
    picked_wins = Counter()
    upgraded = Counter()

    for r in rows:
        won = bool(r.get("won", False))
        if not won:
            ds = str(r.get("death_stage") or f"Act{r.get('act_reached', 1)}")
            deaths[ds] += 1
        for c in r.get("offered_cards") or []:
            offered[str(c)] += 1
        # Per-episode unique picked cards for pick winrate (avoids double-counting duplicates in one run)
        ep_picked = list(r.get("picked_cards") or [])
        for c in ep_picked:
            picked[str(c)] += 1
        for c in set(str(x) for x in ep_picked):
            if won:
                picked_wins[c] += 1
        for c in r.get("upgraded_cards") or []:
            upgraded[str(c)] += 1

    # Also track unique-run pick count for accurate winrate per run
    picked_runs = Counter()
    for r in rows:
        for c in set(str(x) for x in (r.get("picked_cards") or [])):
            picked_runs[c] += 1

    card_stats: Dict[str, Dict[str, Any]] = {}
    all_cards = sorted(set(offered.keys()) | set(picked.keys()) | set(upgraded.keys()))
    for c in all_cards:
        off = offered[c]
        pk = picked[c]
        pk_runs = picked_runs[c]
        pk_rate = (pk / float(off) * 100.0) if off > 0 else 0.0
        pk_win = (picked_wins[c] / float(pk_runs) * 100.0) if pk_runs > 0 else 0.0
        delta = (pk_win - clear_rate) if pk_runs > 0 else 0.0
        card_stats[c] = {
            "offered": off,
            "picked": pk,
            "picked_runs": pk_runs,
            "pick_rate_pct": round(pk_rate, 1),
            "pick_winrate_pct": round(pk_win, 1),
            "winrate_delta_pct": round(delta, 1),
            "upgraded": upgraded[c],
        }

    qualified = [
        {"card": c, **st}
        for c, st in card_stats.items()
        if st["picked_runs"] >= 3
    ]
    top_cards = sorted(qualified, key=lambda x: (-x["winrate_delta_pct"], -x["pick_rate_pct"]))[:10]
    bottom_cards = sorted(
        [{"card": c, **st} for c, st in card_stats.items() if st["offered"] >= 3],
        key=lambda x: (x["pick_rate_pct"], x["winrate_delta_pct"]),
    )[:10]
    death_dist = {
        k: {"count": v, "pct": round(v / float(n) * 100.0, 1)}
        for k, v in deaths.most_common()
    }

    return {
        "episodes": n,
        "clear_rate_pct": round(clear_rate, 2),
        "act1_clear_pct": round(act1_clear, 2),
        "act2_clear_pct": round(act2_clear, 2),
        "act3_clear_pct": round(clear_rate, 2),
        "death_distribution": death_dist,
        "top_winrate_cards": top_cards,
        "low_pick_cards": bottom_cards,
        "top_upgraded_cards": dict(upgraded.most_common(10)),
        "card_stats": card_stats,
    }


def format_fullrun_report(report: Dict[str, Any]) -> str:
    """Format a Full-Run RL JSON report as readable Markdown / CLI text."""
    lines = [
        f"# Full-Run Roguelike RL Report (backend={report.get('backend', '?')}, elapsed={report.get('total_elapsed_sec', '?')}s)",
        "",
    ]
    for name, sc in report.get("scenarios", {}).items():
        m = sc.get("metrics", {})
        fr = sc.get("fullrun_analytics")
        lines.append(f"## Scenario: {name}")
        if not fr:
            lines.append("- (No full-run telemetry present in this scenario)")
            lines.append("")
            continue
        lines.append(
            f"- **Clear Curve**: Act 1 Clear **{fr['act1_clear_pct']:.1f}%** -> "
            f"Act 2 Clear **{fr['act2_clear_pct']:.1f}%** -> "
            f"Full Clear **{fr['clear_rate_pct']:.1f}%** ({fr['episodes']} runs)"
        )
        lines.append(
            f"- **Run Stats**: Avg Deck `{m.get('final_deck_size_mean', '-')}`, "
            f"Upgrades `{m.get('upgrades_mean', '-')}`, Removals `{m.get('removals_mean', '-')}`, "
            f"Skips `{m.get('skips_mean', '-')}`, Entropy `{sc.get('entropy', '-')}`"
        )
        if fr.get("death_distribution"):
            dd = ", ".join(f"{k}: {v['pct']}% ({v['count']})" for k, v in list(fr["death_distribution"].items())[:6])
            lines.append(f"- **Death Hotspots**: {dd}")
        if fr.get("top_upgraded_cards"):
            up = ", ".join(f"{k}={v}" for k, v in list(fr["top_upgraded_cards"].items())[:6])
            lines.append(f"- **Top Upgraded Cards**: {up}")
        lines.append("")
        lines.append("### Card Pick Analytics (Top Winrate Delta)")
        lines.append("| Card | Offered | Picked | Pick% | Pick Win% | Delta | Upgraded |")
        lines.append("|---|---:|---:|---:|---:|---:|---:|")
        for row in fr.get("top_winrate_cards", [])[:10]:
            lines.append(
                f"| `{row['card']}` | {row['offered']} | {row['picked']} | "
                f"{row['pick_rate_pct']:.1f}% | {row['pick_winrate_pct']:.1f}% | "
                f"{row['winrate_delta_pct']:+.1f}% | {row['upgraded']} |"
            )
        if not fr.get("top_winrate_cards"):
            lines.append("| *(insufficient picks >= 3)* | - | - | - | - | - | - |")
        lines.append("")
    return "\n".join(lines)


# =============================================================================
# Built-in Zero-Dependency ToyFullRunEnv (for .\tests\test-rl-ppo.ps1)
# =============================================================================

_TOY_CARDS = ["Strike", "Guard", "Heavy", "Focus", "Aegis"]
_TOY_POOL = ["Heavy", "Focus", "Aegis"]
TOY_FULLRUN_OBS_DIM = 14
TOY_FULLRUN_ACT_DIM = 8  # 0..2: combat (Play0/Play1/EndTurn), 3..6: meta (Pick0/Pick1/Pick2/Skip), 7: unused-safe


class ToyFullRunEnv:
    """Minimal 2-Act Roguelike deckbuilder exercising Combat -> Draft -> Campfire -> Shop -> Boss."""

    def __init__(self, seed: int = 0):
        self.rng = random.Random(seed)
        self.hp = 30
        self.max_hp = 30
        self.gold = 60
        self.deck = ["Strike", "Strike", "Guard", "Guard"]
        self.upgraded_set = set()
        self.stage = 0  # 0: Act1_Mob, 1: Act1_Campfire, 2: Act1_Boss, 3: Act2_Shop, 4: Act2_Boss
        self.phase = "COMBAT"
        self.act = 1
        self.done = False
        self.won = False
        self.death_stage = ""
        self.offered_cards: List[str] = []
        self.picked_cards: List[str] = []
        self.upgraded_cards: List[str] = []
        self.removals = 0
        self.skips = 0
        self.total_turns = 0
        self.counts = Counter()
        self.current_offers: List[str] = []
        self._start_combat(16, 6)

    def _start_combat(self, enemy_hp: int, enemy_dmg: int):
        self.phase = "COMBAT"
        self.enemy_hp = enemy_hp
        self.enemy_dmg = enemy_dmg
        self.block = 0
        self.charge = 0
        self.mana = 2
        self.combat_turn = 1

    def obs(self) -> np.ndarray:
        v = np.zeros(TOY_FULLRUN_OBS_DIM, dtype=np.float32)
        v[0] = self.hp / 30.0
        v[1] = self.gold / 100.0
        v[2] = self.stage / 4.0
        v[3] = 1.0 if self.phase == "COMBAT" else 0.0
        v[4] = 1.0 if self.phase == "DRAFT" else 0.0
        v[5] = 1.0 if self.phase == "CAMPFIRE" else 0.0
        v[6] = 1.0 if self.phase == "SHOP" else 0.0
        v[7] = self.enemy_hp / 30.0
        v[8] = self.block / 20.0
        v[9] = self.mana / 2.0
        v[10] = self.charge / 8.0
        v[11] = len(self.deck) / 10.0
        v[12] = len(self.upgraded_cards) / 4.0
        v[13] = self.act / 2.0
        return v

    def action_mask(self) -> np.ndarray:
        mask = np.zeros(TOY_FULLRUN_ACT_DIM, dtype=np.bool_)
        if self.done:
            mask[2] = True
            return mask
        if self.phase == "COMBAT":
            if self.mana >= 1:
                mask[0] = True  # Attack/Heavy
                mask[1] = True  # Guard/Aegis
            mask[2] = True      # EndTurn
        elif self.phase == "DRAFT":
            mask[3] = True; mask[4] = True; mask[5] = True; mask[6] = True
        elif self.phase == "CAMPFIRE":
            mask[3] = True  # Rest +10 HP
            mask[4] = True  # Upgrade card
        elif self.phase == "SHOP":
            if self.gold >= 50 and "Strike" in self.deck:
                mask[3] = True  # Remove Strike
            mask[6] = True      # Skip
        return mask

    def _advance_node(self):
        self.stage += 1
        if self.stage == 1:
            self.phase = "CAMPFIRE"
        elif self.stage == 2:
            self._start_combat(22, 8)
        elif self.stage == 3:
            self.act = 2
            self.hp = min(self.max_hp, self.hp + 10)
            self.phase = "SHOP"
        elif self.stage == 4:
            self._start_combat(28, 9)
        else:
            self.done = True
            self.won = True

    def step(self, action: int) -> Tuple[float, bool]:
        if self.done:
            return 0.0, True
        rew = -0.01
        if self.phase == "COMBAT":
            if action == 0 and self.mana >= 1:
                self.mana -= 1
                bonus = 2 * self.deck.count("Heavy") + 2 * len(self.upgraded_cards)
                self.enemy_hp = max(0, self.enemy_hp - (6 + bonus))
                self.counts["Combat_Atk"] += 1
                rew += 0.3
            elif action == 1 and self.mana >= 1:
                self.mana -= 1
                bonus = 2 * self.deck.count("Aegis")
                self.block += 6 + bonus
                self.counts["Combat_Def"] += 1
            else:
                self.counts["EndTurn"] += 1
                dmg = max(0, self.enemy_dmg - self.block)
                self.hp = max(0, self.hp - dmg)
                self.block = 0
                self.combat_turn += 1
                self.total_turns += 1
                self.mana = 2
                rew -= 0.25 * dmg
                if self.hp <= 0 or self.combat_turn > 15:
                    self.done = True
                    self.won = False
                    self.death_stage = f"Act{self.act}_Stage{self.stage}"
                    return -15.0, True
            if self.enemy_hp <= 0:
                self.gold += 35
                rew += 4.0
                if self.stage in (0, 2):
                    self.phase = "DRAFT"
                    self.current_offers = list(_TOY_POOL)
                    self.offered_cards.extend(self.current_offers)
                else:
                    self._advance_node()
                    if self.won:
                        rew += 15.0
        elif self.phase == "DRAFT":
            if action in (3, 4, 5):
                card = self.current_offers[action - 3]
                self.deck.append(card)
                self.picked_cards.append(card)
                self.counts[f"Pick_{card}"] += 1
            else:
                self.skips += 1
                self.counts["Draft_Skip"] += 1
            self._advance_node()
        elif self.phase == "CAMPFIRE":
            if action == 3:
                self.hp = min(self.max_hp, self.hp + 10)
                self.counts["Campfire_Rest"] += 1
            else:
                self.upgraded_cards.append("Heavy" if "Heavy" in self.deck else "Strike")
                self.counts["Campfire_Upgrade"] += 1
            self._advance_node()
        elif self.phase == "SHOP":
            if action == 3 and self.gold >= 50 and "Strike" in self.deck:
                self.gold -= 50
                self.deck.remove("Strike")
                self.removals += 1
                self.counts["Shop_Remove"] += 1
            else:
                self.skips += 1
                self.counts["Shop_Skip"] += 1
            self._advance_node()
        return float(rew), self.done

    def metrics(self) -> Dict[str, Any]:
        return {
            "won": self.won,
            "act_reached": self.act,
            "stage_reached": self.stage,
            "hp_end": self.hp,
            "turn": self.total_turns,
            "loss": self.max_hp - self.hp,
            "final_deck_size": len(self.deck),
            "upgrades": len(self.upgraded_cards),
            "removals": self.removals,
            "skips": self.skips,
            "death_stage": self.death_stage,
            "offered_cards": list(self.offered_cards),
            "picked_cards": list(self.picked_cards),
            "upgraded_cards": list(self.upgraded_cards),
            "action_counts": dict(self.counts),
        }


def self_check(rules_cfg: Dict[str, Any] = None) -> None:
    e = ToyFullRunEnv(seed=1)
    assert e.phase == "COMBAT" and e.action_mask()[0] and not e.action_mask()[3]
    for _ in range(10):
        if e.phase != "COMBAT":
            break
        e.step(0 if e.mana >= 1 else 2)
    assert e.phase == "DRAFT" and len(e.offered_cards) == 3
    e.step(3)
    assert len(e.picked_cards) == 1 and e.phase == "CAMPFIRE"


def get_jobs(suite: str = "default", rules_cfg: Dict[str, Any] = None) -> List[Dict[str, Any]]:
    return [
        {
            "name": "ToyFullRun",
            "obs_dim": TOY_FULLRUN_OBS_DIM,
            "act_dim": TOY_FULLRUN_ACT_DIM,
            "n_updates": 4 if suite == "smoke" else 12,
            "n_eval": 30 if suite == "smoke" else 100,
            "seed": 42,
        }
    ]


def make_env(job: Dict[str, Any], rules_cfg: Dict[str, Any], seed: int) -> ToyFullRunEnv:
    return ToyFullRunEnv(seed=seed)
