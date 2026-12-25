"""Read-only GPU / Colab-MCP environment probe, quota ledger, and standalone Colab script packer."""

from __future__ import annotations

import ast
import datetime
import json
import os
import shutil
import subprocess
import sys
from typing import Any, Dict, Optional

import numpy as np

# Reference Colab Compute Unit (CU/hour) rates for estimation only (actual billing is set by Google Colab).
COLAB_CU_RATES_PER_HOUR = (
    ("H100", 14.85),
    ("A100", 11.77),
    ("V100", 5.36),
    ("L4", 4.82),
    ("T4", 1.96),
)


def default_ledger_path() -> str:
    shared_root = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
    return os.path.join(shared_root, "runs", "colab_cu_ledger.json")


def estimate_colab_cu(gpu_name: str, elapsed_sec: float) -> Dict[str, Any]:
    name = (gpu_name or "").strip()
    upper = name.upper()
    rate = 0.0
    matched = "CPU/None"
    for key, r in COLAB_CU_RATES_PER_HOUR:
        if key in upper:
            rate = r
            matched = key
            break
    used = round(max(0.0, float(elapsed_sec)) / 3600.0 * rate, 4)
    return {
        "gpu_name": name or "None",
        "gpu_tier": matched,
        "elapsed_sec": round(float(elapsed_sec), 2),
        "rate_cu_per_hr_est": rate,
        "estimated_cu_used": used,
        "is_estimate": True,
        "exact_balance_url": "https://colab.research.google.com/ (Runtime -> View resources)",
    }


def _now_iso() -> str:
    return datetime.datetime.now().isoformat(timespec="seconds")


def load_quota_ledger(ledger_path: Optional[str] = None) -> Dict[str, Any]:
    path = os.path.abspath(ledger_path or default_ledger_path())
    if os.path.isfile(path):
        with open(path, "r", encoding="utf-8") as fh:
            data = json.load(fh)
        if isinstance(data, dict):
            return data
    return {
        "calibrated_balance_cu": None,
        "calibrated_at": None,
        "calibration_note": "",
        "estimated_used_since_calibration_cu": 0.0,
        "estimated_remaining_cu": None,
        "history": [],
        "exact_balance_guide": "Google Colab exposes no public Python billing API; check exact remaining CU in Colab UI -> Runtime -> View resources, then run `tool.ps1 rl-ppo -ToolArgs @('quota','--set-balance','<CU>')`.",
    }


def _save_quota_ledger(data: Dict[str, Any], ledger_path: Optional[str] = None) -> str:
    path = os.path.abspath(ledger_path or default_ledger_path())
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as fh:
        json.dump(data, fh, indent=2, ensure_ascii=False)
    return path


def set_quota_balance(balance_cu: float, ledger_path: Optional[str] = None, note: str = "") -> Dict[str, Any]:
    data = load_quota_ledger(ledger_path)
    bal = round(float(balance_cu), 3)
    data["calibrated_balance_cu"] = bal
    data["calibrated_at"] = _now_iso()
    data["calibration_note"] = note
    data["estimated_used_since_calibration_cu"] = 0.0
    data["estimated_remaining_cu"] = bal
    saved = _save_quota_ledger(data, ledger_path)
    return {"ledger_path": saved, **data}


def log_quota_result(result_json_path: str, ledger_path: Optional[str] = None) -> Dict[str, Any]:
    abs_res = os.path.abspath(result_json_path)
    with open(abs_res, "r", encoding="utf-8") as fh:
        res = json.load(fh)
    tel = res.get("gpu_telemetry") or estimate_colab_cu("None", float(res.get("total_elapsed_sec", 0.0)))
    used = round(float(tel.get("estimated_cu_used", 0.0)), 4)

    data = load_quota_ledger(ledger_path)
    data["estimated_used_since_calibration_cu"] = round(
        float(data.get("estimated_used_since_calibration_cu", 0.0)) + used, 4
    )
    if data.get("calibrated_balance_cu") is not None:
        rem = max(0.0, round(float(data["calibrated_balance_cu"]) - data["estimated_used_since_calibration_cu"], 4))
        data["estimated_remaining_cu"] = rem
        if rem < 15.0:
            data["low_balance_warning"] = f"Estimated remaining balance ({rem} CU) is below 15 CU; verify exact balance in Colab UI -> View resources."
        else:
            data.pop("low_balance_warning", None)

    hist = list(data.get("history", []))
    hist.append(
        {
            "logged_at": _now_iso(),
            "result_file": os.path.basename(abs_res),
            "adapter": res.get("adapter"),
            "backend": res.get("backend"),
            "gpu_name": tel.get("gpu_name", "None"),
            "elapsed_sec": tel.get("elapsed_sec", res.get("total_elapsed_sec", 0.0)),
            "estimated_cu_used": used,
        }
    )
    data["history"] = hist[-50:]
    saved = _save_quota_ledger(data, ledger_path)
    return {"ledger_path": saved, **data}


