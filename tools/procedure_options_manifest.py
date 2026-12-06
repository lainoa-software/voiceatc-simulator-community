#!/usr/bin/env python3
"""Validate procedure_options.json files and generate the community manifest.

A procedure_options.json file carries per-procedure attributes for an airport,
keyed by procedure ident inside `stars` / `sids` / `iaps` buckets. The attribute
consumed by the simulator are `spawn_enabled` (whether auto-traffic may be
assigned the procedure) and `init_climb` (the initial cleared altitude in feet
for a generated departure). A STAR entry may also carry `join_from`, the fixes
whose arrivals join that STAR although it does not start there. A top-level SID
entry may carry `aircraft_types`, ICAO types that take it instead of the same
exit's SID off the same runway, even when `spawn_enabled` is false for other
traffic (keep it false so builds that predate the key leave it off). The
per-procedure object remains open for future
attributes without changing this tool or the file's distribution.

An optional top-level `runways` object lets a curator override the per-procedure
flag for a specific landing/departure direction: each key is a bare runway token
(e.g. "25") whose `stars`/`sids`/`iaps` sub-objects use the same per-procedure
shape. The simulator resolves per-runway override → global per-procedure value →
the matching default → the built-in fallback.

A `sids` or `stars` key may leave out the AIRAC revision digit: `MARUN.E` is the
basic indicator MARUN with route letter E, which the simulator resolves to the loaded
navdata's MARU5E or MARU6E. Builds before `community.procedure_route_keys` read such a
key as a literal name, so it is allowed only inside `airac_overrides` tiers; the
top-level document keeps exact names, and the full manifest requires the capability.

Validation here is structural only (the same scope as constraints_manifest.py):
JSON shape, airport==folder, bucket/entry types, boolean flags. Procedure idents
are NOT cross-checked against navdata (none ships in this repo); a mistyped ident
is a harmless no-op in-game (it simply matches nothing and stays enabled).
"""
from __future__ import annotations

try:
    from . import airac_overrides, sector_legacy_projection
    from .content_files import content_files
except ImportError:  # run as a script, or loaded by file path (tests)
    import sys
    from pathlib import Path

    if str(Path(__file__).resolve().parent) not in sys.path:
        sys.path.insert(0, str(Path(__file__).resolve().parent))
    import airac_overrides
    import sector_legacy_projection
    from content_files import content_files

import argparse
import hashlib
import json
import re
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable

TOOLS_DIR = Path(__file__).resolve().parent
if str(TOOLS_DIR) not in sys.path:
    sys.path.insert(0, str(TOOLS_DIR))

from legacy_contract import LEGACY_PROCEDURE_OPTIONS_MANIFEST_SCHEMA_VERSION


ROOT = Path(__file__).resolve().parent.parent
MANIFEST_PATH = ROOT / ".voiceatc" / "procedure_options_manifest.json"
USE_MANIFEST_PATH = ROOT / ".voiceatc" / "procedure_use_manifest.json"
CLIMB_MANIFEST_PATH = ROOT / ".voiceatc" / "initial_climb_manifest.json"
VARIANTS_MANIFEST_PATH = ROOT / ".voiceatc" / "departure_variants_manifest.json"
REPO_NAME = "lainoa-software/voiceatc-simulator-community"
OPTIONS_FILENAME = "procedure_options.json"
USE_FILENAME = "procedure_use.json"
CLIMB_FILENAME = "initial_climb.json"
VARIANTS_FILENAME = "departure_variants.json"
BUCKETS = ("stars", "sids", "iaps")
USE_BUCKETS = ("sids", "stars", "approaches", "transitions")
USE_ROW_KINDS = ("all", "sids", "stars", "approaches", "transitions")
USE_ROW_KEYS = {"kind", "spawn", "configs", "runways", "aircraft", "join_from", *USE_ROW_KINDS[1:]}
CLIMB_RULE_KINDS = ("route_contains", "aircraft_type", "utc_window", "fallback")
CLIMB_PATH_TERMS = ("IF", "TF", "DF", "CF", "CA", "VA", "VM", "FM")
CLIMB_LEG_TYPES = {
    "initial_fix", "track_to_fix", "direct_to_fix", "course_to_fix",
    "course_to_altitude", "heading_to_altitude", "heading_to_manual",
    "course_to_manual", "from_fix_manual", "radius_to_fix", "constant_radius_arc",
    "arc_to_fix", "dme_arc", "course_to_dme", "course_to_intercept", "course_to_radial",
    "fix_to_altitude", "track_to_distance", "fix_to_dme", "heading_to_dme",
    "heading_to_intercept", "heading_to_radial", "hold_manual", "hold_single",
}
RUNWAY_TOKEN_RE = re.compile(r"^[0-9]{1,2}[LRCB]?$")
NAVAID_IDENT_RE = re.compile(r"^[A-Z0-9]{2,8}$")
ROUTE_KEY_RE = re.compile(r"^[A-Z0-9]{2,5}\.[A-Z]$")
ROUTE_KEYS_CAPABILITY = "community.procedure_route_keys"
VALIDATION_REPAIR_HINT = (
    "This manifest is CI-owned: format-all-json.yml refreshes it after every merge and "
    "daily-release.yml rebuilds it nightly, both with --write. A failure here means the "
    "writer and the checker disagree, which is a tooling bug rather than a contribution "
    "problem. Contributions are gated on --validate-sources, which ignores this manifest."
)


