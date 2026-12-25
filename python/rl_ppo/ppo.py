"""Pure-NumPy Masked PPO Actor-Critic, multi-core runner, and report comparator.

Zero project-specific logic. Any project plugs in via a small adapter module:
  - get_jobs(suite: str, rules_cfg: dict) -> list[dict]
      Each job dict must contain:
        name: str
        obs_dim: int
        act_dim: int
        n_updates: int (optional, overridden by CLI --updates)
        n_eval: int    (optional, overridden by CLI --eval)
        seed: int      (optional, default 1000)
        plus any project-specific parameters passed to make_env.
  - make_env(job: dict, rules_cfg: dict, seed: int) -> Env
      Env implements:
        obs() -> np.ndarray            # float32, shape (obs_dim,)
        action_mask() -> np.ndarray    # bool, shape (act_dim,), >= 1 True
        step(action: int) -> (reward: float, done: bool)
        metrics() -> dict              # called when done; numeric/bool + optional 'action_counts': dict[str, int]
  - self_check(rules_cfg: dict) -> None  (optional)
"""

from __future__ import annotations

import hashlib
import importlib.util
import json
import os
import sys
import time
from collections import Counter
from concurrent.futures import ProcessPoolExecutor, as_completed
from dataclasses import asdict, dataclass
from typing import Any, Callable, Dict, List, Optional, Tuple

import numpy as np


@dataclass
class PPOConfig:
    hidden: int = 96
    lr: float = 6e-4
    clip_eps: float = 0.2
    vf_coef: float = 0.5
    ent_coef: float = 0.015
    gamma: float = 0.99
    gae_lambda: float = 0.95
    n_envs: int = 32
    steps_per_update: int = 2048
    epochs: int = 3
    minibatch_size: int = 512
    max_grad_norm: float = 0.5


