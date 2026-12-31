"""Minimal Masked PPO adapter example for an LBoL-like turn-based combat simulator.

For actual game runs use scripts/play.ps1 -Driver PPO with python/native_ppo.py.

Plug into python/rl_ppo (run from python/):
    python -m rl_ppo.cli run --adapter rl_ppo/example_adapter.py --out ../runs/example.json
"""

from __future__ import annotations

import numpy as np


class ToyDeckbuilderEnv:
    """Tiny 4-action combat sandbox: 0=Strike(6dmg), 1=Defend(+5blk), 2=Buff(+2str), 3=EndTurn."""

    def __init__(self, job: dict, rules_cfg: dict, seed: int):
        self.rng = np.random.default_rng(seed)
        self.enemy_max = int(job.get("enemy_hp", 40))
        self.enemy_hp = self.enemy_max
        self.player_hp = 30
        self.block = 0
        self.energy = 3
        self.strength = 0
        self.turn = 1
        self.incoming = 7
        self.done = False
        self.won = False
        self.counts = {"Strike": 0, "Defend": 0, "Buff": 0, "EndTurn": 0}

    def obs(self) -> np.ndarray:
        return np.array(
            [
                self.player_hp / 30.0,
                self.enemy_hp / float(self.enemy_max),
                self.block / 15.0,
                self.energy / 3.0,
                self.strength / 6.0,
                self.incoming / 12.0,
                self.turn / 10.0,
                1.0 if self.enemy_hp <= (6 + self.strength) * max(1, self.energy) else 0.0,
            ],
            dtype=np.float32,
        )

    def action_mask(self) -> np.ndarray:
        can_play = self.energy >= 1
        return np.array([can_play, can_play, can_play, True], dtype=np.bool_)

    def step(self, action: int) -> tuple[float, bool]:
        reward = 0.0
        if action == 0 and self.energy >= 1:
            dmg = 6 + self.strength
            self.enemy_hp -= dmg
            self.energy -= 1
            self.counts["Strike"] += 1
            reward += 0.05 * dmg
        elif action == 1 and self.energy >= 1:
            self.block += 5
            self.energy -= 1
            self.counts["Defend"] += 1
            reward += 0.02
        elif action == 2 and self.energy >= 1:
            self.strength += 2
            self.energy -= 1
            self.counts["Buff"] += 1
            reward += 0.04
        else:
            self.counts["EndTurn"] += 1
            leak = max(0, self.incoming - self.block)
            self.player_hp -= leak
            reward -= 0.08 * leak
            self.block = 0
            self.energy = 3
            self.turn += 1
            self.incoming = int(self.rng.integers(6, 11))

        if self.enemy_hp <= 0:
            self.done = True
            self.won = True
            return reward + 2.0 - 0.05 * self.turn, True
        if self.player_hp <= 0 or self.turn > 15:
            self.done = True
            self.won = False
            return reward - 2.0, True
        return reward, False

    def metrics(self) -> dict:
        return {
            "won": self.won,
            "turn": self.turn,
            "loss": max(0, 30 - max(0, self.player_hp)),
            "action_counts": dict(self.counts),
        }


def self_check(rules_cfg: dict) -> None:
    env = ToyDeckbuilderEnv({"enemy_hp": 12}, rules_cfg, seed=1)
    assert env.obs().shape == (8,)
    assert bool(env.action_mask()[-1]) is True


def get_jobs(suite: str, rules_cfg: dict) -> list[dict]:
    return [
        {"name": "Act1_Baseline", "enemy_hp": 40, "obs_dim": 8, "act_dim": 4, "n_updates": 12, "n_eval": 100, "seed": 1000}
    ]


def make_env(job: dict, rules_cfg: dict, seed: int) -> ToyDeckbuilderEnv:
    return ToyDeckbuilderEnv(job, rules_cfg, seed)
