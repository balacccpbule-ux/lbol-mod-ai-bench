"""Built-in synthetic masked-action turn-based arena for rl-ppo selftest.

Zero external project dependencies. Used by `tool.ps1 rl-ppo -ToolArgs @('selftest')`
and `tests/test-rl-ppo.ps1` to verify Masked PPO learns a clean winning policy.
"""

from __future__ import annotations

import random
from collections import Counter
from typing import Any, Dict, List, Tuple

import numpy as np

OBS_DIM = 8
ACT_DIM = 5
ACTION_NAMES = ["Strike", "Charge", "HeavyStrike", "Guard", "EndTurn"]


class ToyArenaEnv:
    """Tiny deterministic-rules turn-based combat:
    - Player HP=30, Mana=3/turn; Enemy HP=28, alternates Attack(8) and BigAttack(13).
    - Actions:
        0: Strike      (cost 1): deal 5 (+charge)
        1: Charge      (cost 1): gain +4 charge (applies to next Strike/HeavyStrike)
        2: HeavyStrike (cost 2): deal 11 (+2*charge)
        3: Guard       (cost 1): gain +9 Block
        4: EndTurn     (cost 0): enemy attacks, next turn
    """

    def __init__(self, seed: int = 0):
        self.rng = random.Random(seed)
        self.hp = 30
        self.max_hp = 30
        self.block = 0
        self.mana = 3
        self.charge = 0
        self.enemy_hp = 28
        self.turn = 1
        self.done = False
        self.won = False
        self.counts = Counter()

    def _enemy_intent(self) -> int:
        return 8 if (self.turn % 2 == 1) else 13

    def obs(self) -> np.ndarray:
        return np.array(
            [
                self.hp / 30.0,
                self.block / 20.0,
                self.mana / 3.0,
                min(self.charge, 12) / 12.0,
                self.enemy_hp / 28.0,
                self._enemy_intent() / 15.0,
                min(self.turn, 15) / 15.0,
                1.0 if self.turn % 2 == 0 else 0.0,
            ],
            dtype=np.float32,
        )

    def action_mask(self) -> np.ndarray:
        mask = np.zeros(ACT_DIM, dtype=np.bool_)
        if not self.done:
            if self.mana >= 1:
                mask[0] = True
                mask[1] = True
                mask[3] = True
            if self.mana >= 2:
                mask[2] = True
        mask[4] = True
        return mask

    def step(self, action: int) -> Tuple[float, bool]:
        if self.done:
            return 0.0, True
        hp0 = self.hp
        ehp0 = self.enemy_hp
        t0 = self.turn

        if action == 0 and self.mana >= 1:
            self.mana -= 1
            self.enemy_hp = max(0, self.enemy_hp - (5 + self.charge))
            self.charge = 0
            self.counts["Strike"] += 1
        elif action == 1 and self.mana >= 1:
            self.mana -= 1
            self.charge = min(12, self.charge + 4)
            self.counts["Charge"] += 1
        elif action == 2 and self.mana >= 2:
            self.mana -= 2
            self.enemy_hp = max(0, self.enemy_hp - (11 + 2 * self.charge))
            self.charge = 0
            self.counts["HeavyStrike"] += 1
        elif action == 3 and self.mana >= 1:
            self.mana -= 1
            self.block += 9
            self.counts["Guard"] += 1
        else:
            self.counts["EndTurn"] += 1
            dmg = max(0, self._enemy_intent() - self.block)
            self.hp = max(0, self.hp - dmg)
            self.block = 0
            if self.hp <= 0:
                self.done = True
                self.won = False
            elif self.turn >= 15:
                self.done = True
                self.won = False
            else:
                self.turn += 1
                self.mana = 3

        if self.enemy_hp <= 0:
            self.done = True
            self.won = True

        rew = 0.15 * (ehp0 - self.enemy_hp) - 0.30 * (hp0 - self.hp) - 0.20 * (self.turn - t0) - 0.01
        if self.done:
            rew += 12.0 if self.won else -12.0
        return float(rew), self.done

    def metrics(self) -> Dict[str, Any]:
        return {
            "won": self.won,
            "turn": self.turn,
            "loss": self.max_hp - self.hp,
            "action_counts": dict(self.counts),
        }


def self_check(rules_cfg: Dict[str, Any] = None) -> None:
    env = ToyArenaEnv(seed=0)
    env.step(1)  # Charge (+4, mana 2)
    env.step(2)  # HeavyStrike (11 + 8 = 19, enemy 9, mana 0)
    assert env.enemy_hp == 9 and env.mana == 0, f"ToyArena check failed: hp={env.enemy_hp}, mana={env.mana}"


def get_jobs(suite: str = "default", rules_cfg: Dict[str, Any] = None) -> List[Dict[str, Any]]:
    return [
        {
            "name": "ToyArena",
            "obs_dim": OBS_DIM,
            "act_dim": ACT_DIM,
            "n_updates": 12 if suite == "smoke" else 16,
            "n_eval": 120,
            "seed": 42,
        }
    ]


def make_env(job: Dict[str, Any], rules_cfg: Dict[str, Any], seed: int) -> ToyArenaEnv:
    return ToyArenaEnv(seed=seed)
