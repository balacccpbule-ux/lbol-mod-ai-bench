#!/usr/bin/env python3
"""Drive one new NativeAdventure worker with the repo's MaskedPPO and train on its actual outcome."""

import argparse
import csv
import hashlib
import json
import os
import re
import time
import zlib
from pathlib import Path

for variable in ("OMP_NUM_THREADS", "MKL_NUM_THREADS", "OPENBLAS_NUM_THREADS", "BLIS_NUM_THREADS"):
    os.environ[variable] = "1"

import numpy as np

import desk_step
from rl_ppo.ppo import MaskedPPO

# Fixed network dimensions, variable legal mask. No pruning/remapping of game option IDs.
OBS, SLOTS = 1024, 4096


def encode(header, options):
    ticket, category, act, floor, board = header.split("\t", 4)
    if not re.fullmatch(r"\d+-[AB]-\d+", ticket):
        raise ValueError("malformed ticket")
    n = len(options)
    if not 2 <= n <= SLOTS or [i for i, _ in options] != list(range(n)):
        raise ValueError("unsupported action count or non-contiguous option IDs")
    obs = np.zeros(OBS, dtype=np.float32)
    obs[:3] = int(act) / 4, int(floor) / 16, np.log1p(n) / np.log1p(SLOTS)
    for index, pattern in enumerate((r"HP=(\d+)", r"HP=\d+/(\d+)", r"P=(\d+)", r"\bT(\d+)"), 3):
        match = re.search(pattern, board)
        if match:
            obs[index] = min(2., int(match[1]) / (10 if index == 6 else 100))

    def add(token):
        code = zlib.crc32(token.encode("utf-8"))
        obs[8 + code % (OBS - 8)] += 1 if code & (1 << 31) else -1

    add(category)
    for token in board.split():
        add(token)
    for i, label in options:
        # Never feed the heuristic's score to the policy.
        for token in label.split("评分=")[0].split()[:8]:
            add(f"{i}/{token}")
    obs[8:] = np.tanh(obs[8:])
    return obs, np.arange(SLOTS) < n


def verify_menus(run, log, picks, prompts, seat):
    lines = (run / "menus.tsv").read_text(encoding="utf-8-sig").splitlines()
    tables = [r for r in log if r["kind"] == "table"]
    answers = [r for r in log if r["kind"] == "coach"]
    if not prompts or len(prompts) != len(picks) or len(lines) != len(tables):
        raise ValueError("incomplete menu trace")
    n = 0
    for step, (line, row) in enumerate(zip(lines, tables), 1):
        fields = line.split("\t")
        ticket = f"{seat}-{step}"
        if len(fields) < 8 or fields[0] != ticket or row["name"] != ticket:
            raise ValueError(f"missing or reordered menu {ticket}")
        _, category, act, floor, board, chosen, prior, *labels = fields
        pick = int(chosen)
        if not (0 <= pick < len(labels) and 0 <= int(prior) < len(labels)):
            raise ValueError(f"invalid choice {ticket}")
        mode = "auto" if len(labels) == 1 else "manual"
        detail = f"{category} {mode} {chosen}/{prior} {labels[pick]}"
        if (row["act"], row["floor"], row["more"], row["detail"]) != (act, floor, board, detail):
            raise ValueError(f"native action mismatch {ticket}")
        if len(labels) == 1:
            continue
        if (n >= len(prompts) or picks[n] != (ticket, pick)
                or prompts[n] != ("\t".join(fields[:5]), list(enumerate(labels)))
                or answers[n]["detail"] != f"{pick} {labels[pick]}"):
            raise ValueError(f"changed observation, options or action {ticket}")
        n += 1
    if n != len(picks):
        raise ValueError("unmatched policy decisions")
    return len(lines)


def terminal(run, picks, prompts):
    """Accept only a complete, matching native episode with every manual action accounted for."""
    result = (run.parents[1] / "runtime-result.txt").read_text(encoding="utf-8-sig")
    if not result.startswith("PASS:"):
        raise ValueError("native worker failed, refusing to update")
    seed, kit = (run / "plan.txt").read_text(encoding="utf-8-sig").split()
    row = (run / "progress.tsv").read_text(encoding="utf-8-sig").strip().split("\t")
    if len(row) != 10 or row[:2] != [seed, kit] or row[4] not in ("TrueEnd", "NormalEnd", "Failure"):
        raise ValueError("missing or mismatched terminal status")
    with (run / f"{seed}-{kit}.tsv").open(encoding="utf-8-sig", newline="") as fp:
        log = list(csv.DictReader(fp, delimiter="\t", quoting=csv.QUOTE_NONE))
    fights = [r for r in log if r["kind"] in ("won", "lost")]
    end = log[-1]
    if (end["kind"] != "end" or [end[k] for k in ("seed", "kit", "act", "floor", "name")] != row[:5]
            or end["hp"] != row[9] or not fights or len(fights) != int(row[6])
            or (fights[-1]["kind"] == "lost") != (row[4] == "Failure")):
        raise ValueError("native battle/terminal mismatch")
    actual = [(r["name"], int(r["detail"].split()[0])) for r in log if r["kind"] == "coach"]
    if not picks or picks != actual:
        raise ValueError("policy and native actions diverged")
    steps = verify_menus(run, log, picks, prompts, f"{seed}-{kit}")
    return row[4], fights, steps


