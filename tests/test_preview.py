import hashlib
import json
from pathlib import Path
import shutil
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from scripts.build_preview import build
from server import Store


class PreviewTests(unittest.TestCase):
    def test_build_uses_fictional_seed_and_never_exports_existing_local_data(self):
        with tempfile.TemporaryDirectory() as directory:
            project = Path(directory) / "project"
            shutil.copytree(ROOT / "static", project / "static")
            live = Store(project / "data")
            live.save("tool", None, {"title": "PRIVATE-CANARY", "description": "Never publish this record", "version": "private"}, "Private user")
            live.db.close()
            database = project / "data/workbench.sqlite3"
            before = hashlib.sha256(database.read_bytes()).hexdigest()
            output = project / "preview"
            with patch("scripts.build_preview.ROOT", project):
                data = build(output)
            self.assertEqual(sum(r["kind"] == "tool" for r in data["state"]["records"]), 2)
            for ext in ("html", "ttl", "jsonld"):
                first = output / ("report.html" if ext == "html" else "audit." + ext)
                self.assertNotIn("Label Lens", first.read_text())
                self.assertIn("Label Lens" if ext != "html" else "Label suggestions", (output / ("second." + ext)).read_text())
            self.assertTrue(all(r["data"]["synthetic"] for r in data["state"]["records"]))
            self.assertEqual(data["state"]["files"], [])
            self.assertIsNone(data["state"]["wikibase"])
            self.assertEqual(hashlib.sha256(database.read_bytes()).hexdigest(), before)
            for file in output.iterdir():
                self.assertNotIn(b"PRIVATE-CANARY", file.read_bytes())
                self.assertNotIn(b"Private user", file.read_bytes())
            self.assertEqual(json.loads((output / "preview.json").read_text()), data)
            self.assertFalse(any(p.suffix in {".py", ".sqlite3", ".db"} for p in output.iterdir()))
            index = (output / "index.html").read_text()
            self.assertNotIn('href="/', index)
            self.assertNotIn('src="/', index)
            self.assertLess(index.index('src="./preview.js"'), index.index('src="./app.js?v='))
            self.assertIn('href="./report.css"', (output / "report.html").read_text())
            self.assertIn("urn:phawm:record:", (output / "audit.ttl").read_text())
            self.assertIsInstance(json.loads((output / "audit.jsonld").read_text()), list)
            self.assertIn("Auditor", (output / "ontology.ttl").read_text())
            self.assertIn("FICTIONAL DEMO", (output / "report.html").read_text())

    def test_build_refuses_to_overwrite_application_or_live_data_directories(self):
        for directory in (ROOT, ROOT / "static", ROOT / "data"):
            with self.subTest(directory=directory), self.assertRaises(ValueError):
                build(directory)

    def test_build_refuses_output_with_unrelated_or_linked_files(self):
        with tempfile.TemporaryDirectory() as directory:
            output = Path(directory) / "preview"
            output.mkdir()
            unrelated = output / "private-backup.json"
            unrelated.write_text("Keep this private")
            with self.assertRaises(ValueError):
                build(output)
            self.assertEqual(unrelated.read_text(), "Keep this private")
            unrelated.unlink()
            (output / "preview.json").symlink_to(Path(directory) / "other.json")
            with self.assertRaises(ValueError):
                build(output)


if __name__ == "__main__":
    unittest.main()