class MaskedPPO:
    """2-layer Tanh Actor-Critic with exact boolean action masking and Adam."""

    def __init__(
        self,
        obs_dim: int,
        act_dim: int,
        hidden: int = 96,
        lr: float = 6e-4,
        seed: int = 42,
    ):
        self.obs_dim = int(obs_dim)
        self.act_dim = int(act_dim)
        self.hidden = int(hidden)
        self.lr = float(lr)
        self.rng = np.random.default_rng(seed)
        self.params: Dict[str, np.ndarray] = {
            "W1": self.rng.normal(0, np.sqrt(2.0 / (obs_dim + hidden)), (obs_dim, hidden)).astype(np.float32),
            "b1": np.zeros(hidden, dtype=np.float32),
            "W2": self.rng.normal(0, np.sqrt(2.0 / (hidden + hidden)), (hidden, hidden)).astype(np.float32),
            "b2": np.zeros(hidden, dtype=np.float32),
            "Wpi": self.rng.normal(0, 0.05, (hidden, act_dim)).astype(np.float32),
            "bpi": np.zeros(act_dim, dtype=np.float32),
            "Wv": self.rng.normal(0, 0.1, (hidden, 1)).astype(np.float32),
            "bv": np.zeros(1, dtype=np.float32),
        }
        self.m = {k: np.zeros_like(v) for k, v in self.params.items()}
        self.v = {k: np.zeros_like(v) for k, v in self.params.items()}
        self.t = 0

    def forward(self, x: np.ndarray, mask: np.ndarray):
        z1 = x @ self.params["W1"] + self.params["b1"]
        h1 = np.tanh(z1)
        z2 = h1 @ self.params["W2"] + self.params["b2"]
        h2 = np.tanh(z2)
        raw_logits = h2 @ self.params["Wpi"] + self.params["bpi"]
        logits = np.where(mask, raw_logits, -1e9)
        m_max = logits.max(axis=-1, keepdims=True)
        ex = np.where(mask, np.exp(np.clip(logits - m_max, -40.0, 0.0)), 0.0)
        denom = ex.sum(axis=-1, keepdims=True)
        uniform_fallback = np.where(mask, 1.0, 0.0) / np.maximum(mask.sum(axis=-1, keepdims=True), 1)
        probs = np.where(denom > 1e-12, ex / np.maximum(denom, 1e-12), uniform_fallback)
        val = (h2 @ self.params["Wv"] + self.params["bv"]).squeeze(-1)
        return probs, val, (x, h1, h2, mask, probs)

    def loss_and_grads(
        self,
        x: np.ndarray,
        mask: np.ndarray,
        acts: np.ndarray,
        old_logp: np.ndarray,
        adv: np.ndarray,
        ret: np.ndarray,
        clip_eps: float = 0.2,
        vf_coef: float = 0.5,
        ent_coef: float = 0.015,
    ):
        bsz = x.shape[0]
        probs, val, (_, h1, h2, _, _) = self.forward(x, mask)
        idx = np.arange(bsz)
        p_act = np.maximum(probs[idx, acts], 1e-12)
        logp = np.log(p_act)
        ratio = np.exp(np.clip(logp - old_logp, -10.0, 10.0))
        surr1 = ratio * adv
        surr2 = np.clip(ratio, 1.0 - clip_eps, 1.0 + clip_eps) * adv
        use_s1 = surr1 <= surr2
        pi_loss = -np.mean(np.where(use_s1, surr1, surr2))
        v_diff = val - ret
        v_loss = np.mean(v_diff * v_diff)
        safe_logp = np.where(mask, np.log(np.maximum(probs, 1e-12)), 0.0)
        ent_per = -np.sum(probs * safe_logp, axis=-1)
        ent = np.mean(ent_per)
        total_loss = pi_loss + vf_coef * v_loss - ent_coef * ent

        d_logp = np.where(use_s1, -ratio * adv / bsz, 0.0)
        d_logits = -d_logp[:, None] * probs
        d_logits[idx, acts] += d_logp
        d_logits += (ent_coef / bsz) * probs * (safe_logp + ent_per[:, None])
        d_logits = np.where(mask, d_logits, 0.0)

        d_val = (vf_coef * 2.0 / bsz) * v_diff[:, None]

        g_wpi = h2.T @ d_logits
        g_bpi = d_logits.sum(axis=0)
        g_wv = h2.T @ d_val
        g_bv = d_val.sum(axis=0)

        dh2 = d_logits @ self.params["Wpi"].T + d_val @ self.params["Wv"].T
        dz2 = dh2 * (1.0 - h2 * h2)
        g_w2 = h1.T @ dz2
        g_b2 = dz2.sum(axis=0)

        dh1 = dz2 @ self.params["W2"].T
        dz1 = dh1 * (1.0 - h1 * h1)
        g_w1 = x.T @ dz1
        g_b1 = dz1.sum(axis=0)

        grads = {
            "W1": g_w1, "b1": g_b1,
            "W2": g_w2, "b2": g_b2,
            "Wpi": g_wpi, "bpi": g_bpi,
            "Wv": g_wv, "bv": g_bv,
        }
        return float(total_loss), grads

    def step_adam(self, grads: Dict[str, np.ndarray], max_norm: float = 0.5):
        clean_grads = {k: np.nan_to_num(g, nan=0.0, posinf=0.0, neginf=0.0) for k, g in grads.items()}
        total_sq = sum(float(np.sum(g * g)) for g in clean_grads.values())
        norm = np.sqrt(total_sq)
        scale = min(1.0, max_norm / (norm + 1e-8))
        self.t += 1
        b1, b2, eps = 0.9, 0.999, 1e-8
        bc1 = 1.0 - b1 ** self.t
        bc2 = 1.0 - b2 ** self.t
        for k, g in clean_grads.items():
            gs = g * scale
            self.m[k] = b1 * self.m[k] + (1.0 - b1) * gs
            self.v[k] = b2 * self.v[k] + (1.0 - b2) * (gs * gs)
            mhat = self.m[k] / bc1
            vhat = self.v[k] / bc2
            self.params[k] -= self.lr * mhat / (np.sqrt(vhat) + eps)

    def save(self, path: str):
        np.savez(path, **self.params)

    def load(self, path: str):
        data = np.load(path)
        for k in self.params:
            self.params[k] = data[k].astype(np.float32)


