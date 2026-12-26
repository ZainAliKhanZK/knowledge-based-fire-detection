import cv2
import threading
import time
import os
import re
import uuid
from collections import deque
from datetime import datetime, timezone
import notification

from detection_policy import DetectionSettings, advance_persistence, validate_roi
from camera_source import mask_source_credentials, open_capture
from krr_engine import CameraFactTracker, evaluate_facts, load_knowledge_base

# Ensure snapshots directory exists
SNAPSHOT_DIR = "snapshots"
if not os.path.exists(SNAPSHOT_DIR):
    os.makedirs(SNAPSHOT_DIR)

class Camera:
    def __init__(self, id, source, name="Camera", is_active=True, roi=None):
        self.id = id
        self.source = source
        self.name = name
        self.is_active = is_active
        self.lock = threading.Lock()
        self.running = True
        self.last_frame = None
        self.last_annotated_frame = None
        self.detection_persistence = {}
        self.detection_settings = None
        self.policy_lock = threading.Lock()
        self.roi = validate_roi(roi or [])
        self.fact_tracker = CameraFactTracker()
        self.last_krr_decision = None
        self.last_logged_level = "none"
        self.last_person_boxes = []
        self.event_cooldowns = {}
        self.frame_count = 0
        self.frames_processed = 0
        self.inference_ms = 0.0
        self.last_frame_at = None
        self.processing_fps = 0.0
        self.processed_frame_times = deque(maxlen=30)
        self.last_inference_error = None
        
        self.status = "connecting"  # connecting, connected, disconnected
        self.last_error = None
        self.consecutive_failures = 0
        self.cap = None
        self.last_reconnect_attempt = 0
        
        # Start connection in a separate thread to avoid blocking startup
        threading.Thread(target=self._connect, daemon=True).start()

    def _connect(self):
        with self.lock:
            if not self.running or not self.is_active:
                self.status = "disconnected"
                return
            self.status = "connecting"
            if self.cap is not None:
                self.cap.release()

            self.cap = open_capture(self.source)
            safe_source = mask_source_credentials(self.source)
            if self.cap is not None and self.cap.isOpened():
                self.status = "connected"
                self.last_error = None
                self.consecutive_failures = 0
                print(f"[Camera {self.id}] Successfully connected to: {safe_source}")
            else:
                self.status = "disconnected"
                self.last_error = "Could not open stream. Verify IP, port, path, and Wi-Fi connection."
                print(f"[Camera {self.id}] Failed to connect to: {safe_source}")

    def trigger_reconnect(self):
        """Attempts to reconnect if currently disconnected and cooldown has passed."""
        current_time = time.time()
        if (self.status == "disconnected" and 
            self.is_active and 
            self.running and 
            current_time - self.last_reconnect_attempt > 10):
            
            self.last_reconnect_attempt = current_time
            print(f"[Camera {self.id}] Asynchronously reconnecting...")
            threading.Thread(target=self._connect, daemon=True).start()

    def read(self):
        if not self.is_active or not self.running:
            return False, None
            
        with self.lock:
            if self.status != "connected" or self.cap is None or not self.cap.isOpened():
                return False, None
                
            success, frame = self.cap.read()
            if success:
                self.last_frame = frame
                self.consecutive_failures = 0
                return True, frame
            else:
                self.consecutive_failures += 1
                if self.consecutive_failures >= 5:
                    self.status = "disconnected"
                    self.last_error = "Lost video stream after 5 failed frame reads."
                    print(f"[Camera {self.id}] Lost connection (5 consecutive failures)")
                return False, None

    def release(self):
        self.running = False
        with self.policy_lock:
            self.detection_persistence.clear()
        with self.lock:
            self.status = "disconnected"
            if self.cap is not None:
                self.cap.release()

