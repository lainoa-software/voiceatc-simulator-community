import contextlib
import hashlib
import importlib.util
import io
import json
import subprocess
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest import mock


REPO_ROOT = Path(__file__).resolve().parents[1]
MODULE_PATH = REPO_ROOT / "tools" / "community_release_manifest.py"
SPEC = importlib.util.spec_from_file_location("community_release_manifest", MODULE_PATH)
MODULE = importlib.util.module_from_spec(SPEC)
assert SPEC.loader is not None
SPEC.loader.exec_module(MODULE)


def write_json(path: Path, payload: dict[str, object]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload), encoding="utf-8")


def build_fixture_repo(root: Path) -> None:
    write_json(
        root / "documentation" / "content_hierarchy.json",
        {
            "nationality_areas": {"E": ["EH"], "L": ["LE"]},
            "release_compatibility": {
                "color_profile_aliases": {},
                "retention": "until_explicit_deprecation",
            }
        },
    )
    routes_path = root / "ROUTES" / "routes.tsv"
    routes_path.parent.mkdir(parents=True, exist_ok=True)
    routes_path.write_text(
        "\n".join(
            [
                "airac 2602",
                "ORIGIN\tDEST\tROUTE\tCREATION_AIRAC\tAUTHOR",
                "LEMD\tLEBL\tLEMD DCT TEST DCT LEBL\t2601\tLainoaSoftware",
            ]
        )
        + "\n",
        encoding="utf-8",
    )
    (root / "ROUTES" / "routes_legacy.tsv").write_bytes(routes_path.read_bytes())
    # The build needs the notices file; this one lists a file no zip carries.
    (root / "NOTICES.md").write_text("- `ROUTES`: routes.tsv\n", encoding="utf-8")

    write_json(
        root / "L" / "LE" / "LECM" / "LECM_R2" / "MADRID_TMA" / "mva.json",
        {
            "airport": "LEMD",
            "mva_areas": [
                {
                    "area_id": "AREA_1",
                    "minimum_altitude_ft": 3000,
                    "polygon": [[40.0, -3.8], [40.1, -3.7], [40.2, -3.8]],
                    "labels": [{"text": "30", "position": [40.1, -3.75]}],
                }
            ],
        },
    )
    write_json(
        root / "L" / "LE" / "LECB" / "LECB_W" / "BARCELONA_TMA" / "mva.json",
        {
            "airport": "LEBL",
            "mva_areas": [
                {
                    "area_id": "AREA_1",
                    "minimum_altitude_ft": 4000,
                    "polygon": [[41.2, 2.0], [41.3, 2.1], [41.4, 2.0]],
                }
            ],
        },
    )

    write_json(
        root / "L" / "LE" / "LECM" / "LECM_R2" / "MADRID_TMA" / "LEMD" / "runway_configs.json",
        {
            "airport": "LEMD",
            "runway_configurations": [{"id": "NORTH", "arr": "32L", "dep": "36R"}],
        },
    )
    write_json(
        root / "L" / "LE" / "LECB" / "LECB_W" / "BARCELONA_TMA" / "LEBL" / "runway_configs.json",
        {
            "airport": "LEBL",
            "runway_configurations": [{"id": "WEST", "arr": "24R", "dep": "24L"}],
        },
    )

    write_json(
        root / "L" / "LE" / "LECM" / "LECM_R2" / "MADRID_TMA" / "tma_definitions.json",
        {
            "schema": 3,
            "units": [
                {
                    "id": "LEMD_APP",
                    "call_sign": "Madrid Approach",
                    "services": ["approach_radar"],
                }
            ],
            "positions": [
                {
                    "call_sign": "LEMD_APP",
                    "unit": "LEMD_APP",
                    "frequency": "119.100",
                }
            ],
        },
    )
    write_json(
        root / "L" / "LE" / "LECM" / "LECM_R2" / "MADRID_TMA" / "tma_layout.json",
        {
            "schema": 3,
            "configurations": {
                "LEMD_APP": {
                    "MADRID_CORE": {
                        "positions": {"LEMD_APP": ["LEMDAAA"]},
                        "airports": ["LEMD"],
                        "valid_for_runways": {"LEMD": ["NORTH"]},
                    }
                }
            },
        },
    )
    write_json(
        root / "L" / "LE" / "LECM" / "LECM_R2" / "MADRID_TMA" / "sector_definitions.json",
        {
            "schema": 3,
            "sectors": {"LEMDAAA": {"name": "AAA", "title": "Madrid (LEMDAAA)"}},
            "volumes": [
                {
                    "sector_ids": ["LEMDAAA"],
                    "lower_limit": 0,
                    "higher_limit": 24500,
                    "polygon": [[40.0, -3.8], [40.1, -3.7], [40.2, -3.8]],
                }
            ],
        },
    )
    write_json(
        root / "L" / "LE" / "LECB" / "LECB_W" / "BARCELONA_TMA" / "tma_definitions.json",
        {
            "schema": 3,
            "units": [
                {
                    "id": "LEBL_APP",
                    "call_sign": "Barcelona Approach",
                    "services": ["approach_radar"],
                }
            ],
            "positions": [
                {
                    "call_sign": "LEBL_APP",
                    "unit": "LEBL_APP",
                    "frequency": "131.125",
                }
            ],
        },
    )
    write_json(
        root / "L" / "LE" / "LECB" / "LECB_W" / "BARCELONA_TMA" / "tma_layout.json",
        {
            "schema": 3,
            "configurations": {
                "LEBL_APP": {
                    "BARCELONA_CORE": {
                        "positions": {"LEBL_APP": ["LEBLAAA"]},
                        "airports": ["LEBL"],
                        "valid_for_runways": {"LEBL": ["WEST"]},
                    }
                }
            },
        },
    )
    write_json(
        root / "L" / "LE" / "LECB" / "LECB_W" / "BARCELONA_TMA" / "sector_definitions.json",
        {
            "schema": 3,
            "sectors": {"LEBLAAA": {"name": "AAA", "title": "Barcelona (LEBLAAA)"}},
            "volumes": [
                {
                    "sector_ids": ["LEBLAAA"],
                    "lower_limit": 0,
                    "higher_limit": 24500,
                    "polygon": [[41.2, 2.0], [41.3, 2.1], [41.4, 2.0]],
                }
            ],
        },
    )
    write_json(
        root / "L" / "LE" / "LECM" / "LECM_R2" / "MADRID_TMA" / "misc_drawings.json",
        {
            "airports": ["LEMD", "LETO"],
            "line_sections": [
                {
                    "color": "STAR",
                    "points": [[40.4, -3.7], [40.5, -3.6]],
                }
            ],
            "labels": [{"text": "TEST", "lat": 40.45, "lon": -3.65}],
        },
    )
    write_json(
        root / "L" / "LE" / "colors.json",
        {
            "assumed_tfc_color": "3bf451",
            "bg_color": "080808",
        },
    )
    write_json(
        root / "L" / "LE" / "style.json",
        {
            "defined_symbols": {"diamond": {"type": "wireframe", "draw": "M 0 -7 L 7 0 L 0 7 L -7 0 L 0 -7", "connection_points": [[0, -7], [7, 0], [0, 7], [-7, 0]]}},
            "assumed_symbol": "diamond",
        },
    )
    write_json(
        root / "E" / "EH" / "colors.json",
        {
            "assumed_tfc_color": "a5a5a7",
            "bg_color": "071010",
        },
    )
    write_json(
        root / "E" / "EH" / "style.json",
        {
            "defined_symbols": {"square": {"type": "wireframe", "draw": "M -7 -7 L 7 -7 L 7 7 L -7 7 L -7 -7", "connection_points": [[-7, -7], [7, -7], [7, 7], [-7, 7]]}},
            "assumed_symbol": "square",
        },
    )


