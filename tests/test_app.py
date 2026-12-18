"""Offline widget tests. No network, local uploads or real credentials."""

import json
import os
import unittest
from unittest.mock import patch

from streamlit.testing.v1 import AppTest

import menu

DATA = menu.ROOT / "dataset"


class RecognitionUI(unittest.TestCase):
    def setUp(self):
        env = patch.dict(os.environ, {"GEMINI_API_KEY": "offline-placeholder"})
        env.start()
        self.addCleanup(env.stop)
        backend = patch.object(menu, "infer")
        self.infer = backend.start()
        self.addCleanup(backend.stop)
        self.result = menu.Menu.model_validate(
            json.loads((DATA / "partial.json").read_text())["expected"]
        )
        self.infer.return_value = self.result.model_dump_json()
        self.app = AppTest.from_file(str(menu.ROOT / "app.py"), default_timeout=10).run()

    def upload(self, name="clean.png", content=None):
        data = (DATA / name).read_bytes() if content is None else content
        mime = "image/png" if name.endswith("png") else "image/jpeg"
        self.app.file_uploader[0].set_value((name, data, mime)).run()
        self.assertFalse(self.app.exception)
        return data

    def test_memory_and_file_inputs_share_validation(self):
        for name in ("clean.png", "photo.jpg"):
            path = DATA / name
            self.assertEqual(menu.image_part(path.read_bytes()), menu.image_part(path))

    def test_preview_without_credentials(self):
        os.environ.pop("GEMINI_API_KEY", None)
        self.upload()
        self.assertTrue(self.app.info)
        self.assertTrue(self.app.button[0].disabled)
        self.assertTrue(self.app.get("image"))
        self.infer.assert_not_called()

    def test_invalid_upload(self):
        self.upload(content=b"not an image")
        self.assertTrue(self.app.error)
        self.assertTrue(self.app.button[0].disabled)
        self.infer.assert_not_called()

    def test_click_rerun_replace_and_reset(self):
        data = self.upload()
        self.app.run()
        self.infer.assert_not_called()
        self.app.button[0].click().run()
        self.app.run()
        self.assertFalse(self.app.exception)
        self.infer.assert_called_once_with(data)
        self.assertTrue(self.app.json)
        self.assertIn("Dienstag", self.app.warning[0].value)
        self.assertTrue(self.app.button[0].disabled)
        self.upload("photo.jpg")
        self.assertFalse(self.app.json)
        self.assertFalse(self.app.button[0].disabled)
        self.app.button[1].click().run()
        self.assertIsNone(self.app.file_uploader[0].value)
        self.assertFalse(self.app.json)
        self.infer.assert_called_once()

    def test_retry_only_on_click(self):
        self.infer.side_effect = [menu.ApiFailure(503), self.result.model_dump_json()]
        self.upload("photo.jpg")
        self.app.button[0].click().run()
        self.app.run()
        self.assertIn("503", self.app.error[0].value)
        self.assertEqual(self.app.button[0].label, "Retry recognition")
        self.infer.assert_called_once()
        self.app.button[0].click().run()
        self.assertFalse(self.app.error)
        self.assertTrue(self.app.json)
        self.assertEqual(self.infer.call_count, 2)

    def test_unexpected_error_is_hidden(self):
        self.infer.side_effect = RuntimeError("private diagnostic")
        self.upload()
        self.app.button[0].click().run()
        self.assertFalse(self.app.exception)
        self.assertNotIn("private diagnostic", self.app.error[0].value)