def options_files(root: Path = ROOT) -> list[Path]:
    return content_files(root, OPTIONS_FILENAME)


def use_files(root: Path = ROOT) -> list[Path]:
    return content_files(root, USE_FILENAME)


def climb_files(root: Path = ROOT) -> list[Path]:
    return content_files(root, CLIMB_FILENAME)


def variant_files(root: Path = ROOT) -> list[Path]:
    return content_files(root, VARIANTS_FILENAME)


def ensure_text_field(value: object, label: str, path: Path) -> str:
    if not isinstance(value, str):
        raise ValueError(f"{path}: '{label}' must be a string")
    text = value.strip()
    if not text:
        raise ValueError(f"{path}: '{label}' must not be empty")
    return text


def _canonical_repo_bytes(raw_bytes: bytes) -> bytes:
    """Match the LF bytes stored and served by Git, regardless of checkout EOL."""
    return raw_bytes.replace(b"\r\n", b"\n").replace(b"\r", b"\n")


def _positive_number(value: object, where: str, path: Path) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)) or value <= 0:
        raise ValueError(f"{path}: {where} must be a positive number")
    return float(value)


def _heading(value: object, where: str, path: Path) -> float:
    heading = _positive_number(value, where, path)
    if heading > 360:
        raise ValueError(f"{path}: {where} must be between 1 and 360 degrees")
    return heading


def _navaid_ident(value: object, where: str, path: Path) -> str:
    ident = ensure_text_field(value, where, path).upper()
    if not NAVAID_IDENT_RE.fullmatch(ident):
        raise ValueError(f"{path}: {where} must be a 2-8 character navaid ident")
    return ident


def _validate_crossing_candidate(candidate: object, where: str, path: Path) -> None:
    if not isinstance(candidate, dict):
        raise ValueError(f"{path}: {where} must be a JSON object")
    kind = ensure_text_field(candidate.get("kind"), f"{where}.kind", path).lower()
    if kind not in ("dme", "radial"):
        raise ValueError(f"{path}: {where}.kind must be 'dme' or 'radial'")
    _navaid_ident(candidate.get("navaid"), f"{where}.navaid", path)
    if kind == "dme":
        _positive_number(candidate.get("distance_nm"), f"{where}.distance_nm", path)
    else:
        _heading(candidate.get("radial"), f"{where}.radial", path)


def _validate_containment(assertions: object, where: str, path: Path) -> None:
    if not isinstance(assertions, list) or not assertions:
        raise ValueError(f"{path}: {where} must be a non-empty array")
    for index, assertion in enumerate(assertions):
        item_where = f"{where}[{index}]"
        if not isinstance(assertion, dict):
            raise ValueError(f"{path}: {item_where} must be a JSON object")
        kind = ensure_text_field(assertion.get("kind"), f"{item_where}.kind", path).lower()
        if kind not in ("east_of_radial", "max_dme"):
            raise ValueError(f"{path}: {item_where}.kind is unsupported")
        _navaid_ident(assertion.get("navaid"), f"{item_where}.navaid", path)
        if kind == "east_of_radial":
            _heading(assertion.get("radial"), f"{item_where}.radial", path)
        else:
            _positive_number(assertion.get("distance_nm"), f"{item_where}.distance_nm", path)


