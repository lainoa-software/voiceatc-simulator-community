#!/usr/bin/env python3
"""Channel gates for community releases.

Content declares what it needs; builds declare what they can do. There are no
version numbers anywhere. The maintainer-edited ``.voiceatc/gates.json`` marks
new content (a file kind, a repo path glob, a route overlay under ``ROUTES/full/``
or a route lane) with ``requires``
(dotted capability names such as ``routes.starless_arrivals``) and/or ``channels``.

The default manifests and zips (the paths every build already reads) keep an
entry only when it has no ``requires`` and its ``channels`` is absent or lists
all three channels: a build that predates the capability system knows no
capability, so anything that requires one stays out of the default feed. The full
manifests under ``.voiceatc/full/`` keep everything plus the gate fields; builds
that read the full feed keep an entry when they have every required capability
and their channel is listed.

Contracts here carry no version keys. A file is identified by its path (and a
full manifest by its ``dataset``); readers ignore keys they do not know, and new
meaning arrives as new optional keys gated with ``requires``.
"""
from __future__ import annotations

try:
    from . import airac_overrides, tma_checker
    from .content_files import content_files
except ImportError:  # run as a script, or loaded by file path (tests)
    import sys
    from pathlib import Path

    if str(Path(__file__).resolve().parent) not in sys.path:
        sys.path.insert(0, str(Path(__file__).resolve().parent))
    import airac_overrides
    import tma_checker
    from content_files import content_files

import argparse
import fnmatch
import json
import re
import sys
from pathlib import Path


ROOT = Path(__file__).resolve().parent.parent
GATES_PATH = Path(".voiceatc") / "gates.json"
FULL_DIR = Path(".voiceatc") / "full"
CAPABILITY_FALLBACKS_DIR = Path("release") / "capability_fallbacks"
CAPABILITY_FALLBACKS_INDEX_PATH = CAPABILITY_FALLBACKS_DIR / "index.json"
CHANNELS = ("stable", "open-beta", "closed-beta")
# Datasets whose default output this producer filters (the release zips).
FILTERED_DATASETS = ("mva", "runway_configs", "sector_data", "misc_drawings", "color_profiles")
# Datasets served by lane (the API worker); a lane gate never touches a default path.
LANE_DATASETS = ("routes", "voice_priors", "snapshots")
# Routes also takes path gates, but only on the gated overlays under ROUTES/full/
# (tools/routes_full_feed.py). The default route tables are never gated.
ROUTES_OVERLAY_PREFIX = "ROUTES/full/"
GATE_SELECTORS = ("kind", "path", "lane")
GATE_RULES = ("requires", "channels")
CAPABILITY_RE = re.compile(r"^[a-z0-9_]+(\.[a-z0-9_]+)+$")
CAPABILITY_MAX_LENGTH = 64
KIND_RE = re.compile(r"^[a-z][a-z0-9_]*$")
LANE_RE = re.compile(r"^[a-z][a-z0-9_-]*$")


def validate_capability(name: object, label: str = "capability") -> str:
    """A capability name is lowercase dotted (``routes.starless_arrivals``), at most 64 characters."""
    if not isinstance(name, str) or len(name) > CAPABILITY_MAX_LENGTH or not CAPABILITY_RE.fullmatch(name):
        raise ValueError(
            f"{label}: {name!r} must be a lowercase dotted capability name such as 'routes.starless_arrivals'"
            f" (at most {CAPABILITY_MAX_LENGTH} characters)"
        )
    return name


def _read_json(path: Path) -> object:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception as exc:
        raise ValueError(f"{path}: invalid JSON ({exc})") from exc


