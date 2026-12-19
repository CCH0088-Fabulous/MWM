"""Holdout boundaries, actual input provenance and equal scene weighting."""
import hashlib
import json
import tempfile
import unittest
from pathlib import Path

from PIL import Image

from experiments.loo import plan
from experiments.inputs import input_names, prepare_inputs
from evaluation.loo import audit_split, summarize, METRICS


class LeaveOneOutTests(unittest.TestCase):
    def test_inference_can_run_without_each_folds_answer(self):
        for fold in plan():
            i = fold["pair"]
            with self.subTest(i=i), tempfile.TemporaryDirectory() as directory:
                root = Path(directory)
                # Deliberately omit the test crop. Use distinct pixel values per file.
                for j in range(1, 5):
                    pair = root / f"pair{j}"
                    pair.mkdir()
                    suffix = "JPG" if j < 3 else "jpg"
                    Image.new("RGB", (8, 8), (j*40,)*3).save(pair / f"org{j}.{suffix}")
                    if i != j:
                        Image.new("RGB", (6, 5), (j*40,)*3).save(pair / f"ext{j}.jpg")
                paths = prepare_inputs(root, root, i, fold["history"])
                self.assertEqual(len(paths), 7)
                self.assertEqual(set(fold["history"]), {1, 2, 3, 4} - {i})
                with Image.open(paths[-1]) as test:
                    self.assertEqual(test.getpixel((0, 0)), (i*40,)*3)
                with self.assertRaises(ValueError):
                    input_names(i, [i])
                with self.assertRaises(ValueError):
                    input_names(i, [fold["history"][0]] * 3)

    def test_score_rejects_swapped_or_contaminated_inputs(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            hashes = []
            for i in range(1, 8):
                raw = bytes([i])
                (root/f"input{i}.png").write_bytes(raw)
                hashes.append(hashlib.sha256(raw).hexdigest())
            protocol = dict(plan()[2], model="test", scene_file="input7.png", input_hashes=hashes)
            path = root/"protocol.json"
            path.write_text(json.dumps(protocol))
            (root/"predictions.json").write_text('{"mentis": {}, "direct": {}}')
            (root/"calls.jsonl").write_text("\n".join(
                json.dumps({"stage": stage, "images": 7}) for stage in ("propose", "mentis", "direct")))
            self.assertEqual(len(audit_split(root, 3, "test", False)), 7)
            (root/"input7.png").write_bytes(b"changed")
            with self.assertRaisesRegex(ValueError, "Changed image"):
                audit_split(root, 3, "test", False)
            protocol["inputs"][-1] = "pair3/ext3.jpg"
            path.write_text(json.dumps(protocol))
            with self.assertRaisesRegex(ValueError, "Unexpected split"):
                audit_split(root, 3, "test", False)

    def test_macro_average_does_not_weight_by_usage(self):
        reports = []
        for pair in range(1, 5):
            score = dict.fromkeys(METRICS, float(pair == 2))
            reports.append(dict(pair=pair, history=[], systems={"direct": score, "mentis": score},
                                model="test", candidates={"A": score}, best_candidate="A",
                                full_image=score, tool_trace=[], tool_successes=0, requests=pair,
                                usage={"total_tokens": pair*100}, tokens_by_stage={}))
        result = summarize(reports)
        self.assertEqual(result["macro"]["mentis"]["iou"], .25)
        self.assertEqual(result["usage"]["total_tokens"], 1000)
        with self.assertRaises(ValueError):
            summarize(reports[:3])
