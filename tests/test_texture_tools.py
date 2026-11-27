"""Offline invariants for image-backed texture actions and their tool transport.

These checks use synthetic gradient pixels, not a model's decisions. They test
what becomes observable, coordinate grounding, collection decisions, and the
budget/history boundary. No API credentials or model calls are needed.
"""

from __future__ import annotations

import base64
import hashlib
from io import BytesIO
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

from PIL import Image, ImageOps


PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from mwm_texture import TextureActionError, TextureSession  # noqa: E402
from mwm_texture.tools import TextureToolbox  # noqa: E402


TOOL_NAMES = {
    "texture_observe", "texture_inspect", "texture_ignore",
    "texture_capture", "texture_decide", "texture_stop",
}


class TextureTestCase(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory(prefix="mwm-texture-tools-test-")
        self.addCleanup(temporary.cleanup)
        self.directory = Path(temporary.name)
        self.source_path = self.directory / "gradient.png"
        self.source_size = (400, 320)
        with Image.new("RGB", self.source_size) as image:
            image.putdata([
                (x % 256, y % 256, (3 * x + 7 * y) % 256)
                for y in range(self.source_size[1])
                for x in range(self.source_size[0])
            ])
            image.save(self.source_path)
        self.session_number = 0
        self.session = self.new_session()
        for target in ("socket.create_connection", "socket.socket.connect"):
            guard = patch(target, side_effect=AssertionError("Offline texture tools must not use the network"))
            guard.start()
            self.addCleanup(guard.stop)

    def new_session(self, **overrides) -> TextureSession:
        self.session_number += 1
        settings = {
            "overview_max_edge": 100,
            "inspection_max_edge": 128,
            "max_actions": 12,
        }
        settings.update(overrides)
        session = TextureSession(
            self.source_path,
            self.directory / f"session_{self.session_number}",
            **settings,
        )
        self.addCleanup(session.close)
        return session

    @staticmethod
    def snapshot(session: TextureSession) -> tuple[dict, dict]:
        files = {
            path.relative_to(session.output_dir).as_posix(): path.read_bytes()
            for path in session.output_dir.rglob("*") if path.is_file()
        }
        return session.state, files

    def assert_rejected_without_mutation(self, session, operation):
        before = self.snapshot(session)
        with self.assertRaises(TextureActionError) as caught:
            operation()
        self.assertTrue(caught.exception.code)
        self.assertEqual(self.snapshot(session), before)

    def assert_native_capture(self, session, capture, expected_pixels):
        self.assertEqual(capture["bbox_xyxy_pixels"], list(expected_pixels))
        with Image.open(self.source_path) as source:
            expected = ImageOps.exif_transpose(source).convert("RGB").crop(expected_pixels)
        with expected, Image.open(session.output_dir / capture["image_path"]) as saved:
            self.assertEqual(saved.format, "PNG")
            self.assertEqual(saved.size, expected.size)
            self.assertEqual(saved.convert("RGB").tobytes(), expected.tobytes())


class TextureEnvironmentTests(TextureTestCase):
    def test_observe_is_read_only_and_public_results_cannot_mutate_state(self):
        before = self.snapshot(self.session)
        first = self.session.observe()
        second = self.session.observe()
        self.assertTrue(first["ok"])
        self.assertEqual(first, second)
        self.assertEqual(self.snapshot(self.session), before)
        observation = first["observation"]
        self.assertEqual(observation["bbox_xyxy_pixels"], [0, 0, 400, 320])
        self.assertEqual(observation["native_size_wh"], [400, 320])
        self.assertEqual(observation["rendered_size_wh"], [100, 80])
        image_path = self.session.output_dir / observation["image_path"]
        self.assertEqual(hashlib.sha256(image_path.read_bytes()).hexdigest(), observation["image_sha256"])
        first["state"]["captures"].append({"capture_id": "forged", "status": "accepted"})
        first["observation"]["bbox_xyxy_pixels"][0] = 999
        self.assertEqual(self.session.state["captures"], [])
        self.assertEqual(self.session.observe()["observation"]["bbox_xyxy_pixels"], [0, 0, 400, 320])

    def test_nested_views_use_original_pixels_and_old_views_remain_referencable(self):
        overview = self.session.observe()["observation"]
        first = self.session.inspect_region(
            overview["observation_id"], [0.25, 0.25, 0.5, 0.5], "inspect the middle area",
        )["observation"]
        self.assertEqual(first["bbox_xyxy_pixels"], [100, 80, 300, 240])
        self.assertEqual(first["native_size_wh"], [200, 160])
        self.assertLess(max(first["rendered_size_wh"]), max(first["native_size_wh"]))
        nested = self.session.inspect_region(
            first["observation_id"], [0.5, 0.5, 0.5, 0.5], "examine the lower-right detail",
        )["observation"]
        self.assertEqual(nested["bbox_xyxy_pixels"], [200, 160, 300, 240])
        self.assertEqual(nested["bbox_xywh_norm"], [0.5, 0.5, 0.25, 0.25])
        self.assertEqual(nested["native_size_wh"], [100, 80])
        self.assertEqual(nested["rendered_size_wh"], [100, 80])  # No invented pixels through upscaling.
        capture = self.session.capture_region(nested["observation_id"], "retain the inspected pixels")["capture"]
        self.assert_native_capture(self.session, capture, (200, 160, 300, 240))
        old_reference = self.session.inspect_region(
            overview["observation_id"], [0, 0, 0.25, 0.25], "return to another overview region",
        )["observation"]
        self.assertEqual(old_reference["bbox_xyxy_pixels"], [0, 0, 100, 80])
        self.assertEqual(old_reference["rendered_size_wh"], [100, 80])
        repeated = self.session.inspect_region(
            overview["observation_id"], [0, 0, 0.25, 0.25], "deliberate comparison with an earlier view",
        )
        self.assertTrue(repeated["previously_observed_region"])
        self.assertIn(old_reference["observation_id"], repeated["previous_observation_ids"])

    def test_invalid_coordinates_and_unobserved_references_are_atomic(self):
        observation_id = self.session.observe()["observation"]["observation_id"]
        boxes = (
            [], [0, 0, 1], [0, 0, 1, 1, 0], "0,0,1,1",
            [False, 0, 1, 1], [0, 0, True, 1],
            [float("nan"), 0, 1, 1], [0, 0, float("inf"), 1],
            [0, float("-inf"), 1, 1], ["0", 0, 1, 1],
            [-0.1, 0, 1, 1], [0, -0.1, 1, 1], [0, 0, 0, 1],
            [0, 0, 1, 0], [0, 0, -0.1, 1], [0.9, 0, 0.2, 1],
            [0, 0.9, 1, 0.2],
        )
        for method_name in ("inspect_region", "ignore_region"):
            method = getattr(self.session, method_name)
            for box in boxes:
                with self.subTest(method=method_name, box=box):
                    self.assert_rejected_without_mutation(
                        self.session, lambda: method(observation_id, box, "invalid request fixture"),
                    )
        for method_name in ("inspect_region", "ignore_region", "capture_region"):
            method = getattr(self.session, method_name)
            args = ("../../unpublished-image.png",)
            if method_name != "capture_region":
                args += ([0, 0, 1, 1],)
            args += ("no such observed evidence",)
            with self.subTest(unknown_reference=method_name):
                self.assert_rejected_without_mutation(self.session, lambda: method(*args))
        self.assert_rejected_without_mutation(
            self.session, lambda: self.session.inspect_region(observation_id, [0, 0, 1, 1], " "),
        )

    def test_ignore_is_evidenced_and_collection_is_separate_from_adoption(self):
        overview = self.session.observe()["observation"]
        rejected = self.session.ignore_region(
            overview["observation_id"], [0, 0, 0.25, 0.25], "too smooth for this task",
        )
        self.assertNotIn("observation", rejected)
        ignored = rejected["state"]["ignored_regions"][0]
        self.assertEqual(ignored["evidence_observation_id"], overview["observation_id"])
        self.assertEqual(ignored["reason"], "too smooth for this task")
        self.assertEqual(ignored["bbox_xyxy_pixels"], [0, 0, 100, 80])
        detail = self.session.inspect_region(
            overview["observation_id"], [0.5, 0.5, 0.5, 0.5], "compare a different region",
        )["observation"]
        result = self.session.capture_region(detail["observation_id"], "save a candidate before deciding")
        capture = result["capture"]
        self.assertNotIn("observation", result)
        self.assertEqual(capture["status"], "pending")
        self.assertEqual(capture["evidence_observation_id"], detail["observation_id"])
        self.assert_native_capture(self.session, capture, (200, 160, 400, 320))
        self.assert_rejected_without_mutation(
            self.session, lambda: self.session.stop_search("selected", "saving is not acceptance"),
        )
        accepted = self.session.decide_capture(capture["capture_id"], "accept", "the observed structure fits")
        self.assertEqual(accepted["capture"]["status"], "accepted")
        self.assertEqual(accepted["state"]["action_count"], 4)
        stopped = self.session.stop_search("selected", "a suitable candidate is accepted")
        self.assertEqual(stopped["state"]["status"], "stopped")
        self.assertEqual(stopped["state"]["action_count"], 4)
        events = [json.loads(line) for line in (self.session.output_dir / "history.jsonl").read_text(encoding="utf-8").splitlines()]
        self.assertTrue({"ignore", "inspect", "capture", "decide", "stop"}.issubset({event["action"] for event in events}))

    def test_rejected_candidate_allows_no_match_and_invalid_decisions_do_not_change_it(self):
        observation_id = self.session.observe()["observation"]["observation_id"]
        capture = self.session.capture_region(observation_id, "collect for comparison")["capture"]
        for capture_id, decision in (("not-a-capture", "accept"), (capture["capture_id"], "maybe")):
            with self.subTest(capture_id=capture_id, decision=decision):
                self.assert_rejected_without_mutation(
                    self.session, lambda: self.session.decide_capture(capture_id, decision, "bad decision fixture"),
                )
        self.session.decide_capture(capture["capture_id"], "reject", "does not suit the intended use")
        stopped = self.session.stop_search("no_suitable_texture", "all considered candidates were rejected")
        self.assertEqual(stopped["state"]["captures"][0]["status"], "rejected")

    def test_exhausted_budget_keeps_observe_and_stop_available(self):
        session = self.new_session(max_actions=1)
        observation_id = session.observe()["observation"]["observation_id"]
        self.assert_rejected_without_mutation(
            session, lambda: session.stop_search("budget_exhausted", "there is still a free action"),
        )
        session.ignore_region(observation_id, [0, 0, 1, 1], "use the final action")
        self.assertEqual(session.state["remaining_actions"], 0)
        self.assertEqual(session.state["action_count"], 1)
        for operation in (
            lambda: session.inspect_region(observation_id, [0, 0, 1, 1], "over budget"),
            lambda: session.ignore_region(observation_id, [0, 0, 1, 1], "over budget"),
            lambda: session.capture_region(observation_id, "over budget"),
            lambda: session.decide_capture("capture_0000", "accept", "over budget"),
        ):
            self.assert_rejected_without_mutation(session, operation)
        before = self.snapshot(session)
        self.assertTrue(session.observe()["ok"])
        self.assertEqual(self.snapshot(session), before)
        self.assertEqual(session.stop_search("budget_exhausted", "no actions remain")["state"]["status"], "stopped")

    def test_stopped_session_rejects_mutation_and_conflicting_outcomes(self):
        observation_id = self.session.observe()["observation"]["observation_id"]
        capture = self.session.capture_region(observation_id, "collect candidate")["capture"]
        self.session.decide_capture(capture["capture_id"], "accept", "fits this purpose")
        self.assert_rejected_without_mutation(
            self.session, lambda: self.session.stop_search("no_suitable_texture", "contradicts the accepted candidate"),
        )
        self.session.stop_search("selected", "selection complete")
        for operation in (
            lambda: self.session.inspect_region(observation_id, [0, 0, 1, 1], "after stop"),
            lambda: self.session.ignore_region(observation_id, [0, 0, 1, 1], "after stop"),
            lambda: self.session.capture_region(observation_id, "after stop"),
            lambda: self.session.decide_capture(capture["capture_id"], "reject", "after stop"),
            lambda: self.session.stop_search("selected", "stop twice"),
        ):
            self.assert_rejected_without_mutation(self.session, operation)
        before = self.snapshot(self.session)
        self.assertTrue(self.session.observe()["ok"])
        self.assertEqual(self.snapshot(self.session), before)

    def test_exif_rotation_is_applied_before_coordinate_mapping(self):
        rotated_path = self.directory / "oriented.jpg"
        with Image.open(self.source_path) as image:
            exif = Image.Exif()
            exif[274] = 6  # Stored landscape pixels should display rotated clockwise.
            image.save(rotated_path, format="JPEG", quality=95, subsampling=0, exif=exif)
        session = TextureSession(
            rotated_path, self.directory / "exif-session", overview_max_edge=100, inspection_max_edge=128,
        )
        self.addCleanup(session.close)
        overview = session.observe()["observation"]
        self.assertEqual(overview["native_size_wh"], [320, 400])
        detail = session.inspect_region(
            overview["observation_id"], [0, 0, 0.5, 0.5], "inspect the displayed top-left quadrant",
        )["observation"]
        self.assertEqual(detail["bbox_xyxy_pixels"], [0, 0, 160, 200])
        capture = session.capture_region(detail["observation_id"], "retain oriented source pixels")["capture"]
        with Image.open(rotated_path) as source:
            expected = ImageOps.exif_transpose(source).convert("RGB").crop((0, 0, 160, 200))
        with expected, Image.open(session.output_dir / capture["image_path"]) as actual:
            self.assertEqual(actual.size, expected.size)
            self.assertEqual(actual.tobytes(), expected.tobytes())


class TextureToolAdapterTests(TextureTestCase):
    def setUp(self):
        super().setUp()
        self.toolbox = TextureToolbox(self.session)

    def assert_no_visual_output(self, result):
        self.assertEqual(result.images, [])
        response = result.as_responses_output("offline_call")
        self.assertFalse(any(part.get("type") == "input_image" for part in response["output"]))
        for message in result.as_chat_messages("offline_call"):
            if isinstance(message.get("content"), list):
                self.assertFalse(any(part.get("type") == "image_url" for part in message["content"]))

    def assert_visual_output(self, result):
        self.assertTrue(result.payload["ok"], result.payload)
        self.assertEqual(len(result.images), 1)
        observation = result.payload["observation"]
        image = result.images[0]
        self.assertEqual(image.observation_id, observation["observation_id"])
        self.assertEqual(hashlib.sha256(image.data).hexdigest(), observation["image_sha256"])
        self.assertEqual(base64.b64decode(image.data_url.split(",", 1)[1]), image.data)
        with Image.open(BytesIO(image.data)) as decoded:
            self.assertEqual(list(decoded.size), observation["rendered_size_wh"])
        response = result.as_responses_output("offline_call")
        self.assertEqual(response["type"], "function_call_output")
        self.assertEqual(response["call_id"], "offline_call")
        text = next(part["text"] for part in response["output"] if part["type"] == "input_text")
        self.assertEqual(json.loads(text), result.payload)
        self.assertEqual(
            [part["image_url"] for part in response["output"] if part["type"] == "input_image"],
            [image.data_url],
        )
        messages = result.as_chat_messages("offline_call")
        self.assertEqual(messages[0]["role"], "tool")
        self.assertEqual(messages[0]["tool_call_id"], "offline_call")
        self.assertEqual(json.loads(messages[0]["content"]), result.payload)
        attached = [
            part["image_url"]["url"]
            for message in messages if isinstance(message.get("content"), list)
            for part in message["content"] if part["type"] == "image_url"
        ]
        self.assertEqual(attached, [image.data_url])

    def test_schemas_only_expose_allowlisted_actions_and_close_extra_arguments(self):
        responses = self.toolbox.responses_tools()
        chat = self.toolbox.chat_tools()
        self.assertEqual({tool["name"] for tool in responses}, TOOL_NAMES)
        self.assertEqual({tool["function"]["name"] for tool in chat}, TOOL_NAMES)
        self.assertEqual(len(responses), len(TOOL_NAMES))
        self.assertEqual(len(chat), len(TOOL_NAMES))
        for definition in responses + [tool["function"] for tool in chat]:
            parameters = definition["parameters"]
            self.assertIs(parameters["additionalProperties"], False)
            self.assertFalse({"image_path", "output_dir", "source_path", "path"}.intersection(parameters["properties"]))

    def test_observe_and_inspect_deliver_actual_image_bytes_in_both_transports(self):
        overview = self.toolbox.invoke("texture_observe", {})
        self.assert_visual_output(overview)
        observation_id = overview.payload["observation"]["observation_id"]
        detail = self.toolbox.invoke("texture_inspect", json.dumps({
            "observation_id": observation_id,
            "bbox_xywh_norm": [0.25, 0.25, 0.5, 0.5],
            "reason": "verify a texture rather than relying on a caption",
        }))
        self.assert_visual_output(detail)
        self.assertNotEqual(overview.images[0].data, detail.images[0].data)
        self.assertEqual(detail.payload["observation"]["bbox_xyxy_pixels"], [100, 80, 300, 240])

    def test_unknown_calls_bad_arguments_and_hidden_paths_reveal_no_images(self):
        overview = self.toolbox.invoke("texture_observe", {})
        observation_id = overview.payload["observation"]["observation_id"]
        hidden = self.directory / "hidden-private-file.txt"
        hidden.write_text("PRIVATE_FILE_MUST_NEVER_BECOME_TOOL_OUTPUT_6e4d", encoding="utf-8")
        cases = (
            ("read_file", {"path": str(hidden)}),
            ("texture_observe", {"image_path": str(hidden)}),
            ("texture_observe", "not-json"),
            ("texture_observe", "[]"),
            ("texture_inspect", {"observation_id": observation_id, "bbox_xywh_norm": [0, 0, 1, 1]}),
            ("texture_inspect", {"observation_id": observation_id, "bbox_xywh_norm": [False, 0, 1, 1], "reason": "invalid boolean"}),
            ("texture_inspect", {"observation_id": str(hidden), "bbox_xywh_norm": [0, 0, 1, 1], "reason": "unknown observation"}),
            ("texture_capture", {"observation_id": "not-published", "reason": "unknown observation"}),
            ("texture_decide", {"capture_id": "not-a-capture", "decision": "accept", "reason": "unknown capture"}),
        )
        for name, arguments in cases:
            with self.subTest(name=name, arguments=arguments):
                before = self.snapshot(self.session)
                result = self.toolbox.invoke(name, arguments)
                self.assertFalse(result.payload["ok"], result.payload)
                self.assert_no_visual_output(result)
                self.assertEqual(self.snapshot(self.session), before)
                self.assertNotIn("PRIVATE_FILE_MUST_NEVER_BECOME_TOOL_OUTPUT_6e4d", json.dumps(result.payload))

    def test_ignore_capture_decision_and_stop_do_not_publish_new_visual_evidence(self):
        overview = self.toolbox.invoke("texture_observe", {})
        observation_id = overview.payload["observation"]["observation_id"]
        ignored = self.toolbox.invoke("texture_ignore", {
            "observation_id": observation_id, "bbox_xywh_norm": [0, 0, 0.25, 0.25],
            "reason": "reject based on the existing view",
        })
        collected = self.toolbox.invoke("texture_capture", {
            "observation_id": observation_id, "reason": "collect a candidate, without accepting it",
        })
        self.assertEqual(collected.payload["capture"]["status"], "pending")
        decided = self.toolbox.invoke("texture_decide", {
            "capture_id": collected.payload["capture"]["capture_id"], "decision": "reject",
            "reason": "not suitable for the current work",
        })
        stopped = self.toolbox.invoke("texture_stop", {
            "outcome": "no_suitable_texture", "reason": "no candidate was accepted",
        })
        for result in (ignored, collected, decided, stopped):
            self.assertTrue(result.payload["ok"], result.payload)
            self.assert_no_visual_output(result)

    def test_audit_failure_reports_executed_action_and_blocks_blind_retries(self):
        overview = self.toolbox.invoke("texture_observe", {})
        observation_id = overview.payload["observation"]["observation_id"]
        before_state, before_files = self.snapshot(self.session)
        history_path = self.session.output_dir / "history.jsonl"
        real_open = Path.open

        def fail_history_write(path, mode="r", *args, **kwargs):
            if path == history_path and any(marker in mode for marker in ("a", "w", "x", "+")):
                raise OSError("intentional audit-write failure fixture")
            return real_open(path, mode, *args, **kwargs)

        inspect_arguments = {
            "observation_id": observation_id,
            "bbox_xywh_norm": [0.25, 0.25, 0.5, 0.5],
            "reason": "the inspection can execute before audit persistence fails",
        }
        with patch.object(Path, "open", new=fail_history_write):
            failed = self.toolbox.invoke("texture_inspect", inspect_arguments)

        self.assertFalse(failed.payload["ok"], failed.payload)
        self.assertEqual(failed.payload["error"]["code"], "audit_write_failed")
        self.assertIs(failed.payload["state_changed"], True)
        self.assert_no_visual_output(failed)
        faulted_state = self.session.state
        self.assertEqual(failed.payload["state"], faulted_state)
        self.assertEqual(faulted_state["status"], "faulted")
        self.assertTrue(faulted_state["audit_error"])
        self.assertEqual(faulted_state["action_count"], before_state["action_count"] + 1)
        self.assertEqual(faulted_state["remaining_actions"], before_state["remaining_actions"] - 1)
        self.assertNotEqual(faulted_state["current_observation_id"], observation_id)
        self.assertEqual(history_path.read_bytes(), before_files["history.jsonl"])

        # The real crop already exists. Recover its actual pixels by reading
        # the current observation, rather than retrying the action or claiming
        # that the failed audit write rolled back the inspection.
        faulted_snapshot = self.snapshot(self.session)
        recovered = self.toolbox.invoke("texture_observe", {})
        self.assert_visual_output(recovered)
        self.assertEqual(recovered.payload["state"]["status"], "faulted")
        self.assertEqual(recovered.payload["observation"]["bbox_xyxy_pixels"], [100, 80, 300, 240])
        self.assertEqual(
            recovered.payload["observation"]["observation_id"],
            faulted_state["current_observation_id"],
        )
        self.assertEqual(self.snapshot(self.session), faulted_snapshot)
        retries = (
            ("texture_inspect", inspect_arguments),
            ("texture_ignore", {"observation_id": observation_id, "bbox_xywh_norm": [0, 0, 1, 1], "reason": "after fault"}),
            ("texture_capture", {"observation_id": faulted_state["current_observation_id"], "reason": "after fault"}),
            ("texture_decide", {"capture_id": "unknown", "decision": "accept", "reason": "after fault"}),
            ("texture_stop", {"outcome": "no_suitable_texture", "reason": "must not conceal the fault"}),
        )
        for name, arguments in retries:
            with self.subTest(after_fault=name):
                result = self.toolbox.invoke(name, arguments)
                self.assertFalse(result.payload["ok"], result.payload)
                self.assertEqual(result.payload["error"]["code"], "session_faulted")
                self.assert_no_visual_output(result)
                self.assertEqual(self.snapshot(self.session), faulted_snapshot)

    def test_changed_observation_pixels_are_not_returned_with_stale_provenance(self):
        original = self.toolbox.invoke("texture_observe", {})
        self.assert_visual_output(original)
        observation = original.payload["observation"]
        path = self.session.output_dir / observation["image_path"]
        # Keep the artifact a valid PNG of the right size. A decoder-only check
        # would pass, but these pixels no longer belong to the published hash.
        with Image.new("RGB", tuple(observation["rendered_size_wh"]), (255, 0, 255)) as changed:
            changed.save(path, format="PNG")
        self.assertNotEqual(hashlib.sha256(path.read_bytes()).hexdigest(), observation["image_sha256"])
        before = self.snapshot(self.session)
        result = self.toolbox.invoke("texture_observe", {})
        self.assertFalse(result.payload["ok"], result.payload)
        self.assertEqual(result.payload["error"]["code"], "observation_unavailable")
        self.assert_no_visual_output(result)
        self.assertEqual(self.snapshot(self.session), before)


if __name__ == "__main__":
    unittest.main(verbosity=2)
