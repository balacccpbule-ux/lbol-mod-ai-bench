#!/usr/bin/env python3
"""Rolling-pool multi-instance headless LBoL driver backed by any OpenAI-compatible LLM endpoint.

Works with llama.cpp, vLLM, SGLang, Ollama, or cloud OpenAI-compatible APIs.
Includes:
- Optional heuristic score stripping (prevents blind chasing of static `评分=` tags)
- Native reasoning_effort control (`high|low|xhigh|adaptive|off`) + 3-tier resilient retry
- File-redirected launcher call (avoids Windows subprocess.PIPE handle inheritance hang)
- Zero-overhead ctypes WorkingSet polling (Windows)
- 1x automatic retry for early boot errors + fail-fast launch circuit breaker
- Respects DRAIN_STOP_NEW.flag and optional POST /__control/shutdown on exit
"""

from __future__ import annotations

import argparse
import ctypes
import json
import os
import re
import shutil
import statistics
import subprocess
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path
from typing import Any

import httpx

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
if hasattr(sys.stderr, "reconfigure"):
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")

SCRIPT_DIR = Path(__file__).resolve().parent
REPO_ROOT = SCRIPT_DIR.parent
sys.path.insert(0, str(SCRIPT_DIR))
import desk_step  # noqa: E402

DEFAULT_LAUNCH_PS1 = REPO_ROOT / "scripts" / "launch_worker.ps1"
SCORE_RE = re.compile(r"评分=(-?\d+(?:\.\d+)?)")
SCORE_STRIP_RE = re.compile(r"\s*评分=-?\d+(?:\.\d+)?")
HP_RE = re.compile(r"HP=(\d+)/(\d+)")
THINK_STRIP_RE = re.compile(r"<think>.*?</think>", re.DOTALL | re.IGNORECASE)
THINK_BLOCK_RE = re.compile(r"<think>(.*?)</think>", re.DOTALL | re.IGNORECASE)
JSON_OBJ_RE = re.compile(r"\{[^{}]*\"pick\"\s*:\s*\d+[^{}]*\}", re.DOTALL)
PICK_RE = re.compile(r"\"pick\"\s*:\s*(\d+)")
REASON_RE = re.compile(r"\"reason\"\s*:\s*\"([^\"]*)\"")

ELITE_OR_BOSS_NAMES = (
    "Sanyue", "Reimu", "Marisa", "Sakuya", "Cirno", "Koishi", "Aya",
    "Seija", "Remilia", "Yuyuko", "Doremy", "Megumu", "Sanae",
    "Patchouli", "Youmu", "Luna", "Star", "Sunny",
)

DEFAULT_SYSTEM_PROMPT = """你是《东方光耀夜》（Touhou: Lost Branch of Legend）Lunatic 难度高水平玩家。

核心纪律：
1. 【符卡纪律】：符卡消耗宝贵的 P 值（并非固定斩杀高血敌人）。普通小怪战（尤其第一幕 F1–F5）除非 P 值即将溢出（≥90P）或面临致命漏伤，否则尽量保留符卡给高危精英、Boss 战或绝境保命！若处于精英/Boss 战且面临致命伤害或卡死回合，必须果断交符卡保命。
2. 【删牌纪律】：在 RemoveCardInteraction 或商店删牌时，务必逐张核对费用与数值！优先删基础白板弱牌（如 1 费 5 伤基础攻击、1 费 5 防基础结界），不要误删高效角色初始牌。
3. 【战斗精确计算】：先核对敌方「来袭=」与「预计漏伤=」；先算本回合能否斩杀全部或高危敌人，不能则优先减免漏伤（格挡/闪避）。注意先增益再打多段爆发，合理保留费用。
4. 【大局与路线】：第一幕开局资源优先经济（金币）或最大生命值提升容错；在卡组尚未成型前避免连续硬撞双精英；血危时隙间休息优于贪升级；在安全前提下考虑真结局链道具。

输出约束：
严格只输出一行合法 JSON（不要 Markdown 代码块、不要多余解释）：
{"pick": <整数选项编号>, "reason": "<不超过28字的简短中文理由>"}"""