def _validate_climb_leg(leg: object, where: str, path: Path) -> None:
    if not isinstance(leg, dict):
        raise ValueError(f"{path}: {where} must be a JSON object")
    if "type" in leg:
        leg_type = ensure_text_field(leg.get("type"), f"{where}.type", path).lower()
        if leg_type not in CLIMB_LEG_TYPES:
            raise ValueError(f"{path}: {where}.type '{leg_type}' is unsupported")
        term = sector_legacy_projection._LEG_TYPE_TO_TERM.get(leg_type, "")
    else:
        term = ensure_text_field(leg.get("path_term"), f"{where}.path_term", path).upper()
        if term not in CLIMB_PATH_TERMS:
            raise ValueError(f"{path}: {where}.path_term '{term}' is unsupported")
    if "ident" in leg:
        ensure_text_field(leg["ident"], f"{where}.ident", path)
    if "course" in leg:
        _heading(leg["course"], f"{where}.course", path)
    if term in ("CA", "VA", "VM", "FM", "CF") and "course" not in leg:
        raise ValueError(f"{path}: {where}.course is required for {term}")
    if "turn_direction" in leg:
        turn = ensure_text_field(leg["turn_direction"], f"{where}.turn_direction", path).upper()
        if turn not in ("L", "R"):
            raise ValueError(f"{path}: {where}.turn_direction must be 'L' or 'R'")
    for key in ("altitude1", "altitude2", "speed_limit", "distance_nm"):
        if key in leg:
            _positive_number(leg[key], f"{where}.{key}", path)
    if "altitude_description" in leg:
        desc = ensure_text_field(leg["altitude_description"], f"{where}.altitude_description", path).upper()
        if desc not in ("+", "-", "@", "B"):
            raise ValueError(f"{path}: {where}.altitude_description is unsupported")
    if "recommended_navaid" in leg:
        _navaid_ident(leg["recommended_navaid"], f"{where}.recommended_navaid", path)
    if "endpoint" in leg:
        endpoint = leg["endpoint"]
        if not isinstance(endpoint, dict):
            raise ValueError(f"{path}: {where}.endpoint must be a JSON object")
        if str(endpoint.get("kind", "")).lower() != "radial_dme":
            raise ValueError(f"{path}: {where}.endpoint.kind must be 'radial_dme'")
        _navaid_ident(endpoint.get("navaid"), f"{where}.endpoint.navaid", path)
        _heading(endpoint.get("radial"), f"{where}.endpoint.radial", path)
        _positive_number(endpoint.get("distance_nm"), f"{where}.endpoint.distance_nm", path)
    if "crossing" in leg:
        crossing = leg["crossing"]
        if not isinstance(crossing, dict):
            raise ValueError(f"{path}: {where}.crossing must be a JSON object")
        ensure_text_field(crossing.get("id"), f"{where}.crossing.id", path)
        first_of = crossing.get("first_of")
        if not isinstance(first_of, list) or len(first_of) < 2:
            raise ValueError(f"{path}: {where}.crossing.first_of must contain at least two alternatives")
        for index, candidate in enumerate(first_of):
            _validate_crossing_candidate(candidate, f"{where}.crossing.first_of[{index}]", path)
        for key in ("altitude1", "altitude2"):
            if key in crossing:
                _positive_number(crossing[key], f"{where}.crossing.{key}", path)
    if "containment" in leg:
        _validate_containment(leg["containment"], f"{where}.containment", path)


def _validate_auto_rule(rule: object, where: str, path: Path) -> str:
    if not isinstance(rule, dict):
        raise ValueError(f"{path}: {where} must be a JSON object")
    kind = ensure_text_field(rule.get("kind"), f"{where}.kind", path).lower()
    if kind not in CLIMB_RULE_KINDS:
        raise ValueError(f"{path}: {where}.kind '{kind}' is unsupported")
    if kind in ("route_contains", "aircraft_type"):
        values = rule.get("values")
        if not isinstance(values, list) or not values:
            raise ValueError(f"{path}: {where}.values must be a non-empty array")
        for index, value in enumerate(values):
            ensure_text_field(value, f"{where}.values[{index}]", path)
    elif kind == "utc_window":
        start = rule.get("start_minute")
        end = rule.get("end_minute")
        if isinstance(start, bool) or not isinstance(start, int) or not 0 <= start < 1440:
            raise ValueError(f"{path}: {where}.start_minute must be an integer from 0 to 1439")
        if isinstance(end, bool) or not isinstance(end, int) or not 0 <= end <= 1440:
            raise ValueError(f"{path}: {where}.end_minute must be an integer from 0 to 1440")
        if start == end:
            raise ValueError(f"{path}: {where} UTC window must not be empty")
    return kind


def _validate_climb_variants(container: object, where: str, path: Path) -> None:
    if not isinstance(container, list) or not container:
        raise ValueError(f"{path}: {where} must be a non-empty array")
    seen_ids: set[str] = set()
    fallback_indices: list[int] = []
    for index, variant in enumerate(container):
        variant_where = f"{where}[{index}]"
        if not isinstance(variant, dict):
            raise ValueError(f"{path}: {variant_where} must be a JSON object")
        variant_id = ensure_text_field(variant.get("id"), f"{variant_where}.id", path).upper()
        if variant_id in seen_ids:
            raise ValueError(f"{path}: duplicate climb variant id '{variant_id}'")
        seen_ids.add(variant_id)
        ensure_text_field(variant.get("display_name"), f"{variant_where}.display_name", path)
        runways = variant.get("runways")
        if not isinstance(runways, list) or not runways:
            raise ValueError(f"{path}: {variant_where}.runways must be a non-empty array")
        for runway_index, runway in enumerate(runways):
            token = ensure_text_field(runway, f"{variant_where}.runways[{runway_index}]", path).upper()
            if not RUNWAY_TOKEN_RE.fullmatch(token):
                raise ValueError(f"{path}: {variant_where}.runways[{runway_index}] is invalid")
        kind = _validate_auto_rule(variant.get("auto_rule"), f"{variant_where}.auto_rule", path)
        if kind == "fallback":
            fallback_indices.append(index)
        legs = variant.get("legs")
        if not isinstance(legs, list) or not legs:
            raise ValueError(f"{path}: {variant_where}.legs must be a non-empty array")
        for leg_index, leg in enumerate(legs):
            _validate_climb_leg(leg, f"{variant_where}.legs[{leg_index}]", path)
    if fallback_indices != [len(container) - 1]:
        raise ValueError(f"{path}: {where} must contain exactly one final fallback rule")


