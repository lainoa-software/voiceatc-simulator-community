import importlib.util
import json
import sys
import tempfile
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
MODULE_PATH = REPO_ROOT / "tools" / "schema_stamp.py"
SPEC = importlib.util.spec_from_file_location("schema_stamp", MODULE_PATH)
MODULE = importlib.util.module_from_spec(SPEC)
assert SPEC.loader is not None
sys.modules["schema_stamp"] = MODULE
SPEC.loader.exec_module(MODULE)


class SchemaStampTests(unittest.TestCase):
    def test_check_fails_on_unstamped_and_write_stamps_first_key_preserving_order(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            target = root / "L" / "LE" / "LECB" / "LECP" / "PALMA_TMA" / "LEPA" / "runway_configs.json"
            target.parent.mkdir(parents=True)
            original = {"airport": "LEPA", "runway_configs": [{"id": "WLR", "arr": "24L", "dep": "24R"}]}
            target.write_text(json.dumps(original, indent=2) + "\n", encoding="utf-8")

            frozen = root / "release" / "legacy_frozen" / "E" / "ED" / "colors.json"
            frozen.parent.mkdir(parents=True)
            frozen_raw = '{"bg_color":"000000"}\n'
            frozen.write_text(frozen_raw, encoding="utf-8")

            generated = root / ".voiceatc" / "colors.json"
            generated.parent.mkdir(parents=True)
            generated_raw = '{"bg_color":"111111"}\n'
            generated.write_text(generated_raw, encoding="utf-8")

            # Red: unstamped registered file fails --check.
            self.assertEqual([target], MODULE.find_unstamped_files(root))
            self.assertEqual(1, MODULE.main(["--check", "--root", str(root)]))

            # Green: --write inserts "schema": 3 first, keeps key order, leaves frozen/.voiceatc untouched.
            self.assertEqual(0, MODULE.main(["--write", "--root", str(root)]))
            self.assertEqual(0, MODULE.main(["--check", "--root", str(root)]))
            stamped = json.loads(target.read_text(encoding="utf-8"))
            self.assertEqual(["schema", "airport", "runway_configs"], list(stamped.keys()))
            self.assertEqual(3, stamped["schema"])
            self.assertEqual(frozen_raw, frozen.read_text(encoding="utf-8"))
            self.assertEqual(generated_raw, generated.read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()