def free_ram_gb() -> float:
    if os.name != "nt":
        return 99.0

    class MEMORYSTATUSEX(ctypes.Structure):
        _fields_ = [
            ("dwLength", ctypes.c_ulong),
            ("dwMemoryLoad", ctypes.c_ulong),
            ("ullTotalPhys", ctypes.c_ulonglong),
            ("ullAvailPhys", ctypes.c_ulonglong),
            ("ullTotalPageFile", ctypes.c_ulonglong),
            ("ullAvailPageFile", ctypes.c_ulonglong),
            ("ullTotalVirtual", ctypes.c_ulonglong),
            ("ullAvailVirtual", ctypes.c_ulonglong),
            ("ullAvailExtendedVirtual", ctypes.c_ulonglong),
        ]

    ms = MEMORYSTATUSEX()
    ms.dwLength = ctypes.sizeof(MEMORYSTATUSEX)
    if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(ms)):
        return ms.ullAvailPhys / (1024**3)
    return 99.0


class _PROCESS_MEMORY_COUNTERS(ctypes.Structure):
    _fields_ = [
        ("cb", ctypes.c_ulong),
        ("PageFaultCount", ctypes.c_ulong),
        ("PeakWorkingSetSize", ctypes.c_size_t),
        ("WorkingSetSize", ctypes.c_size_t),
        ("QuotaPeakPagedPoolUsage", ctypes.c_size_t),
        ("QuotaPagedPoolUsage", ctypes.c_size_t),
        ("QuotaPeakNonPagedPoolUsage", ctypes.c_size_t),
        ("QuotaNonPagedPoolUsage", ctypes.c_size_t),
        ("PagefileUsage", ctypes.c_size_t),
        ("PeakPagefileUsage", ctypes.c_size_t),
    ]


def proc_working_set_mb(pid: int) -> float:
    if pid <= 0 or os.name != "nt":
        return 0.0
    kernel32 = ctypes.windll.kernel32
    psapi = ctypes.windll.psapi
    hproc = kernel32.OpenProcess(0x0400 | 0x0010, False, int(pid))
    if not hproc:
        return 0.0
    try:
        pmc = _PROCESS_MEMORY_COUNTERS()
        pmc.cb = ctypes.sizeof(pmc)
        if psapi.GetProcessMemoryInfo(hproc, ctypes.byref(pmc), pmc.cb):
            return pmc.WorkingSetSize / (1024.0 * 1024.0)
        return 0.0
    except Exception:
        return 0.0
    finally:
        kernel32.CloseHandle(hproc)


def build_user_prompt(
    category: str,
    act: str,
    floor: str,
    board: str,
    options: list[tuple[int, str]],
    compacted: bool,
    total_opts: int,
    effort: str,
    strip_scores: bool = True,
    brief_retry: bool = False,
) -> str:
    opt_lines = [
        f"{idx}\t{(SCORE_STRIP_RE.sub('', txt).strip() if strip_scores else txt)}"
        for idx, txt in options
    ]
    note = f"（原 {total_opts} 项已压缩至 {len(options)} 项）" if compacted else ""
    if effort == "off":
        hint = "直接输出JSON，不要思考。"
    elif brief_retry:
        hint = "请简短思考（不超过120字）关键伤害/格挡/资源得失，然后立即输出一行合法JSON。"
    elif effort == "low":
        hint = "请简洁思考关键斩杀、减伤、费用与符卡保留，然后只输出一行合法JSON。"
    else:
        hint = "请仔细核算伤害、格挡、费用顺序、符卡/删牌长期得失后，只输出一行合法JSON。"
    return (
        f"局面：{category} | Act {act} Floor {floor} {note}\n"
        f"状态：{board}\n"
        f"可选动作：\n" + "\n".join(opt_lines) + "\n"
        f"{hint} 输出格式：{{\"pick\": <编号>, \"reason\": \"<简短理由>\"}}"
    )


def choose_fallback(options: list[tuple[int, str]]) -> tuple[int, str]:
    best_idx = options[0][0]
    best_score = -1e18
    for idx, txt in options:
        m = SCORE_RE.search(txt)
        if m:
            sc = float(m.group(1))
            if sc > best_score:
                best_score = sc
                best_idx = idx
    return best_idx, "fallback_heuristic"


