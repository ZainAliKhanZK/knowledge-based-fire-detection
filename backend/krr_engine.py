"""Camera-only Knowledge Representation and Reasoning (KRR) engine.

Loads rules from ``knowledge_base.json``, converts YOLO camera detections
into 3-valued evidence facts (Supported / Negated / Unknown), and evaluates
the rules non-monotonically on every sampled frame.
"""

from collections import deque
import json
from pathlib import Path
import threading
import time

from detection_policy import point_in_roi

BACKEND_DIR = Path(__file__).resolve().parent
KB_JSON_PATH = BACKEND_DIR / "knowledge_base.json"
KB_PROLOG_PATH = BACKEND_DIR / "knowledge_base.pl"

SUPPORTED = "supported"
NEGATED = "negated"
UNKNOWN = "unknown"

_kb_lock = threading.Lock()
_cached_kb = None


def load_knowledge_base(force_reload: bool = False) -> dict:
    global _cached_kb
    with _kb_lock:
        if _cached_kb is None or force_reload:
            with KB_JSON_PATH.open("r", encoding="utf-8") as handle:
                _cached_kb = json.load(handle)
        return _cached_kb


def load_prolog_text() -> str:
    if KB_PROLOG_PATH.is_file():
        return KB_PROLOG_PATH.read_text(encoding="utf-8")
    return ""


def _box_area(bbox) -> float:
    left, top, right, bottom = bbox
    return max(0.0, right - left) * max(0.0, bottom - top)


def _box_aspect(bbox) -> float:
    left, top, right, bottom = bbox
    height = max(1e-6, bottom - top)
    return max(0.0, right - left) / height


def _normalize_bbox(bbox, frame_shape):
    if not frame_shape or len(frame_shape) < 2 or not frame_shape[0] or not frame_shape[1]:
        return None
    if not isinstance(bbox, (list, tuple)) or len(bbox) != 4:
        return None
    height, width = float(frame_shape[0]), float(frame_shape[1])
    left, top, right, bottom = (float(v) for v in bbox)
    if left > right or top > bottom:
        return None
    return (left / width, top / height, right / width, bottom / height)


def _expand_roi_bounds(roi, margin: float):
    xs = [point[0] for point in roi]
    ys = [point[1] for point in roi]
    return (
        max(0.0, min(xs) - margin),
        max(0.0, min(ys) - margin),
        min(1.0, max(xs) + margin),
        min(1.0, max(ys) + margin),
    )


def _boxes_overlap(first, second) -> bool:
    return not (
        first[2] < second[0]
        or first[0] > second[2]
        or first[3] < second[1]
        or first[1] > second[3]
    )


def is_person_near_stove(person_boxes, frame_shape, roi, margin: float = 0.15) -> bool:
    """True when a detected person box overlaps or lies within margin of the stove zone."""
    if not person_boxes:
        return False
    if not roi:
        return True
    expanded = _expand_roi_bounds(roi, margin)
    for box in person_boxes:
        norm = _normalize_bbox(box, frame_shape)
        if norm is not None and _boxes_overlap(norm, expanded):
            return True
    return False


def classify_fire_zone(bbox, frame_shape, roi) -> str:
    """Zone Ontology (O1, O2): inside stove polygon -> stove_zone; else unexpected_zone."""
    if not roi:
        return "unexpected_zone"
    norm = _normalize_bbox(bbox, frame_shape)
    if norm is None:
        return "unexpected_zone"
    center = ((norm[0] + norm[2]) / 2.0, (norm[1] + norm[3]) / 2.0)
    return "stove_zone" if point_in_roi(center, roi) else "unexpected_zone"


