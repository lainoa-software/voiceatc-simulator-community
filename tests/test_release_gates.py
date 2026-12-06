import importlib.util
import io
import json
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest import mock


REPO_ROOT = Path(__file__).resolve().parents[1]
TOOLS_DIR = REPO_ROOT / "tools"
if str(TOOLS_DIR) not in sys.path:
    sys.path.insert(0, str(TOOLS_DIR))


def _load(name: str, path: Path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(module)
    return module


GATES = _load("release_gates", TOOLS_DIR / "release_gates.py")
RELEASE = _load("community_release_manifest", TOOLS_DIR / "community_release_manifest.py")
RELEASE_TESTS = _load("test_community_release_manifest", REPO_ROOT / "tests" / "test_community_release_manifest.py")

SPEC_GATES = {
    "gates": [
        {"dataset": "color_profiles", "kind": "style", "requires": ["color_profiles.future"]},
        {"dataset": "routes", "lane": "next", "channels": ["closed-beta"]},
        {
            "dataset": "mva",
            "path": "E/ED/EDDM/mva.json",
            "requires": ["community.full_feed", "color_profiles.future"],
            "channels": ["closed-beta", "open-beta"],
        },
    ],
}


def _file(repo_path: str) -> dict[str, object]:
    return {"repo_path": repo_path, "sha256": "0" * 64, "size_bytes": 1}


class GateFileValidationTests(unittest.TestCase):
    def test_spec_example_and_empty_list_are_valid(self) -> None:
        self.assertEqual(len(GATES.validate_gates(SPEC_GATES)), 3)
        self.assertEqual(GATES.validate_gates({"gates": []}), [])

    def test_rejects_malformed_gates(self) -> None:
        bad_gates = [
            {"dataset": "mva", "path": "X/mva.json", "kind": "mva", "channels": ["stable"]},
            {"dataset": "mva", "path": "X/mva.json"},
            {"dataset": "mva", "path": "X/mva.json", "channels": ["beta"]},
            {"dataset": "mva", "path": "X/mva.json", "min_game_version": "0.6.2.380"},
            {"dataset": "mva", "path": "X/mva.json", "requires": []},
            {"dataset": "mva", "path": "X/mva.json", "requires": "color_profiles.future"},
            {"dataset": "mva", "path": "X/mva.json", "requires": ["future"]},
            {"dataset": "mva", "path": "X/mva.json", "requires": ["Color_Profiles.future"]},
            {"dataset": "mva", "path": "X/mva.json", "requires": ["color-profiles.future"]},
            {"dataset": "mva", "path": "X/mva.json", "requires": ["color_profiles."]},
            {"dataset": "mva", "path": "X/mva.json", "requires": ["a." + "b" * 63]},
            {"dataset": "mva", "path": "X/mva.json", "requires": ["a.b", "a.b"]},
            {"dataset": "mva", "lane": "next", "channels": ["closed-beta"]},
            {"dataset": "routes", "path": "ROUTES/x.tsv", "channels": ["closed-beta"]},
            # Routes path gates select overlays under ROUTES/full/ and always carry requires.
            {"dataset": "routes", "path": "ROUTES/x.tsv", "requires": ["routes.starless_arrivals"]},
            {"dataset": "routes", "path": "ROUTES/full/starless_arrivals.tsv", "channels": ["closed-beta"]},
            {"dataset": "routes", "kind": "starless", "requires": ["routes.starless_arrivals"]},
            {"dataset": "voice_priors", "path": "ROUTES/full/x.tsv", "requires": ["routes.starless_arrivals"]},
            {"dataset": "mva", "path": "../x", "channels": ["stable"]},
            {"dataset": "mva", "path": "X/mva.json", "channels": ["stable"], "note": "x"},
            {"dataset": "color_profiles", "kind": "Style", "channels": ["stable"]},
        ]
        for gate in bad_gates:
            with self.subTest(gate=gate), self.assertRaises(ValueError):
                GATES.validate_gates({"gates": [gate]})
        for bad_file in ([], {}, {"gates": {}}, {"gate": []}):
            with self.subTest(file=bad_file), self.assertRaises(ValueError):
                GATES.validate_gates(bad_file)

    def test_routes_accepts_overlay_path_gates_and_keeps_lane_gates(self) -> None:
        gates = GATES.validate_gates(
            {
                "gates": [
                    {
                        "dataset": "routes",
                        "path": "ROUTES/full/starless_arrivals.tsv",
                        "requires": ["routes.starless_arrivals"],
                    },
                    {
                        "dataset": "routes",
                        "path": "ROUTES/full/*.tsv",
                        "requires": ["routes.starless_arrivals"],
                        "channels": ["closed-beta"],
                    },
                    {"dataset": "routes", "lane": "next", "channels": ["closed-beta"]},
                ]
            }
        )
        self.assertEqual(len(gates), 3)

    def test_gates_file_carries_no_version_and_ignores_unknown_top_level_keys(self) -> None:
        self.assertEqual(GATES.validate_gates({"gates": []}), [])
        self.assertEqual(GATES.validate_gates({"gates": [], "note": "added later"}), [])
        self.assertEqual(len(GATES.validate_gates({"gates": SPEC_GATES["gates"], "schema_version": 7})), 3)
        committed = json.loads((REPO_ROOT / ".voiceatc" / "gates.json").read_text(encoding="utf-8"))
        self.assertNotIn("schema_version", committed)

    def test_capability_names_are_lowercase_dotted_and_at_most_64_characters(self) -> None:
        for good in ("color_profiles.future", "mva.extra", "community.full_feed", "a.b.c", "x1.y_2", "a." + "b" * 62):
            with self.subTest(name=good):
                self.assertEqual(GATES.validate_capability(good), good)
        for bad in ("style", "A.b", "a.B", "a-b.c", "a..b", ".a.b", "a.b.", "a b.c", "", 3, None, "a." + "b" * 63):
            with self.subTest(name=bad), self.assertRaises(ValueError):
                GATES.validate_capability(bad)

    def test_committed_files_are_valid(self) -> None:
        GATES.load_gates(REPO_ROOT)
        self.assertFalse((REPO_ROOT / "release" / "live_versions.json").exists())

    def test_no_version_support_remains(self) -> None:
        self.assertFalse(hasattr(GATES, "parse_version"))
        self.assertFalse(hasattr(GATES, "load_live_versions"))
        self.assertNotIn("min_game_version", GATES.GATE_RULES)
        self.assertFalse([name for name in dir(GATES) if "VERSION" in name.upper() or "V3" in name.upper()])

    def test_full_manifests_live_under_voiceatc_full(self) -> None:
        root = Path("repo")
        self.assertEqual(GATES.full_manifest_path("mva", root), root / ".voiceatc" / "full" / "mva_manifest.json")


class GateDecisionTests(unittest.TestCase):
    def test_default_keeps_only_ungated_or_all_channel_content_without_requirements(self) -> None:
        visible = GATES.is_default_visible
        self.assertTrue(visible({}))
        self.assertTrue(visible({"channels": ["stable", "open-beta", "closed-beta"]}))
        self.assertTrue(visible({"channels": ["closed-beta", "stable", "open-beta"]}))
        self.assertFalse(visible({"channels": ["closed-beta", "open-beta"]}))
        self.assertFalse(visible({"channels": ["closed-beta"]}))
        self.assertFalse(visible({"requires": ["mva.extra"]}))
        self.assertFalse(visible({"requires": ["mva.extra"], "channels": ["stable", "open-beta", "closed-beta"]}))

    def test_ungated_entries_come_back_unchanged(self) -> None:
        entries = {"LEMD": _file("L/LE/LEMD/mva.json"), "EHAM": _file("E/EH/EHAM/mva.json")}
        result = GATES.apply_gates("mva", entries, gates=[])
        self.assertEqual(result["default"], entries)
        self.assertEqual([entry["id"] for entry in result["full_entries"]], ["LEMD", "EHAM"])

    def test_path_gate_removes_the_entry_from_default_and_marks_the_full_feed(self) -> None:
        gates = GATES.validate_gates(SPEC_GATES)
        entries = {"EDDM": _file("E/ED/EDDM/mva.json"), "LEMD": _file("L/LE/LEMD/mva.json")}
        result = GATES.apply_gates("mva", entries, gates=gates)
        self.assertEqual(list(result["default"]), ["LEMD"])
        eddm = result["full_entries"][0]
        self.assertEqual(eddm["id"], "EDDM")
        self.assertEqual(eddm["requires"], ["community.full_feed", "color_profiles.future"])
        self.assertEqual(eddm["channels"], ["open-beta", "closed-beta"])
        self.assertNotIn("requires", result["full_entries"][1])

    def test_kind_gate_drops_only_that_file_including_alias_copies(self) -> None:
        gates = GATES.validate_gates(SPEC_GATES)
        profiles = {
            "K/KA": {"files": {"colors": _file("K/KA/colors.json"), "style": _file("K/KA/style.json")}},
            "L/LE": {"files": {"colors": _file("L/LE/colors.json")}},
        }
        result = GATES.apply_gates(
            "color_profiles", profiles, gates=gates, required_kinds=("colors",)
        )
        self.assertEqual(result["default"]["K/KA"], {"files": {"colors": _file("K/KA/colors.json")}})
        self.assertIs(result["default"]["L/LE"], profiles["L/LE"])
        full_style = result["full_entries"][0]["files"]["style"]
        self.assertEqual(full_style["requires"], ["color_profiles.future"])
        self.assertEqual(GATES.entry_repo_paths(result["default"]), ["K/KA/colors.json", "L/LE/colors.json"])

    def test_gating_a_required_kind_removes_the_whole_entry(self) -> None:
        gates = [{"dataset": "color_profiles", "path": "L/LE/colors.json", "channels": ["closed-beta"]}]
        profiles = {"L/LE": {"files": {"colors": _file("L/LE/colors.json"), "style": _file("L/LE/style.json")}}}
        result = GATES.apply_gates(
            "color_profiles", profiles, gates=gates, required_kinds=("colors",)
        )
        self.assertEqual(result["default"], {})
        self.assertEqual(len(result["full_entries"]), 1)

    def test_path_gate_matches_the_alias_source(self) -> None:
        gates = [{"dataset": "color_profiles", "path": "K/style.json", "requires": ["color_profiles.future"]}]
        profiles = {"K/KA": {"files": {"colors": _file("K/KA/colors.json"), "style": _file("K/KA/style.json")}}}
        result = GATES.apply_gates(
            "color_profiles",
            profiles,
            gates=gates,
            archive_sources={"K/KA/colors.json": "K/colors.json", "K/KA/style.json": "K/style.json"},
            required_kinds=("colors",),
        )
        self.assertNotIn("style", result["default"]["K/KA"]["files"])

    def test_all_channel_gate_keeps_entry_in_default(self) -> None:
        gates = [{"dataset": "mva", "path": "L/*", "channels": ["stable", "open-beta", "closed-beta"]}]
        entries = {"LEMD": _file("L/LE/LEMD/mva.json")}
        result = GATES.apply_gates("mva", entries, gates=gates)
        self.assertEqual(result["default"], entries)
        self.assertEqual(result["full_entries"][0]["channels"], ["stable", "open-beta", "closed-beta"])

    def test_requirements_from_several_gates_are_merged_without_duplicates(self) -> None:
        gates = [
            {"dataset": "mva", "path": "L/*", "requires": ["mva.extra"]},
            {"dataset": "mva", "path": "L/LE/*", "requires": ["color_profiles.future", "mva.extra"]},
        ]
        entries = {"LEMD": _file("L/LE/LEMD/mva.json")}
        result = GATES.apply_gates("mva", entries, gates=gates)
        self.assertEqual(result["default"], {})
        self.assertEqual(result["full_entries"][0]["requires"], ["mva.extra", "color_profiles.future"])


class ProducerGateTests(unittest.TestCase):
    def _bundle(self, root: Path, out: str) -> dict[str, object]:
        return RELEASE.build_release_bundle(
            output_dir=root / out,
            release_tag="daily-2026-10-01",
            published_at="2026-10-01T00:00:00Z",
            commit_sha="abc123",
            download_repo="lainoa-software/voiceatc-simulator-community",
            root=root,
        )

    def _gate(self, root: Path, gates: list[dict[str, object]]) -> None:
        RELEASE_TESTS.write_json(root / ".voiceatc" / "gates.json", {"gates": gates})

    def test_empty_gate_list_output_is_byte_identical_to_no_gates(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            RELEASE_TESTS.build_fixture_repo(root)
            before = self._bundle(root, "a")
            self._gate(root, [])
            after = self._bundle(root, "b")
            self.assertEqual(before["manifests"], after["manifests"])
            for key in ("mva_zip", "runway_configs_zip", "sector_data_zip", "misc_drawings_zip", "color_profiles_zip"):
                self.assertEqual(
                    Path(before["assets"][key]["path"]).read_bytes(),
                    Path(after["assets"][key]["path"]).read_bytes(),
                )

    def test_gated_entries_leave_default_but_stay_in_the_full_feed_and_zip(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            RELEASE_TESTS.build_fixture_repo(root)
            ungated = self._bundle(root, "a")
            self._gate(
                root,
                [
                    {"dataset": "mva", "path": "L/LE/LECB/*", "requires": ["community.full_feed"]},
                    {"dataset": "color_profiles", "kind": "style", "channels": ["closed-beta"]},
                ],
            )
            bundle = self._bundle(root, "b")
            mva = bundle["manifests"]["mva"]
            self.assertEqual(sorted(mva["airports"]), ["LEMD"])
            self.assertEqual(mva["airport_count"], 1)
            with zipfile.ZipFile(bundle["assets"]["mva_zip"]["path"]) as archive:
                self.assertEqual(archive.namelist(), ["L/LE/LECM/LECM_R2/MADRID_TMA/mva.json"])
            with zipfile.ZipFile(bundle["assets"]["mva_full_zip"]["path"]) as archive:
                self.assertEqual(len(archive.namelist()), 2)
            full_mva = bundle["full_manifests"]["mva"]
            self.assertNotIn("schema_version", full_mva)
            self.assertEqual(full_mva["dataset"], "mva")
            self.assertEqual(full_mva["asset_name"], "mva-2602-full.zip")
            self.assertEqual(full_mva["sha256"], bundle["assets"]["mva_full_zip"]["sha256"])
            lebl = next(entry for entry in full_mva["entries"] if entry["id"] == "LEBL")
            self.assertEqual(lebl["requires"], ["community.full_feed"])

            colors = bundle["manifests"]["color_profiles"]["profiles"]
            self.assertTrue(all(set(profile["files"]) == {"colors"} for profile in colors.values()))
            with zipfile.ZipFile(bundle["assets"]["color_profiles_zip"]["path"]) as archive:
                self.assertFalse(any(name.endswith("style.json") for name in archive.namelist()))
            # Datasets without gates are untouched.
            self.assertEqual(bundle["manifests"]["runway_configs"], ungated["manifests"]["runway_configs"])

    def test_gates_need_no_other_file(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            RELEASE_TESTS.build_fixture_repo(root)
            RELEASE_TESTS.write_json(
                root / ".voiceatc" / "gates.json",
                {"gates": [{"dataset": "mva", "path": "L/*", "channels": ["closed-beta"]}]},
            )
            bundle = self._bundle(root, "a")
            self.assertEqual(bundle["manifests"]["mva"]["airports"], {})


class CapabilityFallbacksValidationTests(unittest.TestCase):
    def test_missing_index_returns_empty_and_valid_index_passes(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            self.assertEqual({}, GATES.load_capability_fallbacks(root))

            fb_dir = root / "release" / "capability_fallbacks" / "L" / "LE" / "LECB"
            fb_dir.mkdir(parents=True)
            (fb_dir / "acc_definitions.json").write_text("{}\n", encoding="utf-8")
            (root / "release" / "capability_fallbacks" / "index.json").write_text(
                json.dumps(
                    {
                        "L/LE/LECB": {
                            "requires": ["community.seat_handoffs", "community.setup_follows_player"],
                            "files": ["acc_definitions.json"],
                        }
                    }
                )
                + "\n",
                encoding="utf-8",
            )
            loaded = GATES.load_capability_fallbacks(root)
            self.assertEqual(
                {
                    "L/LE/LECB": {
                        "requires": ["community.seat_handoffs", "community.setup_follows_player"],
                        "files": ["acc_definitions.json"],
                    }
                },
                loaded,
            )

    def test_rejects_missing_file_or_malformed_index_entries(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            fb_dir = root / "release" / "capability_fallbacks" / "L" / "LE" / "LECB"
            fb_dir.mkdir(parents=True)
            (fb_dir / "acc_definitions.json").write_text("{}\n", encoding="utf-8")
            bad_payloads = [
                [],
                {"L/LE/LECB": {"requires": ["community.seat_handoffs"], "files": ["missing.json"]}},
                {"L/LE/LECB": {"requires": ["badcap"], "files": ["acc_definitions.json"]}},
                {"L/LE/LECB": {"requires": ["a.b", "a.b"], "files": ["acc_definitions.json"]}},
                {"L/LE/LECB": {"requires": [], "files": ["acc_definitions.json"]}},
                {"L/LE/LECB": {"requires": ["a.b"], "files": []}},
                {"L/LE/LECB": {"requires": ["a.b"], "files": ["acc_definitions.json", "acc_definitions.json"]}},
                {"L/LE/LECB": {"requires": ["a.b"], "files": ["sub/acc_definitions.json"]}},
                {"L/LE/LECB": {"requires": ["a.b"], "files": ["acc_definitions.json"], "extra": 1}},
                {"../escape": {"requires": ["a.b"], "files": ["acc_definitions.json"]}},
            ]
            for payload in bad_payloads:
                with self.subTest(payload=payload), self.assertRaises(ValueError):
                    GATES.validate_capability_fallbacks(payload, root=root)


TMA = "L/LE/LECB/LECP/PALMA_TMA"
POSITION = {"call_sign": "LECPAPR", "unit": "LEPA_APP", "frequency": "119.400"}


def _write_json(path: Path, payload: object) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload), encoding="utf-8")


def _bundle_with_seat_kind(root: Path, fallback: dict | None, requires: list[str]) -> None:
    _write_json(root / TMA / "tma_definitions.json", {"positions": [{**POSITION, "seat_kind": "approach"}]})
    if fallback is not None:
        _write_json(root / "release" / "capability_fallbacks" / TMA / "tma_definitions.json", fallback)
        _write_json(
            root / "release" / "capability_fallbacks" / "index.json",
            {TMA: {"requires": requires, "files": ["tma_definitions.json"]}},
        )


class GatedKeyTests(unittest.TestCase):
    def _problems(self, root: Path) -> list[str]:
        return GATES.check_gated_keys(root, GATES.load_capability_fallbacks(root))

    def test_new_position_field_without_fallback_fails_validation(self) -> None:
        # Community PR 419's shape: seat_kind added to a TMA with no copy for older builds.
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _bundle_with_seat_kind(root, None, [])
            with mock.patch.object(GATES, "ROOT", root), mock.patch("sys.argv", ["release_gates.py"]), mock.patch(
                "sys.stderr", io.StringIO()
            ) as err:
                self.assertEqual(1, GATES.main())
            self.assertIn(f"{TMA}/tma_definitions.json uses position.seat_kind", err.getvalue())
            self.assertIn("requiring community.seat_kind", err.getvalue())

    def test_field_behind_its_capability_with_an_unmarked_copy_passes(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _bundle_with_seat_kind(root, {"positions": [POSITION]}, ["community.seat_kind"])
            self.assertEqual([], self._problems(root))

    def test_copy_that_still_carries_the_field_or_a_gate_without_its_capability_fails(self) -> None:
        cases = {
            "still carries position.seat_kind": (
                {"positions": [{**POSITION, "seat_kind": "approach"}]},
                ["community.seat_kind"],
            ),
            "must also require community.seat_kind": ({"positions": [POSITION]}, ["community.seat_handoffs"]),
        }
        for expected, (fallback, requires) in cases.items():
            with self.subTest(expected), tempfile.TemporaryDirectory() as tmp:
                root = Path(tmp)
                _bundle_with_seat_kind(root, fallback, requires)
                problems = self._problems(root)
                self.assertEqual(1, len(problems), problems)
                self.assertIn(expected, problems[0])

    def test_layout_and_sub_centre_keys_are_gated(self) -> None:
        layout = {"configurations": {"LEPA_APP": {"1": {"positions": {}, "preferred": True}}}}
        definitions = {
            "units": [
                {"id": "LECP_CTR", "part_of": "LECB_CTR", "call_sign": "Palma Control"},
                {"id": "LEPA_TWR", "part_of": "LEPA_APP", "services": ["tower"], "call_sign": "Palma Tower"},
            ]
        }
        self.assertEqual(
            {"configuration_entry.preferred": "community.preferred_configurations"}, GATES.gated_keys_used(layout)
        )
        self.assertEqual(
            {"sub_centre.call_sign": "community.subcentre_call_sign"}, GATES.gated_keys_used(definitions)
        )

    def test_a_gated_key_inside_an_airac_override_counts(self) -> None:
        doc = {"positions": [POSITION], "airac_overrides": {"latest": {"positions": [{**POSITION, "seat_kind": "center"}]}}}
        self.assertEqual({"position.seat_kind": "community.seat_kind"}, GATES.gated_keys_used(doc))

    def test_a_gated_kind_the_walker_never_visits_fails(self) -> None:
        with tempfile.TemporaryDirectory() as tmp, mock.patch.dict(GATES.GATED_KEYS, {"zone": {"band": "community.zone_band"}}):
            problems = GATES.check_gated_keys(Path(tmp), {})
        self.assertTrue(any("GATED_KEYS gates zone keys" in problem for problem in problems), problems)

    def test_a_key_the_checker_learns_needs_a_capability_row(self) -> None:
        self.assertEqual([], GATES.ungated_checker_keys())
        keys = {**GATES.tma_checker.KEYS, "position": GATES.tma_checker.KEYS["position"] | {"desk"}}
        with mock.patch.object(GATES.tma_checker, "KEYS", keys):
            self.assertEqual(["position.desk"], GATES.ungated_checker_keys())


if __name__ == "__main__":
    unittest.main()
