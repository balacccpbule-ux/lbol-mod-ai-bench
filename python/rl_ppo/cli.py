"""CLI entry point for .\\tools\\rl_ppo."""

from __future__ import annotations

import argparse
import json
import os
import sys
import time
from typing import Any, Dict

from .fullrun import format_fullrun_report
from .gpu import gpu_doctor, log_quota_result, pack_colab_script, set_quota_balance, show_quota_ledger
from .ppo import (
    PPOConfig,
    compare_reports,
    eval_policy,
    load_adapter,
    run_gradcheck,
    run_jobs,
    train_ppo,
)
from .selftest_env import ACT_DIM, OBS_DIM, ToyArenaEnv, self_check as toy_self_check


def _resolve_backend(requested: str) -> str:
    if requested != "auto":
        return requested
    try:
        import torch  # type: ignore

        if torch.cuda.is_available():
            return "torch-gpu"
    except Exception:
        pass
    return "numpy"


def _print_summary_table(report: Dict[str, Any]):
    print(f"\n=== RL-PPO Report (backend={report['backend']}, total={report['total_elapsed_sec']}s) ===")
    print(f"{'Scenario':<24} {'Win%':>8} {'Turn(mean)':>11} {'Loss(mean)':>11} {'Entropy':>9} {'Time':>7}")
    print("-" * 76)
    for name, s in report.get("scenarios", {}).items():
        m = s.get("metrics", {})
        win = m.get("won_pct", m.get("win_pct", "-"))
        turn = m.get("turn_mean", m.get("turns_mean", "-"))
        loss = m.get("loss_mean", m.get("hp_loss_mean", "-"))
        ent = s.get("entropy", "-")
        el = s.get("elapsed_sec", "-")
        w_s = f"{win:7.1f}%" if isinstance(win, (int, float)) else f"{win:>8}"
        t_s = f"{turn:11.2f}" if isinstance(turn, (int, float)) else f"{turn:>11}"
        l_s = f"{loss:11.2f}" if isinstance(loss, (int, float)) else f"{loss:>11}"
        e_s = f"{ent:9.3f}" if isinstance(ent, (int, float)) else f"{ent:>9}"
        s_s = f"{el:6.1f}s" if isinstance(el, (int, float)) else f"{el:>7}"
        print(f"{name:<24} {w_s} {t_s} {l_s} {e_s} {s_s}")


def cmd_doctor(_args):
    print(json.dumps(gpu_doctor(), indent=2, ensure_ascii=False))


def cmd_gradcheck(_args):
    run_gradcheck(verbose=True)


def cmd_selftest(args):
    t0 = time.perf_counter()
    err = run_gradcheck(verbose=True)
    toy_self_check()
    rand_res = eval_policy(None, lambda s: ToyArenaEnv(s), n_episodes=150, seed_base=50000)
    ppo = train_ppo(
        lambda s: ToyArenaEnv(s),
        OBS_DIM,
        ACT_DIM,
        n_updates=14,
        cfg=PPOConfig(hidden=48, lr=2e-3, n_envs=16, steps_per_update=512, epochs=3, minibatch_size=128),
        seed=42,
    )
    ppo_res = eval_policy(ppo, lambda s: ToyArenaEnv(s), n_episodes=150, seed_base=60000)
    rand_win = rand_res["metrics"].get("won_pct", 0.0)
    ppo_win = ppo_res["metrics"].get("won_pct", 0.0)
    print(f"SELFTEST Random={rand_win:.1f}% vs MaskedPPO={ppo_win:.1f}% (elapsed={time.perf_counter()-t0:.2f}s)")
    if ppo_win < 80.0 or ppo_win < rand_win + 20.0:
        raise SystemExit(f"SELFTEST FAILED: ppo_win={ppo_win}%, rand_win={rand_win}%")
    report = {
        "adapter": "builtin:ToyArenaEnv",
        "backend": "numpy",
        "gradcheck_max_rel_err": err,
        "total_elapsed_sec": round(time.perf_counter() - t0, 2),
        "scenarios": {"ToyArena_Random": rand_res, "ToyArena_PPO": ppo_res},
    }
    if args.out:
        os.makedirs(os.path.dirname(os.path.abspath(args.out)), exist_ok=True)
        with open(args.out, "w", encoding="utf-8") as fh:
            json.dump(report, fh, indent=2, ensure_ascii=False)
    print("SELFTEST PASS")