def add_bundle_tma(root: Path) -> None:
    """Add schema-3 coordination and ACC definition files for release projection tests."""
    write_json(
        root / "L" / "LE" / "LECB" / "acc_definitions.json",
        {
            "schema": 3,
            "units": [
                {
                    "id": "LECB_CTR",
                    "call_sign": "Barcelona Control",
                    "services": ["center"],
                }
            ],
            "positions": [
                {
                    "call_sign": "LECB_CTR",
                    "unit": "LECB_CTR",
                    "frequency": "132.580",
                }
            ],
        },
    )
    write_json(
        root / "L" / "LE" / "LECB" / "LECB_W" / "BARCELONA_TMA" / "tma_coordination.json",
        {
            "schema": 3,
            "agreements": [
                {
                    "name": "BCN_ARR",
                    "from": "LECB_CTR",
                    "to": "LEBL_APP",
                    "arrives": ["LEBL"],
                    "fix": ["MAMUK"],
                    "level": "F110",
                }
            ],
        },
    )
    write_json(
        root / "L" / "LE" / "LECM" / "acc_definitions.json",
        {
            "schema": 3,
            "units": [
                {
                    "id": "LECM_CTR",
                    "call_sign": "Madrid Control",
                    "services": ["center"],
                }
            ],
            "positions": [
                {
                    "call_sign": "LECM_CTR",
                    "unit": "LECM_CTR",
                    "frequency": "133.755",
                }
            ],
        },
    )
    write_json(
        root / "L" / "LE" / "LECM" / "LECM_R2" / "MADRID_TMA" / "tma_coordination.json",
        {
            "schema": 3,
            "agreements": [
                {
                    "name": "MAD_ARR",
                    "from": "LECM_CTR",
                    "to": "LEMD_APP",
                    "arrives": ["LEMD"],
                    "fix": ["ASBIN"],
                    "level": "F130",
                }
            ],
        },
    )