class CameraFactTracker:
    """Maintains rolling sampled-frame history and computes 3-valued KRR facts."""

    def __init__(self, kb: dict | None = None):
        kb = kb or load_knowledge_base()
        params = kb.get("parameters", {})
        self.window_size = int(params.get("voting_window", 5))
        self.min_hits = int(params.get("voting_min_hits", 3))
        self.growth_ratio = float(params.get("growth_ratio", 1.3))
        self.flicker_min = float(params.get("flicker_min", 0.01))
        self.person_margin = float(params.get("person_proximity_margin", 0.15))
        self.no_person_timeout = float(params.get("no_person_timeout_seconds", 180.0))
        self.history = deque(maxlen=self.window_size)
        self.last_person_near_ts: float | None = None
        self.last_facts: dict[str, str] = {}
        self.last_decision: dict | None = None

    def reset(self):
        self.history.clear()
        self.last_person_near_ts = None

    def _compute_growth(self, box_series) -> str:
        valid = [_box_area(box) for box in box_series if box is not None]
        if len(valid) < self.min_hits:
            return UNKNOWN
        midpoint = max(1, len(valid) // 2)
        earlier = sum(valid[:midpoint]) / midpoint
        latest = sum(valid[midpoint:]) / (len(valid) - midpoint)
        if earlier <= 1e-6:
            return NEGATED
        return SUPPORTED if (latest / earlier) > self.growth_ratio else NEGATED

    def _compute_flicker(self, box_series) -> str:
        valid = [box for box in box_series if box is not None]
        if len(valid) < 2:
            return UNKNOWN
        areas = [_box_area(box) for box in valid]
        aspects = [_box_aspect(box) for box in valid]
        mean_area = sum(areas) / len(areas)
        mean_aspect = sum(aspects) / len(aspects)
        area_var = (max(areas) - min(areas)) / mean_area if mean_area > 1e-6 else 0.0
        aspect_var = (max(aspects) - min(aspects)) / mean_aspect if mean_aspect > 1e-6 else 0.0
        return SUPPORTED if max(area_var, aspect_var) > self.flicker_min else NEGATED

    def update(
        self,
        *,
        fire_detections: list[dict],
        smoke_detections: list[dict],
        person_boxes: list,
        frame_shape,
        roi,
        smoke_supported: bool,
        now: float | None = None,
    ) -> dict[str, str]:
        timestamp = time.monotonic() if now is None else now

        stove_best = None
        other_best = None
        for det in fire_detections:
            bbox = det.get("bbox")
            if not bbox or len(bbox) != 4:
                continue
            zone = classify_fire_zone(bbox, frame_shape, roi)
            if zone == "stove_zone":
                if stove_best is None or det.get("confidence", 0) > stove_best.get("confidence", 0):
                    stove_best = det
            else:
                if other_best is None or det.get("confidence", 0) > other_best.get("confidence", 0):
                    other_best = det

        smoke_best = max(smoke_detections, key=lambda d: d.get("confidence", 0), default=None)
        person_near = is_person_near_stove(person_boxes, frame_shape, roi, margin=self.person_margin)
        if person_near:
            self.last_person_near_ts = timestamp

        self.history.append({
            "stove_box": stove_best["bbox"] if stove_best else None,
            "other_box": other_best["bbox"] if other_best else None,
            "smoke_seen": smoke_best is not None,
            "person_near": person_near,
            "ts": timestamp,
        })

        sample_count = len(self.history)
        stove_hits = sum(1 for item in self.history if item["stove_box"] is not None)
        other_hits = sum(1 for item in self.history if item["other_box"] is not None)
        smoke_hits = sum(1 for item in self.history if item["smoke_seen"])

        if sample_count < self.min_hits:
            voted_stove = UNKNOWN
            voted_other = UNKNOWN
            smoke_state = UNKNOWN
        else:
            voted_stove = SUPPORTED if stove_hits >= self.min_hits else NEGATED
            voted_other = SUPPORTED if other_hits >= self.min_hits else NEGATED
            smoke_state = (
                (SUPPORTED if smoke_hits >= self.min_hits else NEGATED)
                if smoke_supported
                else UNKNOWN
            )

        voted_any = (
            SUPPORTED
            if SUPPORTED in (voted_stove, voted_other)
            else (NEGATED if voted_stove == NEGATED and voted_other == NEGATED else UNKNOWN)
        )

        # Evaluate growth & flicker against the active zone's fire boxes.
        if voted_other == SUPPORTED:
            active_series = [item["other_box"] for item in self.history]
        elif voted_stove == SUPPORTED:
            active_series = [item["stove_box"] for item in self.history]
        else:
            active_series = [item["other_box"] or item["stove_box"] for item in self.history]

        flickering = self._compute_flicker(active_series) if voted_any == SUPPORTED else UNKNOWN
        growing = self._compute_growth(active_series) if voted_any == SUPPORTED else UNKNOWN

        # Evidence Rule E1: VotedFireBox(x, z) AND Flickering(x) -> Fire(x, z)
        if voted_stove == SUPPORTED and flickering == SUPPORTED:
            fire_stove = SUPPORTED
        elif voted_stove == NEGATED or flickering == NEGATED:
            fire_stove = NEGATED
        else:
            fire_stove = UNKNOWN

        if voted_other == SUPPORTED and flickering == SUPPORTED:
            fire_other = SUPPORTED
        elif voted_other == NEGATED or flickering == NEGATED:
            fire_other = NEGATED
        else:
            fire_other = UNKNOWN

        fire_any = (
            SUPPORTED
            if SUPPORTED in (fire_stove, fire_other)
            else (NEGATED if fire_stove == NEGATED and fire_other == NEGATED else UNKNOWN)
        )

        # Person proximity & unattended timer
        person_state = SUPPORTED if person_near else NEGATED
        if person_near:
            no_person_long = NEGATED
        elif self.last_person_near_ts is None:
            first_ts = self.history[0]["ts"]
            no_person_long = SUPPORTED if (timestamp - first_ts) >= self.no_person_timeout else NEGATED
        else:
            no_person_long = SUPPORTED if (timestamp - self.last_person_near_ts) >= self.no_person_timeout else NEGATED

        facts = {
            "voted_fire_stove": voted_stove,
            "voted_fire_other": voted_other,
            "voted_fire_any": voted_any,
            "flickering": flickering,
            "fire_stove": fire_stove,
            "fire_other": fire_other,
            "fire_any": fire_any,
            "smoke": smoke_state,
            "growing": growing,
            "person_near": person_state,
            "no_person_long": no_person_long,
            "camera_offline": NEGATED,
        }
        self.last_facts = facts
        return facts


def _rule_matches(rule: dict, facts: dict[str, str]) -> bool:
    for required in rule.get("all", []):
        if facts.get(required, UNKNOWN) != SUPPORTED:
            return False
    for forbidden in rule.get("none", []):
        if facts.get(forbidden, UNKNOWN) != NEGATED:
            return False
    return True


def evaluate_facts(facts: dict[str, str], kb: dict | None = None) -> dict:
    """Evaluate camera-only KRR rules over a 3-valued fact map (non-monotonic)."""
    kb = kb or load_knowledge_base()
    level_order = kb.get("level_order", ["none", "normal", "warning", "danger", "critical"])

    rules_fired = []
    if facts.get("fire_stove") == SUPPORTED:
        rules_fired.extend(["O1", "E1"])
    if facts.get("fire_other") == SUPPORTED:
        rules_fired.extend(["O2", "E1"])

    event_types = []
    for rule in kb.get("classification_rules", []):
        if _rule_matches(rule, facts):
            rules_fired.append(rule["id"])
            event_types.append(rule["event_type"])

    flags = []
    for rule in kb.get("flag_rules", []):
        if _rule_matches(rule, facts):
            rules_fired.append(rule["id"])
            flags.append(rule["flag"])

    matched_alert_rules = [
        rule for rule in kb.get("alert_rules", []) if _rule_matches(rule, facts)
    ]

    if not matched_alert_rules:
        if facts.get("voted_fire_any") == SUPPORTED and facts.get("flickering") == NEGATED:
            reason = "Possible lookalike: static detection box with no flame flicker."
        elif facts.get("smoke") == SUPPORTED and facts.get("fire_other") != SUPPORTED:
            reason = "Smoke observed by camera without confirmed fire outside the stove zone."
        else:
            reason = "No confirmed fire alert rules matched."
        return {
            "level": "none",
            "zone": "none",
            "core_rule": None,
            "matched_rules": [],
            "rules_fired": list(dict.fromkeys(rules_fired)),
            "event_types": event_types,
            "flags": flags,
            "reason": reason,
            "actions": [],
            "facts": dict(facts),
        }

    # Conflict resolution (H1): highest severity level wins
    best_rule = max(
        matched_alert_rules,
        key=lambda r: level_order.index(r["level"]) if r["level"] in level_order else 0,
    )
    winning_level = best_rule["level"]
    winning_rules = [r for r in matched_alert_rules if r["level"] == winning_level]
    for rule in winning_rules:
        rules_fired.append(rule["id"])

    # Pick core rule label if one fired at the winning level
    core_match = next((r for r in winning_rules if r.get("category") == "core"), None)
    core_rule = core_match["label"] if core_match else winning_rules[0].get("label")
    reason = "; ".join(r["why"] for r in winning_rules)

    # Action rules (T1-T4)
    actions = []
    for action_rule in kb.get("action_rules", []):
        if action_rule.get("level") == winning_level:
            rules_fired.append(action_rule["id"])
            actions = list(action_rule.get("actions", []))
            break

    if facts.get("fire_other") == SUPPORTED:
        zone = "unexpected_zone"
    elif facts.get("fire_stove") == SUPPORTED:
        zone = "stove_zone"
    else:
        zone = "none"

    return {
        "level": winning_level,
        "zone": zone,
        "core_rule": core_rule,
        "matched_rules": [
            {"id": r["id"], "label": r.get("label", r["id"]), "level": r["level"], "why": r["why"]}
            for r in winning_rules
        ],
        "rules_fired": list(dict.fromkeys(rules_fired)),
        "event_types": event_types,
        "flags": flags,
        "reason": reason,
        "actions": actions,
        "facts": dict(facts),
    }


def simulate_facts(payload: dict, kb: dict | None = None) -> dict:
    """Build a 3-valued fact map from boolean simulator toggles and evaluate it."""
    kb = kb or load_knowledge_base()
    fire_stove = bool(payload.get("fire_stove", False))
    fire_other = bool(payload.get("fire_other", False))
    smoke = bool(payload.get("smoke", False))
    person_near = bool(payload.get("person_near", False))
    growing = bool(payload.get("growing", False))
    flickering = bool(payload.get("flickering", True))
    no_person_long = bool(payload.get("no_person_long", False)) if not person_near else False

    voted_stove = SUPPORTED if fire_stove else NEGATED
    voted_other = SUPPORTED if fire_other else NEGATED
    voted_any = SUPPORTED if (fire_stove or fire_other) else NEGATED
    eff_fire_stove = SUPPORTED if (fire_stove and flickering) else NEGATED
    eff_fire_other = SUPPORTED if (fire_other and flickering) else NEGATED

    facts = {
        "voted_fire_stove": voted_stove,
        "voted_fire_other": voted_other,
        "voted_fire_any": voted_any,
        "flickering": SUPPORTED if flickering else NEGATED,
        "fire_stove": eff_fire_stove,
        "fire_other": eff_fire_other,
        "fire_any": SUPPORTED if (eff_fire_stove == SUPPORTED or eff_fire_other == SUPPORTED) else NEGATED,
        "smoke": SUPPORTED if smoke else NEGATED,
        "growing": SUPPORTED if growing else NEGATED,
        "person_near": SUPPORTED if person_near else NEGATED,
        "no_person_long": SUPPORTED if no_person_long else NEGATED,
        "camera_offline": NEGATED,
    }
    return evaluate_facts(facts, kb)
