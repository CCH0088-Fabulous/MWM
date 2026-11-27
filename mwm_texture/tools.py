"""Provider adapters for the deterministic texture observation environment.

Only the image environment executes actions. This module describes the public
tools, validates untrusted arguments, and transports *already observed* images
as image content rather than embedding their base64 bytes inside JSON text.
There is no model client or network request in this module.
"""
from __future__ import annotations

import base64
from copy import deepcopy
from dataclasses import dataclass, field
import hashlib
import json
import math
from pathlib import Path
from typing import Any

from .environment import TextureActionError, TextureSession


@dataclass(frozen=True)
class ImageAttachment:
    """Pixels returned by an executed observation, held outside text metadata."""

    observation_id: str
    data: bytes
    mime_type: str = "image/png"

    @property
    def data_url(self) -> str:
        encoded = base64.b64encode(self.data).decode("ascii")
        return f"data:{self.mime_type};base64,{encoded}"


@dataclass
class ToolResult:
    """Public action metadata plus optional real observation images."""

    payload: dict[str, Any]
    images: list[ImageAttachment] = field(default_factory=list)

    def _text(self) -> str:
        return json.dumps(self.payload, ensure_ascii=False, allow_nan=False)

    @staticmethod
    def _check_call_id(call_id: str) -> None:
        if not isinstance(call_id, str) or not call_id.strip():
            raise ValueError("A nonempty tool call_id is required")

    def as_responses_output(self, call_id: str) -> dict[str, Any]:
        """Return a native multimodal Responses function_call_output item.

        The installed SDK explicitly supports function outputs containing
        input_text and input_image content items. The caller appends this item
        to the Responses input after preserving the model's function call.
        """
        self._check_call_id(call_id)
        content: list[dict[str, Any]] = [{"type": "input_text", "text": self._text()}]
        content.extend(
            {"type": "input_image", "image_url": image.data_url, "detail": "auto"}
            for image in self.images
        )
        return {"type": "function_call_output", "call_id": call_id, "output": content}

    def as_chat_messages(self, call_id: str) -> list[dict[str, Any]]:
        """Return tool metadata followed by a user image message when needed.

        Chat tool messages contain JSON text. A separate image-capable user
        message carries actual observed pixels and names their tool call and
        observation IDs so they cannot be mistaken for a hypothetical future.
        """
        self._check_call_id(call_id)
        messages: list[dict[str, Any]] = [
            {"role": "tool", "tool_call_id": call_id, "content": self._text()}
        ]
        if self.images:
            observed_ids = ", ".join(image.observation_id for image in self.images)
            content: list[dict[str, Any]] = [{
                "type": "text",
                "text": (
                    f"Actual image observations returned by executed tool call {call_id}: "
                    f"{observed_ids}. These images are current evidence, not predicted views."
                ),
            }]
            content.extend(
                {"type": "image_url", "image_url": {"url": image.data_url, "detail": "auto"}}
                for image in self.images
            )
            messages.append({"role": "user", "content": content})
        return messages


_OBSERVATION_ID = {
    "type": "string",
    "minLength": 1,
    "description": "ID of an observation already returned by this session.",
}
_REASON = {
    "type": "string",
    "minLength": 1,
    "description": "Brief purpose or evidence-based reason for this action.",
}
_BBOX = {
    "type": "array",
    "items": {"type": "number", "minimum": 0, "maximum": 1},
    "minItems": 4,
    "maxItems": 4,
    "description": (
        "[x, y, width, height] relative to the named observation, normalized to [0,1]. "
        "Width and height must be positive, and the box must stay inside that observation. "
        "[0,0,1,1] covers the entire referenced view. Returned observation boxes use "
        "source-image coordinates."
    ),
}


def _definition(name: str, description: str, properties: dict[str, Any]) -> dict[str, Any]:
    return {
        "type": "function",
        "name": name,
        "description": description,
        "strict": True,
        "parameters": {
            "type": "object",
            "properties": properties,
            "required": list(properties),
            "additionalProperties": False,
        },
    }


_TOOLS = [
    _definition(
        "texture_observe",
        "Read the current observation image and session state. This does not inspect "
        "a new region or consume an action. Use only returned observations as evidence.",
        {},
    ),
    _definition(
        "texture_inspect",
        "Execute a closer inspection of a region and receive actual pixels cropped "
        "from the original image. Coordinates are relative to a previously returned "
        "observation. Refer to an earlier wider observation to move or zoom back out. "
        "The environment never fabricates additional source detail.",
        {"observation_id": _OBSERVATION_ID, "bbox_xywh_norm": _BBOX, "reason": _REASON},
    ),
    _definition(
        "texture_ignore",
        "Record why an observed region is unsuitable or not worth further inspection. "
        "This records a decision without returning a new image or secretly inspecting "
        "the region at higher resolution.",
        {"observation_id": _OBSERVATION_ID, "bbox_xywh_norm": _BBOX, "reason": _REASON},
    ),
    _definition(
        "texture_capture",
        "Save the complete view of an already returned observation as a candidate "
        "texture at native source resolution. This collects a candidate; it does not "
        "automatically accept it for creative use or provide a new image observation.",
        {"observation_id": _OBSERVATION_ID, "reason": _REASON},
    ),
    _definition(
        "texture_decide",
        "Accept or reject a previously captured candidate for the current creative "
        "purpose. Explain the decision using available observations. Collection and "
        "creative acceptance are separate actions.",
        {
            "capture_id": {"type": "string", "minLength": 1},
            "decision": {"type": "string", "enum": ["accept", "reject"]},
            "reason": _REASON,
        },
    ),
    _definition(
        "texture_stop",
        "End the search with a reason. Select 'selected' only after accepting a "
        "captured candidate, 'no_suitable_texture' when no candidate is accepted, "
        "or 'budget_exhausted' when the action budget has been used. Stopping remains "
        "available at the budget limit.",
        {
            "outcome": {"type": "string", "enum": ["selected", "no_suitable_texture", "budget_exhausted"]},
            "reason": _REASON,
        },
    ),
]
_BY_NAME = {tool["name"]: tool for tool in _TOOLS}
_METHODS = {
    "texture_observe": "observe",
    "texture_inspect": "inspect_region",
    "texture_ignore": "ignore_region",
    "texture_capture": "capture_region",
    "texture_decide": "decide_capture",
    "texture_stop": "stop_search",
}