def add_us_region_profile(root: Path) -> None:
    aliases = [f"K/K{chr(letter)}" for letter in range(ord("A"), ord("Z") + 1)]
    write_json(
        root / "documentation" / "content_hierarchy.json",
        {
            "nationality_areas": {"E": ["EH"], "K": [], "L": ["LE"]},
            "release_compatibility": {
                "color_profile_aliases": {"K": aliases},
                "retention": "until_explicit_deprecation",
            }
        },
    )
    write_json(
        root / "K" / "colors.json",
        {
            "assumed_tfc_color": "3bf451",
            "bg_color": "080808",
        },
    )
    write_json(
        root / "K" / "style.json",
        {
            "defined_symbols": {
                "diamond": {
                    "type": "wireframe",
                    "draw": "M 0 -7 L 7 0 L 0 7 L -7 0 L 0 -7",
                    "connection_points": [[0, -7], [7, 0], [0, 7], [-7, 0]],
                }
            },
            "assumed_symbol": "diamond",
        },
    )


class CommunityReleaseManifestTests(unittest.TestCase):
    def test_mapped_zip_rejects_normalized_archive_collision(self) -> None:
        with tempfile.TemporaryDirectory() as tmp_dir:
            root = Path(tmp_dir)
            source = root / "K" / "colors.json"
            write_json(source, {"bg_color": "080808"})
            with self.assertRaisesRegex(ValueError, "duplicate archive path"):
                MODULE.build_deterministic_zip_from_sources(
                    root,
                    {
                        "K/KA/colors.json": "K/colors.json",
                        "K\\KA\\colors.json": "K/colors.json",
                    },
                    root / "color-profiles.zip",
                )

    def test_build_release_bundle_creates_expected_assets_and_manifests(self) -> None:
        with tempfile.TemporaryDirectory() as tmp_dir:
            root = Path(tmp_dir) / "repo"
            build_fixture_repo(root)
            output_dir = root / "build" / "release"

            bundle = MODULE.build_release_bundle(
                output_dir=output_dir,
                release_tag="daily-2026-03-18",
                published_at="2026-03-18T01:15:00Z",
                commit_sha="test-commit",
                download_repo="lainoa-software/voiceatc-simulator-community",
                root=root,
            )

            self.assertEqual("2602", bundle["airac"])
            self.assertEqual("routes-2602.tsv", bundle["assets"]["routes_tsv"]["asset_name"])
            self.assertEqual(
                "routes-rich-2602.tsv",
                bundle["assets"]["routes_rich_tsv"]["asset_name"],
            )
            self.assertEqual("mva-2602.zip", bundle["assets"]["mva_zip"]["asset_name"])
            self.assertEqual("runway-configs-2602.zip", bundle["assets"]["runway_configs_zip"]["asset_name"])
            self.assertEqual("sector-data-2602.zip", bundle["assets"]["sector_data_zip"]["asset_name"])
            self.assertEqual("misc-drawings-2602.zip", bundle["assets"]["misc_drawings_zip"]["asset_name"])
            self.assertEqual("color-profiles-2602.zip", bundle["assets"]["color_profiles_zip"]["asset_name"])
            self.assertEqual("release-manifest.json", bundle["assets"]["release_manifest"]["asset_name"])

            release_manifest = bundle["manifests"]["release"]
            self.assertEqual(4, release_manifest["schema_version"])
            self.assertEqual("daily-2026-03-18", release_manifest["release_tag"])
            self.assertEqual("Daily Community Release - Wednesday 2026-03-18", release_manifest["release_title"])
            self.assertIn("mva_zip", release_manifest["assets"])
            self.assertIn("runway_configs_zip", release_manifest["assets"])
            self.assertIn("sector_data_zip", release_manifest["assets"])
            self.assertIn("misc_drawings_zip", release_manifest["assets"])
            self.assertIn("color_profiles_zip", release_manifest["assets"])
            self.assertIn("routes_rich_tsv", release_manifest["assets"])
            self.assertEqual("2601", release_manifest["assets"]["routes_tsv"]["source_airac"])
            self.assertTrue(release_manifest["assets"]["routes_tsv"]["compatibility_fallback"])

            mva_manifest = bundle["manifests"]["mva"]
            self.assertEqual(2, mva_manifest["schema_version"])
            self.assertEqual("mva-2602.zip", mva_manifest["asset_name"])
            self.assertEqual(2, mva_manifest["airport_count"])

            runway_manifest = bundle["manifests"]["runway_configs"]
            self.assertEqual(2, runway_manifest["schema_version"])
            self.assertEqual("runway-configs-2602.zip", runway_manifest["asset_name"])
            self.assertEqual(2, runway_manifest["airport_count"])

            sector_manifest = bundle["manifests"]["sector_data"]
            self.assertEqual(2, sector_manifest["schema_version"])
            self.assertEqual("sector-data-2602.zip", sector_manifest["asset_name"])
            self.assertEqual(2, sector_manifest["bundle_count"])

            misc_drawings_manifest = bundle["manifests"]["misc_drawings"]
            self.assertEqual(2, misc_drawings_manifest["schema_version"])
            self.assertEqual("misc-drawings-2602.zip", misc_drawings_manifest["asset_name"])
            self.assertEqual(2, misc_drawings_manifest["airport_count"])

            color_profiles_manifest = bundle["manifests"]["color_profiles"]
            self.assertEqual(2, color_profiles_manifest["schema_version"])
            self.assertEqual("color-profiles-2602.zip", color_profiles_manifest["asset_name"])
            self.assertEqual(2, color_profiles_manifest["profile_count"])

    def test_zip_assets_are_deterministic_and_preserve_repo_paths(self) -> None:
        with tempfile.TemporaryDirectory() as tmp_dir:
            root = Path(tmp_dir) / "repo"
            build_fixture_repo(root)

            first = MODULE.build_release_bundle(
                output_dir=root / "build" / "one",
                release_tag="daily-2026-03-18",
                published_at="2026-03-18T01:15:00Z",
                commit_sha="test-commit",
                download_repo="lainoa-software/voiceatc-simulator-community",
                root=root,
            )
            second = MODULE.build_release_bundle(
                output_dir=root / "build" / "two",
                release_tag="daily-2026-03-18",
                published_at="2026-03-18T01:15:00Z",
                commit_sha="test-commit",
                download_repo="lainoa-software/voiceatc-simulator-community",
                root=root,
            )

            self.assertEqual(first["assets"]["mva_zip"]["sha256"], second["assets"]["mva_zip"]["sha256"])
            self.assertEqual(
                first["assets"]["runway_configs_zip"]["sha256"],
                second["assets"]["runway_configs_zip"]["sha256"],
            )
            self.assertEqual(
                first["assets"]["sector_data_zip"]["sha256"],
                second["assets"]["sector_data_zip"]["sha256"],
            )
            self.assertEqual(
                first["assets"]["misc_drawings_zip"]["sha256"],
                second["assets"]["misc_drawings_zip"]["sha256"],
            )
            self.assertEqual(
                first["assets"]["color_profiles_zip"]["sha256"],
                second["assets"]["color_profiles_zip"]["sha256"],
            )

            with zipfile.ZipFile(first["assets"]["mva_zip"]["path"], "r") as archive:
                self.assertEqual(
                    [
                        "L/LE/LECB/LECB_W/BARCELONA_TMA/mva.json",
                        "L/LE/LECM/LECM_R2/MADRID_TMA/mva.json",
                    ],
                    archive.namelist(),
                )

            with zipfile.ZipFile(first["assets"]["runway_configs_zip"]["path"], "r") as archive:
                self.assertEqual(
                    [
                        "L/LE/LECB/LECB_W/BARCELONA_TMA/LEBL/runway_configs.json",
                        "L/LE/LECM/LECM_R2/MADRID_TMA/LEMD/runway_configs.json",
                    ],
                    archive.namelist(),
                )

            with zipfile.ZipFile(first["assets"]["sector_data_zip"]["path"], "r") as archive:
                self.assertEqual(
                    [
                        "L/LE/LECB/LECB_W/BARCELONA_TMA/sector_configs.json",
                        "L/LE/LECB/LECB_W/BARCELONA_TMA/sector_definitions.json",
                        "L/LE/LECB/LECB_W/BARCELONA_TMA/sector_influence.json",
                        "L/LE/LECM/LECM_R2/MADRID_TMA/sector_configs.json",
                        "L/LE/LECM/LECM_R2/MADRID_TMA/sector_definitions.json",
                        "L/LE/LECM/LECM_R2/MADRID_TMA/sector_influence.json",
                    ],
                    archive.namelist(),
                )

            with zipfile.ZipFile(first["assets"]["misc_drawings_zip"]["path"], "r") as archive:
                self.assertEqual(
                    [
                        "L/LE/LECM/LECM_R2/MADRID_TMA/misc_drawings.json",
                    ],
                    archive.namelist(),
                )

            with zipfile.ZipFile(first["assets"]["color_profiles_zip"]["path"], "r") as archive:
                self.assertEqual(
                    [
                        "E/EH/colors.json",
                        "E/EH/style.json",
                        "L/LE/colors.json",
                        "L/LE/style.json",
                    ],
                    archive.namelist(),
                )

    def test_tma_json_stays_out_of_the_default_feed_and_ships_in_the_full_one(self) -> None:
        with tempfile.TemporaryDirectory() as tmp_dir:
            root = Path(tmp_dir) / "repo"
            build_fixture_repo(root)

            without = MODULE.build_release_bundle(
                output_dir=root / "build" / "without",
                release_tag="daily-2026-03-18",
                published_at="2026-03-18T01:15:00Z",
                commit_sha="test-commit",
                download_repo="lainoa-software/voiceatc-simulator-community",
                root=root,
            )
            add_bundle_tma(root)
            with_tma = MODULE.build_release_bundle(
                output_dir=root / "build" / "with",
                release_tag="daily-2026-03-18",
                published_at="2026-03-18T01:15:00Z",
                commit_sha="test-commit",
                download_repo="lainoa-software/voiceatc-simulator-community",
                root=root,
            )

            self.assertEqual(without["manifests"]["sector_data"], with_tma["manifests"]["sector_data"])
            self.assertEqual(
                without["assets"]["sector_data_zip"]["sha256"],
                with_tma["assets"]["sector_data_zip"]["sha256"],
            )
            with zipfile.ZipFile(with_tma["assets"]["sector_data_zip"]["path"]) as archive:
                self.assertEqual(
                    [],
                    [
                        name
                        for name in archive.namelist()
                        if name.endswith((
                            "/tma.json",
                            "/tma_definitions.json",
                            "/tma_layout.json",
                            "/tma_coordination.json",
                            "/acc_definitions.json",
                        ))
                    ],
                )

            bcn_variants = [
                entry
                for entry in with_tma["full_manifests"]["sector_data"]["entries"]
                if entry["id"] == "L/LE/LECB/LECB_W/BARCELONA_TMA"
            ]
            self.assertEqual(2, len(bcn_variants))
            bcn_legacy, bcn_s3 = bcn_variants
            self.assertNotIn("requires", bcn_legacy)
            self.assertEqual(["community.tma_file"], bcn_legacy["files"]["tma"]["requires"])
            self.assertEqual("L/LE/LECB/LECB_W/BARCELONA_TMA/tma.json", bcn_legacy["files"]["tma"]["repo_path"])
            self.assertEqual(["community.airspace_files"], bcn_s3["requires"])
            self.assertEqual(
                {
                    "definitions",
                    "tma_coordination",
                    "tma_definitions",
                    "tma_layout",
                },
                set(bcn_s3["files"]),
            )
            self.assertEqual(
                "airac_variants/L/LE/LECB/LECB_W/BARCELONA_TMA/sector_definitions.json",
                bcn_s3["files"]["definitions"]["repo_path"],
            )
            self.assertEqual(
                "airac_variants/L/LE/LECB/LECB_W/BARCELONA_TMA/tma_definitions.json",
                bcn_s3["files"]["tma_definitions"]["repo_path"],
            )
            full_entries = {entry["id"]: entry for entry in with_tma["full_manifests"]["sector_data"]["entries"]}
            self.assertIn("L/LE/LECB", full_entries)
            self.assertEqual(["community.airspace_files"], full_entries["L/LE/LECB"]["requires"])
            self.assertEqual(
                "airac_variants/L/LE/LECB/acc_definitions.json",
                full_entries["L/LE/LECB"]["files"]["acc_definitions"]["repo_path"],
            )

            with zipfile.ZipFile(with_tma["assets"]["sector_data_full_zip"]["path"]) as archive:
                names = set(archive.namelist())
                self.assertIn("L/LE/LECB/LECB_W/BARCELONA_TMA/tma.json", names)
                self.assertIn("L/LE/LECM/LECM_R2/MADRID_TMA/tma.json", names)
                self.assertIn("airac_variants/L/LE/LECB/LECB_W/BARCELONA_TMA/tma_definitions.json", names)
                self.assertIn("airac_variants/L/LE/LECB/LECB_W/BARCELONA_TMA/tma_layout.json", names)
                self.assertIn("airac_variants/L/LE/LECB/LECB_W/BARCELONA_TMA/tma_coordination.json", names)
                self.assertIn("airac_variants/L/LE/LECB/acc_definitions.json", names)
                self.assertIn("airac_variants/L/LE/LECB/LECB_W/BARCELONA_TMA/sector_definitions.json", names)
                s3_def_doc = json.loads(
                    archive.read("airac_variants/L/LE/LECB/LECB_W/BARCELONA_TMA/sector_definitions.json")
                )
                self.assertEqual(3, s3_def_doc.get("schema"))
                leg_def_doc = json.loads(archive.read("L/LE/LECB/LECB_W/BARCELONA_TMA/sector_definitions.json"))
                self.assertNotIn("schema", leg_def_doc)

    def test_build_release_bundle_accepts_suffixed_manual_release_title(self) -> None:
        with tempfile.TemporaryDirectory() as tmp_dir:
            root = Path(tmp_dir) / "repo"
            build_fixture_repo(root)

            bundle = MODULE.build_release_bundle(
                output_dir=root / "build" / "manual",
                release_tag="daily-2026-03-18-b",
                release_title="Daily Community Release - Wednesday 2026-03-18 b",
                published_at="2026-03-18T12:15:00Z",
                commit_sha="test-commit",
                download_repo="lainoa-software/voiceatc-simulator-community",
                root=root,
            )

            release_manifest = bundle["manifests"]["release"]
            self.assertEqual("daily-2026-03-18-b", release_manifest["release_tag"])
            self.assertEqual("Daily Community Release - Wednesday 2026-03-18 b", release_manifest["release_title"])

    def test_us_region_profile_is_projected_to_deterministic_legacy_aliases(self) -> None:
        with tempfile.TemporaryDirectory() as tmp_dir:
            root = Path(tmp_dir) / "repo"
            build_fixture_repo(root)
            add_us_region_profile(root)

            first = MODULE.build_release_bundle(
                output_dir=root / "build" / "one",
                release_tag="daily-2026-03-18",
                published_at="2026-03-18T01:15:00Z",
                commit_sha="test-commit",
                download_repo="lainoa-software/voiceatc-simulator-community",
                root=root,
            )
            second = MODULE.build_release_bundle(
                output_dir=root / "build" / "two",
                release_tag="daily-2026-03-18",
                published_at="2026-03-18T01:15:00Z",
                commit_sha="test-commit",
                download_repo="lainoa-software/voiceatc-simulator-community",
                root=root,
            )

            color_manifest = first["manifests"]["color_profiles"]
            aliases = {f"K/K{chr(letter)}" for letter in range(ord("A"), ord("Z") + 1)}
            self.assertEqual(2, color_manifest["schema_version"])
            self.assertEqual(28, color_manifest["profile_count"])
            self.assertNotIn("K", color_manifest["profiles"])
            self.assertEqual(aliases, {scope for scope in color_manifest["profiles"] if scope.startswith("K/")})
            self.assertEqual(
                first["assets"]["color_profiles_zip"]["sha256"],
                second["assets"]["color_profiles_zip"]["sha256"],
            )

            with zipfile.ZipFile(first["assets"]["color_profiles_zip"]["path"], "r") as archive:
                names = archive.namelist()
                self.assertEqual(sorted(names), names)
                self.assertEqual(56, len(names))
                self.assertNotIn("K/colors.json", names)
                self.assertNotIn("K/style.json", names)
                canonical_colors = (root / "K" / "colors.json").read_bytes()
                canonical_style = (root / "K" / "style.json").read_bytes()
                for alias in aliases:
                    self.assertEqual(canonical_colors, archive.read(f"{alias}/colors.json"))
                    self.assertEqual(canonical_style, archive.read(f"{alias}/style.json"))

            full_color_entries = {e["id"]: e for e in first["full_manifests"]["color_profiles"]["entries"]}
            self.assertIn("K", full_color_entries)
            self.assertIn("K/KA", full_color_entries)
            self.assertNotIn("requires", full_color_entries["K/KA"])
            self.assertEqual(["community.airspace_files"], full_color_entries["K"]["requires"])
            self.assertEqual(
                "airac_variants/K/colors.json",
                full_color_entries["K"]["files"]["colors"]["repo_path"],
            )
            with zipfile.ZipFile(first["assets"]["color_profiles_full_zip"]["path"], "r") as full_archive:
                self.assertIn("airac_variants/K/colors.json", full_archive.namelist())
                self.assertIn("K/KA/colors.json", full_archive.namelist())

    def test_mva_schema3_full_feed_stores_schema3_bytes_in_airac_variant(self) -> None:
        with tempfile.TemporaryDirectory() as tmp_dir:
            root = Path(tmp_dir) / "repo"
            build_fixture_repo(root)
            mva_path = root / "L" / "LE" / "LECM" / "LECM_R2" / "MADRID_TMA" / "mva.json"
            s3_payload = {
                "schema": 3,
                "airports": ["LEMD"],
                "mva_areas": [
                    {
                        "area_id": "AREA_1",
                        "minimum_altitude_ft": 3000,
                        "polygon": [[40.0, -3.8], [40.1, -3.7], [40.2, -3.8]],
                    }
                ],
            }
            write_json(mva_path, s3_payload)

            bundle = MODULE.build_release_bundle(
                output_dir=root / "build" / "release",
                release_tag="daily-2026-03-18",
                published_at="2026-03-18T01:15:00Z",
                commit_sha="test-commit",
                download_repo="lainoa-software/voiceatc-simulator-community",
                root=root,
            )

            lemd_entries = [e for e in bundle["full_manifests"]["mva"]["entries"] if e["id"] == "LEMD"]
            self.assertEqual(2, len(lemd_entries))
            legacy_entry, s3_entry = lemd_entries
            self.assertNotIn("requires", legacy_entry)
            self.assertEqual(["community.airspace_files"], s3_entry["requires"])
            variant_path = s3_entry["repo_path"]
            self.assertTrue(variant_path.startswith("airac_variants/"))

            with zipfile.ZipFile(bundle["assets"]["mva_full_zip"]["path"], "r") as archive:
                variant_bytes = archive.read(variant_path)
                self.assertEqual(s3_entry["sha256"], MODULE._hash_bytes(variant_bytes))
                self.assertEqual(3, json.loads(variant_bytes).get("schema"))
                legacy_bytes = archive.read(legacy_entry["repo_path"])
                self.assertEqual(legacy_entry["sha256"], MODULE._hash_bytes(legacy_bytes))
                self.assertNotIn("schema", json.loads(legacy_bytes))

    def test_runway_configs_default_strips_schema3_and_full_preserves_schema3(self) -> None:
        with tempfile.TemporaryDirectory() as tmp_dir:
            root = Path(tmp_dir) / "repo"
            build_fixture_repo(root)
            rc_path = root / "L" / "LE" / "LECM" / "LECM_R2" / "MADRID_TMA" / "LEMD" / "runway_configs.json"
            payload = json.loads(rc_path.read_text(encoding="utf-8"))
            payload["schema"] = 3
            payload["airac_overrides"] = {"latest": {**payload}}
            write_json(rc_path, payload)

            bundle = MODULE.build_release_bundle(
                output_dir=root / "build" / "release",
                release_tag="daily-2026-03-18",
                published_at="2026-03-18T01:15:00Z",
                commit_sha="test-commit",
                download_repo="lainoa-software/voiceatc-simulator-community",
                root=root,
            )

            default_entry = bundle["manifests"]["runway_configs"]["airports"]["LEMD"]
            with zipfile.ZipFile(bundle["assets"]["runway_configs_zip"]["path"], "r") as archive:
                default_doc = json.loads(archive.read(default_entry["repo_path"]))
                self.assertNotIn("schema", default_doc)
                self.assertNotIn("airac_overrides", default_doc)

            lemd_entries = [e for e in bundle["full_manifests"]["runway_configs"]["entries"] if e["id"] == "LEMD"]
            self.assertGreaterEqual(len(lemd_entries), 2)
            s3_entry = lemd_entries[-1]
            self.assertIn("community.airspace_files", s3_entry["requires"])
            with zipfile.ZipFile(bundle["assets"]["runway_configs_full_zip"]["path"], "r") as full_archive:
                s3_doc = json.loads(full_archive.read(s3_entry["repo_path"]))
                self.assertEqual(3, s3_doc.get("schema"))

    def test_cli_writes_summary_and_leaves_voiceatc_manifests_untouched(self) -> None:
        with tempfile.TemporaryDirectory() as tmp_dir:
            root = Path(tmp_dir) / "repo"
            build_fixture_repo(root)
            output_dir = root / "build" / "release"
            argv = [
                "community_release_manifest.py",
                "--output-dir",
                str(output_dir),
                "--release-tag",
                "daily-2026-03-18",
                "--published-at",
                "2026-03-18T01:15:00Z",
                "--commit-sha",
                "test-commit",
            ]
            stdout = io.StringIO()
            with mock.patch.object(MODULE, "ROOT", root), mock.patch.object(sys, "argv", argv):
                with contextlib.redirect_stdout(stdout):
                    exit_code = MODULE.main()

            self.assertEqual(0, exit_code)
            summary = json.loads(stdout.getvalue())
            self.assertEqual("2602", summary["airac"])
            self.assertEqual(
                summary["assets"]["release_manifest"]["sha256"],
                MODULE._hash_bytes((output_dir / "release-manifest.json").read_bytes()),
            )
            self.assertFalse((root / ".voiceatc").exists())

    def test_cli_rejects_removed_write_manifests_flag(self) -> None:
        with tempfile.TemporaryDirectory() as tmp_dir:
            result = subprocess.run(
                [
                    sys.executable,
                    str(MODULE_PATH),
                    "--output-dir",
                    tmp_dir,
                    "--release-tag",
                    "daily-2026-03-18",
                    "--published-at",
                    "2026-03-18T01:15:00Z",
                    "--write-manifests",
                ],
                capture_output=True,
                text=True,
                check=False,
            )

            self.assertEqual(2, result.returncode)
            self.assertIn("unrecognized arguments: --write-manifests", result.stderr)
            self.assertEqual([], list(Path(tmp_dir).iterdir()))


if __name__ == "__main__":
    unittest.main()