def update(policy, trace, status, fights):
    """Single-episode PPO. A small progress reward and an explicit terminal bonus."""
    bonus = PROTOCOL["terminal"][status]
    bonus += PROTOCOL["per_win"] * sum(b["kind"] == "won" for b in fights)
    x, legal, actions, old_logp, values = map(np.asarray, zip(*trace))
    # Collect with a frozen policy, then estimate advantages backwards from terminal.
    advantages = np.zeros(len(trace), dtype=np.float32)
    next_value = gae = 0.0
    for i in reversed(range(len(trace))):
        reward = bonus if i == len(trace) - 1 else 0.0
        delta = reward + PROTOCOL["gamma"] * next_value - values[i]
        gae = delta + PROTOCOL["gamma"] * PROTOCOL["lambda"] * gae
        advantages[i] = gae
        next_value = values[i]
    returns = advantages + values
    if advantages.std() > 1e-6:
        advantages = (advantages - advantages.mean()) / advantages.std()
    size = PROTOCOL["minibatch"]
    for _ in range(PROTOCOL["epochs"]):
        indices = policy.rng.permutation(len(trace))
        for start in range(0, len(indices), size):
            idx = indices[start:start + size]
            _, grads = policy.loss_and_grads(x[idx], legal[idx], actions[idx], old_logp[idx],
                                             advantages[idx], returns[idx])
            if not all(np.isfinite(g).all() for g in grads.values()):
                raise ValueError("nonfinite gradients")
            policy.step_adam(grads)
    return bonus


def drive(worker, policy, timeout, evaluate=False):
    run = desk_step.find_run_dir(worker, worker.name)
    desk = run / "desk"
    meta = json.loads((worker / "process.json").read_text(encoding="utf-8-sig"))
    if any(desk.glob("*.answer")) or (worker / "out/runtime-result.txt").exists():
        raise ValueError("attach only to a fresh, unanswered worker")
    trace, picks, prompts = [], [], []
    last = 0
    deadline = time.monotonic() + timeout
    while not (worker / "out/runtime-result.txt").exists():
        if time.monotonic() > deadline or not desk_step.pid_alive(int(meta["pid"])):
            raise TimeoutError("worker exited or no new prompt")
        pending = [p for p in desk.glob("*.ask") if desk_step.parse_step(p) > last]
        if not pending:
            time.sleep(0.05)
            continue
        if len(pending) != 1:
            raise ValueError("expected exactly one pending prompt")
        ask = pending[0]
        header, options = desk_step.read_ask(ask)
        if not header.startswith(ask.stem + "\t") or ask.with_suffix(".answer").exists():
            raise ValueError("ticket mismatch or second driver")
        obs, mask = encode(header, options)
        probs, val, _ = policy.forward(obs[None], mask[None])
        weights = probs[0, :len(options)].astype(np.float64)
        weights /= weights.sum()
        pick = int(weights.argmax() if evaluate else policy.rng.choice(len(options), p=weights))
        desk_step.submit_answer(worker, desk, ask.stem, pick, "MaskedPPO", "native_ppo.jsonl")
        picks.append((ask.stem, pick))
        prompts.append((header, options))
        trace.append((obs, mask, pick, np.log(weights[pick]), val[0]))
        last = desk_step.parse_step(ask)
        deadline = time.monotonic() + timeout
    status, fights, steps = terminal(run, picks, prompts)
    reward = None if evaluate else update(policy, trace, status, fights)
    return dict(status=status, battles=len(fights), choices=len(picks), reward=reward, menu_steps=steps)


PROTOCOL = {
    "format": 1, "encoding": "crc32-slot-utf8-v1", "mask": "contiguous-zero-based-v1",
    "normalization": "fixed-hp100-power100-turn10-tanh", "obs": OBS, "slots": SLOTS,
    "hidden": 64, "lr": 0.0006, "gamma": 0.997, "lambda": 0.97, "epochs": 3,
    "minibatch": 64, "clip": 0.2, "entropy": 0.015, "value_coef": 0.5, "max_grad_norm": 0.5,
    "terminal": {"TrueEnd": 1., "NormalEnd": .5, "Failure": -1.}, "per_win": .02,
    "difficulty": "Lunatic-127", "numpy": np.__version__,
}