class _InvalidArguments(ValueError):
    pass


def _reject_constant(value: str) -> None:
    raise _InvalidArguments("JSON arguments must not contain NaN or infinity")


def _unique_object(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, value in pairs:
        if key in result:
            raise _InvalidArguments("JSON arguments must not contain duplicate keys")
        result[key] = value
    return result


def _arguments(value: dict[str, Any] | str, properties: dict[str, Any]) -> dict[str, Any]:
    if isinstance(value, str):
        try:
            value = json.loads(value, parse_constant=_reject_constant, object_pairs_hook=_unique_object)
        except (ValueError, TypeError, RecursionError) as exc:
            raise _InvalidArguments("Tool arguments must be a valid JSON object with unique keys") from exc
    if not isinstance(value, dict):
        raise _InvalidArguments("Tool arguments must be a JSON object")
    if set(value) != set(properties):
        raise _InvalidArguments("Arguments must contain exactly the tool's required properties")
    for name, schema in properties.items():
        item = value[name]
        if schema["type"] == "string":
            if not isinstance(item, str) or not item.strip():
                raise _InvalidArguments(f"{name} must be a nonempty string")
            if "enum" in schema and item not in schema["enum"]:
                raise _InvalidArguments(f"{name} is not one of the allowed values")
        elif schema["type"] == "array":
            if not isinstance(item, list) or len(item) != 4:
                raise _InvalidArguments(f"{name} must contain exactly four numbers")
            if any(not isinstance(number, (int, float)) or isinstance(number, bool)
                   or not math.isfinite(number) or not 0 <= number <= 1 for number in item):
                raise _InvalidArguments(f"{name} coordinates must be finite numbers in [0,1]")
    return dict(value)


def _failure(code: str, message: str) -> ToolResult:
    return ToolResult({"ok": False, "error": {"code": code, "message": message}})


class TextureToolbox:
    """Six explicit LLM tools over one host-created image session."""

    def __init__(self, session: TextureSession) -> None:
        self.session = session

    @staticmethod
    def responses_tools() -> list[dict[str, Any]]:
        """Responses API function definitions (also provider-neutral JSON schemas)."""
        return deepcopy(_TOOLS)

    @staticmethod
    def chat_tools() -> list[dict[str, Any]]:
        """Chat Completions function definitions with the standard function wrapper."""
        return [
            {"type": "function", "function": {key: deepcopy(value) for key, value in tool.items() if key != "type"}}
            for tool in _TOOLS
        ]

    def invoke(self, name: str, arguments: dict[str, Any] | str) -> ToolResult:
        """Validate and execute one whitelisted action without making API requests."""
        if not isinstance(name, str) or name not in _BY_NAME:
            return _failure("unknown_tool", "Unknown texture tool")
        try:
            args = _arguments(arguments, _BY_NAME[name]["parameters"]["properties"])
        except (_InvalidArguments, TypeError, OverflowError):
            return _failure("invalid_arguments", "Arguments do not match the texture tool schema")
        try:
            payload = getattr(self.session, _METHODS[name])(**args)
        except TextureActionError as exc:
            if exc.state_changed:
                return ToolResult({
                    "ok": False,
                    "error": {"code": exc.code, "message": exc.message},
                    "state_changed": True,
                    "state": self.session.state,
                })
            return _failure(exc.code, exc.message)
        except (TypeError, ValueError, OverflowError):
            return _failure("invalid_arguments", "The action rejected its argument values")
        except Exception as exc:
            # Do not echo filesystem paths or other host exception details to the model.
            return _failure("action_failed", f"The environment could not execute the action ({type(exc).__name__})")
        images: list[ImageAttachment] = []
        if name in {"texture_observe", "texture_inspect"} and payload.get("ok"):
            try:
                observation_id = payload["observation"]["observation_id"]
                path = Path(self.session.observation_image(observation_id))
                mime = {".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg"}.get(path.suffix.lower())
                if mime is None:
                    raise ValueError("Unsupported observation image format")
                data = path.read_bytes()
                if hashlib.sha256(data).hexdigest() != payload["observation"].get("image_sha256"):
                    raise ValueError("Observation image no longer matches its recorded evidence hash")
                images.append(ImageAttachment(observation_id, data, mime))
            except Exception:
                return ToolResult({
                    "ok": False,
                    "error": {"code": "observation_unavailable", "message": "The action returned metadata but its observation image could not be loaded"},
                    "action_result": payload,
                })
        return ToolResult(payload, images)