def _validate_option_entry(
    container: object,
    where: str,
    path: Path,
    allow_climb_variants: bool = False,
    allow_join_from: bool = False,
    allow_aircraft_types: bool = False,
) -> None:
    if not isinstance(container, dict):
        raise ValueError(f"{path}: {where} must be a JSON object")
    if "spawn_enabled" in container and not isinstance(container["spawn_enabled"], bool):
        raise ValueError(f"{path}: {where}.spawn_enabled must be true or false")
    if "init_climb" in container:
        init_climb = container["init_climb"]
        if isinstance(init_climb, bool) or not isinstance(init_climb, int) or init_climb <= 0:
            raise ValueError(f"{path}: {where}.init_climb must be a positive integer feet value")
    if "climb_variants" in container:
        if not allow_climb_variants:
            raise ValueError(f"{path}: {where}.climb_variants is only supported on SID entries")
        _validate_climb_variants(container["climb_variants"], f"{where}.climb_variants", path)
    if "join_from" in container:
        if not allow_join_from:
            raise ValueError(f"{path}: {where}.join_from is only supported on STAR entries")
        join_from = container["join_from"]
        if not isinstance(join_from, list) or not all(
            isinstance(fix, str) and fix.strip() for fix in join_from
        ):
            raise ValueError(f"{path}: {where}.join_from must be an array of fix idents")
    if "aircraft_types" in container:
        if not allow_aircraft_types:
            raise ValueError(f"{path}: {where}.aircraft_types is only supported on top-level SID entries")
        aircraft_types = container["aircraft_types"]
        if not isinstance(aircraft_types, list) or not aircraft_types or not all(
            isinstance(code, str) and code.strip() for code in aircraft_types
        ):
            raise ValueError(f"{path}: {where}.aircraft_types must be a non-empty array of ICAO type codes")


def _validate_transitions(container: object, where: str, path: Path) -> None:
    """Validate a `transitions` block: an optional blanket `spawn_enabled` bool
    (forbids/allows every approach feeder at once) plus optional per-feeder
    `{spawn_enabled: bool}` objects keyed by transition ident."""
    if not isinstance(container, dict):
        raise ValueError(f"{path}: '{where}' must be a JSON object")
    for key, value in container.items():
        if key == "spawn_enabled":
            if not isinstance(value, bool):
                raise ValueError(f"{path}: {where}.spawn_enabled must be true or false")
            continue
        _validate_option_entry(value, f"{where}.{key}", path)


def _validate_buckets(payload: dict[str, object], prefix: str, path: Path) -> None:
    for bucket in BUCKETS:
        if bucket not in payload:
            continue
        bucket_payload = payload[bucket]
        if not isinstance(bucket_payload, dict):
            raise ValueError(f"{path}: '{prefix}{bucket}' must be a JSON object")
        for proc_ident, entry in bucket_payload.items():
            _validate_option_entry(
                entry,
                f"{prefix}{bucket}.{proc_ident}",
                path,
                allow_climb_variants=bucket == "sids",
                allow_join_from=bucket == "stars",
                allow_aircraft_types=bucket == "sids" and prefix == "",
            )


def _validate_direction_overrides(
    payload: dict[str, object],
    key: str,
    path: Path,
) -> None:
    if key not in payload:
        return
    overrides = payload[key]
    if not isinstance(overrides, dict):
        raise ValueError(f"{path}: '{key}' must be a JSON object")
    for override_key, override_payload in overrides.items():
        if not isinstance(override_key, str) or not override_key.strip():
            raise ValueError(f"{path}: {key} key must be a non-empty string")
        if not isinstance(override_payload, dict):
            raise ValueError(f"{path}: '{key}.{override_key}' must be a JSON object")
        _validate_buckets(override_payload, f"{key}.{override_key}.", path)
        if "transitions" in override_payload:
            _validate_transitions(
                override_payload["transitions"],
                f"{key}.{override_key}.transitions",
                path,
            )


def validate_options_schema(payload: dict[str, object], path: Path) -> None:
    if "defaults" in payload:
        _validate_option_entry(payload["defaults"], "defaults", path)
    for key in ("schema_version", "airac_min"):
        if key in payload and not isinstance(payload[key], int):
            raise ValueError(f"{path}: '{key}' must be an integer")
    _validate_buckets(payload, "", path)
    if "transitions" in payload:
        _validate_transitions(payload["transitions"], "transitions", path)
    _validate_direction_overrides(payload, "runways", path)
    _validate_direction_overrides(payload, "runway_ends", path)
    _validate_direction_overrides(payload, "configs", path)
    _validate_direction_overrides(payload, "runway_configs", path)


def validate_options_file(path: Path, root: Path = ROOT) -> dict[str, object]:
    raw_bytes = path.read_bytes()
    canonical_bytes = _canonical_repo_bytes(raw_bytes)
    try:
        payload = json.loads(raw_bytes.decode("utf-8"))
    except Exception as exc:
        raise ValueError(f"{path}: invalid JSON ({exc})") from exc
    airac_overrides.validate_references(payload, path)
    result = {}
    for tier, document in airac_overrides.documents(payload):
        checked = _validate_options_document(document, path, root, raw_bytes, tier)
        if not tier:
            _reject_route_keys(document, path)
            result = checked
    return result


