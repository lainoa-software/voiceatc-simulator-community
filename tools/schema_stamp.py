#!/usr/bin/env python3
"""Stamp `"schema": 3` on community JSON files gated by Steam builds."""
from __future__ import annotations

try:
    from .content_files import content_files
except ImportError:  # run as a script, or loaded by file path (tests)
    import sys
    from pathlib import Path

    if str(Path(__file__).resolve().parent) not in sys.path:
        sys.path.insert(0, str(Path(__file__).resolve().parent))
    from content_files import content_files

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
STAMP_VALUE = 3
STAMPED_FILENAMES: tuple[str, ...] = (
    "runway_configs.json",
    "runway_config.json",
    "mva.json",
    "tma_definitions.json",
    "tma_layout.json",
    "tma_coordination.json",
    "acc_definitions.json",
    "acc_layout.json",
    "acc_coordination.json",
    "sector_definitions.json",
    "colors.json",
    "style.json",
)
EXCLUDED_ROOTS: tuple[str, ...] = (
    "release/legacy_frozen/",
    ".voiceatc/",
)


def _is_excluded(rel_posix: str) -> bool:
    return any(rel_posix.startswith(prefix) for prefix in EXCLUDED_ROOTS)


def iter_registered_files(root: Path = ROOT) -> list[Path]:
    """Return sorted registered files under `root`, excluding frozen and generated roots."""
    found: list[Path] = []
    for basename in STAMPED_FILENAMES:
        for path in content_files(root, basename):
            rel = path.relative_to(root).as_posix()
            if not _is_excluded(rel):
                found.append(path)
    return sorted(set(found))


def _needs_stamp(payload: object) -> bool:
    if not isinstance(payload, dict):
        return False
    if "schema" not in payload:
        return True
    overrides = payload.get("airac_overrides")
    if isinstance(overrides, dict):
        for tier_doc in overrides.values():
            if isinstance(tier_doc, dict) and "schema" not in tier_doc:
                return True
    return False


def _stamp_dict(payload: dict[str, object]) -> dict[str, object]:
    if "schema" not in payload:
        stamped: dict[str, object] = {"schema": STAMP_VALUE}
        for key, value in payload.items():
            stamped[key] = value
    else:
        stamped = dict(payload)
    overrides = stamped.get("airac_overrides")
    if isinstance(overrides, dict):
        new_overrides: dict[str, object] = {}
        for tier_key, tier_doc in overrides.items():
            if isinstance(tier_doc, dict) and "schema" not in tier_doc:
                new_tier: dict[str, object] = {"schema": STAMP_VALUE}
                for k, v in tier_doc.items():
                    new_tier[k] = v
                new_overrides[tier_key] = new_tier
            else:
                new_overrides[tier_key] = tier_doc
        stamped["airac_overrides"] = new_overrides
    return stamped


def find_unstamped_files(root: Path = ROOT) -> list[Path]:
    """Return registered files missing `"schema"`."""
    missing: list[Path] = []
    for path in iter_registered_files(root):
        try:
            payload = json.loads(path.read_text(encoding="utf-8"))
        except Exception as exc:
            raise ValueError(f"{path}: invalid JSON ({exc})") from exc
        if _needs_stamp(payload):
            missing.append(path)
    return missing


def stamp_files(root: Path = ROOT) -> list[Path]:
    """Insert `"schema": 3` as the first key of any registered file lacking it."""
    written: list[Path] = []
    for path in iter_registered_files(root):
        payload = json.loads(path.read_text(encoding="utf-8"))
        if not _needs_stamp(payload):
            continue
        stamped = _stamp_dict(payload)
        path.write_text(json.dumps(stamped, indent=2, ensure_ascii=False) + "\n", encoding="utf-8", newline="\n")
        written.append(path)
    return written


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--check", action="store_true", help="Exit 1 if any registered file lacks 'schema'.")
    mode.add_argument("--write", action="store_true", help="Insert '\"schema\": 3' into files lacking it.")
    parser.add_argument("--root", type=Path, default=ROOT, help="Repository root.")
    args = parser.parse_args(argv)

    root = args.root.resolve()
    if args.write:
        written = stamp_files(root)
        for path in written:
            print(f"Stamped {path.relative_to(root).as_posix()}")
        return 0

    missing = find_unstamped_files(root)
    if missing:
        for path in missing:
            print(f"Missing \"schema\": {path.relative_to(root).as_posix()}", file=sys.stderr)
        return 1
    print(f"schema_stamp: OK ({len(iter_registered_files(root))} files stamped)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
