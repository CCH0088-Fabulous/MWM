"""Score frozen predictions locally, including older two-example runs."""
import argparse
import json
from pathlib import Path

from PIL import Image, ImageOps

from .metrics import align, metrics, raster_box, appearance, visual_stats
from .audit import digest, verify_crop, verify_trace
from .report import make_page


def evaluate(folder, reference=None):
    def read(name):
        return json.loads((folder / name).read_text(encoding="utf-8"))

    frozen = read("predictions.json")
    choices = read("candidates.json")
    protocol = read("protocol.json")
    pair = protocol.get("pair", 3)
    if reference is None:
        reference = Path(__file__).resolve().parents[1] / f"data/raw/AZmiruSS/pair{pair}/ext{pair}.jpg"
    history = protocol.get("history", [1, 2])
    scene_file = f"input{len(protocol['inputs'])}.png"
    if len(history)*2 + 1 != len(protocol["inputs"]) or pair in history:
        raise ValueError("Invalid holdout split")
    path = folder / scene_file
    if digest(path) != protocol["input_hashes"][-1]:
        raise ValueError("Input image changed after prediction")
    trace = []
    tool_dir = folder / "refinement"
    with Image.open(path) as scene, Image.open(reference) as ext:
        gt = ImageOps.exif_transpose(ext).convert("RGB")
        target, error = align(scene, gt)
        size = scene.size
        gt.info.clear()
        gt.save(folder / "reference.png")
        candidates = {key: metrics(raster_box(item["box"], size), target, size)
                      for key, item in choices.items()}
        # Measure both regions on the same source to remove JPEG recompression noise.
        ref_stats = visual_stats(scene.crop(target))
        systems = {}
        for system, entry in frozen.items():
            capture = entry["capture"]
            box = candidates[entry["choice"]]["xyxy"]
            verify_crop(scene, folder / system, capture, box)
            systems[system] = dict(choice=entry["choice"], **metrics(box, target, size),
                                   **appearance(scene.crop(box), ref_stats),
                                   path=system+"/"+capture["image_path"], concerns=entry["concerns"])
        if (tool_dir / "prediction.json").is_file():
            final = read("refinement/prediction.json")["capture"]
            trace = verify_trace(tool_dir, scene, final, systems["mentis"]["xyxy"], target)
            box = final["bbox_xyxy_pixels"]
            systems["tools"] = dict(choice=final["evidence_observation_id"], **metrics(box, target, size),
                                    **appearance(scene.crop(box), ref_stats),
                                    path="refinement/session/"+final["image_path"], concerns=[])
        baseline = metrics([0, 0, *size], target, size)
        baseline.update(appearance(scene, ref_stats))
    calls = []
    for log in (folder / "calls.jsonl", tool_dir / "calls.jsonl"):
        if log.is_file():
            calls.extend(json.loads(line) for line in log.read_text(encoding="utf-8").splitlines())
    usage = {key: sum(c["usage"][key] for c in calls)
             for key in ("prompt_tokens", "completion_tokens", "total_tokens")}
    report = dict(pair=pair, history=history, scene_file=scene_file, scene_size=size, target_xyxy=target, grayscale_mae=error,
                  reference_sha256=digest(reference), systems=systems, full_image=baseline,
                  candidates=candidates, best_candidate=max(candidates, key=lambda k: candidates[k]["iou"]),
                  model=protocol["model"], requests=len(calls), usage=usage, tool_trace=trace,
                  tool_successes=sum("error" not in s for s in trace),
                  tool_run_incomplete=tool_dir.exists() and not trace,
                  tokens_by_stage={stage: sum(c["usage"]["total_tokens"] for c in calls
                                              if c["stage"] == stage)
                                   for stage in ("propose", "mentis", "direct", "refine")})
    (folder / "metrics.json").write_text(json.dumps(report, indent=2), encoding="utf-8")
    make_page(folder, report, choices)
    return report


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("folder", type=Path)
    parser.add_argument("--reference", type=Path)
    args = parser.parse_args()
    print(json.dumps(evaluate(args.folder, args.reference), indent=2))