def _reject_route_keys(document: dict, path: Path) -> None:
    payloads = [("", document)]
    for axis in ("runways", "runway_ends", "configs", "runway_configs"):
        for name, payload in (document.get(axis) or {}).items():
            payloads.append((f"{axis}.{name}.", payload))
    for prefix, payload in payloads:
        for bucket in ("sids", "stars"):
            for key in payload.get(bucket) or {}:
                if ROUTE_KEY_RE.fullmatch(str(key).strip().upper()):
                    raise ValueError(
                        f"{path}: {prefix}{bucket}.{key} is a digit-free key, which older builds read "
                        "as a literal name; put it in both airac_overrides tiers and keep exact names "
                        "at the top level"
                    )


def _validate_options_document(payload: dict, path: Path, root: Path, raw_bytes: bytes, tier: str) -> dict:
    canonical_bytes = _canonical_repo_bytes(raw_bytes)

    if not isinstance(payload, dict):
        raise ValueError(f"{path}: procedure options file must be a JSON object")

    airport = ensure_text_field(payload.get("airport"), "airport", path).upper()
    parent_folder = path.parent.name.strip().upper()
    if airport != parent_folder:
        raise ValueError(f"{path}: airport '{airport}' must match parent folder '{parent_folder}'")

    validate_options_schema(payload, path)

    repo_path = path.relative_to(root).as_posix()
    return {
        "airport": airport,
        "repo_path": repo_path,
        "sha256": hashlib.sha256(canonical_bytes).hexdigest(),
        "size_bytes": len(canonical_bytes),
    }


def existing_published_at(path: Path = MANIFEST_PATH) -> str:
    """Read the stable publication time for byte-only maintenance rewrites."""
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except Exception as exc:
        raise ValueError(f"{path}: invalid or missing manifest ({exc})") from exc
    value = str(payload.get("published_at", "")) if isinstance(payload, dict) else ""
    try:
        datetime.strptime(value, "%Y-%m-%dT%H:%M:%SZ")
    except ValueError as exc:
        raise ValueError(f"{path}: published_at must be an ISO-8601 UTC timestamp") from exc
    return value


def _require_schema3(payload: dict, path: Path) -> None:
    schema = payload.get("schema")
    if isinstance(schema, bool) or schema != 3:
        raise ValueError(f"{path}: 'schema' must be 3")


def _reject_route_keys_in_use(document: dict, path: Path) -> None:
    for index, row in enumerate(document.get("use", []) or []):
        if not isinstance(row, dict):
            continue
        for bucket in ("sids", "stars"):
            for key in row.get(bucket) or []:
                if ROUTE_KEY_RE.fullmatch(str(key).strip().upper()):
                    raise ValueError(
                        f"{path}: use[{index}].{bucket}.{key} is a digit-free key, which older builds read "
                        "as a literal name; put it in both airac_overrides tiers and keep exact names "
                        "at the top level"
                    )


def validate_use_file(path: Path, root: Path = ROOT) -> dict[str, object]:
    raw_bytes = path.read_bytes()
    canonical_bytes = _canonical_repo_bytes(raw_bytes)
    try:
        payload = json.loads(raw_bytes.decode("utf-8"))
    except Exception as exc:
        raise ValueError(f"{path}: invalid JSON ({exc})") from exc
    airac_overrides.validate_references(payload, path)
    result = {}
    for tier, document in airac_overrides.documents(payload):
        _require_schema3(document, path)
        airport = ensure_text_field(document.get("airport"), "airport", path).upper()
        if airport != path.parent.name.strip().upper():
            raise ValueError(f"{path}: airport '{airport}' must match parent folder '{path.parent.name}'")
        use = document.get("use")
        if not isinstance(use, list):
            raise ValueError(f"{path}: 'use' must be an array")
        for idx, row in enumerate(use):
            if not isinstance(row, dict):
                raise ValueError(f"{path}: use[{idx}] must be an object")
            if "kind" in row and row["kind"] not in USE_ROW_KINDS:
                raise ValueError(f"{path}: use[{idx}].kind is invalid")
            unknown = sorted(set(row) - USE_ROW_KEYS)
            if unknown:
                raise ValueError(
                    f"{path}: use[{idx}] has unknown key(s) {', '.join(unknown)}; the game ignores them, so the row "
                    "matches every procedure of its kind. Name procedures in the bucket itself, e.g. "
                    '{"sids": ["ABC1D"], "spawn": false}'
                )
            if "spawn" in row and not isinstance(row["spawn"], bool):
                raise ValueError(f"{path}: use[{idx}].spawn must be boolean")
        if not tier:
            _reject_route_keys_in_use(document, path)
            result = {
                "airport": airport,
                "repo_path": path.relative_to(root).as_posix(),
                "sha256": hashlib.sha256(canonical_bytes).hexdigest(),
                "size_bytes": len(canonical_bytes),
            }
    return result