def validate_gates(payload: object, label: str = str(GATES_PATH)) -> list[dict[str, object]]:
    if not isinstance(payload, dict):
        raise ValueError(f"{label}: must be a JSON object")
    # Tolerant reader: only "gates" is read; other top-level keys are ignored.
    if "gates" not in payload:
        raise ValueError(f"{label}: needs a gates array")
    gates = payload["gates"]
    if not isinstance(gates, list):
        raise ValueError(f"{label}: gates must be an array")
    result: list[dict[str, object]] = []
    for index, gate in enumerate(gates):
        where = f"{label}: gates[{index}]"
        if not isinstance(gate, dict):
            raise ValueError(f"{where} must be an object")
        unknown = set(gate) - {"dataset", *GATE_SELECTORS, *GATE_RULES}
        if unknown:
            raise ValueError(f"{where} has unknown keys {sorted(unknown)}")
        dataset = gate.get("dataset")
        selectors = [key for key in GATE_SELECTORS if key in gate]
        if len(selectors) != 1:
            raise ValueError(f"{where} needs exactly one of kind, path or lane")
        selector = selectors[0]
        if selector == "lane":
            if dataset not in LANE_DATASETS:
                raise ValueError(f"{where}: lane gates apply to {', '.join(LANE_DATASETS)}")
            if not isinstance(gate["lane"], str) or not LANE_RE.fullmatch(gate["lane"]):
                raise ValueError(f"{where}: lane must be a lowercase name")
        elif dataset == "routes":
            value = gate[selector]
            if selector != "path":
                raise ValueError(f"{where}: routes takes a path gate (an overlay under {ROUTES_OVERLAY_PREFIX}) or a lane gate")
            if not isinstance(value, str) or not value.startswith(ROUTES_OVERLAY_PREFIX) or ".." in value:
                raise ValueError(f"{where}: a routes path gate selects an overlay under {ROUTES_OVERLAY_PREFIX}")
            if "requires" not in gate:
                raise ValueError(f"{where}: a routes overlay gate needs requires")
        else:
            if dataset not in FILTERED_DATASETS:
                raise ValueError(f"{where}: dataset must be one of {', '.join(FILTERED_DATASETS)}")
            value = gate[selector]
            if selector == "kind" and (not isinstance(value, str) or not KIND_RE.fullmatch(value)):
                raise ValueError(f"{where}: kind must be a lowercase file kind such as 'style'")
            if selector == "path":
                if not isinstance(value, str) or not value.strip() or value.startswith("/") or ".." in value:
                    raise ValueError(f"{where}: path must be a repo-relative path or glob")
        if not any(key in gate for key in GATE_RULES):
            raise ValueError(f"{where} needs requires and/or channels")
        if "requires" in gate:
            requires = gate["requires"]
            if not isinstance(requires, list) or not requires:
                raise ValueError(f"{where}: requires must be a non-empty array of capability names")
            for name in requires:
                validate_capability(name, f"{where}: requires")
            if len(set(requires)) != len(requires):
                raise ValueError(f"{where}: duplicate capability in requires")
        if "channels" in gate:
            channels = gate["channels"]
            if not isinstance(channels, list) or not channels:
                raise ValueError(f"{where}: channels must be a non-empty array")
            for channel in channels:
                if channel not in CHANNELS:
                    raise ValueError(f"{where}: unknown channel {channel!r}")
            if len(set(channels)) != len(channels):
                raise ValueError(f"{where}: duplicate channel")
        result.append(dict(gate))
    return result


def load_gates(root: Path = ROOT) -> list[dict[str, object]]:
    path = root / GATES_PATH
    if not path.is_file():
        return []
    return validate_gates(_read_json(path), str(path))


def validate_capability_fallbacks(
    payload: object,
    root: Path = ROOT,
    label: str = str(CAPABILITY_FALLBACKS_INDEX_PATH),
) -> dict[str, dict[str, object]]:
    """Validate ``release/capability_fallbacks/index.json``: bundles, requires, and existing files."""
    if not isinstance(payload, dict):
        raise ValueError(f"{label}: must be a JSON object")
    result: dict[str, dict[str, object]] = {}
    for raw_bundle, entry in payload.items():
        if not isinstance(raw_bundle, str):
            raise ValueError(f"{label}: bundle key must be a string")
        bundle = raw_bundle.strip().replace("\\", "/").strip("/")
        if not bundle or raw_bundle.strip().startswith("/") or ".." in bundle.split("/"):
            raise ValueError(f"{label}: invalid bundle path {raw_bundle!r}")
        where = f"{label}: {bundle}"
        if not isinstance(entry, dict):
            raise ValueError(f"{where} must be an object")
        unknown = set(entry) - {"requires", "files"}
        if unknown:
            raise ValueError(f"{where} has unknown keys {sorted(unknown)}")
        requires = entry.get("requires")
        if not isinstance(requires, list) or not requires:
            raise ValueError(f"{where}: requires must be a non-empty array of capability names")
        for name in requires:
            validate_capability(name, f"{where}: requires")
        if len(set(requires)) != len(requires):
            raise ValueError(f"{where}: duplicate capability in requires")
        files = entry.get("files")
        if not isinstance(files, list) or not files:
            raise ValueError(f"{where}: files must be a non-empty array of file names")
        normalized_files: list[str] = []
        for raw_file in files:
            if not isinstance(raw_file, str) or not raw_file.strip():
                raise ValueError(f"{where}: file name must be a non-empty string")
            fname = raw_file.strip()
            if "/" in fname or "\\" in fname or fname in (".", ".."):
                raise ValueError(f"{where}: invalid file name {raw_file!r}")
            fallback_path = root / CAPABILITY_FALLBACKS_DIR / bundle / fname
            if not fallback_path.is_file():
                raise ValueError(f"{where}: missing fallback file '{fallback_path.relative_to(root).as_posix()}'")
            normalized_files.append(fname)
        if len(set(normalized_files)) != len(normalized_files):
            raise ValueError(f"{where}: duplicate file in files")
        result[bundle] = {"requires": list(requires), "files": normalized_files}
    return result