def run_gradcheck(verbose: bool = True) -> float:
    """Verify analytical gradients against central finite differences."""
    ppo = MaskedPPO(8, 5, hidden=12, seed=7)
    for k in ppo.params:
        ppo.params[k] = ppo.params[k].astype(np.float64)
    rng = np.random.default_rng(11)
    x = rng.normal(size=(6, 8))
    mask = np.array(
        [
            [1, 1, 0, 1, 1],
            [1, 0, 1, 1, 1],
            [0, 1, 1, 0, 1],
            [1, 1, 1, 1, 1],
            [1, 0, 0, 1, 1],
            [0, 1, 1, 1, 0],
        ],
        dtype=bool,
    )
    acts = np.array([0, 2, 1, 3, 4, 2], dtype=np.int64)
    probs0, _, _ = ppo.forward(x, mask)
    old_logp = np.log(probs0[np.arange(6), acts]) + rng.normal(0, 0.03, size=6)
    adv = rng.normal(size=6)
    ret = rng.normal(size=6)
    _, grads = ppo.loss_and_grads(x, mask, acts, old_logp, adv, ret)
    eps = 1e-6
    max_err = 0.0
    for k in ("W1", "W2", "Wpi", "Wv", "bpi", "bv"):
        arr = ppo.params[k]
        g = grads[k]
        it = np.ndindex(arr.shape)
        for _ in range(min(10, arr.size)):
            idx = next(it)
            orig = arr[idx]
            arr[idx] = orig + eps
            lp, _ = ppo.loss_and_grads(x, mask, acts, old_logp, adv, ret)
            arr[idx] = orig - eps
            lm, _ = ppo.loss_and_grads(x, mask, acts, old_logp, adv, ret)
            arr[idx] = orig
            num = (lp - lm) / (2.0 * eps)
            ana = g[idx]
            err = abs(num - ana) / max(1e-6, abs(num) + abs(ana))
            if err > max_err:
                max_err = err
    assert max_err < 1e-4, f"GRADCHECK FAILED: max_rel_err={max_err:.2e}"
    if verbose:
        print(f"GRADCHECK PASS (max_rel_err={max_err:.2e})")
    return float(max_err)