def validate_climb_file(path: Path, root: Path = ROOT) -> dict[str, object]:
    raw_bytes = path.read_bytes()
    canonical_bytes = _canonical_repo_bytes(raw_bytes)
    try:
        payload = json.loads(raw_bytes.decode("utf-8"))
    except Exception as exc:
        raise ValueError(f"{path}: invalid JSON ({exc})") from exc
    airac_overrides.validate_references(payload, path)
    result = {}
    for tier, document in airac_overrides.documents(payload):
        _require_schema3(document, path)
        airport = ensure_text_field(document.get("airport"), "airport", path).upper()
        if airport != path.parent.name.strip().upper():
            raise ValueError(f"{path}: airport '{airport}' must match parent folder '{path.parent.name}'")
        if "initial_climb_ft" in document:
            ic = document["initial_climb_ft"]
            if isinstance(ic, bool) or not isinstance(ic, int) or ic <= 0:
                raise ValueError(f"{path}: initial_climb_ft must be a positive integer")
        if "exceptions" in document:
            ex_list = document["exceptions"]
            if not isinstance(ex_list, list):
                raise ValueError(f"{path}: 'exceptions' must be an array")
            for idx, ex in enumerate(ex_list):
                if not isinstance(ex, dict):
                    raise ValueError(f"{path}: exceptions[{idx}] must be an object")
                ic = ex.get("initial_climb_ft")
                if isinstance(ic, bool) or not isinstance(ic, int) or ic <= 0:
                    raise ValueError(f"{path}: exceptions[{idx}].initial_climb_ft must be a positive integer")
        if not tier:
            result = {
                "airport": airport,
                "repo_path": path.relative_to(root).as_posix(),
                "sha256": hashlib.sha256(canonical_bytes).hexdigest(),
                "size_bytes": len(canonical_bytes),
            }
    return result


def validate_variants_file(path: Path, root: Path = ROOT) -> dict[str, object]:
    raw_bytes = path.read_bytes()
    canonical_bytes = _canonical_repo_bytes(raw_bytes)
    try:
        payload = json.loads(raw_bytes.decode("utf-8"))
    except Exception as exc:
        raise ValueError(f"{path}: invalid JSON ({exc})") from exc
    airac_overrides.validate_references(payload, path)
    result = {}
    for tier, document in airac_overrides.documents(payload):
        _require_schema3(document, path)
        airport = ensure_text_field(document.get("airport"), "airport", path).upper()
        if airport != path.parent.name.strip().upper():
            raise ValueError(f"{path}: airport '{airport}' must match parent folder '{path.parent.name}'")
        sids = document.get("sids")
        if not isinstance(sids, dict):
            raise ValueError(f"{path}: 'sids' must be an object")
        for sid_id, sid_entry in sids.items():
            if not isinstance(sid_entry, dict) or "variants" not in sid_entry:
                raise ValueError(f"{path}: sids.{sid_id}.variants is required")
            _validate_climb_variants(sid_entry["variants"], f"sids.{sid_id}.variants", path)
        if not tier:
            result = {
                "airport": airport,
                "repo_path": path.relative_to(root).as_posix(),
                "sha256": hashlib.sha256(canonical_bytes).hexdigest(),
                "size_bytes": len(canonical_bytes),
            }
    return result


def _build_kind_manifest(
    files: list[Path],
    validator: Callable[[Path, Path], dict[str, object]],
    label: str,
    root: Path = ROOT,
    published_at: str | None = None,
) -> dict[str, object]:
    airports: dict[str, dict[str, object]] = {}
    for path in files:
        entry = validator(path, root)
        airport = str(entry["airport"])
        if airport in airports:
            raise ValueError(f"duplicate airport '{airport}' across {label} files")
        airports[airport] = {
            "repo_path": entry["repo_path"],
            "sha256": entry["sha256"],
            "size_bytes": entry["size_bytes"],
        }
    if published_at is None:
        published_at = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    return {
        "schema_version": LEGACY_PROCEDURE_OPTIONS_MANIFEST_SCHEMA_VERSION,
        "repo": REPO_NAME,
        "airports": dict(sorted(airports.items())),
        "published_at": published_at,
    }


def build_use_manifest(
    root: Path = ROOT,
    published_at: str | None = None,
) -> dict[str, object]:
    return _build_kind_manifest(use_files(root), validate_use_file, "procedure use", root, published_at)


def build_climb_manifest(
    root: Path = ROOT,
    published_at: str | None = None,
) -> dict[str, object]:
    return _build_kind_manifest(climb_files(root), validate_climb_file, "initial climb", root, published_at)


def build_variants_manifest(
    root: Path = ROOT,
    published_at: str | None = None,
) -> dict[str, object]:
    return _build_kind_manifest(variant_files(root), validate_variants_file, "departure variants", root, published_at)