class CameraManager:
    def __init__(self, detector):
        self.cameras = {}
        self.detector = detector
        self.running = True
        self.alert_callback = None
        
        # Load persisted cameras from database
        self.load_cameras_from_db()
        
        # Start background detection thread
        self.thread = threading.Thread(target=self._detection_loop, daemon=True)
        self.thread.start()

    def load_cameras_from_db(self):
        """Load all cameras from the database."""
        try:
            import database
            db_cams = database.get_all_db_cameras()
            for db_cam in db_cams:
                cam_id = db_cam["id"]
                name = db_cam["name"]
                source = db_cam["source"]
                is_active = db_cam["is_active"] == 1
                roi = validate_roi(db_cam.get("roi", []))
                
                if cam_id in self.cameras:
                    self.cameras[cam_id].name = name
                    self.cameras[cam_id].source = source
                    self.cameras[cam_id].is_active = is_active
                    self.cameras[cam_id].roi = roi
                else:
                    cam = Camera(cam_id, source, name, is_active, roi=roi)
                    self.cameras[cam_id] = cam
            print(f"Loaded {len(db_cams)} cameras from database.")
        except Exception as e:
            print(f"Error loading cameras from database: {e}")

    def add_camera(self, source, name="Camera"):
        """Add a new camera source to database and memory."""
        import database
        cam_id = database.add_db_camera(name, source, 1)
        cam = Camera(cam_id, source, name, True)
        self.cameras[cam_id] = cam
        return cam_id

    def remove_camera(self, camera_id):
        """Remove a camera."""
        import database
        if camera_id in self.cameras:
            self.cameras[camera_id].release()
            del self.cameras[camera_id]
            database.delete_db_camera(camera_id)
            return True
        return False

    def toggle_camera(self, camera_id, is_active):
        """Enable or disable a camera."""
        import database
        if camera_id in self.cameras:
            self.cameras[camera_id].is_active = is_active
            database.set_db_camera_status(camera_id, is_active)
            if not is_active:
                self.cameras[camera_id].release()
            else:
                self.cameras[camera_id].running = True
                self.cameras[camera_id].status = "connecting"
                threading.Thread(target=self.cameras[camera_id]._connect, daemon=True).start()
            return True
        return False

    def set_camera_roi(self, camera_id, points):
        """Persist a monitoring polygon and start a new confirmation sequence."""
        import database
        roi = validate_roi(points)
        cam = self.cameras.get(camera_id)
        if cam is None:
            return False
        with cam.policy_lock:
            if not database.set_db_camera_roi(camera_id, roi):
                return False
            cam.roi = roi
            cam.detection_persistence.clear()
            if hasattr(cam, "fact_tracker"):
                cam.fact_tracker.reset()
        return True

    def shutdown(self):
        """Stop background processing and close all camera devices."""
        self.running = False
        for cam in list(self.cameras.values()):
            cam.release()
        if self.thread is not threading.current_thread():
            self.thread.join(timeout=3)

    def get_frame(self, camera_id):
        """Get the latest annotated frame for a camera."""
        if camera_id in self.cameras:
            cam = self.cameras[camera_id]
            if cam.last_annotated_frame is not None:
                return cam.last_annotated_frame
            elif cam.last_frame is not None:
                return cam.last_frame
        return None

    def _detection_loop(self):
        """Background loop to process frames from all cameras."""
        while self.running:
            for cam_id in list(self.cameras.keys()):
                cam = self.cameras.get(cam_id)
                if not cam or not cam.running or not cam.is_active:
                    continue

                try:
                    success, frame = cam.read()
                    if not success:
                        with cam.policy_lock:
                            cam.detection_persistence.clear()
                        cam.trigger_reconnect()
                        continue
                    cam.frame_count += 1
                    # Only inference frames contribute to alert persistence.
                    if cam.frame_count % 3 == 0:
                        self._process_camera_frame(cam, frame)
                except Exception as exc:
                    # A failing camera, model or event must not stop the other cameras.
                    with cam.policy_lock:
                        cam.detection_persistence.clear()
                    error = str(exc)
                    if cam.last_inference_error != error:
                        print(f"[Camera {cam.id}] Processing error: {error}")
                    cam.last_inference_error = error
            
            time.sleep(0.01)

    @staticmethod
    def _get_detection_settings():
        import database
        try:
            return DetectionSettings.from_mapping(database.get_all_settings())
        except Exception:
            return DetectionSettings()

    def _draw_krr_overlay(self, frame, cam, decision):
        """Draw stove zone polygon, detected person boxes, and KRR decision banner."""
        height, width = frame.shape[:2]
        if cam.roi:
            pts = [(int(x * width), int(y * height)) for x, y in cam.roi]
            import numpy as np
            cv2.polylines(frame, [np.array(pts, dtype=np.int32)], True, (0, 215, 255), 2)
            label_pos = (pts[0][0], max(18, pts[0][1] - 6))
            cv2.putText(frame, "Stove Zone (expected)", label_pos, cv2.FONT_HERSHEY_SIMPLEX, 0.5, (0, 215, 255), 1, cv2.LINE_AA)

        for box in getattr(cam, "last_person_boxes", []):
            x1, y1, x2, y2 = (int(v) for v in box)
            cv2.rectangle(frame, (x1, y1), (x2, y2), (80, 220, 120), 2)
            cv2.putText(frame, "Person", (x1, max(18, y1 - 6)), cv2.FONT_HERSHEY_SIMPLEX, 0.5, (80, 220, 120), 1, cv2.LINE_AA)

        if decision:
            level = decision.get("level", "none").upper()
            colors = {
                "CRITICAL": (0, 0, 255),
                "DANGER": (0, 90, 255),
                "WARNING": (0, 200, 255),
                "NORMAL": (80, 200, 100),
                "NONE": (180, 180, 180),
            }
            color = colors.get(level, (180, 180, 180))
            core_rule = decision.get("core_rule")
            banner = f"KRR: {level}" + (f" ({core_rule})" if core_rule else "")
            cv2.rectangle(frame, (8, 8), (min(width - 8, 430), 36), (15, 15, 15), -1)
            cv2.putText(frame, banner, (16, 28), cv2.FONT_HERSHEY_SIMPLEX, 0.6, color, 2, cv2.LINE_AA)

    def _process_camera_frame(self, cam, frame):
        settings = self._get_detection_settings()
        model_info = self.detector.model_info()
        confidence = settings.inference_confidence(model_info["classes"])
        started = time.perf_counter()
        try:
            annotated_frame, detections = self.detector.process_frame(
                frame, confidence=confidence, iou=settings.iou,
            )
            # Run COCO person detection when fire/smoke is seen or every 3rd sampled frame.
            has_fire_or_smoke = any(
                str(det.get("class", "")).strip().lower() in ("fire", "smoke") for det in detections
            )
            if hasattr(self.detector, "detect_persons") and (has_fire_or_smoke or cam.frames_processed % 3 == 0):
                kb_params = load_knowledge_base().get("parameters", {})
                person_conf = float(kb_params.get("person_confidence", 0.4))
                cam.last_person_boxes = self.detector.detect_persons(frame, confidence=person_conf)
        finally:
            cam.inference_ms = round((time.perf_counter() - started) * 1000, 2)
        cam.last_inference_error = None
        cam.frames_processed += 1
        cam.last_frame_at = datetime.now(timezone.utc).isoformat()
        cam.processed_frame_times.append(time.perf_counter())
        if len(cam.processed_frame_times) > 1:
            elapsed = cam.processed_frame_times[-1] - cam.processed_frame_times[0]
            cam.processing_fps = round((len(cam.processed_frame_times) - 1) / elapsed, 2) if elapsed > 0 else 0.0

        decision = None
        if hasattr(cam, "fact_tracker"):
            decision = self._evaluate_krr(cam, detections, annotated_frame, settings, model_info)
            self._draw_krr_overlay(annotated_frame, cam, decision)
        cam.last_annotated_frame = annotated_frame

        if decision is None:
            self._process_detections(cam, detections, annotated_frame, settings=settings)

    def _evaluate_krr(self, cam, detections, annotated_frame, settings, model_info):
        fire_dets = []
        smoke_dets = []
        for det in detections:
            cls_name = str(det.get("class", "")).strip().lower()
            conf = float(det.get("confidence", 0.0))
            if conf < settings.threshold_for(cls_name):
                continue
            if cls_name == "fire":
                fire_dets.append({**det, "class": "fire", "confidence": conf})
            elif cls_name == "smoke":
                smoke_dets.append({**det, "class": "smoke", "confidence": conf})

        with cam.policy_lock:
            facts = cam.fact_tracker.update(
                fire_detections=fire_dets,
                smoke_detections=smoke_dets,
                person_boxes=getattr(cam, "last_person_boxes", []),
                frame_shape=annotated_frame.shape,
                roi=cam.roi,
                smoke_supported=bool(model_info.get("smoke_supported", False)),
            )
            decision = evaluate_facts(facts, load_knowledge_base())
            cam.fact_tracker.last_decision = decision
            cam.last_krr_decision = decision

            level = decision["level"]
            prev_level = getattr(cam, "last_logged_level", "none")
            cam.last_logged_level = level
            if level != "none":
                current_time = time.monotonic()
                cooldown_key = f"krr:{level}"
                last_time = cam.event_cooldowns.get(cooldown_key)
                level_changed = level != prev_level
                cooldown_elapsed = last_time is None or (current_time - last_time) >= settings.cooldown_seconds
                # Log Normal on transition only (quiet, no spam); alert levels obey cooldown or escalation.
                should_record = (level_changed or (level != "normal" and cooldown_elapsed))
                if should_record:
                    if fire_dets:
                        best_det = max(fire_dets, key=lambda d: d["confidence"])
                    elif smoke_dets:
                        best_det = max(smoke_dets, key=lambda d: d["confidence"])
                    else:
                        best_det = {"class": "fire", "confidence": 0.0}
                    self._save_event(
                        cam,
                        best_det["class"],
                        best_det["confidence"],
                        annotated_frame,
                        alert_level=level,
                        zone=decision.get("zone"),
                        rules_fired=decision.get("rules_fired"),
                        reason=decision.get("reason"),
                        facts=decision.get("facts"),
                    )
                    cam.event_cooldowns[cooldown_key] = current_time
        return decision

    def _process_detections(self, cam, detections, annotated_frame, settings=None):
        settings = settings or self._get_detection_settings()
        with cam.policy_lock:
            # Confirmation frames must all satisfy the same detection policy.
            if getattr(cam, "detection_settings", None) != settings:
                cam.detection_persistence.clear()
                cam.detection_settings = settings
            confirmed = advance_persistence(
                cam.detection_persistence, detections, settings,
                roi=cam.roi, frame_shape=annotated_frame.shape,
            )
            current_time = time.monotonic()
            for cls_name, detection in confirmed.items():
                last_time = cam.event_cooldowns.get(cls_name)
                if last_time is None or current_time - last_time >= settings.cooldown_seconds:
                    self._save_event(cam, cls_name, detection["confidence"], annotated_frame)
                    cam.event_cooldowns[cls_name] = current_time

    def _save_event(
        self,
        cam,
        cls_name,
        conf,
        frame,
        *,
        alert_level=None,
        zone=None,
        rules_fired=None,
        reason=None,
        facts=None,
    ):
        # Save Snapshot
        timestamp_str = time.strftime("%Y%m%d_%H%M%S")
        safe_class = re.sub(r"[^a-z0-9_-]", "_", cls_name.lower())
        filename = f"event_{timestamp_str}_{cam.id}_{safe_class}_{uuid.uuid4().hex[:8]}.jpg"
        filepath = os.path.join(SNAPSHOT_DIR, filename)
        
        if not cv2.imwrite(filepath, frame):
            raise OSError("Could not save the event snapshot")
        
        # Database
        snapshot_url = f"/snapshots/{filename}"
        import database
        event_id, timestamp = database.add_event(
            cls_name,
            conf,
            snapshot_url,
            camera_id=cam.id,
            camera_name=cam.name,
            alert_level=alert_level,
            zone=zone,
            rules_fired=rules_fired,
            reason=reason,
            facts=facts,
        )
        
        print(f"[Cam {cam.id}] [{(alert_level or cls_name).upper()}] {reason or f'Detected {cls_name} ({conf:.2f})'}")
        
        # Trigger WebSocket callback if registered
        if self.alert_callback:
            try:
                self.alert_callback({
                    "id": event_id,
                    "timestamp": timestamp,
                    "type": cls_name,
                    "confidence": conf,
                    "snapshot": snapshot_url,
                    "camera_id": cam.id,
                    "camera_name": cam.name,
                    "alert_level": alert_level,
                    "zone": zone,
                    "rules_fired": rules_fired or [],
                    "reason": reason,
                    "facts": facts or {},
                    "user_reply": None,
                })
            except Exception as e:
                print(f"Error in alert callback: {e}")
        
        # Notifications (skipped automatically for Normal level)
        if (alert_level or "").lower() != "normal":
            threading.Thread(
                target=notification.trigger_notifications,
                args=(cls_name, conf, filepath),
                kwargs={
                    "alert_level": alert_level,
                    "zone": zone,
                    "reason": reason,
                    "rules_fired": rules_fired,
                    "event_id": event_id,
                },
                daemon=True,
            ).start()