def train_ppo(
    env_factory: Callable[[int], Any],
    obs_dim: int,
    act_dim: int,
    n_updates: int,
    cfg: Optional[PPOConfig] = None,
    seed: int = 1000,
) -> MaskedPPO:
    cfg = cfg or PPOConfig()
    ppo = MaskedPPO(obs_dim, act_dim, hidden=cfg.hidden, lr=cfg.lr, seed=seed)
    n_envs = cfg.n_envs
    steps_per_env = max(1, cfg.steps_per_update // n_envs)
    total_steps = steps_per_env * n_envs

    seed_ctr = int(seed)
    envs = [env_factory(seed_ctr + i) for i in range(n_envs)]
    seed_ctr += n_envs

    for _ in range(n_updates):
        obs_buf = np.zeros((total_steps, obs_dim), dtype=np.float32)
        mask_buf = np.zeros((total_steps, act_dim), dtype=np.bool_)
        act_buf = np.zeros(total_steps, dtype=np.int64)
        logp_buf = np.zeros(total_steps, dtype=np.float32)
        val_buf = np.zeros(total_steps, dtype=np.float32)
        rew_buf = np.zeros(total_steps, dtype=np.float32)
        done_buf = np.zeros(total_steps, dtype=np.float32)

        idx = 0
        for _ in range(steps_per_env):
            ob = np.stack([e.obs() for e in envs])
            mk = np.stack([e.action_mask() for e in envs])
            probs, val, _ = ppo.forward(ob, mk)
            cdf = np.cumsum(probs, axis=-1)
            u = ppo.rng.random(n_envs)[:, None]
            acts = np.clip((cdf < u).sum(axis=-1), 0, act_dim - 1)
            logp = np.log(np.maximum(probs[np.arange(n_envs), acts], 1e-12))

            for i, e in enumerate(envs):
                rew, done = e.step(int(acts[i]))
                obs_buf[idx] = ob[i]
                mask_buf[idx] = mk[i]
                act_buf[idx] = acts[i]
                logp_buf[idx] = logp[i]
                val_buf[idx] = val[i]
                rew_buf[idx] = rew
                done_buf[idx] = float(done)
                idx += 1
                if done:
                    envs[i] = env_factory(seed_ctr)
                    seed_ctr += 1

        adv_buf = np.zeros(total_steps, dtype=np.float32)
        ret_buf = np.zeros(total_steps, dtype=np.float32)
        last_ob = np.stack([e.obs() for e in envs])
        last_mk = np.stack([e.action_mask() for e in envs])
        _, last_val, _ = ppo.forward(last_ob, last_mk)
        for i in range(n_envs):
            gae = 0.0
            next_v = last_val[i]
            for s in reversed(range(steps_per_env)):
                k = s * n_envs + i
                nt = 1.0 - done_buf[k]
                delta = rew_buf[k] + cfg.gamma * next_v * nt - val_buf[k]
                gae = delta + cfg.gamma * cfg.gae_lambda * nt * gae
                adv_buf[k] = gae
                ret_buf[k] = gae + val_buf[k]
                next_v = val_buf[k]
        adv_buf = (adv_buf - adv_buf.mean()) / (adv_buf.std() + 1e-8)

        for _ in range(cfg.epochs):
            perm = ppo.rng.permutation(total_steps)
            for st in range(0, total_steps, cfg.minibatch_size):
                mb = perm[st : st + cfg.minibatch_size]
                _, grads = ppo.loss_and_grads(
                    obs_buf[mb],
                    mask_buf[mb],
                    act_buf[mb],
                    logp_buf[mb],
                    adv_buf[mb],
                    ret_buf[mb],
                    clip_eps=cfg.clip_eps,
                    vf_coef=cfg.vf_coef,
                    ent_coef=cfg.ent_coef,
                )
                ppo.step_adam(grads, max_norm=cfg.max_grad_norm)

    return ppo


def summarize_episodes(rows: List[Dict[str, Any]], entropies: List[float], actions: Counter) -> Dict[str, Any]:
    n = max(1, len(rows))
    summary: Dict[str, Any] = {
        "episodes": len(rows),
        "entropy": round(float(np.mean(entropies)), 4) if entropies else 0.0,
    }
    if not rows:
        return summary

    keys = sorted({k for r in rows for k in r.keys() if k != "action_counts"})
    metrics_agg: Dict[str, Any] = {}
    for k in keys:
        vals = [r[k] for r in rows if k in r]
        if not vals:
            continue
        if isinstance(vals[0], bool):
            metrics_agg[f"{k}_pct"] = round(float(np.mean([1.0 if v else 0.0 for v in vals]) * 100.0), 2)
        elif isinstance(vals[0], (int, float, np.integer, np.floating)):
            arr = np.asarray(vals, dtype=np.float64)
            metrics_agg[f"{k}_mean"] = round(float(np.mean(arr)), 3)
            metrics_agg[f"{k}_med"] = round(float(np.median(arr)), 3)
            metrics_agg[f"{k}_max"] = round(float(np.max(arr)), 3)
    summary["metrics"] = metrics_agg
    if actions:
        summary["top_actions"] = {k: round(v / float(n), 3) for k, v in actions.most_common(10)}
    try:
        from .fullrun import aggregate_fullrun_analytics
    except Exception:
        aggregate_fullrun_analytics = globals().get("aggregate_fullrun_analytics")
    if callable(aggregate_fullrun_analytics):
        fr = aggregate_fullrun_analytics(rows)
        if fr is not None:
            summary["fullrun_analytics"] = fr
    return summary


def eval_policy(
    ppo: Optional[MaskedPPO],
    env_factory: Callable[[int], Any],
    n_episodes: int = 200,
    seed_base: int = 60000,
    batch_size: int = 100,
    deterministic: bool = True,
) -> Dict[str, Any]:
    """Evaluate a trained MaskedPPO (or random legal baseline if ppo is None)."""
    rows: List[Dict[str, Any]] = []
    entropies: List[float] = []
    actions = Counter()
    rng = np.random.default_rng(seed_base + 777)

    for base in range(0, n_episodes, batch_size):
        cur = min(batch_size, n_episodes - base)
        envs = [env_factory(seed_base + base + i) for i in range(cur)]
        active = list(range(cur))
        while active:
            ob = np.stack([envs[i].obs() for i in active])
            mk = np.stack([envs[i].action_mask() for i in active])
            if ppo is None:
                probs = np.where(mk, 1.0, 0.0) / np.maximum(mk.sum(axis=-1, keepdims=True), 1)
                cdf = np.cumsum(probs, axis=-1)
                u = rng.random(len(active))[:, None]
                acts = np.clip((cdf < u).sum(axis=-1), 0, mk.shape[1] - 1)
            else:
                probs, _, _ = ppo.forward(ob, mk)
                if deterministic:
                    acts = np.where(mk, probs, -1.0).argmax(axis=-1)
                else:
                    cdf = np.cumsum(probs, axis=-1)
                    u = rng.random(len(active))[:, None]
                    acts = np.clip((cdf < u).sum(axis=-1), 0, mk.shape[1] - 1)

            n_legal = mk.sum(axis=1)
            safe_lp = np.where(mk, np.log(np.maximum(probs, 1e-12)), 0.0)
            ent = -(probs * safe_lp).sum(axis=-1)
            for k, nl in enumerate(n_legal):
                if nl > 1:
                    entropies.append(float(ent[k]))

            nxt = []
            for k, idx in enumerate(active):
                e = envs[idx]
                _, done = e.step(int(acts[k]))
                if done:
                    m = dict(e.metrics())
                    ac = m.pop("action_counts", None)
                    if isinstance(ac, dict):
                        actions.update(ac)
                    rows.append(m)
                else:
                    nxt.append(idx)
            active = nxt

    return summarize_episodes(rows, entropies, actions)


def load_adapter(adapter_path: str):
    """Dynamically load a project env adapter by absolute/relative path."""
    abs_path = os.path.abspath(adapter_path)
    if not os.path.isfile(abs_path):
        raise FileNotFoundError(f"Adapter file not found: {abs_path}")
    parent = os.path.dirname(abs_path)
    if parent and parent not in sys.path:
        sys.path.insert(0, parent)
    mod_name = "rl_ppo_adapter_" + hashlib.sha1(abs_path.encode("utf-8")).hexdigest()[:10]
    spec = importlib.util.spec_from_file_location(mod_name, abs_path)
    if spec is None or spec.loader is None:
        raise RuntimeError(f"Failed to load adapter spec: {abs_path}")
    mod = importlib.util.module_from_spec(spec)
    sys.modules[mod_name] = mod
    spec.loader.exec_module(mod)
    return mod


def _worker_init():
    os.environ["OMP_NUM_THREADS"] = "1"
    os.environ["OPENBLAS_NUM_THREADS"] = "1"
    os.environ["MKL_NUM_THREADS"] = "1"
    os.environ["NUMEXPR_NUM_THREADS"] = "1"


def _round_list(arr: np.ndarray, decimals: int = 5):
    return np.round(np.asarray(arr, dtype=np.float32), decimals).tolist()


def export_policy_dict(
    model: Any,
    name: str,
    obs_dim: int,
    hidden: int,
    act_dim: int,
    eval_summary: Optional[Dict[str, Any]] = None,
    action_names: Optional[List[str]] = None,
) -> Dict[str, Any]:
    """Export either MaskedPPO (NumPy) or TorchMaskedPPO (PyTorch) to unified [out, in] JSON weights."""
    if hasattr(model, "params") and isinstance(model.params, dict):
        w1 = np.asarray(model.params["W1"], dtype=np.float32).T
        b1 = np.asarray(model.params["b1"], dtype=np.float32)
        w2 = np.asarray(model.params["W2"], dtype=np.float32).T
        b2 = np.asarray(model.params["b2"], dtype=np.float32)
        wpi = np.asarray(model.params["Wpi"], dtype=np.float32).T
        bpi = np.asarray(model.params["bpi"], dtype=np.float32)
    else:
        w1 = model.fc1.weight.detach().cpu().numpy().astype(np.float32)
        b1 = model.fc1.bias.detach().cpu().numpy().astype(np.float32)
        w2 = model.fc2.weight.detach().cpu().numpy().astype(np.float32)
        b2 = model.fc2.bias.detach().cpu().numpy().astype(np.float32)
        wpi = model.pi.weight.detach().cpu().numpy().astype(np.float32)
        bpi = model.pi.bias.detach().cpu().numpy().astype(np.float32)
    payload: Dict[str, Any] = {
        "format": "rl_ppo_mlp_v1",
        "name": str(name),
        "obs_dim": int(obs_dim),
        "hidden": int(hidden),
        "act_dim": int(act_dim),
        "activation": "tanh",
        "W1": _round_list(w1),
        "b1": _round_list(b1),
        "W2": _round_list(w2),
        "b2": _round_list(b2),
        "Wpi": _round_list(wpi),
        "bpi": _round_list(bpi),
    }
    if action_names:
        payload["action_names"] = [str(a) for a in action_names]
    if eval_summary is not None:
        payload["eval_summary"] = eval_summary
    return payload


def _run_single_job(payload: Tuple[str, Dict[str, Any], Dict[str, Any], Dict[str, Any], str, str]):
    adapter_path, job, rules_cfg, ppo_cfg_dict, backend, save_policy_dir = payload
    t0 = time.perf_counter()
    adapter = load_adapter(adapter_path)
    cfg = PPOConfig(**ppo_cfg_dict)
    obs_dim = int(job["obs_dim"])
    act_dim = int(job["act_dim"])
    n_updates = int(job.get("n_updates", 20))
    n_eval = int(job.get("n_eval", 200))
    seed = int(job.get("seed", 1000))

    def factory(s: int):
        return adapter.make_env(job, rules_cfg, s)

    if backend in ("torch-gpu", "torch-cpu"):
        from .torch_ppo import eval_torch_policy, train_torch_ppo

        device = "cuda" if backend == "torch-gpu" else "cpu"
        model = train_torch_ppo(factory, obs_dim, act_dim, n_updates=n_updates, cfg=cfg, seed=seed, device=device)
        summary = eval_torch_policy(model, factory, n_episodes=n_eval, seed_base=60000 + seed, device=device)
    else:
        model = train_ppo(factory, obs_dim, act_dim, n_updates=n_updates, cfg=cfg, seed=seed)
        summary = eval_policy(model, factory, n_episodes=n_eval, seed_base=60000 + seed)

    summary["elapsed_sec"] = round(time.perf_counter() - t0, 2)
    summary["backend"] = backend
    summary["n_updates"] = n_updates
    if save_policy_dir:
        os.makedirs(save_policy_dir, exist_ok=True)
        safe_name = "".join(c if (c.isalnum() or c in "-_") else "_" for c in str(job["name"]))
        pol_path = os.path.join(save_policy_dir, f"{safe_name}.policy.json")
        pol_obj = export_policy_dict(
            model,
            name=str(job["name"]),
            obs_dim=obs_dim,
            hidden=cfg.hidden,
            act_dim=act_dim,
            eval_summary=summary,
            action_names=job.get("action_names"),
        )
        with open(pol_path, "w", encoding="utf-8", newline="\n") as fh:
            json.dump(pol_obj, fh, ensure_ascii=False, separators=(",", ":"))
        summary["policy_path"] = os.path.abspath(pol_path)
    return str(job["name"]), summary


def run_jobs(
    adapter_path: str,
    jobs: List[Dict[str, Any]],
    rules_cfg: Optional[Dict[str, Any]] = None,
    ppo_cfg: Optional[PPOConfig] = None,
    backend: str = "numpy",
    max_workers: Optional[int] = None,
    save_policy_dir: str = "",
) -> Dict[str, Any]:
    rules_cfg = rules_cfg or {}
    ppo_cfg = ppo_cfg or PPOConfig()
    ppo_cfg_dict = asdict(ppo_cfg)

    t0 = time.perf_counter()
    abs_pol_dir = os.path.abspath(save_policy_dir) if save_policy_dir else ""
    payloads = [(os.path.abspath(adapter_path), job, rules_cfg, ppo_cfg_dict, backend, abs_pol_dir) for job in jobs]
    results: Dict[str, Any] = {}

    if backend == "torch-gpu" or len(payloads) <= 1 or (max_workers is not None and max_workers <= 1):
        for p in payloads:
            name, summary = _run_single_job(p)
            results[name] = summary
            print(f"  [DONE] {name} ({summary['elapsed_sec']}s, backend={backend})", flush=True)
    else:
        workers = min(len(payloads), max_workers or min(9, os.cpu_count() or 4))
        with ProcessPoolExecutor(max_workers=workers, initializer=_worker_init) as ex:
            futs = {ex.submit(_run_single_job, p): p[1]["name"] for p in payloads}
            for fut in as_completed(futs):
                name, summary = fut.result()
                results[name] = summary
                print(f"  [DONE] {name} ({summary['elapsed_sec']}s, backend={backend})", flush=True)

    ordered = {str(j["name"]): results[str(j["name"])] for j in jobs if str(j["name"]) in results}
    return {
        "adapter": os.path.abspath(adapter_path),
        "backend": backend,
        "cpu_count": os.cpu_count(),
        "total_elapsed_sec": round(time.perf_counter() - t0, 2),
        "rules_cfg": rules_cfg,
        "scenarios": ordered,
    }


def compare_reports(path_a: str, path_b: str) -> str:
    with open(path_a, "r", encoding="utf-8") as fa:
        ra = json.load(fa)
    with open(path_b, "r", encoding="utf-8") as fb:
        rb = json.load(fb)

    sa = ra.get("scenarios", {})
    sb = rb.get("scenarios", {})
    names = [n for n in sa.keys() if n in sb] + [n for n in sb.keys() if n not in sa]

    lines = [
        f"COMPARE: {os.path.basename(path_a)} -> {os.path.basename(path_b)}",
        f"{'Scenario':<24} {'Win%':>15} {'Turn(mean)':>15} {'Loss(mean)':>15} {'Entropy':>15}",
        "-" * 88,
    ]
    for name in names:
        a = sa.get(name, {})
        b = sb.get(name, {})
        ma = a.get("metrics", {})
        mb = b.get("metrics", {})

        def fmt(key: str, top: bool = False) -> str:
            va = a.get(key) if top else ma.get(key)
            vb = b.get(key) if top else mb.get(key)
            if va is None or vb is None:
                return f"{'-':>15}"
            diff = vb - va
            return f"{vb:6.2f}({diff:+6.2f})"

        win_key = "won_pct" if ("won_pct" in ma or "won_pct" in mb) else "win_pct"
        turn_key = "turn_mean" if ("turn_mean" in ma or "turn_mean" in mb) else "turns_mean"
        loss_key = "loss_mean" if ("loss_mean" in ma or "loss_mean" in mb) else "hp_loss_mean"
        lines.append(
            f"{name:<24} {fmt(win_key):>15} {fmt(turn_key):>15} {fmt(loss_key):>15} {fmt('entropy', top=True):>15}"
        )
    text = "\n".join(lines)
    print(text)
    return text
