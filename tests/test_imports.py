"""Smoke tests for the package layout."""

from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest import mock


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
        from image_caption_utility.captioning import endpoint_profiles_dir, settings_path

        self.assertEqual(Path(settings_path()).resolve().parent, ROOT)
        self.assertEqual(Path(endpoint_profiles_dir()).resolve().parent, ROOT)

    def test_prompts_are_loaded_from_root_settings_file(self):
        from image_caption_utility import captioning

        with TemporaryDirectory() as tmp_dir:
            temp_root = Path(tmp_dir)
            settings_path = temp_root / "auto_caption_settings.yaml"
            settings_path.write_text(
                "app:\n"
                "  selected_profile: default\n"
                "  dataset_start_dir: ~/datasets\n\n"
                "prompts:\n"
                "  system_prompt: shared system\n"
                "  user_prompt: shared user\n",
                encoding="utf-8",
            )
            profile_dir = temp_root / "llm_endpoints"
            profile_dir.mkdir()
            (profile_dir / "default.yaml").write_text(
                "llm:\n"
                "  base_url: http://example.invalid/v1\n"
                "  api_key: secret\n"
                "  model: test-model\n",
                encoding="utf-8",
            )

            with mock.patch.object(captioning, "repo_root", return_value=temp_root):
                app_settings, settings, prompts = captioning.load_active_settings()

                self.assertEqual(app_settings.selected_profile, "default")
                self.assertEqual(app_settings.dataset_start_dir, "~/datasets")
                self.assertEqual(settings.base_url, "http://example.invalid/v1")
                self.assertEqual(settings.api_key, "secret")
                self.assertEqual(settings.model, "test-model")
                self.assertEqual(prompts.system_prompt, "shared system")
                self.assertEqual(prompts.user_prompt, "shared user")

    def test_caption_output_paths_match_expected_sidecars(self):
        from image_caption_utility.captioning import caption_output_paths

        paths = caption_output_paths("/tmp/example.image.png")

        self.assertEqual(
            paths,
            {
                "txt": "/tmp/example.image.txt",
                "tag": "/tmp/example.image.tag",
                "ponytags": "/tmp/example.image.ponytags",
            },
        )

    def test_write_caption_outputs_persists_all_sidecars(self):
        from image_caption_utility.captioning import CaptionOutputs, write_caption_outputs

        with TemporaryDirectory() as tmp_dir:
            image_path = Path(tmp_dir) / "sample.webp"
            image_path.write_bytes(b"stub")

            write_caption_outputs(
                str(image_path),
                CaptionOutputs(
                    txt="detailed caption",
                    tag="solo, outdoors",
                    ponytags="safe, pony, solo",
                ),
            )

            self.assertEqual(image_path.with_suffix(".txt").read_text(encoding="utf-8"), "detailed caption")
            self.assertEqual(image_path.with_suffix(".tag").read_text(encoding="utf-8"), "solo, outdoors")
            self.assertEqual(image_path.with_suffix(".ponytags").read_text(encoding="utf-8"), "safe, pony, solo")

    def test_parse_caption_outputs_uses_third_block_for_ponytags(self):
        from image_caption_utility.captioning import parse_caption_outputs

        parsed = parse_caption_outputs(
            """
            ---
            [BLOCK 1: NATURAL LANGUAGE]
            ---
            detailed text caption

            ---
            [BLOCK 2: ANIME TAGS]
            ---
            tag_one, tag_two

            ---
            [BLOCK 3: PONY TAGS]
            ---
            score_9, score_8_up, pony tag
            """
        )

        self.assertIsNotNone(parsed)
        self.assertEqual(parsed.txt, "detailed text caption")
        self.assertEqual(parsed.tag, "tag_one, tag_two")
        self.assertEqual(parsed.ponytags, "score_9, score_8_up, pony tag")


if __name__ == "__main__":
    unittest.main()
