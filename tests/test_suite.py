#!/usr/bin/env python3
"""Comprehensive offline verification & privacy sanitizer gate for lbol-mod-ai-bench."""

from __future__ import annotations

import ast
import csv
import json
import py_compile
import subprocess
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT / "python"))

FORBIDDEN_SUBSTRINGS = [
    "C:\\Users\\Afires",
    "C:/Users/Afires",
    "Q:\\SteamLibrary",
    "Q:/SteamLibrary",
    "K:\\Project",
    "K:/Project",
    "K:\\Anacon",
    "K:/Anacon",
    "东方光耀夜影狼mod",
    "trycloudflare.com",
    "gho_",
    "e80cd115bb32b32f",
    "77bee5b970b25d63",
    "4d710cdf56f571af",
    "127.0.0.1:7892",
    "chatAudio",
]
FORBIDDEN_EXTS = {".dll", ".exe", ".pdb", ".gguf", ".bin", ".sav", ".so", ".dylib"}


def check_privacy_and_binaries() -> None:
    hits = []
    for p in REPO_ROOT.rglob("*"):
        if ".git" in p.parts or "__pycache__" in p.parts or "bin" in p.parts or "obj" in p.parts:
            continue
        if not p.is_file():
            continue
        if p.suffix.lower() in FORBIDDEN_EXTS:
            hits.append(f"BINARY_FILE: {p.relative_to(REPO_ROOT)}")
            continue
        if p.name == "test_suite.py":
            continue
        try:
            txt = p.read_text(encoding="utf-8", errors="ignore")
        except Exception:
            continue
        for bad in FORBIDDEN_SUBSTRINGS:
            if bad in txt:
                hits.append(f"LEAK({bad}): {p.relative_to(REPO_ROOT)}")
    assert not hits, "Privacy/binary gate failed:\n" + "\n".join(hits)
    print("PRIVACY_AND_BINARY_GATE=PASS")


def check_python_syntax() -> None:
    files = sorted((REPO_ROOT / "python").rglob("*.py")) + sorted((REPO_ROOT / "tests").rglob("*.py"))
    for f in files:
        py_compile.compile(str(f), doraise=True)
    print(f"PY_COMPILE_OK ({len(files)} files)")


def check_json_csv_notebook() -> None:
    for jf in [
        REPO_ROOT / "config.example.json",
        REPO_ROOT / "data" / "benchmarks" / "benchmark_summary.json",
        REPO_ROOT / "data" / "benchmarks" / "ablation_qwen4_r1_vs_r2.json",
    ]:
        json.loads(jf.read_text(encoding="utf-8"))

    nb_path = REPO_ROOT / "python" / "cloud" / "Colab_OpenAI_LLM_Server.ipynb"
    nb = json.loads(nb_path.read_text(encoding="utf-8"))
    for i, cell in enumerate(nb["cells"]):
        if cell["cell_type"] == "code":
            ast.parse("".join(cell["source"]), filename=f"nb_cell_{i}")

    csv_path = REPO_ROOT / "data" / "benchmarks" / "paired_runs.csv"
    with csv_path.open("r", encoding="utf-8") as fh:
        rows = list(csv.reader(fh))
    assert len(rows) == 17, f"Expected header + 16 rows in paired_runs.csv, got {len(rows)}"
    width = len(rows[0])
    assert all(len(r) == width for r in rows), "Inconsistent CSV row width"
    print("JSON_CSV_NOTEBOOK_OK")


def check_unit_tests() -> None:
    import desk_step
    import host_snapshot
    import openai_swarm_driver as drv

    # 1. compact_options preserves 0 and spellcard
    opts = [(0, "结束回合 伤≈0 防≈0 评分=0"), (1, "符卡 伤≈30 评分=54")]
    opts += [(i, f"{i}.Card{i} R 伤≈{i} 评分={i}") for i in range(2, 100)]
    comp, flag = desk_step.compact_options(opts, max_shown=70)
    assert flag is True and len(comp) <= 70
    ids = {i for i, _ in comp}
    assert 0 in ids and 1 in ids

    # 2. score stripping & factual retention
    prompt = drv.build_user_prompt(
        "打牌", "1", "1", "T1 HP=80/80 敌=WhiteFairy",
        [(0, "结束回合 伤≈0 防≈0 缓解≈0 评分=0"), (1, "符卡 伤≈30 防≈0 缓解≈0 评分=54")],
        False, 2, "high", strip_scores=True,
    )
    assert "评分=" not in prompt and "伤≈30" in prompt and "缓解≈0" in prompt

    # 3. resolve_effort never returns "off" in adaptive mode
    assert drv.resolve_effort("adaptive", "dialog:Debut", "1", "0", "HP=70/70", 4) == "high"
    assert drv.resolve_effort("adaptive", "打牌", "1", "1", "T1 HP=80/80 敌=WhiteFairy", 10) == "high"
    assert drv.resolve_effort("adaptive", "打牌", "1", "3", "T2 HP=68/70 敌=WhiteFairy", 10) == "low"
    assert drv.resolve_effort("adaptive", "打牌", "1", "3", "T2 HP=20/70 敌=WhiteFairy", 10) == "high"
    assert drv.resolve_effort("adaptive", "打牌", "1", "4", "T2 HP=70/70 敌=Sanyue", 10) == "high"

    # 4. parse_pick_json strips <think> and markdown fences
    p, r = drv.parse_pick_json("<think>ignore {\"pick\": 9}</think>\n```json\n{\"pick\": 2, \"reason\": \"ok\"}\n```", {0, 1, 2})
    assert p == 2 and r == "ok"

    # 5. host_snapshot diff detects zero and nonzero changes
    snap = {"files": {"a.sav": {"size": 1, "sha256": "abc"}}, "profile": {"exists": False}, "registry": {"exists": True, "values": {"k": {"type": 1, "data": "v"}}}}
    assert host_snapshot.diff_snapshots(snap, snap) == []
    snap2 = {"files": {"a.sav": {"size": 2, "sha256": "def"}}, "profile": {"exists": False}, "registry": {"exists": True, "values": {"k": {"type": 1, "data": "v"}}}}
    assert len(host_snapshot.diff_snapshots(snap, snap2)) == 1
    print("UNIT_TESTS_OK")


def check_rl_ppo() -> None:
    py_dir = REPO_ROOT / "python"
    res = subprocess.run([sys.executable, "-m", "rl_ppo.cli", "gradcheck"], cwd=str(py_dir), capture_output=True, text=True, timeout=60)
    assert res.returncode == 0, f"gradcheck failed:\n{res.stdout}\n{res.stderr}"
    res2 = subprocess.run(
        [sys.executable, "-m", "rl_ppo.cli", "run", "--adapter", str(py_dir / "rl_ppo" / "example_adapter.py")],
        cwd=str(py_dir), capture_output=True, text=True, timeout=60,
    )
    assert res2.returncode == 0, f"example_adapter failed:\n{res2.stdout}\n{res2.stderr}"
    print("RL_PPO_CHECKS_OK")


def main() -> int:
    check_python_syntax()
    check_json_csv_notebook()
    check_unit_tests()
    subprocess.run([sys.executable, str(REPO_ROOT / "tests" / "test_astra.py")], check=True)
    print("ASTRA_L7_CHECKS_OK")
    subprocess.run([sys.executable, str(REPO_ROOT / "tests" / "test_native.py")], check=True)
    print("NATIVE_ARCHIVE_AND_PPO_OK")
    check_rl_ppo()
    check_privacy_and_binaries()
    print("ALL_CHECKS_PASSED")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