def build_manifest(
    root: Path = ROOT,
    published_at: str | None = None,
) -> dict[str, object]:
    airports: dict[str, dict[str, object]] = {}
    by_folder: dict[Path, list[tuple[str, Path]]] = {}
    for path in use_files(root):
        by_folder.setdefault(path.parent, []).append(("use", path))
    for path in climb_files(root):
        by_folder.setdefault(path.parent, []).append(("climb", path))
    for path in variant_files(root):
        by_folder.setdefault(path.parent, []).append(("variants", path))
    for path in options_files(root):
        by_folder.setdefault(path.parent, []).append(("legacy", path))

    validators = {
        "use": validate_use_file,
        "climb": validate_climb_file,
        "variants": validate_variants_file,
        "legacy": validate_options_file,
    }
    for folder in sorted(by_folder):
        entries_for_folder = by_folder[folder]
        primary_entry: dict[str, object] | None = None
        for kind, path in entries_for_folder:
            validated = validators[kind](path, root)
            if primary_entry is None:
                primary_entry = validated
        assert primary_entry is not None
        airport = str(primary_entry["airport"])
        if airport in airports:
            raise ValueError(f"duplicate airport '{airport}' across procedure options files")
        airports[airport] = {
            "repo_path": primary_entry["repo_path"],
            "sha256": primary_entry["sha256"],
            "size_bytes": primary_entry["size_bytes"],
        }

    if published_at is None:
        published_at = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")

    return {
        "schema_version": LEGACY_PROCEDURE_OPTIONS_MANIFEST_SCHEMA_VERSION,
        "repo": REPO_NAME,
        "airports": dict(sorted(airports.items())),
        "published_at": published_at,
    }


def _safe_relative_path(repo_path: str, root: Path) -> Path:
    candidate = (root / repo_path).resolve()
    try:
        candidate.relative_to(root.resolve())
    except ValueError as exc:
        raise ValueError(f"manifest entry path escapes repository root: {repo_path}") from exc
    return candidate


def validate_existing_manifest_entries(
    root: Path = ROOT,
    manifest_path: Path = MANIFEST_PATH,
    expected_airports: set[str] | None = None,
    validator: Callable[[Path, Path], dict[str, object]] = validate_options_file,
) -> int:
    if not manifest_path.exists():
        raise ValueError(f"{manifest_path}: manifest is missing")

    try:
        payload = json.loads(manifest_path.read_text(encoding="utf-8"))
    except Exception as exc:
        raise ValueError(f"{manifest_path}: invalid JSON ({exc})") from exc

    if not isinstance(payload, dict):
        raise ValueError(f"{manifest_path}: manifest must be a JSON object")

    if int(payload.get("schema_version", -1)) != LEGACY_PROCEDURE_OPTIONS_MANIFEST_SCHEMA_VERSION:
        raise ValueError(f"{manifest_path}: schema_version must be {LEGACY_PROCEDURE_OPTIONS_MANIFEST_SCHEMA_VERSION}")

    repo = str(payload.get("repo", "")).strip()
    if repo != REPO_NAME:
        raise ValueError(f"{manifest_path}: repo must be '{REPO_NAME}'")

    airports = payload.get("airports", {})
    if not isinstance(airports, dict):
        raise ValueError(f"{manifest_path}: airports must be an object")

    seen_airports: set[str] = set()
    for airport_key in airports:
        airport = str(airport_key).strip().upper()
        if not airport:
            raise ValueError(f"{manifest_path}: airport key must not be empty")
        if airport in seen_airports:
            raise ValueError(f"{manifest_path}: duplicate airport '{airport}' in manifest")
        seen_airports.add(airport)

    if expected_airports is None:
        builder_by_validator = {
            validate_use_file: build_use_manifest,
            validate_climb_file: build_climb_manifest,
            validate_variants_file: build_variants_manifest,
        }
        builder = builder_by_validator.get(validator, build_manifest)
        generated = builder(root, published_at="")
        expected_airports = set(generated["airports"])  # type: ignore[arg-type]
    expected_airports = {str(airport).strip().upper() for airport in expected_airports}
    missing_airports = sorted(expected_airports - seen_airports)
    unexpected_airports = sorted(seen_airports - expected_airports)
    if missing_airports or unexpected_airports:
        differences: list[str] = []
        if missing_airports:
            differences.append(f"missing entries: {', '.join(missing_airports)}")
        if unexpected_airports:
            differences.append(f"unexpected entries: {', '.join(unexpected_airports)}")
        message = f"{manifest_path}: manifest airport set does not match source files ({'; '.join(differences)})"
        raise ValueError(message)

    for airport_key, entry in airports.items():
        airport = str(airport_key).strip().upper()
        if not isinstance(entry, dict):
            raise ValueError(f"{manifest_path}: entry for airport '{airport}' must be an object")

        repo_path = ensure_text_field(entry.get("repo_path"), "repo_path", manifest_path)
        candidate = _safe_relative_path(repo_path, root)
        if not candidate.exists():
            raise ValueError(f"{manifest_path}: missing file for airport '{airport}' at '{repo_path}'")
        if not candidate.is_file():
            raise ValueError(f"{manifest_path}: repo_path for airport '{airport}' is not a file")

        generated_entry = validator(candidate, root)
        if str(generated_entry["airport"]) != airport:
            raise ValueError(
                f"{manifest_path}: airport key '{airport}' does not match file airport '{generated_entry['airport']}'"
            )

        expected_sha = str(entry.get("sha256", "")).strip().lower()
        expected_size = int(entry.get("size_bytes", -1))
        if expected_sha != str(generated_entry["sha256"]):
            raise ValueError(f"{manifest_path}: sha256 mismatch for airport '{airport}'")
        if expected_size != int(generated_entry["size_bytes"]):
            raise ValueError(f"{manifest_path}: size_bytes mismatch for airport '{airport}'")

    return len(seen_airports)