def parse_pick_json(raw_text: str, valid_ids: set[int]) -> tuple[int | None, str]:
    if not raw_text:
        return None, ""
    cleaned = THINK_STRIP_RE.sub("", raw_text).strip()
    cleaned = cleaned.replace("```json", "").replace("```", "").strip()

    candidates: list[str] = [cleaned]
    for m in JSON_OBJ_RE.finditer(cleaned):
        candidates.append(m.group(0))
    for cand in reversed(candidates):
        try:
            obj = json.loads(cand)
            if isinstance(obj, dict) and "pick" in obj:
                p = int(obj["pick"])
                if p in valid_ids:
                    reason = str(obj.get("reason", "")).strip()[:60]
                    return p, reason
        except Exception:
            pass

    ms = list(PICK_RE.finditer(cleaned))
    if ms:
        p = int(ms[-1].group(1))
        if p in valid_ids:
            rm = REASON_RE.search(cleaned)
            return p, (rm.group(1).strip()[:60] if rm else "regex_json")
    return None, ""


def resolve_effort(effort_cfg: str, category: str, act: str, floor: str, board: str, num_options: int) -> str:
    if effort_cfg in ("high", "low", "xhigh", "off"):
        return effort_cfg
    # adaptive: keeps thinking ON across all steps (never returns "off")
    if not category.startswith("打牌") and not category.lower().startswith("combat"):
        return "high"
    act_i = int(act) if str(act).isdigit() else 1
    floor_i = int(floor) if str(floor).isdigit() else 0
    if act_i >= 2 or floor_i >= 14 or "T1 " in board:
        return "high"
    hm = HP_RE.search(board)
    if hm:
        cur_hp, max_hp = int(hm.group(1)), int(hm.group(2))
        if max_hp > 0 and cur_hp <= max_hp * 0.45:
            return "high"
    if any(name in board for name in ELITE_OR_BOSS_NAMES):
        return "high"
    return "low"


def call_llm(
    client: httpx.Client,
    url: str,
    api_key: str,
    model: str,
    system_prompt: str,
    user_prompt: str,
    valid_ids: set[int],
    effort: str,
    think_max_tokens: int,
    timeout_s: float,
) -> dict[str, Any]:
    endpoint = url.rstrip("/") + "/v1/chat/completions"
    headers = {"Content-Type": "application/json"}
    if api_key:
        headers["Authorization"] = f"Bearer {api_key}"
    is_think = effort != "off"
    payload: dict[str, Any] = {
        "model": model,
        "messages": [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": user_prompt},
        ],
        "temperature": 1.0 if is_think else 0.7,
        "top_p": 0.95 if is_think else 0.80,
        "top_k": 20,
        "min_p": 0.0,
        "presence_penalty": 0.0 if is_think else 1.5,
        "max_tokens": think_max_tokens if is_think else 192,
        "chat_template_kwargs": {
            "reasoning_effort": effort,
            "enable_thinking": is_think,
            "preserve_thinking": False,
        },
    }
    t0 = time.monotonic()
    resp = client.post(endpoint, headers=headers, json=payload, timeout=timeout_s)
    latency = time.monotonic() - t0
    resp.raise_for_status()
    data = resp.json()
    msg = ((data.get("choices") or [{}])[0]).get("message") or {}
    content = msg.get("content") or ""
    reasoning = msg.get("reasoning_content") or msg.get("reasoning") or ""
    reasoning_chars = len(reasoning) if reasoning else sum(len(m.group(1)) for m in THINK_BLOCK_RE.finditer(content))
    usage = data.get("usage") or {}
    pick, reason = parse_pick_json(content, valid_ids)
    if pick is None and reasoning:
        pick, reason = parse_pick_json(reasoning, valid_ids)
    return {
        "pick": pick,
        "reason": reason,
        "latency_s": round(latency, 3),
        "prompt_tokens": int(usage.get("prompt_tokens") or 0),
        "completion_tokens": int(usage.get("completion_tokens") or 0),
        "thinking_used": is_think,
        "reasoning_effort": effort,
        "reasoning_chars": reasoning_chars,
        "raw_preview": (content or reasoning)[:200],
    }