def cmd_run(args):
    rules_cfg = json.loads(args.config_json) if args.config_json else {}
    adapter = load_adapter(args.adapter)
    if hasattr(adapter, "self_check") and callable(adapter.self_check):
        adapter.self_check(rules_cfg)
    jobs = adapter.get_jobs(args.suite, rules_cfg)
    if args.updates is not None:
        for j in jobs:
            j["n_updates"] = args.updates
    if args.n_eval is not None:
        for j in jobs:
            j["n_eval"] = args.n_eval
    backend = _resolve_backend(args.backend)
    report = run_jobs(
        adapter_path=args.adapter,
        jobs=jobs,
        rules_cfg=rules_cfg,
        ppo_cfg=PPOConfig(
            hidden=args.hidden,
            lr=args.lr,
            n_envs=args.n_envs,
            steps_per_update=args.steps_per_update,
            epochs=args.epochs,
            minibatch_size=args.minibatch_size,
            ent_coef=args.ent_coef,
            gamma=args.gamma,
        ),
        backend=backend,
        max_workers=args.workers,
        save_policy_dir=args.save_policy_dir,
    )
    _print_summary_table(report)
    if args.out:
        os.makedirs(os.path.dirname(os.path.abspath(args.out)), exist_ok=True)
        with open(args.out, "w", encoding="utf-8") as fh:
            json.dump(report, fh, indent=2, ensure_ascii=False)
        print(f"REPORT_SAVED={os.path.abspath(args.out)}")


def cmd_compare(args):
    compare_reports(args.baseline, args.candidate)


def cmd_colab_pack(args):
    rules_cfg = json.loads(args.config_json) if args.config_json else {}
    pack_colab_script(
        adapter_path=args.adapter,
        suite=args.suite,
        rules_cfg=rules_cfg,
        updates=args.updates,
        eval_episodes=args.n_eval,
        backend=args.backend,
        out_path=args.out,
        auto_unassign=not args.no_auto_unassign,
        hidden=args.hidden,
        steps_per_update=args.steps_per_update,
    )
    print(f"COLAB_SCRIPT_PACKED={os.path.abspath(args.out)}")
    print(f"AUTO_UNASSIGN={'OFF' if args.no_auto_unassign else 'ON (calls google.colab.runtime.unassign() after flushing results)'}")
    print("Next steps (Google Colab GPU via colab-mcp):")
    print("  1. Call open_colab_browser_connection and switch Colab Runtime -> A100 / H100 / L4 GPU.")
    print("  2. Paste/run the generated script; results print between RL_PPO_RESULT_JSON_BEGIN/END and GPU auto-disconnects on finish.")
    print("  3. Save result JSON locally and run `quota --log-result <json>` to track estimated CU; verify exact balance in Colab UI -> View resources.")


def cmd_quota(args):
    ledger = args.ledger or None
    if args.set_balance is not None:
        out = set_quota_balance(args.set_balance, ledger_path=ledger, note=args.note)
    elif args.log_result:
        out = log_quota_result(args.log_result, ledger_path=ledger)
    else:
        out = show_quota_ledger(ledger_path=ledger)
    print(json.dumps(out, indent=2, ensure_ascii=False))


def cmd_fullrun_report(args):
    with open(args.report_json, "r", encoding="utf-8") as fh:
        rep = json.load(fh)
    md = format_fullrun_report(rep)
    print(md)
    if args.out_md:
        os.makedirs(os.path.dirname(os.path.abspath(args.out_md)), exist_ok=True)
        with open(args.out_md, "w", encoding="utf-8") as fh:
            fh.write(md)
        print(f"FULLRUN_MD_SAVED={os.path.abspath(args.out_md)}")