def load_capability_fallbacks(root: Path = ROOT) -> dict[str, dict[str, object]]:
    path = root / CAPABILITY_FALLBACKS_INDEX_PATH
    if not path.is_file():
        return {}
    return validate_capability_fallbacks(_read_json(path), root=root, label=str(path))


# Keys every build that reads the airspace files (community.airspace_files) accepts. Frozen: a
# key a build learns later never goes here; it gets a GATED_KEYS row instead.
BASELINE_KEYS: dict[str, frozenset[str]] = {
    "definitions_root": frozenset({"units", "positions", "zones"}),
    "layout_root": frozenset({"configurations", "runway_combinations"}),
    "coordination_root": frozenset({"agreements"}),
    "unit": frozenset({"id", "call_sign", "part_of", "title", "services", "airport", "unassigned_frequencies"}),
    "position": frozenset({"call_sign", "unit", "frequency", "roles"}),
    "zone": frozenset({"sector", "kind", "airport"}),
    "configuration_entry": frozenset({"positions", "airports", "valid_for_runways"}),
    "runway_combination": frozenset({"id", "title", "airports"}),
    "agreement": frozenset({"name", "from", "to", "arrives", "departs", "fix", "level", "runways"}),
}
# Keys older builds refuse, each with the capability a build that reads it declares. A file that
# uses one ships behind that capability, with an unmarked copy in release/capability_fallbacks/.
# "sub_centre" is a unit with part_of that works as a centre: older builds refuse its call_sign.
GATED_KEYS: dict[str, dict[str, str]] = {
    "position": {
        "airports": "community.seat_airports",
        "counters": "community.seat_counters",
        "map_kind": "community.position_map_kind",
        "seat_kind": "community.seat_kind",
        "name": "community.seat_kind",
    },
    "configuration_entry": {
        "acc_configurations": "community.acc_configuration_links",
        "preferred": "community.preferred_configurations",
    },
    "sub_centre": {"call_sign": "community.subcentre_call_sign"},
}
GATED_FILES = ("tma_definitions.json", "acc_definitions.json", "tma_layout.json", "acc_layout.json")
# The object kinds gated_keys_used visits; a GATED_KEYS row of another kind would go unchecked.
WALKED_KINDS = frozenset({"position", "sub_centre", "configuration_entry"})


def ungated_checker_keys() -> list[str]:
    """Keys tma_checker accepts that older builds may refuse but no capability covers."""
    return sorted(
        f"{kind}.{key}"
        for kind, keys in tma_checker.KEYS.items()
        for key in keys
        if key not in BASELINE_KEYS.get(kind, frozenset()) and key not in GATED_KEYS.get(kind, {})
    )


def _is_sub_centre(unit: dict) -> bool:
    services = unit.get("services")
    return bool(str(unit.get("part_of", "")).strip()) and (
        not isinstance(services, list) or not services or "center" in services
    )


def gated_keys_used(doc: object) -> dict[str, str]:
    """``kind.key`` -> capability for every gated key a definitions or layout document uses, in any AIRAC tier."""
    used: dict[str, str] = {}
    if not isinstance(doc, dict):
        return used

    def visit(kind: str, node: object) -> None:
        if isinstance(node, dict):
            for key in node.keys() & GATED_KEYS[kind].keys():
                used[f"{kind}.{key}"] = GATED_KEYS[kind][key]

    for _tier, variant in airac_overrides.documents(doc):
        for position in variant.get("positions") or []:
            visit("position", position)
        for unit in variant.get("units") or []:
            if isinstance(unit, dict) and _is_sub_centre(unit):
                visit("sub_centre", unit)
        configurations = variant.get("configurations")
        for by_id in (configurations.values() if isinstance(configurations, dict) else []):
            for entry in (by_id.values() if isinstance(by_id, dict) else []):
                visit("configuration_entry", entry)
    return used