def show_quota_ledger(ledger_path: Optional[str] = None) -> Dict[str, Any]:
    path = os.path.abspath(ledger_path or default_ledger_path())
    data = load_quota_ledger(path)
    return {"ledger_path": path, **data}


def _probe_nvidia_smi() -> Dict[str, Any]:
    exe = shutil.which("nvidia-smi")
    if not exe:
        return {"available": False, "gpus": []}
    try:
        proc = subprocess.run(
            [exe, "--query-gpu=name,memory.total,driver_version", "--format=csv,noheader"],
            capture_output=True,
            text=True,
            timeout=5,
            check=False,
        )
        if proc.returncode != 0:
            return {"available": False, "gpus": [], "error": proc.stderr.strip()}
        gpus = []
        for line in proc.stdout.splitlines():
            parts = [p.strip() for p in line.split(",")]
            if len(parts) >= 3:
                gpus.append({"name": parts[0], "memory": parts[1], "driver": parts[2]})
        return {"available": len(gpus) > 0, "gpus": gpus}
    except Exception as exc:
        return {"available": False, "gpus": [], "error": str(exc)}


def _probe_torch() -> Dict[str, Any]:
    try:
        import torch  # type: ignore

        cuda_ok = bool(torch.cuda.is_available())
        dev_name = torch.cuda.get_device_name(0) if cuda_ok else None
        bf16_ok = bool(cuda_ok and torch.cuda.is_bf16_supported())
        return {
            "installed": True,
            "version": str(torch.__version__),
            "cuda_available": cuda_ok,
            "device_name": dev_name,
            "bf16_supported": bf16_ok,
        }
    except Exception:
        return {
            "installed": False,
            "version": None,
            "cuda_available": False,
            "device_name": None,
            "bf16_supported": False,
        }


def _probe_colab_mcp() -> Dict[str, Any]:
    home = os.path.expanduser("~")
    candidates = [
        os.path.join(home, ".local", "colab-mcp-venv", "Scripts", "colab-mcp.exe"),
        os.path.join(home, ".local", "colab-mcp-venv", "bin", "colab-mcp"),
    ]
    bridge_path = next((p for p in candidates if os.path.isfile(p)), None) or shutil.which("colab-mcp")
    uvx_path = shutil.which("uvx")

    # Read-only boolean check for whether MCP client config registers "colab-mcp" (never prints tokens/values).
    mcp_configs = [
        os.path.join(home, ".gemini", "antigravity", "mcp_config.json"),
        os.path.join(home, ".gemini", "config", "mcp_config.json"),
    ]
    registered = False
    for cfg_path in mcp_configs:
        if os.path.isfile(cfg_path):
            try:
                with open(cfg_path, "r", encoding="utf-8") as fh:
                    data = json.load(fh)
                if isinstance(data, dict) and "colab-mcp" in (data.get("mcpServers") or {}):
                    registered = True
                    break
            except Exception:
                pass

    return {
        "bridge_available": bool(bridge_path),
        "bridge_path": bridge_path,
        "uvx_available": bool(uvx_path),
        "mcp_config_registered": registered,
    }