def main(argv=None):
    ap = argparse.ArgumentParser(prog="rl-ppo", description="Shared Masked PPO RL & GPU workflow CLI")
    sub = ap.add_subparsers(dest="cmd", required=True)

    p_doc = sub.add_parser("doctor", aliases=["gpu-doctor"], help="Inspect local CPU/GPU, PyTorch, and colab-mcp")
    p_doc.set_defaults(func=cmd_doctor)

    p_gc = sub.add_parser("gradcheck", help="Run analytical vs finite-difference PPO gradient check")
    p_gc.set_defaults(func=cmd_gradcheck)

    p_st = sub.add_parser("selftest", help="Run built-in synthetic masked-action PPO selftest")
    p_st.add_argument("--out", default="", help="Optional JSON report path")
    p_st.set_defaults(func=cmd_selftest)

    p_run = sub.add_parser("run", help="Train and evaluate Masked PPO on a project adapter")
    p_run.add_argument("--adapter", required=True, help="Path to project adapter .py file")
    p_run.add_argument("--suite", default="default", help="Suite name passed to adapter.get_jobs()")
    p_run.add_argument("--config-json", default="", help="JSON string passed as rules_cfg")
    p_run.add_argument("--updates", type=int, default=None, help="Override PPO updates per scenario")
    p_run.add_argument("--eval", dest="n_eval", type=int, default=None, help="Override eval episodes per scenario")
    p_run.add_argument("--workers", type=int, default=None, help="Max CPU worker processes")
    p_run.add_argument("--hidden", type=int, default=96, help="MLP hidden width")
    p_run.add_argument("--n-envs", type=int, default=32, help="Parallel envs per rollout")
    p_run.add_argument("--steps-per-update", type=int, default=2048, help="Rollout steps per PPO update")
    p_run.add_argument("--epochs", type=int, default=3, help="PPO optimization epochs per update")
    p_run.add_argument("--minibatch-size", type=int, default=512, help="PPO minibatch size")
    p_run.add_argument("--ent-coef", type=float, default=0.015, help="Entropy bonus coefficient")
    p_run.add_argument("--gamma", type=float, default=0.99, help="Discount factor gamma")
    p_run.add_argument("--lr", type=float, default=6e-4, help="Adam learning rate")
    p_run.add_argument("--backend", default="auto", choices=["auto", "numpy", "torch-cpu", "torch-gpu"])
    p_run.add_argument("--save-policy-dir", default="", help="Optional directory to export trained .policy.json weights")
    p_run.add_argument("--out", default="", help="Output JSON report path")
    p_run.set_defaults(func=cmd_run)

    p_cmp = sub.add_parser("compare", help="Compare two RL-PPO JSON reports side-by-side")
    p_cmp.add_argument("baseline", help="Baseline JSON report")
    p_cmp.add_argument("candidate", help="Candidate JSON report")
    p_cmp.set_defaults(func=cmd_compare)

    p_cp = sub.add_parser("colab-pack", help="Pack adapter + engine into a single Colab GPU script")
    p_cp.add_argument("--adapter", required=True, help="Path to project adapter .py file")
    p_cp.add_argument("--suite", default="default")
    p_cp.add_argument("--config-json", default="")
    p_cp.add_argument("--updates", type=int, default=None)
    p_cp.add_argument("--eval", dest="n_eval", type=int, default=None)
    p_cp.add_argument("--backend", default="torch-gpu", choices=["torch-gpu", "torch-cpu", "numpy", "auto"])
    p_cp.add_argument("--hidden", type=int, default=96, help="MLP hidden width")
    p_cp.add_argument("--steps-per-update", type=int, default=2048, help="Rollout steps per PPO update")
    p_cp.add_argument("--no-auto-unassign", action="store_true", help="Keep Colab runtime alive after script finishes (default auto-releases GPU)")
    p_cp.add_argument("--out", required=True, help="Output standalone .py script path")
    p_cp.set_defaults(func=cmd_colab_pack)

    p_fr = sub.add_parser("fullrun-report", help="Render SpireLogs-style Act clear curve & per-card pick winrate report")
    p_fr.add_argument("report_json", help="Full-Run JSON report produced by `run` or Colab")
    p_fr.add_argument("--out-md", default="", help="Optional Markdown output file")
    p_fr.set_defaults(func=cmd_fullrun_report)

    p_q = sub.add_parser("quota", help="Track local Colab Compute Unit estimates and calibrate from Colab UI")
    p_q.add_argument("--ledger", default="", help="Optional ledger JSON path (default .\\runs\\colab_cu_ledger.json)")
    p_q.add_argument("--set-balance", type=float, default=None, help="Calibrate exact remaining CU observed in Colab UI")
    p_q.add_argument("--note", default="", help="Optional calibration note")
    p_q.add_argument("--log-result", default="", help="Deduct estimated CU from a finished Colab result JSON")
    p_q.set_defaults(func=cmd_quota)

    args = ap.parse_args(argv)
    args.func(args)


if __name__ == "__main__":
    main()