def check_gated_keys(root: Path, fallbacks: dict[str, dict[str, object]]) -> list[str]:
    """A gated key reaches only builds that declare its capability; older builds get a copy without it."""
    problems = [
        f"tools/tma_checker.py accepts {key}, which older builds refuse: add it to GATED_KEYS in "
        "tools/release_gates.py with its capability"
        for key in ungated_checker_keys()
    ]
    problems += [
        f"tools/release_gates.py: GATED_KEYS gates {kind} keys, which gated_keys_used never visits"
        for kind in sorted(GATED_KEYS.keys() - WALKED_KINDS)
    ]
    for name in GATED_FILES:
        for path in content_files(root, name):
            bundle = path.parent.relative_to(root).as_posix()
            used = gated_keys_used(_read_json(path))
            entry = fallbacks.get(bundle, {})
            listed = name in entry.get("files", [])
            missing = sorted(set(used.values()) - set(entry.get("requires", [])))
            if used and not listed:
                problems.append(
                    f"{bundle}/{name} uses {', '.join(sorted(used))}, which older builds refuse: add a copy "
                    f"without them at {CAPABILITY_FALLBACKS_DIR.as_posix()}/{bundle}/{name} and list it in "
                    f"{CAPABILITY_FALLBACKS_INDEX_PATH.as_posix()} requiring {', '.join(missing)}"
                )
            elif missing:
                problems.append(
                    f"{CAPABILITY_FALLBACKS_INDEX_PATH.as_posix()}: {bundle} must also require "
                    f"{', '.join(missing)}, which {name} uses"
                )
            if listed:
                left = gated_keys_used(_read_json(root / CAPABILITY_FALLBACKS_DIR / bundle / name))
                if left:
                    problems.append(
                        f"{CAPABILITY_FALLBACKS_DIR.as_posix()}/{bundle}/{name} still carries "
                        f"{', '.join(sorted(left))}; older builds refuse it"
                    )
    return problems


def is_default_visible(rule: dict[str, object]) -> bool:
    """True when a build that knows no capabilities, on any channel, keeps this entry.

    Old builds know no capabilities, so any ``requires`` keeps the entry out of the
    default feed. A ``channels`` list keeps it only when it names all three channels.
    """
    if rule.get("requires"):
        return False
    channels = rule.get("channels")
    if isinstance(channels, list) and any(channel not in channels for channel in CHANNELS):
        return False
    return True


def _merge_rules(gates: list[dict[str, object]]) -> dict[str, object]:
    """Several gates on one item: every required capability and the common channels."""
    merged: dict[str, object] = {}
    for gate in gates:
        if "requires" in gate:
            current_requires = list(merged.get("requires", []))
            merged["requires"] = current_requires + [
                name for name in gate["requires"] if name not in current_requires
            ]
        if "channels" in gate:
            current_channels = merged.get("channels")
            allowed = list(gate["channels"])
            if isinstance(current_channels, list):
                allowed = [channel for channel in current_channels if channel in allowed]
            merged["channels"] = [channel for channel in CHANNELS if channel in allowed]
    return merged


def _matching_gates(
    gates: list[dict[str, object]],
    *,
    kind: str | None,
    paths: list[str],
) -> list[dict[str, object]]:
    matched: list[dict[str, object]] = []
    for gate in gates:
        if "kind" in gate and kind is not None and gate["kind"] == kind:
            matched.append(gate)
        elif "path" in gate and any(fnmatch.fnmatchcase(path, str(gate["path"])) for path in paths):
            matched.append(gate)
    return matched


