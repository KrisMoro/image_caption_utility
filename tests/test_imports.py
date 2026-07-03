"""Smoke tests for the package layout."""

from pathlib import Path
import sys
import unittest


ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))


class ImportSmokeTests(unittest.TestCase):
    def test_main_launcher_imports(self):
        import main

        self.assertTrue(callable(main.run))

    def test_package_modules_import(self):
        from image_caption_utility import app, captioning, db, metadata, thumbnails

        self.assertTrue(callable(app.run))
        self.assertTrue(hasattr(captioning, "AutoCaptioner"))
        self.assertTrue(hasattr(db, "ImageDB"))
        self.assertTrue(callable(metadata.extract_caption))
        self.assertTrue(hasattr(thumbnails, "ThumbnailView"))

    def test_caption_settings_stay_in_repo_root(self):
        from image_caption_utility.captioning import settings_path

        self.assertEqual(Path(settings_path()).resolve().parent, ROOT)


if __name__ == "__main__":
    unittest.main()