class StatsTracker:
    def __init__(self) -> None:
        self.lock = threading.Lock()
        self.in_flight = 0
        self.completed_runs = 0
        self.failed_runs = 0
        self.total_reqs = 0
        self.valid_json_first = 0
        self.valid_json_retry = 0
        self.retry_non_think = 0
        self.fallbacks = 0
        self.auto_singles = 0
        self.thinking_reqs = 0
        self.thinking_with_reasoning_chars = 0
        self.total_reasoning_chars = 0
        self.prompt_tokens = 0
        self.completion_tokens = 0
        self.latencies: list[float] = []

    def snapshot(self) -> dict[str, Any]:
        with self.lock:
            lats = sorted(self.latencies)
            p50 = round(statistics.median(lats), 3) if lats else 0.0
            p95 = round(lats[min(len(lats) - 1, int(len(lats) * 0.95))], 3) if lats else 0.0
            return {
                "in_flight": self.in_flight,
                "completed_runs": self.completed_runs,
                "failed_runs": self.failed_runs,
                "total_reqs": self.total_reqs,
                "valid_json_first": self.valid_json_first,
                "valid_json_retry": self.valid_json_retry,
                "retry_non_think": self.retry_non_think,
                "fallbacks": self.fallbacks,
                "auto_singles": self.auto_singles,
                "thinking_reqs": self.thinking_reqs,
                "thinking_with_reasoning_chars": self.thinking_with_reasoning_chars,
                "total_reasoning_chars": self.total_reasoning_chars,
                "prompt_tokens": self.prompt_tokens,
                "completion_tokens": self.completion_tokens,
                "p50_s": p50,
                "p95_s": p95,
            }