def fingerprint():
    source = Path(__file__).resolve()
    return {f.name: hashlib.sha256(f.read_bytes().replace(b"\r\n", b"\n")).hexdigest()
            for f in (source, source.parent / "rl_ppo/ppo.py", source.parent / "desk_step.py")}


def fresh(seed):
    net = MaskedPPO(OBS, SLOTS, hidden=PROTOCOL["hidden"], lr=PROTOCOL["lr"], seed=seed)
    return net, dict(protocol=PROTOCOL, code=fingerprint(), policy_seed=seed, episodes=0,
                     decisions=0, menu_steps=0, trained_map_seeds=[])


def save_checkpoint(path, net, state):
    """Atomically replace the whole state. No pickle or Python object arrays."""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".partial")
    meta = dict(state, rng=net.rng.bit_generator.state, adam_step=net.t)
    arrays = {f"{name}.{key}": value for name in ("params", "m", "v")
              for key, value in getattr(net, name).items()}
    if not all(np.isfinite(x).all() for x in arrays.values()):
        raise ValueError("nonfinite checkpoint")
    with tmp.open("wb") as stream:
        np.savez(stream, meta=json.dumps(meta, sort_keys=True), **arrays)
    os.replace(tmp, path)


def load_checkpoint(path):
    with np.load(path, allow_pickle=False) as data:
        state = json.loads(data["meta"].item())
        if state["protocol"] != PROTOCOL or state["code"] != fingerprint():
            raise ValueError("checkpoint encoding, implementation or NumPy version changed")
        net, _ = fresh(state["policy_seed"])
        for name in ("params", "m", "v"):
            for key, expected in getattr(net, name).items():
                x = data[f"{name}.{key}"]
                if x.shape != expected.shape or x.dtype not in (np.float32, np.float64) or not np.isfinite(x).all():
                    raise ValueError(f"invalid tensor {name}.{key}")
                getattr(net, name)[key] = x.copy()
        net.rng.bit_generator.state = state.pop("rng")
        net.t = state.pop("adam_step")
    return net, state


def validate_split(seed, state, evaluate):
    # Map seeds are grouped across all kits, characters, outcomes and continuations.
    known = set(range(270000, 270009)) | {270099, 615743}
    if evaluate and (seed in known or seed in state["trained_map_seeds"]):
        raise ValueError("use a held-out map seed for evaluation")



def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("worker", type=Path, help="Fresh runsRoot/WorkerId directory")
    ap.add_argument("--weights", type=Path, required=True, help="Single-writer .npz checkpoint")
    ap.add_argument("--seed", type=int, default=42, help="Initial policy RNG seed; resume restores the RNG")
    ap.add_argument("--timeout", type=float, default=350)
    ap.add_argument("--check-only", action="store_true", help="Validate before the game process starts")
    ap.add_argument("--eval", action="store_true", help="Greedy evaluation on a held-out map seed")
    args = ap.parse_args()
    worker = args.worker.resolve()
    plan = (desk_step.find_run_dir(worker, worker.name) / "plan.txt").read_text(encoding="utf-8-sig")
    map_seed, kit = plan.split()
    map_seed = int(map_seed)
    manifest = json.loads((worker / "bench-manifest.json").read_text(encoding="utf-8-sig"))
    if args.weights.exists():
        policy, state = load_checkpoint(args.weights)
        if state["environment"] != manifest:
            ap.error("environment changed; use a matching game build, profile and plugins")
    elif args.eval:
        ap.error("--eval requires an existing checkpoint")
    else:
        policy, state = fresh(args.seed)
        state["environment"] = manifest
    validate_split(map_seed, state, args.eval)
    initial = args.weights.with_suffix(".initial.npz")
    if not args.weights.exists() and initial.exists():
        ap.error("initial snapshot already exists; restore it or choose another checkpoint")
    if args.check_only:
        return
    meta = json.loads((worker / "process.json").read_text(encoding="utf-8-sig"))
    if (map_seed, kit) != (int(meta["seed"]), meta["kit"]):
        ap.error("worker plan mismatch")
    if not args.eval and not args.weights.exists():
        save_checkpoint(initial, policy, state)
    result = drive(worker, policy, args.timeout, args.eval)
    if not args.eval:
        state["episodes"] += 1
        state["decisions"] += result["choices"]
        state["menu_steps"] += result["menu_steps"]
        state["trained_map_seeds"].append(map_seed)
        save_checkpoint(args.weights, policy, state)
    result.update(seed=map_seed, kit=meta["kit"], mode="eval" if args.eval else "train",
                  episodes=state["episodes"], adam_step=policy.t,
                  checkpoint_sha256=hashlib.sha256(args.weights.read_bytes()).hexdigest())
    (worker / "native-episode.json").write_text(json.dumps(result, indent=2), encoding="utf-8")
    print(json.dumps(result))


if __name__ == "__main__":
    main()
