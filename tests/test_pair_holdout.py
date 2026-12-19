"""Offline checks for holdout isolation, crop coordinates and branch grounding."""
import json
import tempfile
import unittest
from types import SimpleNamespace
from pathlib import Path
from unittest.mock import AsyncMock

from PIL import Image

from experiments.engine import GroundedEngine
from experiments.inputs import prepare_inputs
from evaluation.metrics import align, metrics, appearance, visual_stats
from evaluation.audit import verify_trace
from experiments.refine import execute
from mwm_texture import TextureSession
from mentis.config import Settings
from mentis.engine import RunStats
from mentis.llm import LLMReply
from mentis.schema import Sample, WorldState


class HoldoutTests(unittest.IsolatedAsyncioTestCase):
    def test_prediction_inputs_without_reference(self):
        with tempfile.TemporaryDirectory() as directory:
            base = Path(directory)
            names = ["pair1/org1.JPG", "pair1/ext1.jpg", "pair2/org2.JPG", "pair2/ext2.jpg",
                     "pair3/org3.jpg"]
            for i, name in enumerate(names):
                (base / name).parent.mkdir(exist_ok=True)
                Image.new("RGB", (60+i, 50)).save(base / name)
            files = prepare_inputs(base, base)
            sizes = []
            for path in files:
                with Image.open(path) as image:
                    sizes.append(image.width)
            self.assertEqual(sizes, [60, 61, 62, 63, 64])

    def test_nested_prediction_and_alignment(self):
        scene = Image.new("L", (100, 80))
        scene.putdata([(i * i + i // 17) % 251 for i in range(8000)])
        target = [23, 16, 83, 76]
        self.assertEqual(align(scene, scene.crop(target)), (target, 0))
        stats = metrics([30, 20, 60, 50], target, scene.size)
        self.assertEqual(stats["iou"], .25)
        self.assertEqual(stats["prediction_inside_target"], 1)

    def test_wide_reference_and_shifted_colors(self):
        scene = Image.new("RGB", (100, 50), "#103040")
        target = [0, 20, 100, 50]
        full = metrics([0, 0, 100, 50], target, scene.size)
        self.assertAlmostEqual(full["iou"], .6)
        self.assertEqual(full["width_ratio"], 1)
        self.assertEqual(full["edge_offsets_px"], [0, -20, 0, 0])
        sample = visual_stats(scene)
        identical = appearance(scene, sample)
        self.assertAlmostEqual(identical["color_overlap"], 1)
        self.assertAlmostEqual(identical["gradient_overlap"], 1)
        flat_white = appearance(Image.new("RGB", (80, 30), "white"), sample)
        self.assertEqual(flat_white["color_overlap"], 0)
        self.assertEqual(flat_white["gradient_overlap"], 1)
        self.assertGreater(flat_white["brightness_delta"], 0)

    def test_pair4_inputs_do_not_require_pair3_or_evaluation_reference(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            for name in ("pair1/org1.JPG", "pair1/ext1.jpg", "pair2/org2.JPG", "pair2/ext2.jpg",
                         "pair4/org4.jpg"):
                (root/name).parent.mkdir(exist_ok=True)
                Image.new("RGB", (100, 30)).save(root/name)
            self.assertEqual(len(prepare_inputs(root, root, pair=4)), 5)

    async def test_real_tool_transport_revisits_first_view_and_detects_tampering(self):
        first = [0, 0, .5, 1]
        actions = [
            ("inspect", {"observation_id": "obs_0000", "bbox_xywh_norm": first}),
            ("inspect", {"observation_id": "obs_0000", "bbox_xywh_norm": [.5, 0, .5, 1]}),
            ("capture", {"observation_id": "obs_0000"}),  # not an inspected view
            ("capture", {"observation_id": "obs_0001"}),
            ("decide", {"capture_id": "capture_0000", "decision": "accept"}),
            ("stop", {"outcome": "selected"}),
        ]
        replies = []
        for n, (name, args) in enumerate(actions):
            call = SimpleNamespace(type="function_call", name="texture_"+name, call_id=str(n),
                                   arguments=json.dumps(dict(args, reason="test")))
            replies.append(SimpleNamespace(status="completed", output=[call],
                usage=SimpleNamespace(input_tokens=1, output_tokens=1, total_tokens=2)))
        requests = []
        async def create(**kwargs):
            requests.append(list(kwargs["input"]))
            return replies.pop(0)
        client = SimpleNamespace(responses=SimpleNamespace(create=create))
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            scene = Image.new("RGB", (100, 40), "green")
            scene.paste("red", (50, 0, 100, 40))
            scene.save(root/"scene.png")
            with TextureSession(root/"scene.png", root/"session") as session:
                result = await execute(client, root, "offline", session, {"box": first}, {})
            self.assertEqual(result["bbox_xyxy_pixels"], [0, 0, 50, 40])
            self.assertEqual(requests[1][-1]["output"][1]["type"], "input_image")
            self.assertFalse(json.loads(requests[3][-1]["output"][0]["text"])["ok"])
            steps = verify_trace(root, scene, result, [0, 0, 50, 40], [0, 0, 90, 40])
            self.assertEqual(len(steps), 6)
            self.assertEqual(steps[3]["observation"], "obs_0001")
            scene.save(root/"session"/result["image_path"])
            with self.assertRaisesRegex(ValueError, "hash changed"):
                verify_trace(root, scene, result, [0, 0, 50, 40], [0, 0, 90, 40])

    async def test_grounded_branch_keeps_exact_box_and_does_not_change_world(self):
        engine = GroundedEngine(Settings())
        engine.llm.json_call = AsyncMock(return_value=LLMReply(data={"relations": {}}))
        sample = Sample.model_validate({"sample_id": "holdout", "story": {"text": "test"},
            "options": [{"option_id": key, "action_description": f"Save rectangle {box}"}
                        for key, box in [("A", [0, 0, .5, .5]), ("B", [.5, .5, .5, .5])]]})
        state = WorldState()
        initial = state.as_dict()
        stats = RunStats()
        plans = await engine._decompose_actions(sample, stats)
        for option, plan in zip(sample.options, plans, strict=True):
            branch = await engine._simulate_branch(state, plan, stats)
            obj = branch.successor.physical_state.entity_and_attribute["objects"][-1]
            self.assertEqual(obj["contextual_attributes"]["semantic_content"], option.action_description)
            self.assertIn(option.action_description, engine.llm.json_call.call_args.kwargs["prompt"])
        self.assertEqual(state.as_dict(), initial)