def decide_safe(
    client: httpx.Client,
    stats: StatsTracker,
    args: argparse.Namespace,
    system_prompt: str,
    ask_path: Path,
) -> dict[str, Any]:
    header, all_options = desk_step.read_ask(ask_path)
    parts = header.split("\t", 4)
    ticket = parts[0] if len(parts) > 0 else ask_path.stem
    category = parts[1] if len(parts) > 1 else ""
    act = parts[2] if len(parts) > 2 else ""
    floor = parts[3] if len(parts) > 3 else ""
    board = parts[4] if len(parts) > 4 else ""

    if not all_options:
        return {
            "ticket": ticket, "pick": 0, "reason": "empty_options", "options_count": 0,
            "fallback_used": True, "auto_single": False, "retry_used": False, "retry_non_think": False,
            "latency_s": 0.0, "prompt_tokens": 0, "completion_tokens": 0,
            "thinking_used": False, "reasoning_effort": "off", "reasoning_chars": 0,
        }
    if len(all_options) == 1:
        with stats.lock:
            stats.auto_singles += 1
        return {
            "ticket": ticket, "pick": all_options[0][0], "reason": "single_option", "options_count": 1,
            "fallback_used": False, "auto_single": True, "retry_used": False, "retry_non_think": False,
            "latency_s": 0.0, "prompt_tokens": 0, "completion_tokens": 0,
            "thinking_used": False, "reasoning_effort": "off", "reasoning_chars": 0,
        }

    shown, compacted = desk_step.compact_options(all_options)
    valid_ids = {i for i, _ in all_options}
    target_effort = resolve_effort(args.reasoning_effort, category, act, floor, board, len(all_options))

    attempts: list[tuple[str, int, float, bool]] = [
        (target_effort, args.think_max_tokens, args.http_timeout, False),
    ]
    if target_effort != "off":
        attempts.append(("low", min(1536, args.think_max_tokens), min(90.0, args.http_timeout), True))
    attempts.append(("off", 192, 30.0, False))

    with stats.lock:
        stats.in_flight += 1
        stats.total_reqs += 1
    try:
        total_lat = 0.0
        pt = ct = rchars_best = 0
        err_preview = ""
        for idx, (eff, max_tok, tout, brief_retry) in enumerate(attempts):
            prompt = build_user_prompt(
                category, act, floor, board, shown, compacted, len(all_options), eff,
                strip_scores=not args.keep_heuristic_scores, brief_retry=brief_retry,
            )
            try:
                res = call_llm(
                    client, args.url, args.api_key, args.model, system_prompt,
                    prompt, valid_ids, eff, max_tok, tout,
                )
                total_lat += res["latency_s"]
                pt += res["prompt_tokens"]
                ct += res["completion_tokens"]
                rchars_best = max(rchars_best, int(res["reasoning_chars"]))
                if res["pick"] is not None:
                    is_retry = idx > 0
                    is_nt = is_retry and eff == "off"
                    with stats.lock:
                        if is_retry:
                            stats.valid_json_retry += 1
                        else:
                            stats.valid_json_first += 1
                        if is_nt:
                            stats.retry_non_think += 1
                        if res["thinking_used"]:
                            stats.thinking_reqs += 1
                            stats.total_reasoning_chars += int(res["reasoning_chars"])
                            if int(res["reasoning_chars"]) > 0:
                                stats.thinking_with_reasoning_chars += 1
                        stats.prompt_tokens += pt
                        stats.completion_tokens += ct
                        stats.latencies.append(total_lat)
                    return {
                        "ticket": ticket, "pick": res["pick"], "reason": res["reason"] or "llm_choice",
                        "options_count": len(all_options), "fallback_used": False, "auto_single": False,
                        "retry_used": is_retry, "retry_non_think": is_nt,
                        "latency_s": round(total_lat, 3), "prompt_tokens": pt, "completion_tokens": ct,
                        "thinking_used": res["thinking_used"], "reasoning_effort": eff,
                        "reasoning_chars": int(res["reasoning_chars"]),
                    }
                err_preview = f"BAD_JSON({eff}):{res.get('raw_preview', '')}"
            except Exception as exc:
                err_preview = f"ERR_{idx+1}({eff}):{exc}"

        fb_pick, fb_reason = choose_fallback(all_options)
        with stats.lock:
            stats.fallbacks += 1
            stats.prompt_tokens += pt
            stats.completion_tokens += ct
            if total_lat > 0:
                stats.latencies.append(total_lat)
        return {
            "ticket": ticket, "pick": fb_pick, "reason": fb_reason,
            "options_count": len(all_options), "fallback_used": True, "auto_single": False,
            "retry_used": True, "retry_non_think": True, "latency_s": round(total_lat, 3),
            "prompt_tokens": pt, "completion_tokens": ct, "thinking_used": target_effort != "off",
            "reasoning_effort": target_effort, "reasoning_chars": rchars_best,
            "error": err_preview[:180],
        }
    finally:
        with stats.lock:
            stats.in_flight = max(0, stats.in_flight - 1)


def write_answer_and_logs(worker_dir: Path, desk_dir: Path, ask_path: Path, dec: dict[str, Any]) -> None:
    ticket = dec["ticket"]
    ans_path = desk_dir / f"{ticket}.answer"
    if ans_path.exists():
        return
    clean_reason = re.sub(r"[\t\r\n]+", " ", str(dec["reason"])).strip() or "llm_choice"
    tmp = desk_dir / f"{ticket}.answer.tmp"
    tmp.write_text(f"{ticket}\t{int(dec['pick'])}\t{clean_reason}\n", encoding="utf-8")
    os.replace(tmp, ans_path)
    now = time.time()
    rec = {**dec, "reason": clean_reason, "ask_age_s": round(max(0.0, now - ask_path.stat().st_mtime), 3), "answered_at": round(now, 3)}
    with (worker_dir / "llm_decisions.jsonl").open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(rec, ensure_ascii=False) + "\n")


