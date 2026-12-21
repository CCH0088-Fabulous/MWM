"""Audit and score all four frozen AZmiruSS folds locally. No inference imports."""
import argparse
import json
from statistics import fmean

from project_paths import cli_path
from .audit import digest
from .score import evaluate
from .summary import render

PAIRS = (1, 2, 3, 4)
METRICS = ("iou", "target_coverage", "prediction_inside_target", "area_ratio",
           "width_ratio", "height_ratio", "center_distance_diagonal", "color_overlap",
           "gradient_overlap", "brightness_delta", "contrast_delta")


def read(path):
    return json.loads(path.read_text(encoding="utf-8"))


def audit_split(folder, pair, model, tools):
    """Independently reconstruct the allowed inputs, without trusting the run plan."""
    protocol = read(folder / "protocol.json")
    history = [i for i in PAIRS if i != pair]
    expected = [f"pair{i}/{kind}{i}.jpg" for i in history for kind in ("org", "ext")]
    expected.append(f"pair{pair}/org{pair}.jpg")
    if (protocol["pair"] != pair or protocol["history"] != history or protocol["model"] != model
            or [p.lower() for p in protocol["inputs"]] != expected or protocol["scene_file"] != "input7.png"):
        raise ValueError(f"Unexpected split or model in pair{pair}")
    hashes = [digest(folder / f"input{i}.png") for i in range(1, 8)]
    if hashes != protocol["input_hashes"]:
        raise ValueError(f"Changed image inputs in pair{pair}")
    if set(read(folder / "predictions.json")) != {"mentis", "direct"}:
        raise ValueError(f"Missing system in pair{pair}")
    if tools != (folder / "refinement/prediction.json").is_file():
        raise ValueError(f"Unexpected refinement status in pair{pair}")
    calls = [json.loads(line) for line in (folder / "calls.jsonl").read_text().splitlines()]
    for stage in ("propose", "mentis", "direct"):
        if [c["images"] for c in calls if c["stage"] == stage and c["images"]] != [7]:
            raise ValueError(f"Unexpected image count for {stage} in pair{pair}")
    return dict(zip(expected, hashes))


def summarize(reports):
    if sorted(r["pair"] for r in reports) != list(PAIRS):
        raise ValueError("Require exactly one complete report per pair")
    methods = list(reports[0]["systems"])
    if any(set(r["systems"]) != set(methods) for r in reports):
        raise ValueError("Inconsistent methods across folds")
    averages = {}
    for method in methods + ["full_image"]:
        samples = [r[method] if method == "full_image" else r["systems"][method] for r in reports]
        averages[method] = {k: fmean(row[k] for row in samples)
                            if all(row[k] is not None for row in samples) else None for k in METRICS}
    inspection_counts = [sum(s["name"] == "texture_inspect" and "error" not in s
                             for s in report["tool_trace"]) for report in reports]
    return {
        "inspections_per_fold": inspection_counts,
        "changed_selections": sum(r["systems"]["mentis"]["xyxy"] != r["systems"]["tools"]["xyxy"]
                                  for r in reports if "tools" in r["systems"]),
        "model": reports[0]["model"], "folds": len(reports), "macro": averages,
        "best_candidate_mean_iou": fmean(r["candidates"][r["best_candidate"]]["iou"] for r in reports),
        "requests": sum(r["requests"] for r in reports),
        "usage": {k: sum(r["usage"][k] for r in reports) for k in reports[0]["usage"]},
        "successful_tools": sum(r["tool_successes"] for r in reports),
        "tool_attempts": sum(len(r["tool_trace"]) for r in reports),
        "per_pair": [{k: r[k] for k in ("pair", "history", "systems", "full_image", "best_candidate",
                                         "requests", "usage", "tokens_by_stage")} for r in reports],
    }


def evaluate_all(root):
    plan = read(root / "plan.json")
    # Complete all split checks before opening any held-out reference.
    inputs = {}
    for i in PAIRS:
        folder = root / f"pair{i}"
        seen = audit_split(folder, i, plan["model"], plan["tools"])
        fold = read(folder / "protocol.json")
        if len(plan["folds"]) != 4 or plan["folds"][i-1] != {k: fold[k] for k in ("pair", "history", "inputs")}:
            raise ValueError(f"Plan and actual inputs differ in pair{i}")
        for name, sha in seen.items():
            if inputs.setdefault(name, sha) != sha:
                raise ValueError(f"Inconsistent image across folds: {name}")
    if len(set(inputs.values())) != 8:
        raise ValueError("Duplicate image content across history and test files")
    reports = []
    for i in PAIRS:
        folder = root / f"pair{i}"
        # Ground truth is the same image used only as history in OTHER folds.
        report = evaluate(folder)
        if digest(folder / "reference.png") != inputs[f"pair{i}/ext{i}.jpg"]:
            raise ValueError(f"Reference changed since prediction in pair{i}")
        reports.append(report)
    result = summarize(reports)
    result["verified_input_hashes"] = inputs
    (root / "summary.json").write_text(json.dumps(result, indent=2), encoding="utf-8")
    (root / "index.html").write_text(render(result, reports), encoding="utf-8")
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("folder", type=cli_path)
    summary = evaluate_all(parser.parse_args().folder)
    print(json.dumps({k: v for k, v in summary.items() if k not in ("per_pair", "verified_input_hashes")}, indent=2))
    for row in summary["per_pair"]:
        print(row["pair"], {k: round(v["iou"], 4) for k, v in row["systems"].items()},
              "full", round(row["full_image"]["iou"], 4), "best", row["best_candidate"])
