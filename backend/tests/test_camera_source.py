import importlib.util
import os
from pathlib import Path
import sys
import tempfile
from types import ModuleType, SimpleNamespace
import unittest
from unittest.mock import MagicMock, patch

import numpy as np
from fastapi.testclient import TestClient

BACKEND = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BACKEND))
import camera_source
import database


class CameraSourceTests(unittest.TestCase):
    def test_validate_camera_source_accepts_valid_inputs(self):
        self.assertEqual(camera_source.validate_camera_source("0"), "0")
        self.assertEqual(camera_source.validate_camera_source(" 01 "), "1")
        self.assertEqual(
            camera_source.validate_camera_source("http://192.168.1.42:8080/video"),
            "http://192.168.1.42:8080/video",
        )
        self.assertEqual(
            camera_source.validate_camera_source("rtsp://user:pass@192.168.1.42:8554/live"),
            "rtsp://user:pass@192.168.1.42:8554/live",
        )
        self.assertEqual(
            camera_source.validate_camera_source("https://192.168.1.42/video"),
            "https://192.168.1.42/video",
        )

    def test_validate_camera_source_rejects_invalid_inputs(self):
        for bad in (
            "",
            "   ",
            "ftp://192.168.1.42/video",
            "http://",
            "rtsp://",
            "http://192.168.1.42:99999/video",
            "http://192.168.1.42/my video",
            "http://192.168.1.42/video\nfoo",
        ):
            with self.subTest(bad=bad):
                with self.assertRaises(ValueError):
                    camera_source.validate_camera_source(bad)

    def test_mask_source_credentials(self):
        self.assertEqual(
            camera_source.mask_source_credentials("http://admin:s3cr3t@192.168.1.42:8080/video"),
            "http://admin:***@192.168.1.42:8080/video",
        )
        self.assertEqual(
            camera_source.mask_source_credentials("http://192.168.1.42:8080/video"),
            "http://192.168.1.42:8080/video",
        )
        self.assertEqual(camera_source.mask_source_credentials("0"), "0")

    def test_probe_camera_source_reads_frame_and_releases(self):
        fake_cap = MagicMock()
        fake_cap.isOpened.return_value = True
        fake_cap.read.return_value = (True, np.zeros((720, 1280, 3), dtype=np.uint8))
        with patch.object(camera_source, "open_capture", return_value=fake_cap) as mock_open:
            result = camera_source.probe_camera_source("http://u:p@192.168.1.42:8080/video")
        mock_open.assert_called_once()
        fake_cap.release.assert_called_once()
        self.assertEqual(result["width"], 1280)
        self.assertEqual(result["height"], 720)
        self.assertEqual(result["source"], "http://u:***@192.168.1.42:8080/video")

    def test_probe_camera_source_errors_when_unopened_or_empty_frame(self):
        closed_cap = MagicMock()
        closed_cap.isOpened.return_value = False
        with patch.object(camera_source, "open_capture", return_value=closed_cap):
            with self.assertRaises(RuntimeError):
                camera_source.probe_camera_source("http://192.168.1.42:8080/video")
        closed_cap.release.assert_called_once()

        empty_cap = MagicMock()
        empty_cap.isOpened.return_value = True
        empty_cap.read.return_value = (False, None)
        with patch.object(camera_source, "open_capture", return_value=empty_cap):
            with self.assertRaises(RuntimeError):
                camera_source.probe_camera_source("http://192.168.1.42:8080/video")
        empty_cap.release.assert_called_once()


class PhoneCameraAPITests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.directory = tempfile.TemporaryDirectory()
        cls.old_cwd = os.getcwd()
        cls.old_database = database.DB_NAME
        os.chdir(cls.directory.name)
        database.DB_NAME = str(Path(cls.directory.name) / "api.db")

        class FakeDetector:
            def model_info(self):
                return {"classes": ["fire"], "smoke_supported": False, "model_name": "best.pt"}

        class FakeCameraManager:
            def __init__(self, _detector):
                self.cameras = {
                    1: SimpleNamespace(
                        id=1, name="Camera 1", source="0", is_active=True,
                        status="connected", last_error=None, roi=[],
                        frames_processed=0, inference_ms=None,
                        processing_fps=0.0, last_frame_at=None,
                    )
                }
                self.alert_callback = None

            def add_camera(self, source, name="Camera"):
                new_id = max(self.cameras) + 1
                self.cameras[new_id] = SimpleNamespace(
                    id=new_id, name=name, source=source, is_active=True,
                    status="connecting", last_error=None, roi=[],
                    frames_processed=0, inference_ms=None,
                    processing_fps=0.0, last_frame_at=None,
                )
                return new_id

            def shutdown(self):
                pass

        detection = ModuleType("detection")
        detection.FireDetector = FakeDetector
        camera = ModuleType("camera_manager")
        camera.CameraManager = FakeCameraManager
        spec = importlib.util.spec_from_file_location("phone_api_under_test", BACKEND / "main.py")
        cls.api = importlib.util.module_from_spec(spec)
        sys.modules[spec.name] = cls.api
        with patch.dict(sys.modules, {"detection": detection, "camera_manager": camera}):
            spec.loader.exec_module(cls.api)
        cls.client_context = TestClient(cls.api.app)
        cls.client = cls.client_context.__enter__()

    @classmethod
    def tearDownClass(cls):
        cls.client_context.__exit__(None, None, None)
        database.DB_NAME = cls.old_database
        os.chdir(cls.old_cwd)
        cls.directory.cleanup()
        sys.modules.pop("phone_api_under_test", None)

    def test_phone_ip_camera_endpoints(self):
        for bad in ("", "ftp://192.168.1.2/video", "http://192.168.1.2:99999/video"):
            self.assertEqual(self.client.post("/cameras/test", json={"source": bad}).status_code, 422)
            self.assertEqual(self.client.post("/cameras", json={"name": "Bad", "source": bad}).status_code, 422)

        phone_url = "http://admin:secretpass@192.168.1.42:8080/video"
        with patch.object(self.api, "probe_camera_source", return_value={
            "status": "ok", "reachable": True, "width": 1280, "height": 720,
            "source": "http://admin:***@192.168.1.42:8080/video",
        }):
            ok_resp = self.client.post("/cameras/test", json={"source": phone_url})
        self.assertEqual(ok_resp.status_code, 200)
        self.assertEqual((ok_resp.json()["width"], ok_resp.json()["height"]), (1280, 720))

        with patch.object(self.api, "probe_camera_source", side_effect=RuntimeError("Unreachable")):
            fail_resp = self.client.post("/cameras/test", json={"source": "http://192.168.1.42:8080/video"})
        self.assertEqual(fail_resp.status_code, 502)

        created = self.client.post("/cameras", json={"name": "Phone", "source": phone_url})
        self.assertEqual(created.status_code, 200)
        self.assertEqual(created.json()["source"], "http://admin:***@192.168.1.42:8080/video")
        new_id = created.json()["id"]
        listed = {cam["id"]: cam for cam in self.client.get("/cameras").json()["cameras"]}
        self.assertEqual(listed[new_id]["source"], "http://admin:***@192.168.1.42:8080/video")
        self.assertNotIn("secretpass", str(listed[new_id]))


if __name__ == "__main__":
    unittest.main()