def _probe_local_cuda_python() -> Optional[Dict[str, Any]]:
    """Read-only probe for an existing local Python environment with PyTorch CUDA."""
    import glob as _glob

    home = os.path.expanduser("~")
    candidates = []
    env_py = os.environ.get("RL_PPO_CUDA_PYTHON")
    if env_py:
        candidates.append(env_py)
    candidates.extend(
        [
            os.path.join(home, ".local", "rl-gpu-venv", "Scripts", "python.exe"),
            os.path.join(home, ".local", "rl-gpu-venv", "bin", "python"),
        ]
    )
    for pattern in (
        str(Path.home() / "anaconda3" / "envs" / "*" / "python.exe"),
        str(Path.home() / "miniconda3" / "envs" / "*" / "python.exe"),
        os.path.join(home, "miniconda3", "envs", "*", "python.exe"),
        os.path.join(home, "anaconda3", "envs", "*", "python.exe"),
    ):
        candidates.extend(sorted(_glob.glob(pattern)))

    seen = set()
    for py in candidates:
        if not py or not os.path.isfile(py):
            continue
        norm = os.path.normcase(os.path.abspath(py))
        if norm in seen:
            continue
        seen.add(norm)
        try:
            proc = subprocess.run(
                [
                    py,
                    "-c",
                    "import json, torch; print(json.dumps({'torch': str(torch.__version__), 'cuda': bool(torch.cuda.is_available()), 'device': torch.cuda.get_device_name(0) if torch.cuda.is_available() else None}))",
                ],
                capture_output=True,
                text=True,
                timeout=4,
                check=False,
            )
            if proc.returncode == 0 and proc.stdout.strip():
                info = json.loads(proc.stdout.strip().splitlines()[-1])
                if info.get("cuda"):
                    return {"python": os.path.abspath(py), "torch": info.get("torch"), "device_name": info.get("device")}
        except Exception:
            continue
    return None


def gpu_doctor() -> Dict[str, Any]:
    """Inspect local CPU/GPU, PyTorch CUDA, and Colab-MCP readiness without modifying anything."""
    nv = _probe_nvidia_smi()
    th = _probe_torch()
    cm = _probe_colab_mcp()
    local_cuda_py = (
        {"python": sys.executable, "torch": th["version"], "device_name": th["device_name"]}
        if th["cuda_available"]
        else _probe_local_cuda_python()
    )
    cpus = os.cpu_count() or 1

    policy = {
        "tier1_light_discrete": "Local multi-core CPU (--backend numpy, OMP_NUM_THREADS=1, 0 cloud CU)",
        "tier2_low_medium_gpu": "Local NVIDIA GPU <= 8 GB VRAM (--backend torch-gpu, 0 cloud CU)",
        "tier3_heavy_gpu": "Google Colab A100/H100 > 8 GB VRAM (colab-pack with default --auto-unassign + quota ledger)",
    }

    if local_cuda_py:
        rec = (
            f"Tier 1: numpy (local {cpus}-core CPU); "
            f"Tier 2 (low/medium GPU): --backend torch-gpu on local {local_cuda_py['device_name']} via {local_cuda_py['python']}; "
            "Tier 3 (heavy >8GB): colab-pack -> Google Colab A100/H100 (auto runtime.unassign())"
        )
    elif cm["bridge_available"] and cm["mcp_config_registered"]:
        rec = "Tier 1: numpy (local multi-core CPU); Tier 3: colab-pack -> Google Colab A100/H100 via colab-mcp (auto runtime.unassign())"
    else:
        rec = "numpy (local multi-core CPU); see .\\docs\\rl-gpu-workflow.md"

    return {
        "python": sys.version.split()[0],
        "numpy": str(np.__version__),
        "cpu_count": cpus,
        "local_gpu": nv,
        "pytorch": th,
        "local_cuda_python": local_cuda_py,
        "colab_mcp": cm,
        "compute_policy": policy,
        "recommended_backend": rec,
    }


