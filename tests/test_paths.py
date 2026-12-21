"""Reproduction paths must survive moving the checkout or changing the working directory."""
import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

from PIL import Image

from project_paths import ROOT, load_paths


class PathTests(unittest.TestCase):
    def test_nonportable_config_values_are_rejected(self):
        config = json.loads((ROOT / "config.yaml").read_text(encoding="utf-8"))
        with tempfile.TemporaryDirectory() as tmp:
            test_config = Path(tmp) / "config.yaml"
            for bad in ("", "~", "/rooted", "X:" + "/rooted", "X:relative", "//server/share", None):
                with self.subTest(value=bad):
                    config["paths"]["outputs"] = bad
                    test_config.write_text(json.dumps(config), encoding="utf-8")
                    with self.assertRaisesRegex(ValueError, "paths.outputs"):
                        load_paths(test_config)

    def test_relocated_offline_demo_uses_config_from_its_checkout(self):
        with tempfile.TemporaryDirectory() as tmp:
            checkout = Path(tmp) / "cloned project"
            checkout.mkdir()
            shutil.copyfile(ROOT / "project_paths.py", checkout / "project_paths.py")
            for name in ("mwm_texture", "experiments"):
                shutil.copytree(ROOT / name, checkout / name, ignore=shutil.ignore_patterns("__pycache__"))
            config = json.loads((ROOT / "config.yaml").read_text(encoding="utf-8"))
            config["paths"].update(outputs="custom results", pairs="sample pictures")
            (checkout / "config.yaml").write_text(json.dumps(config), encoding="utf-8")
            pictures = checkout / "sample pictures"
            pictures.mkdir()
            Image.new("RGB", (60, 48), "green").save(pictures / "photo.png")
            script = """
import sys, runpy
sys.path.insert(0, sys.argv[1])
from experiments.inputs import BASE
assert (BASE / 'photo.png').is_file()
sys.argv = ['experiments.demo', '--image', 'sample pictures/photo.png']
runpy.run_module('experiments.demo', run_name='__main__')
"""
            result = subprocess.run([sys.executable, "-B", "-c", script, str(checkout)],
                                    cwd=tmp, check=True, capture_output=True, text=True)
            output = Path(json.loads(result.stdout)["output_dir"])
            self.assertFalse(output.is_absolute())
            self.assertEqual(output.parts[:2], ("custom results", "texture_tools"))
            summary = json.loads((checkout / output / "summary.json").read_text(encoding="utf-8"))
            self.assertEqual(summary["source"]["image"], "sample pictures/photo.png")
            self.assertEqual(summary["api_calls"], 0)
