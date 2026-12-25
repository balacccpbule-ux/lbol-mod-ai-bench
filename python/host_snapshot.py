#!/usr/bin/env python3
"""Snapshot and verify host LBoL saves, optional Profile.txt, and PlayerPrefs registry key."""

from __future__ import annotations

import argparse
import base64
import hashlib
import json
import os
from pathlib import Path
from typing import Any

if os.name == "nt":
    import winreg
else:
    winreg = None  # type: ignore

DEFAULT_SAVE_ROOT = Path.home() / "AppData" / "LocalLow" / "AliothStudio" / "LBoL"
REG_SUBKEY = r"Software\AliothStudio\LBoL"


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def snapshot_registry() -> dict[str, Any]:
    if winreg is None:
        return {"exists": False, "values": {}, "skipped": "non-windows"}
    try:
        key = winreg.OpenKey(winreg.HKEY_CURRENT_USER, REG_SUBKEY, 0, winreg.KEY_READ)
    except FileNotFoundError:
        return {"exists": False, "values": {}}
    values: dict[str, Any] = {}
    with key:
        idx = 0
        while True:
            try:
                name, data, reg_type = winreg.EnumValue(key, idx)
            except OSError:
                break
            idx += 1
            if isinstance(data, bytes):
                enc: Any = base64.b64encode(data).decode("ascii")
            elif isinstance(data, list):
                enc = list(data)
            else:
                enc = data
            values[name] = {"type": reg_type, "data": enc}
    return {"exists": True, "values": dict(sorted(values.items()))}


def take_snapshot(save_root: Path, profile_txt: Path | None = None) -> dict[str, Any]:
    files: dict[str, dict[str, Any]] = {}
    if save_root.exists():
        for p in sorted(save_root.rglob("*")):
            if p.is_file():
                rel = p.relative_to(save_root).as_posix()
                files[rel] = {"size": p.stat().st_size, "sha256": sha256_file(p)}
    profile: dict[str, Any] = {"exists": bool(profile_txt and profile_txt.exists())}
    if profile_txt and profile_txt.exists():
        profile["size"] = profile_txt.stat().st_size
        profile["sha256"] = sha256_file(profile_txt)
    return {
        "save_root": str(save_root),
        "profile_txt": str(profile_txt) if profile_txt else "",
        "reg_subkey": f"HKCU\\{REG_SUBKEY}",
        "files": files,
        "profile": profile,
        "registry": snapshot_registry(),
    }


def diff_snapshots(before: dict[str, Any], after: dict[str, Any]) -> list[str]:
    diffs: list[str] = []
    bf, af = before["files"], after["files"]
    for k in sorted(set(bf) | set(af)):
        if k not in bf:
            diffs.append(f"NEW_FILE: {k}")
        elif k not in af:
            diffs.append(f"DELETED_FILE: {k}")
        elif bf[k] != af[k]:
            diffs.append(f"MODIFIED_FILE: {k} ({bf[k]['sha256']} -> {af[k]['sha256']})")
    if before.get("profile") != after.get("profile"):
        diffs.append(f"PROFILE_TXT_CHANGED: {before.get('profile')} -> {after.get('profile')}")
    br, ar = before["registry"], after["registry"]
    if br["exists"] != ar["exists"]:
        diffs.append(f"REG_KEY_EXISTS_CHANGED: {br['exists']} -> {ar['exists']}")
    else:
        bv, av = br["values"], ar["values"]
        for k in sorted(set(bv) | set(av)):
            if k not in bv:
                diffs.append(f"NEW_REG_VALUE: {k}")
            elif k not in av:
                diffs.append(f"DELETED_REG_VALUE: {k}")
            elif bv[k] != av[k]:
                diffs.append(f"MODIFIED_REG_VALUE: {k}")
    return diffs


def main() -> int:
    ap = argparse.ArgumentParser()
    g = ap.add_mutually_exclusive_group(required=True)
    g.add_argument("--save", type=Path)
    g.add_argument("--verify", type=Path)
    ap.add_argument("--save-root", type=Path, default=DEFAULT_SAVE_ROOT)
    ap.add_argument("--profile-txt", type=Path, default=None, help="Optional path to <SteamGameDir>/Profile.txt")
    args = ap.parse_args()

    snap = take_snapshot(args.save_root, args.profile_txt)
    if args.save:
        args.save.parent.mkdir(parents=True, exist_ok=True)
        args.save.write_text(json.dumps(snap, indent=2, ensure_ascii=False), encoding="utf-8")
        print(f"SAVED: {args.save} (files={len(snap['files'])}, reg_values={len(snap['registry']['values'])})")
        return 0

    before = json.loads(args.verify.read_text(encoding="utf-8"))
    diffs = diff_snapshots(before, snap)
    if diffs:
        print(f"VERIFY_FAIL: {len(diffs)} change(s) detected:")
        for d in diffs[:50]:
            print(f"  - {d}")
        return 1
    print(f"VERIFY_PASS: 0 changes (files={len(snap['files'])}, reg_values={len(snap['registry']['values'])}, profile_match=True)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