def launch_worker(args: argparse.Namespace, worker_id: str, seed: int, kit: str) -> dict[str, Any]:
    runs_root = Path(args.runs_root)
    wdir = runs_root / worker_id
    if wdir.exists():
        shutil.rmtree(wdir)
    launch_log = runs_root / f"_launch_{worker_id}.log"
    launch_log.unlink(missing_ok=True)
    cmd = [
        "pwsh", "-NoProfile", "-NonInteractive",
        "-File", str(args.launch_script),
        "-WorkerId", worker_id, "-Seed", str(seed), "-Kit", kit,
        "-Mode", "coach", "-Fights", "999",
        "-MinFreeRamGB", f"{args.min_free_ram_gb:.1f}",
        "-RunsRoot", str(runs_root),
    ]
    if args.player_id:
        cmd += ["-PlayerId", args.player_id]
    if args.config_path:
        cmd += ["-ConfigPath", str(args.config_path)]
    # Redirect to regular file (NOT PIPE) so child LBoL.exe cannot inherit pipe handles and hang subprocess.run
    with launch_log.open("wb") as lf:
        res = subprocess.run(cmd, stdout=lf, stderr=subprocess.STDOUT, timeout=60, close_fds=True)
    log_txt = launch_log.read_text(encoding="utf-8", errors="replace").strip() if launch_log.exists() else ""
    if res.returncode != 0:
        raise RuntimeError(f"launch failed {worker_id} rc={res.returncode}: {log_txt[-500:]}")
    pjson = wdir / "process.json"
    if not pjson.exists():
        raise RuntimeError(f"missing process.json for {worker_id}: {log_txt[-500:]}")
    pinfo = json.loads(pjson.read_text(encoding="utf-8-sig"))
    pid = int(pinfo["pid"])
    if not desk_step.pid_alive(pid):
        raise RuntimeError(f"pid={pid} not alive for {worker_id}")
    launch_log.unlink(missing_ok=True)
    run_dir = desk_step.find_run_dir(wdir, worker_id)
    print(f"LAUNCHED {worker_id} pid={pid} seed={seed} kit={kit} freeRamGB={free_ram_gb():.2f}", flush=True)
    return {
        "worker_id": worker_id, "seed": seed, "kit": kit, "pid": pid,
        "dir": wdir, "run_dir": run_dir, "desk_dir": run_dir / "desk",
        "pending_future": None, "pending_ask": None, "finished_at": None, "started_at": time.time(),
    }