def pack_colab_script(
    adapter_path: str,
    suite: str = "default",
    rules_cfg: Optional[Dict[str, Any]] = None,
    updates: Optional[int] = None,
    eval_episodes: Optional[int] = None,
    backend: str = "torch-gpu",
    out_path: Optional[str] = None,
    auto_unassign: bool = True,
    hidden: int = 96,
    steps_per_update: int = 2048,
) -> str:
    """Pack shared RL engine + project adapter into a single standalone Colab GPU script."""
    pkg_dir = os.path.dirname(os.path.abspath(__file__))
    ppo_src = open(os.path.join(pkg_dir, "ppo.py"), "r", encoding="utf-8").read()
    fullrun_src = open(os.path.join(pkg_dir, "fullrun.py"), "r", encoding="utf-8").read()
    torch_src = open(os.path.join(pkg_dir, "torch_ppo.py"), "r", encoding="utf-8").read()
    abs_adapter = os.path.abspath(adapter_path)
    if not os.path.isfile(abs_adapter):
        raise FileNotFoundError(f"Adapter file not found: {abs_adapter}")
    adapter_src = open(abs_adapter, "r", encoding="utf-8").read()

    torch_src_flat = torch_src.replace("from .ppo import PPOConfig, summarize_episodes", "# (flattened PPOConfig, summarize_episodes)")
    ppo_src_flat = ppo_src.replace("from __future__ import annotations", "# (future annotations at top)")
    fullrun_src_flat = fullrun_src.replace("from __future__ import annotations", "# (future annotations at top)")
    torch_src_flat = torch_src_flat.replace("from __future__ import annotations", "# (future annotations at top)")
    adapter_src_flat = adapter_src.replace("from __future__ import annotations", "# (future annotations at top)")

    cfg_json = json.dumps(rules_cfg or {}, ensure_ascii=False)
    script = f'''from __future__ import annotations
r"""Auto-generated standalone Colab GPU / Local RL-PPO runner.
Source adapter: {os.path.basename(abs_adapter)}
Generated by: .\\tool.ps1 rl-ppo -ToolArgs @('colab-pack', ...)
Features: GPU telemetry, CU estimation, stdout JSON flush, and optional auto runtime.unassign().
"""

# ==================== 1. Shared Full-Run Analytics ====================
{fullrun_src_flat}

# ==================== 2. Shared Masked PPO (NumPy) ====================
{ppo_src_flat}

# ==================== 2. Shared Masked PPO (PyTorch GPU/CPU) ====================
{torch_src_flat}

# ==================== 3. Project Environment Adapter ====================
{adapter_src_flat}

# ==================== 4. Standalone Runner (Colab GPU / Local + Auto-Unassign) ====================
_COLAB_CU_RATES = (("H100", 14.85), ("A100", 11.77), ("V100", 5.36), ("L4", 4.82), ("T4", 1.96))


def _estimate_cu(gpu_name: str, elapsed_sec: float) -> dict:
    upper = (gpu_name or "").upper()
    rate = 0.0
    tier = "CPU/None"
    for k, r in _COLAB_CU_RATES:
        if k in upper:
            rate = r
            tier = k
            break
    return {{
        "gpu_name": gpu_name or "None",
        "gpu_tier": tier,
        "elapsed_sec": round(float(elapsed_sec), 2),
        "rate_cu_per_hr_est": rate,
        "estimated_cu_used": round(max(0.0, float(elapsed_sec)) / 3600.0 * rate, 4),
        "is_estimate": True,
        "exact_balance_url": "https://colab.research.google.com/ (Runtime -> View resources)",
    }}


def _colab_main():
    import argparse as _ap
    import shutil as _shutil
    import subprocess as _sp

    in_colab = ("google.colab" in sys.modules) or os.path.isdir("/content")
    p = _ap.ArgumentParser(description="Standalone RL-PPO Runner")
    p.add_argument("--suite", default={suite!r})
    p.add_argument("--backend", default={backend!r}, choices=["auto", "torch-gpu", "torch-cpu", "numpy"])
    p.add_argument("--updates", type=int, default={updates!r})
    p.add_argument("--eval", dest="n_eval", type=int, default={eval_episodes!r})
    p.add_argument("--out", default="/content/rl_ppo_result.json" if in_colab else "rl_ppo_result.json")
    p.add_argument("--auto-unassign", dest="auto_unassign", action="store_true", default={auto_unassign!r})
    p.add_argument("--no-auto-unassign", dest="auto_unassign", action="store_false")
    args, _ = p.parse_known_args()

    t0 = time.perf_counter()
    gpu_name = "None"
    if _shutil.which("nvidia-smi"):
        _nv = _sp.run(["nvidia-smi", "--query-gpu=name,memory.total", "--format=csv,noheader"], capture_output=True, text=True)
        if _nv.returncode == 0 and _nv.stdout.strip():
            gpu_name = _nv.stdout.strip().splitlines()[0]
            print("GPU:", gpu_name)

    backend = args.backend
    if backend == "auto":
        try:
            import torch as _t
            backend = "torch-gpu" if _t.cuda.is_available() else "numpy"
        except Exception:
            backend = "numpy"
    print(f"Backend={{backend}} | Suite={{args.suite}} | CPUs={{os.cpu_count()}} | InColab={{in_colab}} | AutoUnassign={{args.auto_unassign}}")

    try:
        run_gradcheck(verbose=True)
        rules_cfg = json.loads({cfg_json!r})
        if "self_check" in globals() and callable(globals()["self_check"]):
            globals()["self_check"](rules_cfg)

        jobs = get_jobs(args.suite, rules_cfg)
        if args.updates is not None:
            for j in jobs:
                j["n_updates"] = args.updates
        if args.n_eval is not None:
            for j in jobs:
                j["n_eval"] = args.n_eval

        cfg = PPOConfig(hidden={hidden!r}, steps_per_update={steps_per_update!r})
        scenarios = {{}}
        for job in jobs:
            jt0 = time.perf_counter()
            seed = int(job.get("seed", 1000))
            obs_dim = int(job["obs_dim"])
            act_dim = int(job["act_dim"])
            n_updates = int(job.get("n_updates", 20))
            n_eval = int(job.get("n_eval", 200))

            def _fac(s, _job=job):
                return make_env(_job, rules_cfg, s)

            if backend in ("torch-gpu", "torch-cpu"):
                dev = "cuda" if backend == "torch-gpu" else "cpu"
                model = train_torch_ppo(_fac, obs_dim, act_dim, n_updates=n_updates, cfg=cfg, seed=seed, device=dev)
                summary = eval_torch_policy(model, _fac, n_episodes=n_eval, seed_base=60000 + seed, device=dev)
            else:
                model = train_ppo(_fac, obs_dim, act_dim, n_updates=n_updates, cfg=cfg, seed=seed)
                summary = eval_policy(model, _fac, n_episodes=n_eval, seed_base=60000 + seed)
            summary["elapsed_sec"] = round(time.perf_counter() - jt0, 2)
            summary["backend"] = backend
            scenarios[str(job["name"])] = summary
            m = summary.get("metrics", {{}})
            print(f"  [DONE] {{job['name']}}: win={{m.get('won_pct', '-')}}% turn={{m.get('turn_mean', '-')}} ent={{summary['entropy']}} ({{summary['elapsed_sec']}}s)")

        total_sec = round(time.perf_counter() - t0, 2)
        telemetry = _estimate_cu(gpu_name if backend == "torch-gpu" else "None", total_sec)
        telemetry["auto_unassign_enabled"] = bool(args.auto_unassign)
        telemetry["in_colab"] = bool(in_colab)

        report = {{
            "adapter": {os.path.basename(abs_adapter)!r},
            "backend": backend,
            "total_elapsed_sec": total_sec,
            "gpu_telemetry": telemetry,
            "rules_cfg": rules_cfg,
            "scenarios": scenarios,
        }}
        with open(args.out, "w", encoding="utf-8") as fh:
            json.dump(report, fh, indent=2, ensure_ascii=False)
        print(f"SAVED: {{args.out}} (total {{total_sec}}s)")

        # Optional Drive backup if already mounted
        if in_colab and os.path.isdir("/content/drive/MyDrive"):
            drv_dir = "/content/drive/MyDrive/rl_ppo_runs"
            os.makedirs(drv_dir, exist_ok=True)
            drv_dst = os.path.join(drv_dir, f"rl_ppo_{{int(time.time())}}.json")
            _shutil.copy2(args.out, drv_dst)
            print(f"DRIVE_BACKUP: {{drv_dst}}")

        print("=== RL_PPO_RESULT_JSON_BEGIN ===")
        print(json.dumps(report, ensure_ascii=False))
        print("=== RL_PPO_RESULT_JSON_END ===")
        print(
            f"GPU_TELEMETRY: GPU={{telemetry['gpu_name']}} | Elapsed={{total_sec}}s | "
            f"Est.CU={{telemetry['estimated_cu_used']}} (rate={{telemetry['rate_cu_per_hr_est']}}/h) | "
            f"Exact balance: Colab UI -> Runtime -> View resources"
        )
    finally:
        sys.stdout.flush()
        sys.stderr.flush()
        if in_colab and args.auto_unassign:
            print("AUTO_UNASSIGN: Flushing output and releasing Colab runtime in 2s to stop GPU billing...")
            sys.stdout.flush()
            time.sleep(2.0)
            try:
                from google.colab import runtime as _colab_runtime  # type: ignore
                _colab_runtime.unassign()
            except Exception as _exc:
                print(f"AUTO_UNASSIGN_WARNING: {{_exc}}")


if __name__ == "__main__":
    _colab_main()
'''
    ast.parse(script)
    if out_path:
        os.makedirs(os.path.dirname(os.path.abspath(out_path)), exist_ok=True)
        with open(out_path, "w", encoding="utf-8") as fh:
            fh.write(script)
    return script
