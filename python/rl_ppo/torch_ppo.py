"""Optional PyTorch GPU/CPU Masked PPO backend (lazy torch import).

Matches the exact 4-method Adapter contract of ppo.py so any project adapter
can run locally on 32-core NumPy OR on Local CUDA / Google Colab A100/H100 GPU.
"""

from __future__ import annotations

from collections import Counter
import time
from typing import Any, Callable, Dict, List, Optional

import numpy as np

from .ppo import PPOConfig, summarize_episodes


def _import_torch():
    try:
        import torch
        import torch.nn as nn
        return torch, nn
    except ImportError as exc:
        raise RuntimeError(
            "PyTorch is not installed in this Python environment. "
            "Use --backend numpy locally, install PyTorch CUDA locally, "
            "or run `colab-pack` to execute on Google Colab A100/H100 GPU."
        ) from exc


def build_torch_model(obs_dim: int, act_dim: int, hidden: int = 96):
    torch, nn = _import_torch()

    class TorchMaskedPPO(nn.Module):
        def __init__(self):
            super().__init__()
            self.fc1 = nn.Linear(obs_dim, hidden)
            self.fc2 = nn.Linear(hidden, hidden)
            self.pi = nn.Linear(hidden, act_dim)
            self.v = nn.Linear(hidden, 1)
            nn.init.orthogonal_(self.fc1.weight, gain=np.sqrt(2.0))
            nn.init.zeros_(self.fc1.bias)
            nn.init.orthogonal_(self.fc2.weight, gain=np.sqrt(2.0))
            nn.init.zeros_(self.fc2.bias)
            nn.init.orthogonal_(self.pi.weight, gain=0.05)
            nn.init.zeros_(self.pi.bias)
            nn.init.orthogonal_(self.v.weight, gain=0.1)
            nn.init.zeros_(self.v.bias)

        def forward(self, x, mask):
            h = torch.tanh(self.fc1(x))
            h = torch.tanh(self.fc2(h))
            raw_logits = self.pi(h)
            logits = raw_logits.masked_fill(~mask, -1e9)
            probs = torch.softmax(logits, dim=-1)
            val = self.v(h).squeeze(-1)
            return logits, probs, val

    return TorchMaskedPPO()


