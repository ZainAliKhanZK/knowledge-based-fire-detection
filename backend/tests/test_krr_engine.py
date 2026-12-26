import importlib.util
import os
from pathlib import Path
import sqlite3
import sys
import tempfile
from types import ModuleType, SimpleNamespace
import unittest
from unittest.mock import patch

from fastapi.testclient import TestClient

BACKEND = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BACKEND))
import database
import krr_engine


class KrrRuleEngineTests(unittest.TestCase):
    def setUp(self):
        self.kb = krr_engine.load_knowledge_base(force_reload=True)

    def test_no_sensor_references_in_knowledge_base_or_prolog(self):
        kb_text = (BACKEND / "knowledge_base.json").read_text(encoding="utf-8").lower()
        pl_text = (BACKEND / "knowledge_base.pl").read_text(encoding="utf-8").lower()
        for forbidden in ("sensor", "esp32", "mq-2", "mq2", "dht11", "temp_high", "temp_rising"):
            self.assertNotIn(forbidden, kb_text)
            self.assertNotIn(forbidden, pl_text)

    def test_rule_1_normal_stove_person_near_not_growing(self):
        result = krr_engine.simulate_facts(
            {"fire_stove": True, "person_near": True, "growing": False, "flickering": True},
            self.kb,
        )
        self.assertEqual(result["level"], "normal")
        self.assertEqual(result["zone"], "stove_zone")
        self.assertEqual(result["core_rule"], "Rule 1: Normal")
        self.assertIn("N1", result["rules_fired"])
        self.assertEqual(result["actions"], ["log_only"])

    def test_rule_2_danger_fire_outside_stove(self):
        result = krr_engine.simulate_facts(
            {"fire_other": True, "smoke": False, "flickering": True},
            self.kb,
        )
        self.assertEqual(result["level"], "danger")
        self.assertEqual(result["zone"], "unexpected_zone")
        self.assertEqual(result["core_rule"], "Rule 2: Danger")
        self.assertIn("D1", result["rules_fired"])
        self.assertIn("sound_siren", result["actions"])

    def test_rule_3_critical_fire_outside_stove_with_smoke(self):
        result = krr_engine.simulate_facts(
            {"fire_other": True, "smoke": True, "flickering": True},
            self.kb,
        )
        self.assertEqual(result["level"], "critical")
        self.assertEqual(result["zone"], "unexpected_zone")
        self.assertEqual(result["core_rule"], "Rule 3: Critical")
        self.assertIn("K1", result["rules_fired"])
        self.assertIn("sound_siren", result["actions"])
        self.assertIn("repeat_until_reply", result["actions"])

    def test_non_monotonic_unattended_stove_and_person_returns(self):
        warning = krr_engine.simulate_facts(
            {"fire_stove": True, "person_near": False, "no_person_long": True, "growing": False, "flickering": True},
            self.kb,
        )
        self.assertEqual(warning["level"], "warning")
        self.assertIn("W1", warning["rules_fired"])

        back_to_normal = krr_engine.simulate_facts(
            {"fire_stove": True, "person_near": True, "no_person_long": False, "growing": False, "flickering": True},
            self.kb,
        )
        self.assertEqual(back_to_normal["level"], "normal")
        self.assertNotIn("W1", back_to_normal["rules_fired"])
        self.assertIn("N1", back_to_normal["rules_fired"])

    def test_growing_stove_fire_escalates_to_danger(self):
        result = krr_engine.simulate_facts(
            {"fire_stove": True, "person_near": True, "growing": True, "flickering": True},
            self.kb,
        )
        self.assertEqual(result["level"], "danger")
        self.assertIn("D2", result["rules_fired"])

    def test_static_red_lamp_flagged_as_lookalike(self):
        result = krr_engine.simulate_facts(
            {"fire_other": True, "flickering": False},
            self.kb,
        )
        self.assertEqual(result["level"], "none")
        self.assertIn("possible_lookalike", result["flags"])

    def test_fact_tracker_voting_flicker_growth_and_stove_zone(self):
        tracker = krr_engine.CameraFactTracker(self.kb)
        stove_roi = [[0.2, 0.4], [0.6, 0.4], [0.6, 0.8], [0.2, 0.8]]
        frame_shape = (100, 100, 3)

        # Feed 3 flickering fire boxes inside stove zone with a nearby person.
        boxes = [
            [30, 50, 42, 62],
            [30, 50, 44, 63],
            [30, 50, 41, 61],
        ]
        for idx, bbox in enumerate(boxes):
            facts = tracker.update(
                fire_detections=[{"class": "fire", "confidence": 0.8, "bbox": bbox}],
                smoke_detections=[],
                person_boxes=[[55, 35, 85, 95]],
                frame_shape=frame_shape,
                roi=stove_roi,
                smoke_supported=False,
                now=float(idx),
            )
        decision = krr_engine.evaluate_facts(facts, self.kb)
        self.assertEqual(decision["level"], "normal")
        self.assertEqual(decision["core_rule"], "Rule 1: Normal")
        self.assertEqual(facts["smoke"], "unknown")

        # Now feed 3 growing boxes outside stove zone + smoke -> Critical (Rule 3)
        tracker.reset()
        for idx, bbox in enumerate([[5, 5, 15, 15], [5, 5, 22, 22], [5, 5, 30, 30]]):
            facts = tracker.update(
                fire_detections=[{"class": "fire", "confidence": 0.9, "bbox": bbox}],
                smoke_detections=[{"class": "smoke", "confidence": 0.8, "bbox": [2, 2, 40, 40]}],
                person_boxes=[],
                frame_shape=frame_shape,
                roi=stove_roi,
                smoke_supported=True,
                now=float(idx + 10),
            )
        decision = krr_engine.evaluate_facts(facts, self.kb)
        self.assertEqual(decision["level"], "critical")
        self.assertEqual(decision["core_rule"], "Rule 3: Critical")
        self.assertEqual(facts["growing"], "supported")