def main() -> int:
    parser = argparse.ArgumentParser(description="Validate procedure_options.json files and generate the community procedure-options manifest.")
    parser.add_argument("--write", action="store_true", help="Write .voiceatc/procedure_options_manifest.json")
    parser.add_argument("--validate-only", action="store_true", help="Validate source files and the checked-in manifest (run this after --write)")
    parser.add_argument("--validate-sources", action="store_true", help="Validate source files only; the manifest is CI-owned")
    parser.add_argument("--preserve-published-at", action="store_true", help="Retain published_at while refreshing hashes after formatting")
    args = parser.parse_args()
    if args.preserve_published_at and not args.write:
        parser.error("--preserve-published-at requires --write")

    try:
        published_at = existing_published_at() if args.preserve_published_at else None
        manifest = build_manifest(published_at=published_at)
        validated_entries = 0
        if args.validate_only:
            validated_entries = validate_existing_manifest_entries(expected_airports=set(manifest["airports"]))
            for kind_path, builder, validator in (
                (USE_MANIFEST_PATH, build_use_manifest, validate_use_file),
                (CLIMB_MANIFEST_PATH, build_climb_manifest, validate_climb_file),
                (VARIANTS_MANIFEST_PATH, build_variants_manifest, validate_variants_file),
            ):
                expected = set(builder(published_at="")["airports"])  # type: ignore[arg-type]
                validate_existing_manifest_entries(
                    manifest_path=kind_path,
                    expected_airports=expected,
                    validator=validator,
                )
                validate_existing_manifest_entries(
                    manifest_path=ROOT / ".voiceatc" / "full" / kind_path.name,
                    expected_airports=expected,
                    validator=validator,
                )
    except Exception as exc:
        message = str(exc)
        if args.validate_only:
            message = f"{message}\n{VALIDATION_REPAIR_HINT}"
        print(message, file=sys.stderr)
        return 1

    if args.write:
        source_airports = {
            ap: str(entry["repo_path"])
            for ap, entry in manifest["airports"].items()  # type: ignore[union-attr]
        }
        for kind_path, builder in (
            (USE_MANIFEST_PATH, build_use_manifest),
            (CLIMB_MANIFEST_PATH, build_climb_manifest),
            (VARIANTS_MANIFEST_PATH, build_variants_manifest),
        ):
            kind_pub_at = published_at
            if args.preserve_published_at and kind_path.is_file():
                kind_pub_at = existing_published_at(kind_path)
            kind_manifest = builder(published_at=kind_pub_at)
            kind_default = airac_overrides.publish_raw_manifest(
                ROOT, kind_path, kind_manifest, requires=("community.airspace_files", ROUTE_KEYS_CAPABILITY)
            )
            kind_path.parent.mkdir(parents=True, exist_ok=True)
            kind_path.write_text(
                json.dumps(kind_default, indent=2, sort_keys=True) + "\n", encoding="utf-8", newline="\n"
            )

        manifest = airac_overrides.publish_raw_manifest(
            ROOT, MANIFEST_PATH, manifest, requires=("community.airspace_files", ROUTE_KEYS_CAPABILITY)
        )
        files_index = sector_legacy_projection.load_frozen_files_index(ROOT)
        for ap, entry in manifest["airports"].items():  # type: ignore[union-attr]
            orig_repo = source_airports[ap]
            legacy_repo = f"{orig_repo.rsplit('/', 1)[0]}/{OPTIONS_FILENAME}"
            raw_bytes = _canonical_repo_bytes((ROOT / orig_repo).read_bytes())
            leg_bytes = sector_legacy_projection.project_procedure_options_default_bytes(
                ROOT, legacy_repo, files_index=files_index
            )
            if leg_bytes != raw_bytes or orig_repo != legacy_repo:
                dest = ROOT / ".voiceatc" / "defaults" / legacy_repo
                dest.parent.mkdir(parents=True, exist_ok=True)
                dest.write_bytes(leg_bytes)
                entry["repo_path"] = f".voiceatc/defaults/{legacy_repo}"
                entry["sha256"] = hashlib.sha256(leg_bytes).hexdigest()
                entry["size_bytes"] = len(leg_bytes)
        MANIFEST_PATH.parent.mkdir(parents=True, exist_ok=True)
        MANIFEST_PATH.write_text(json.dumps(manifest, indent=2, sort_keys=True) + "\n", encoding="utf-8", newline="\n")
        print(f"Wrote {MANIFEST_PATH.relative_to(ROOT).as_posix()}")
    elif args.validate_only:
        print(f"Validated {len(manifest['airports'])} procedure options files and {validated_entries} manifest entries.")
    elif args.validate_sources:
        print(f"Validated {len(manifest['airports'])} procedure options files.")
    else:
        print(json.dumps(manifest, indent=2, sort_keys=True))

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