def train_torch_ppo(
    env_factory: Callable[[int], Any],
    obs_dim: int,
    act_dim: int,
    n_updates: int = 24,
    cfg: Optional[PPOConfig] = None,
    seed: int = 1000,
    device: str = "cuda",
):
    torch, _ = _import_torch()
    cfg = cfg or PPOConfig()
    if device == "cuda" and not torch.cuda.is_available():
        raise RuntimeError("CUDA requested (--backend torch-gpu) but torch.cuda.is_available() is False.")
    dev = torch.device(device)
    if dev.type == "cuda":
        torch.set_float32_matmul_precision("high")

    torch.manual_seed(seed)
    rng = np.random.default_rng(seed)
    model = build_torch_model(obs_dim, act_dim, hidden=cfg.hidden).to(dev)
    opt = torch.optim.Adam(model.parameters(), lr=cfg.lr)

    n_envs = cfg.n_envs
    steps_per_env = max(1, cfg.steps_per_update // n_envs)
    total_steps = steps_per_env * n_envs
    seed_ctr = int(seed)
    envs = [env_factory(seed_ctr + i) for i in range(n_envs)]
    seed_ctr += n_envs

    t_train0 = time.perf_counter()
    log_every = max(1, n_updates // 4) if n_updates >= 20 else 0

    for u_idx in range(n_updates):
        obs_buf = np.zeros((total_steps, obs_dim), dtype=np.float32)
        mask_buf = np.zeros((total_steps, act_dim), dtype=np.bool_)
        act_buf = np.zeros(total_steps, dtype=np.int64)
        logp_buf = np.zeros(total_steps, dtype=np.float32)
        val_buf = np.zeros(total_steps, dtype=np.float32)
        rew_buf = np.zeros(total_steps, dtype=np.float32)
        done_buf = np.zeros(total_steps, dtype=np.float32)

        idx = 0
        with torch.no_grad():
            for _ in range(steps_per_env):
                ob_np = np.stack([e.obs() for e in envs])
                mk_np = np.stack([e.action_mask() for e in envs])
                ob_t = torch.from_numpy(ob_np).to(dev)
                mk_t = torch.from_numpy(mk_np).to(dev)
                _, probs_t, val_t = model(ob_t, mk_t)
                probs = probs_t.cpu().numpy()
                val = val_t.cpu().numpy()

                cdf = np.cumsum(probs, axis=-1)
                u = rng.random(n_envs)[:, None]
                acts = np.clip((cdf < u).sum(axis=-1), 0, act_dim - 1)
                logp = np.log(np.maximum(probs[np.arange(n_envs), acts], 1e-12))

                for i, e in enumerate(envs):
                    rew, done = e.step(int(acts[i]))
                    obs_buf[idx] = ob_np[i]
                    mask_buf[idx] = mk_np[i]
                    act_buf[idx] = acts[i]
                    logp_buf[idx] = logp[i]
                    val_buf[idx] = val[i]
                    rew_buf[idx] = rew
                    done_buf[idx] = float(done)
                    idx += 1
                    if done:
                        envs[i] = env_factory(seed_ctr)
                        seed_ctr += 1

            last_ob = torch.from_numpy(np.stack([e.obs() for e in envs])).to(dev)
            last_mk = torch.from_numpy(np.stack([e.action_mask() for e in envs])).to(dev)
            _, _, last_val_t = model(last_ob, last_mk)
            last_val = last_val_t.cpu().numpy()

        adv_buf = np.zeros(total_steps, dtype=np.float32)
        ret_buf = np.zeros(total_steps, dtype=np.float32)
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

        obs_all = torch.from_numpy(obs_buf).to(dev)
        mask_all = torch.from_numpy(mask_buf).to(dev)
        act_all = torch.from_numpy(act_buf).to(dev)
        logp_all = torch.from_numpy(logp_buf).to(dev)
        adv_all = torch.from_numpy(adv_buf).to(dev)
        ret_all = torch.from_numpy(ret_buf).to(dev)

        for _ in range(cfg.epochs):
            perm = torch.randperm(total_steps, device=dev)
            for st in range(0, total_steps, cfg.minibatch_size):
                mb = perm[st : st + cfg.minibatch_size]
                _, probs, val = model(obs_all[mb], mask_all[mb])
                p_act = probs.gather(-1, act_all[mb].unsqueeze(-1)).squeeze(-1).clamp_min(1e-12)
                logp = torch.log(p_act)
                ratio = torch.exp((logp - logp_all[mb]).clamp(-10.0, 10.0))
                surr1 = ratio * adv_all[mb]
                surr2 = ratio.clamp(1.0 - cfg.clip_eps, 1.0 + cfg.clip_eps) * adv_all[mb]
                pi_loss = -torch.min(surr1, surr2).mean()
                v_loss = ((val - ret_all[mb]) ** 2).mean()
                safe_lp = torch.where(mask_all[mb], torch.log(probs.clamp_min(1e-12)), torch.zeros_like(probs))
                ent = -(probs * safe_lp).sum(dim=-1).mean()
                loss = pi_loss + cfg.vf_coef * v_loss - cfg.ent_coef * ent

                opt.zero_grad(set_to_none=True)
                loss.backward()
                torch.nn.utils.clip_grad_norm_(model.parameters(), cfg.max_grad_norm)
                opt.step()

        if log_every and (((u_idx + 1) % log_every == 0) or (u_idx + 1 == n_updates)):
            print(
                f"    [train] update {u_idx + 1}/{n_updates} ({time.perf_counter() - t_train0:.1f}s)",
                flush=True,
            )

    return model


def eval_torch_policy(
    model,
    env_factory: Callable[[int], Any],
    n_episodes: int = 200,
    seed_base: int = 60000,
    batch_size: int = 100,
    device: str = "cuda",
) -> Dict[str, Any]:
    torch, _ = _import_torch()
    dev = torch.device(device)
    model.eval()
    rows: List[Dict[str, Any]] = []
    entropies: List[float] = []
    actions = Counter()

    with torch.no_grad():
        for base in range(0, n_episodes, batch_size):
            cur = min(batch_size, n_episodes - base)
            envs = [env_factory(seed_base + base + i) for i in range(cur)]
            active = list(range(cur))
            while active:
                ob_np = np.stack([envs[i].obs() for i in active])
                mk_np = np.stack([envs[i].action_mask() for i in active])
                _, probs_t, _ = model(torch.from_numpy(ob_np).to(dev), torch.from_numpy(mk_np).to(dev))
                probs = probs_t.cpu().numpy()

                n_legal = mk_np.sum(axis=1)
                safe_lp = np.where(mk_np, np.log(np.maximum(probs, 1e-12)), 0.0)
                ent = -(probs * safe_lp).sum(axis=-1)
                for k, nl in enumerate(n_legal):
                    if nl > 1:
                        entropies.append(float(ent[k]))

                acts = np.where(mk_np, probs, -1.0).argmax(axis=-1)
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