class KrrAPITests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.directory = tempfile.TemporaryDirectory()
        cls.old_cwd = os.getcwd()
        cls.old_database = database.DB_NAME
        cls.old_csv = database.KRR_CSV_LOG
        os.chdir(cls.directory.name)
        database.DB_NAME = str(Path(cls.directory.name) / "api.db")
        database.KRR_CSV_LOG = str(Path(cls.directory.name) / "krr_events.csv")

        class FakeDetector:
            def model_info(self):
                return {"classes": ["fire"], "smoke_supported": False, "model_name": "best.pt"}

        class FakeCameraManager:
            def __init__(self, _detector):
                self.cameras = {
                    1: SimpleNamespace(
                        id=1, name="Camera 1", source="0", is_active=True,
                        status="connected", last_error=None, roi=[[0.1, 0.1], [0.5, 0.1], [0.5, 0.5]],
                        fact_tracker=SimpleNamespace(last_facts={"fire_stove": "supported", "person_near": "supported"}),
                        last_krr_decision={"level": "normal", "zone": "stove_zone", "core_rule": "Rule 1: Normal", "rules_fired": ["O1", "E1", "C1", "N1"], "reason": "ok"},
                        frames_processed=5, inference_ms=20.0,
                        processing_fps=2.5, last_frame_at=None,
                    )
                }
                self.alert_callback = None

            def shutdown(self):
                pass

        detection = ModuleType("detection")
        detection.FireDetector = FakeDetector
        camera = ModuleType("camera_manager")
        camera.CameraManager = FakeCameraManager
        spec = importlib.util.spec_from_file_location("krr_api_under_test", BACKEND / "main.py")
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
        database.KRR_CSV_LOG = cls.old_csv
        os.chdir(cls.old_cwd)
        cls.directory.cleanup()
        sys.modules.pop("krr_api_under_test", None)

    def test_krr_rules_simulate_status_and_reply(self):
        rules_resp = self.client.get("/krr/rules")
        self.assertEqual(rules_resp.status_code, 200)
        self.assertIn("knowledge_base", rules_resp.json())
        self.assertIn("rule_level(critical", rules_resp.json()["prolog"])

        sim_resp = self.client.post("/krr/simulate", json={"fire_other": True, "smoke": True, "flickering": True})
        self.assertEqual(sim_resp.status_code, 200)
        self.assertEqual(sim_resp.json()["level"], "critical")
        self.assertEqual(sim_resp.json()["core_rule"], "Rule 3: Critical")

        status_resp = self.client.get("/krr/status")
        self.assertEqual(status_resp.status_code, 200)
        self.assertEqual(status_resp.json()["cameras"][0]["decision"]["level"], "normal")

        event_id, _ = database.add_event(
            "fire", 0.91, "/snapshots/test.jpg", camera_id=1, camera_name="Camera 1",
            alert_level="danger", zone="unexpected_zone", rules_fired=["O2", "E1", "D1"],
            reason="Rule 2 (Danger)", facts={"fire_other": "supported"},
        )
        self.assertTrue(Path(database.KRR_CSV_LOG).is_file())
        self.assertEqual(self.client.post(f"/events/{event_id}/reply", json={"reply": "confirm"}).status_code, 200)
        self.assertEqual(self.client.post(f"/events/{event_id}/reply", json={"reply": "bad"}).status_code, 422)
        self.assertEqual(self.client.post("/events/9999/reply", json={"reply": "confirm"}).status_code, 404)
        self.assertEqual(self.client.get("/alerts").json()["alerts"][0]["user_reply"], "confirm")


if __name__ == "__main__":
    unittest.main()
