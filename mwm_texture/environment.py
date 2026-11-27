"""A bounded, image-backed observation environment. No model calls are made.

Coordinates are normalized to a referenced, previously returned observation.
Every crop is mapped into the EXIF-oriented source image, never a thumbnail.
Only execution publishes a new observation; imagined branches are not evidence.
"""
from __future__ import annotations

from copy import deepcopy
import hashlib
import io
import json
import math
from pathlib import Path
from typing import Any

from PIL import Image, ImageOps


class TextureActionError(ValueError):
    """An action error; state_changed distinguishes rejection from audit failure."""

    def __init__(self, code: str, message: str, *, state_changed: bool = False) -> None:
        self.code = code
        self.message = message
        self.state_changed = state_changed
        super().__init__(message)


class TextureSession:
    """One source photograph, observable views, and explicit collection decisions.

    The trusted host supplies filesystem paths at construction. LLM actions take
    observation/capture IDs and coordinates, not arbitrary paths. This first
    environment is an in-process session; its saved history is an audit record,
    not a persistence/restore API or a concurrent transaction service.
    """

    def __init__(
        self,
        image_path: str | Path,
        output_dir: str | Path,
        *,
        overview_max_edge: int = 1280,
        inspection_max_edge: int = 1280,
        max_actions: int = 12,
    ) -> None:
        for name, value in (("overview_max_edge", overview_max_edge),
                            ("inspection_max_edge", inspection_max_edge),
                            ("max_actions", max_actions)):
            if isinstance(value, bool) or not isinstance(value, int) or value < 1:
                raise ValueError(f"{name} must be a positive integer")
        source_path = Path(image_path).resolve()
        output_path = Path(output_dir).resolve()
        # Read and orient before creating output artifacts. Keep the full image
        # private to the environment; tool responses expose only published views.
        source_bytes = source_path.read_bytes()
        with Image.open(io.BytesIO(source_bytes)) as source:
            source.load()
            self._source = ImageOps.exif_transpose(source).convert("RGB")
        self._source_hash = hashlib.sha256(source_bytes).hexdigest()
        self.output_dir = output_path
        if output_path.exists() and any(output_path.iterdir()):
            self._source.close()
            raise ValueError("Use a new or empty session output directory")
        self.output_dir.mkdir(parents=True, exist_ok=True)
        (self.output_dir / "observations").mkdir()
        (self.output_dir / "captures").mkdir()
        self._inspection_max_edge = inspection_max_edge
        self._max_actions = max_actions
        self._action_count = 0
        self._observations: dict[str, dict[str, Any]] = {}
        self._captures: dict[str, dict[str, Any]] = {}
        self._ignored: list[dict[str, Any]] = []
        self._status = "active"
        self._audit_error: dict[str, str] | None = None
        self._stop: dict[str, str] | None = None
        self._events: list[dict[str, Any]] = []
        self._current_observation_id = ""
        self._publish_observation((0, 0, *self._source.size), overview_max_edge)
        self._record("start", {"source_sha256": self._source_hash,
                               "source_size_wh": list(self._source.size),
                               "overview_max_edge": overview_max_edge,
                               "inspection_max_edge": inspection_max_edge,
                               "max_actions": max_actions,
                               "observation": self._current_observation()})

    @property
    def state(self) -> dict[str, Any]:
        return deepcopy({
            "status": self._status,
            "action_count": self._action_count,
            "remaining_actions": self._max_actions - self._action_count,
            "max_actions": self._max_actions,
            "current_observation_id": self._current_observation_id,
            "observed_views": list(self._observations.values()),
            "captures": list(self._captures.values()),
            "ignored_regions": self._ignored,
            "stop": self._stop,
            "audit_error": self._audit_error,
        })

    def observe(self) -> dict[str, Any]:
        """Read the current view/state without new pixels, history, or budget use."""
        return self._result("observe", observation=self._current_observation())

    def inspect_region(
        self, observation_id: str, bbox_xywh_norm: list[float], reason: str,
    ) -> dict[str, Any]:
        """Reveal a crop from the original source at its available resolution.

        A previous overview ID can be referenced to return to a wider view.
        A repeated view is explicitly marked and still costs one action.
        """
        self._ensure_action_available()
        reason = self._reason(reason)
        pixels = self._resolve_region(observation_id, bbox_xywh_norm)
        already_seen = [entry["observation_id"] for entry in self._observations.values()
                        if tuple(entry["bbox_xyxy_pixels"]) == pixels]
        observation = self._publish_observation(pixels, self._inspection_max_edge,
                                                reference_observation_id=observation_id)
        self._action_count += 1
        self._record("inspect", {"reference_observation_id": observation_id,
                                 "requested_bbox_xywh_norm": list(bbox_xywh_norm),
                                 "reason": reason, "observation": observation,
                                 "previously_observed_region": bool(already_seen),
                                 "previous_observation_ids": already_seen})
        return self._result("inspect", observation=observation,
                            previously_observed_region=bool(already_seen),
                            previous_observation_ids=already_seen)

    def ignore_region(
        self, observation_id: str, bbox_xywh_norm: list[float], reason: str,
    ) -> dict[str, Any]:
        """Record rejection grounded in an existing view, without revealing pixels."""
        self._ensure_action_available()
        reason = self._reason(reason)
        pixels = self._resolve_region(observation_id, bbox_xywh_norm)
        ignored = {"region_id": self._region_id(pixels),
                   "bbox_xyxy_pixels": list(pixels),
                   "bbox_xywh_norm": self._global_bbox(pixels),
                   "evidence_observation_id": observation_id,
                   "reason": reason}
        self._ignored.append(ignored)
        self._action_count += 1
        self._record("ignore", {"ignored_region": ignored})
        return self._result("ignore", ignored_region=ignored)

    def capture_region(self, observation_id: str, reason: str) -> dict[str, Any]:
        """Save the native-resolution viewport as a pending candidate.

        Saving a file is not an adoption decision and does not publish that
        file as a new visual observation. Its pixel size may exceed the view.
        """
        self._ensure_action_available()
        reason = self._reason(reason)
        observation = self._known_observation(observation_id)
        pixels = tuple(observation["bbox_xyxy_pixels"])
        capture_id = f"capture_{len(self._captures):04d}"
        relative_path = f"captures/{capture_id}.png"
        with self._source.crop(pixels) as image:
            self._save_image(image, relative_path)
        image_path = self.output_dir / relative_path
        capture = {"capture_id": capture_id, "image_path": relative_path,
                   "region_id": self._region_id(pixels),
                   "evidence_observation_id": observation_id,
                   "bbox_xyxy_pixels": list(pixels),
                   "bbox_xywh_norm": self._global_bbox(pixels),
                   "native_size_wh": observation["native_size_wh"],
                   "observed_size_wh": observation["rendered_size_wh"],
                   "image_sha256": self._sha256(image_path),
                   "status": "pending", "capture_reason": reason,
                   "decision_reason": None}
        self._captures[capture_id] = capture
        self._action_count += 1
        self._record("capture", {"capture": capture})
        return self._result("capture", capture=capture)

    def decide_capture(self, capture_id: str, decision: str, reason: str) -> dict[str, Any]:
        """Explicitly accept or reject an already-collected candidate."""
        self._ensure_action_available()
        reason = self._reason(reason)
        if not isinstance(capture_id, str) or capture_id not in self._captures:
            raise TextureActionError("unknown_capture", "Use an existing capture_id")
        if decision not in ("accept", "reject"):
            raise TextureActionError("invalid_decision", "decision must be accept or reject")
        capture = self._captures[capture_id]
        capture["status"] = "accepted" if decision == "accept" else "rejected"
        capture["decision_reason"] = reason
        self._action_count += 1
        self._record("decide", {"capture_id": capture_id,
                                "decision": decision, "reason": reason})
        return self._result("decide", capture=capture)

    def stop_search(self, outcome: str, reason: str) -> dict[str, Any]:
        """End an episode explicitly; stopping remains possible at zero budget."""
        if self._status == "faulted":
            raise TextureActionError("session_faulted", "Audit persistence failed; inspect current state and start a new session")
        if self._status == "stopped":
            raise TextureActionError("session_stopped", "The search has already stopped")
        reason = self._reason(reason)
        if outcome not in ("selected", "no_suitable_texture", "budget_exhausted"):
            raise TextureActionError("invalid_outcome", "Unknown stop outcome")
        accepted = any(capture["status"] == "accepted" for capture in self._captures.values())
        if outcome == "selected" and not accepted:
            raise TextureActionError("no_accepted_capture", "Accept a capture before stopping as selected")
        if outcome == "no_suitable_texture" and accepted:
            raise TextureActionError("accepted_capture_exists", "An accepted capture conflicts with this outcome")
        if outcome == "budget_exhausted" and self._action_count < self._max_actions:
            raise TextureActionError("budget_remaining", "The action budget is not exhausted")
        self._status = "stopped"
        self._stop = {"outcome": outcome, "reason": reason}
        self._record("stop", self._stop)
        return self._result("stop")

    def observation_image(self, observation_id: str) -> Path:
        """Trusted transport bridge: read only an already-published observation."""
        observation = self._known_observation(observation_id)
        return self.output_dir / observation["image_path"]

    def _ensure_action_available(self) -> None:
        if self._status == "faulted":
            raise TextureActionError("session_faulted", "Audit persistence failed; inspect current state and start a new session")
        if self._status != "active":
            raise TextureActionError("session_stopped", "The search has already stopped")
        if self._action_count >= self._max_actions:
            raise TextureActionError("budget_exhausted", "Observe or stop; no action budget remains")

    @staticmethod
    def _reason(reason: str) -> str:
        if not isinstance(reason, str) or not reason.strip():
            raise TextureActionError("invalid_reason", "A nonempty reason is required")
        return reason.strip()

    def _known_observation(self, observation_id: str) -> dict[str, Any]:
        if not isinstance(observation_id, str) or observation_id not in self._observations:
            raise TextureActionError("unknown_observation", "Use an observation_id already returned by this session")
        return self._observations[observation_id]

    def _resolve_region(self, observation_id: str, bbox: list[float]) -> tuple[int, int, int, int]:
        observation = self._known_observation(observation_id)
        if not isinstance(bbox, (list, tuple)) or len(bbox) != 4:
            raise TextureActionError("invalid_bbox", "bbox_xywh_norm must contain exactly four numbers")
        if any(isinstance(value, bool) or not isinstance(value, (int, float))
               or not math.isfinite(value) for value in bbox):
            raise TextureActionError("invalid_bbox", "Coordinates must be finite numbers")
        x, y, width, height = bbox
        if x < 0 or y < 0 or width <= 0 or height <= 0 or x + width > 1 or y + height > 1:
            raise TextureActionError("invalid_bbox", "The positive-area box must lie inside its reference view")
        left, top, right, bottom = observation["bbox_xyxy_pixels"]
        # Tolerate floating point noise at integer boundaries, without allowing
        # coordinates outside the referenced observation's actual source pixels.
        px_left = left + math.floor(x * (right - left) + 1e-9)
        px_top = top + math.floor(y * (bottom - top) + 1e-9)
        px_right = left + math.ceil((x + width) * (right - left) - 1e-9)
        px_bottom = top + math.ceil((y + height) * (bottom - top) - 1e-9)
        if px_right <= px_left or px_bottom <= px_top:
            raise TextureActionError("invalid_bbox", "The box must contain at least one source pixel")
        return px_left, px_top, px_right, px_bottom

    def _publish_observation(
        self, pixels: tuple[int, int, int, int], max_edge: int,
        *, reference_observation_id: str | None = None,
    ) -> dict[str, Any]:
        observation_id = f"obs_{len(self._observations):04d}"
        relative_path = f"observations/{observation_id}.png"
        with self._source.crop(pixels) as view:
            native_size = list(view.size)
            view.thumbnail((max_edge, max_edge), Image.Resampling.LANCZOS)
            rendered_size = list(view.size)
            self._save_image(view, relative_path)
        observation = {"observation_id": observation_id,
                       "reference_observation_id": reference_observation_id,
                       "image_path": relative_path,
                       "source_sha256": self._source_hash,
                       "region_id": self._region_id(pixels),
                       "coordinate_reference": "exif_oriented_source_image",
                       "bbox_xyxy_pixels": list(pixels),
                       "bbox_xywh_norm": self._global_bbox(pixels),
                       "native_size_wh": native_size,
                       "rendered_size_wh": rendered_size,
                       "image_sha256": self._sha256(self.output_dir / relative_path)}
        self._observations[observation_id] = observation
        self._current_observation_id = observation_id
        return deepcopy(observation)

    def _global_bbox(self, pixels: tuple[int, int, int, int]) -> list[float]:
        left, top, right, bottom = pixels
        width, height = self._source.size
        return [left / width, top / height, (right - left) / width, (bottom - top) / height]

    def _region_id(self, pixels: tuple[int, int, int, int]) -> str:
        return self._source_hash[:16] + ":" + ",".join(str(value) for value in pixels)

    def _current_observation(self) -> dict[str, Any]:
        return deepcopy(self._observations[self._current_observation_id])

    @staticmethod
    def _sha256(path: Path) -> str:
        return hashlib.sha256(path.read_bytes()).hexdigest()

    def _save_image(self, image: Image.Image, relative_path: str) -> None:
        target = self.output_dir / relative_path
        temporary = target.with_suffix(".tmp.png")
        try:
            image.save(temporary, format="PNG")
            temporary.replace(target)
        finally:
            temporary.unlink(missing_ok=True)

    def _result(self, action: str, **fields: Any) -> dict[str, Any]:
        return deepcopy({"ok": True, "action": action, "state": self.state, **fields})

    def _record(self, action: str, details: dict[str, Any]) -> None:
        event = deepcopy({"event_id": len(self._events), "action": action,
                          "details": details, "state": self.state})
        self._events.append(event)
        try:
            with (self.output_dir / "history.jsonl").open("a", encoding="utf-8") as stream:
                stream.write(json.dumps(event, ensure_ascii=False, allow_nan=False) + "\n")
            target = self.output_dir / "session.json"
            temporary = target.with_suffix(".tmp.json")
            temporary.write_text(json.dumps(self.state, ensure_ascii=False, indent=2,
                                            allow_nan=False) + "\n", encoding="utf-8")
            temporary.replace(target)
        except (OSError, ValueError) as exc:
            # The image/decision has already been applied in memory. Never tell
            # an agent it was unexecuted or permit a blind action retry. Preserve
            # inspectable state and freeze further state-changing actions.
            self._status = "faulted"
            self._audit_error = {"action": action, "error_type": type(exc).__name__}
            raise TextureActionError(
                "audit_write_failed",
                "The action was applied in memory but audit persistence failed. "
                "Do not retry it; read current state and start a new session.",
                state_changed=True,
            ) from exc

    def close(self) -> None:
        self._source.close()

    def __enter__(self) -> TextureSession:
        return self

    def __exit__(self, *_: Any) -> None:
        self.close()