def worker_status(w: dict[str, Any]) -> str:
    res_file = w["dir"] / "out" / "runtime-result.txt"
    err_file = w["run_dir"] / "errors.txt"
    prog_file = w["run_dir"] / "progress.tsv"
    alive = desk_step.pid_alive(w["pid"])
    has_marker = res_file.exists() or err_file.exists() or (prog_file.exists() and bool(prog_file.read_text(encoding="utf-8-sig").strip()))
    if has_marker:
        if not alive:
            return "finished"
        if w["finished_at"] is None:
            w["finished_at"] = time.time()
            return "exiting"
        if (time.time() - w["finished_at"]) >= 10.0:
            subprocess.run(["taskkill", "/PID", str(w["pid"]), "/F"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=10)
            return "finished"
        return "exiting"
    return "running" if alive else "crashed"


def shutdown_remote(url: str, api_key: str, proxy: str | None) -> None:
    try:
        headers = {"Authorization": f"Bearer {api_key}"} if api_key else {}
        with httpx.Client(trust_env=True, proxy=proxy or None, timeout=15.0) as client:
            r = client.post(url.rstrip("/") + "/__control/shutdown", headers=headers)
            print(f"SHUTDOWN_RESP status={r.status_code} body={r.text[:200]}", flush=True)
    except Exception as exc:
        print(f"SHUTDOWN_ERR: {exc}", flush=True)


def run_swarm(args: argparse.Namespace, system_prompt: str) -> int:
    runs_root = Path(args.runs_root)
    runs_root.mkdir(parents=True, exist_ok=True)
    seeds = [int(s.strip()) for s in args.seeds.split(",") if s.strip()]
    kits = [k.strip() for k in args.kits.split(",") if k.strip()]
    queue = [(f"{args.prefix}_{seed}_{kit}", seed, kit) for seed in seeds for kit in kits]
    total_runs = len(queue)
    tel_path = runs_root / f"supervisor_telemetry_{args.prefix}.jsonl"
    summary_path = runs_root / f"llm_summary_{args.prefix}.json"
    tel_path.unlink(missing_ok=True)

    stats = StatsTracker()
    active: dict[str, dict[str, Any]] = {}
    finished_ids: list[str] = []
    crashed_ids: list[str] = []
    boot_retried: set[str] = set()
    last_launch_ts = last_tel_ts = 0.0
    consecutive_launch_errors = 0
    start_ts = time.time()

    limits = httpx.Limits(max_connections=max(16, args.max_concurrency * 2), max_keepalive_connections=max(16, args.max_concurrency * 2))
    print(f"SWARM_START prefix={args.prefix} total={total_runs} conc={args.max_concurrency} effort={args.reasoning_effort}", flush=True)
    try:
        with httpx.Client(limits=limits, trust_env=True, proxy=args.proxy or None) as client:
            with ThreadPoolExecutor(max_workers=max(8, args.max_concurrency)) as pool:
                while queue or active:
                    now = time.time()
                    for wid, w in list(active.items()):
                        fut = w["pending_future"]
                        if fut is not None and fut.done():
                            try:
                                write_answer_and_logs(w["dir"], w["desk_dir"], w["pending_ask"], fut.result())
                            except Exception as exc:
                                print(f"WRITE_DEC_ERR {wid}: {exc}", flush=True)
                            w["pending_future"] = None
                            w["pending_ask"] = None

                    for wid, w in list(active.items()):
                        st = worker_status(w)
                        if st in ("finished", "crashed"):
                            if w["pending_future"] is not None:
                                w["pending_future"].cancel()
                            elapsed = round(time.time() - w["started_at"], 1)
                            err_exists = (w["run_dir"] / "errors.txt").exists()
                            if elapsed < 120.0 and err_exists and wid not in boot_retried:
                                boot_retried.add(wid)
                                print(f"BOOT_ERROR_RETRY {wid} elapsed={elapsed}s", flush=True)
                                shutil.rmtree(w["dir"], ignore_errors=True)
                                queue.append((wid, w["seed"], w["kit"]))
                                del active[wid]
                                continue
                            print(f"WORKER_{st.upper()} {wid} elapsed={elapsed}s", flush=True)
                            with stats.lock:
                                if st == "finished":
                                    stats.completed_runs += 1
                                    finished_ids.append(wid)
                                else:
                                    stats.failed_runs += 1
                                    crashed_ids.append(wid)
                            del active[wid]

                    while queue and len(active) < args.max_concurrency and (time.time() - last_launch_ts) >= args.stagger:
                        if free_ram_gb() < args.min_free_ram_gb:
                            break
                        wid, seed, kit = queue.pop(0)
                        try:
                            active[wid] = launch_worker(args, wid, seed, kit)
                            consecutive_launch_errors = 0
                            last_launch_ts = time.time()
                        except Exception as exc:
                            consecutive_launch_errors += 1
                            print(f"LAUNCH_DEFER {wid} (err#{consecutive_launch_errors}): {exc}", flush=True)
                            queue.insert(0, (wid, seed, kit))
                            last_launch_ts = time.time()
                            if consecutive_launch_errors >= 3 and not active:
                                print("FATAL_LAUNCH_CIRCUIT_BREAKER: aborting queue", flush=True)
                                queue.clear()
                            break

                    for wid, w in active.items():
                        if w["pending_future"] is not None or not w["desk_dir"].exists():
                            continue
                        pending = sorted(
                            (a for a in w["desk_dir"].glob("*.ask") if not (w["desk_dir"] / f"{a.stem}.answer").exists()),
                            key=desk_step.parse_step,
                        )
                        if pending:
                            w["pending_ask"] = pending[0]
                            w["pending_future"] = pool.submit(decide_safe, client, stats, args, system_prompt, pending[0])

                    if now - last_tel_ts >= 10.0:
                        last_tel_ts = now
                        snap = stats.snapshot()
                        tel = {
                            "utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(now)),
                            "aliveCount": len(active),
                            "queuedCount": len(queue),
                            "totalWsMB": round(sum(proc_working_set_mb(w["pid"]) for w in active.values()), 1),
                            "freeRamGB": round(free_ram_gb(), 2),
                            "inFlightLlmReqs": snap["in_flight"],
                            "completedRuns": snap["completed_runs"],
                            "totalReqs": snap["total_reqs"],
                            "p50_s": snap["p50_s"],
                            "fallbacks": snap["fallbacks"],
                        }
                        with tel_path.open("a", encoding="utf-8") as fh:
                            fh.write(json.dumps(tel, ensure_ascii=False) + "\n")
                        print(f"TEL alive={tel['aliveCount']} q={tel['queuedCount']} done={tel['completedRuns']}/{total_runs} ram={tel['freeRamGB']}GB req={tel['totalReqs']} think={snap['thinking_with_reasoning_chars']}/{snap['thinking_reqs']} p50={tel['p50_s']}s fb={tel['fallbacks']}", flush=True)
                    time.sleep(0.08)
    finally:
        snap = stats.snapshot()
        summary = {
            "prefix": args.prefix, "model": args.model, "reasoning_effort": args.reasoning_effort,
            "think_max_tokens": args.think_max_tokens, "max_concurrency": args.max_concurrency,
            "total_runs": total_runs, "finished_runs": finished_ids, "crashed_runs": crashed_ids,
            "boot_retried_runs": sorted(boot_retried), "elapsed_sec": round(time.time() - start_ts, 2), **snap,
        }
        summary_path.write_text(json.dumps(summary, indent=2, ensure_ascii=False), encoding="utf-8")
        print("SWARM_SUMMARY=" + json.dumps(summary, ensure_ascii=False), flush=True)
        if args.shutdown_on_exit:
            shutdown_remote(args.url, args.api_key, args.proxy)
    return 0 if not crashed_ids else 1


def load_endpoint_json(raw_or_path: str) -> dict[str, Any]:
    txt = raw_or_path.strip()
    if txt.startswith("ENDPOINT_JSON="):
        txt = txt.split("=", 1)[1].strip()
    if not txt.startswith("{") and Path(txt).is_file():
        txt = Path(txt).read_text(encoding="utf-8-sig").strip()
    return json.loads(txt)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--endpoint-json", default=None)
    ap.add_argument("--url", default=None)
    ap.add_argument("--api-key", default="")
    ap.add_argument("--model", default=None)
    ap.add_argument("--proxy", default=None)
    ap.add_argument("--config-path", default=None)
    ap.add_argument("--runs-root", default="./runs")
    ap.add_argument("--launch-script", type=Path, default=DEFAULT_LAUNCH_PS1)
    ap.add_argument("--system-prompt-file", type=Path, default=None)
    ap.add_argument("--keep-heuristic-scores", action="store_true")
    ap.add_argument("--prefix", default="LLM")
    ap.add_argument("--seeds", default="270000,270001,270002")
    ap.add_argument("--player-id", help="Player ID from scripts/play.ps1 -ListPlayers")
    ap.add_argument("--kits", default="A,B")
    ap.add_argument("--max-concurrency", type=int, default=5)
    ap.add_argument("--min-free-ram-gb", type=float, default=3.5)
    ap.add_argument("--stagger", type=float, default=10.0)
    ap.add_argument("--reasoning-effort", choices=("high", "low", "xhigh", "adaptive", "off"), default="adaptive")
    ap.add_argument("--think-max-tokens", type=int, default=2048)
    ap.add_argument("--http-timeout", type=float, default=120.0)
    ap.add_argument("--shutdown-on-exit", action="store_true")
    args = ap.parse_args()

    if args.endpoint_json:
        ep = load_endpoint_json(args.endpoint_json)
        args.url = args.url or ep.get("url")
        args.api_key = args.api_key or ep.get("api_key", "")
        args.model = args.model or ep.get("model")
    if not args.url or not args.model:
        ap.error("Provide --endpoint-json OR both --url and --model")

    system_prompt = (
        args.system_prompt_file.read_text(encoding="utf-8")
        if args.system_prompt_file and args.system_prompt_file.exists()
        else DEFAULT_SYSTEM_PROMPT
    )
    return run_swarm(args, system_prompt)


if __name__ == "__main__":
    raise SystemExit(main())