def apply_gates(
    dataset: str,
    entries: dict[str, object],
    *,
    gates: list[dict[str, object]],
    archive_sources: dict[str, str] | None = None,
    required_kinds: tuple[str, ...] | None = None,
) -> dict[str, object]:
    """Split one dataset's entries into the default view and the annotated full-feed list.

    ``entries`` is the manifest's entry map (airports, bundles or profiles). An
    entry is either one file (``repo_path``) or a ``files`` map by kind. A gated
    file whose rule is not default-visible leaves the default entry; when that
    removes a required kind (``required_kinds``; ``None`` means every kind the
    entry has) or the last file, the whole entry leaves. Ungated data returns
    ``default`` equal to ``entries`` (same objects, same order).
    """
    dataset_gates = [gate for gate in gates if gate.get("dataset") == dataset and "lane" not in gate]
    sources = archive_sources or {}
    default: dict[str, object] = {}
    full_entries: list[dict[str, object]] = []
    for key, entry in entries.items():
        if not isinstance(entry, dict):
            raise ValueError(f"{dataset}: entry '{key}' must be an object")
        full_entry: dict[str, object] = {"id": key}
        files = entry.get("files")
        if isinstance(files, dict):
            kept_files: dict[str, object] = {}
            full_files: dict[str, object] = {}
            dropped_kinds: list[str] = []
            for kind, file_entry in files.items():
                repo_path = str(file_entry.get("repo_path", "")) if isinstance(file_entry, dict) else ""
                paths = [repo_path, sources.get(repo_path, repo_path)]
                matched_gates = _matching_gates(dataset_gates, kind=kind, paths=paths)
                if isinstance(file_entry, dict) and any(key in file_entry for key in GATE_RULES):
                    matched_gates = [
                        {key: file_entry[key] for key in GATE_RULES if key in file_entry},
                        *matched_gates,
                    ]
                rule = _merge_rules(matched_gates)
                full_files[kind] = {**file_entry, **rule} if rule else file_entry
                if rule and not is_default_visible(rule):
                    dropped_kinds.append(kind)
                else:
                    kept_files[kind] = file_entry
            required = tuple(files) if required_kinds is None else required_kinds
            entry_survives = bool(kept_files) and not any(kind in required for kind in dropped_kinds)
            if entry_survives:
                default[key] = entry if not dropped_kinds else {**entry, "files": kept_files}
            full_entry.update({**entry, "files": full_files})
        else:
            repo_path = str(entry.get("repo_path", ""))
            paths = [repo_path, sources.get(repo_path, repo_path)]
            rule = _merge_rules(_matching_gates(dataset_gates, kind=None, paths=paths))
            if not rule or is_default_visible(rule):
                default[key] = entry
            full_entry.update({**entry, **rule})
        full_entries.append(full_entry)
    return {"default": default, "full_entries": full_entries}


def entry_repo_paths(entries: dict[str, object]) -> list[str]:
    paths: set[str] = set()
    for entry in entries.values():
        if not isinstance(entry, dict):
            continue
        files = entry.get("files")
        if isinstance(files, dict):
            paths.update(str(item["repo_path"]) for item in files.values() if isinstance(item, dict))
        elif "repo_path" in entry:
            paths.add(str(entry["repo_path"]))
    return sorted(paths)


def build_full_manifest(
    *,
    dataset: str,
    full_entries: list[dict[str, object]],
    repo: str,
    release_tag: str,
    commit_sha: str,
    published_at: str,
    asset: dict[str, object] | None,
    download_url: str = "",
) -> dict[str, object]:
    manifest: dict[str, object] = {
        "dataset": dataset,
        "repo": repo,
        "release_tag": release_tag.strip(),
        "commit_sha": commit_sha.strip(),
        "published_at": published_at.strip(),
        "generated_at": published_at.strip(),
        "entry_count": len(full_entries),
        "entries": full_entries,
    }
    if asset is not None:
        manifest["asset_name"] = str(asset["asset_name"])
        manifest["download_url"] = download_url
        manifest["sha256"] = str(asset["sha256"])
        manifest["size_bytes"] = int(asset["size_bytes"])
    return manifest


def full_manifest_path(dataset: str, root: Path = ROOT) -> Path:
    return root / FULL_DIR / f"{dataset}_manifest.json"


def main() -> int:
    parser = argparse.ArgumentParser(description="Validate .voiceatc/gates.json.")
    parser.add_argument("--validate-only", action="store_true", help="Validate the gates file (the default action)")
    parser.parse_args()
    try:
        gates = load_gates(ROOT)
        fallbacks = load_capability_fallbacks(ROOT)
        problems = check_gated_keys(ROOT, fallbacks)
    except Exception as exc:
        print(str(exc), file=sys.stderr)
        return 1
    for problem in problems:
        print(problem, file=sys.stderr)
    if problems:
        return 1
    print(f"Validated {len(gates)} gates and {len(fallbacks)} capability fallback bundle(s).")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
