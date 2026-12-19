"""Verify archived crops and model requests against source pixels."""
import hashlib
import json

from PIL import Image, ImageChops

from .metrics import metrics, raster_box


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def verify_crop(scene, folder, capture, box):
    """Check both provenance and decoded native pixels, independently of the model."""
    path = folder / capture["image_path"]
    if capture["bbox_xyxy_pixels"] != box or digest(path) != capture["image_sha256"]:
        raise ValueError("Capture coordinates or file hash changed")
    with Image.open(path) as actual:
        if actual.mode != "RGB" or actual.size != (box[2]-box[0], box[3]-box[1]) or (
                ImageChops.difference(scene.crop(box), actual).getbbox() is not None):
            raise ValueError("Saved crop differs from input pixels")


def verify_trace(folder, scene, capture, initial_box, target):
    """Replay the model's selected IDs and relative boxes against source pixels."""
    session = folder / "session"
    state = json.loads((session/"session.json").read_text(encoding="utf-8"))
    trace = [json.loads(line) for line in (folder/"trace.jsonl").read_text(encoding="utf-8").splitlines()]
    views = {"obs_0000": [0, 0, *scene.size]}
    accepted, captured, steps = set(), {}, []
    stopped = False
    for event in trace:
        if stopped:
            raise ValueError("Action after stop")
        if not event["ok"]:
            steps.append({"name": event["name"], "error": event["error"]})
            continue
        args = json.loads(event["arguments"])
        name = event["name"]
        step = {"name": name, "reason": args["reason"]}
        if name == "texture_inspect":
            obs = event["observation"]
            parent = views[args["observation_id"]]
            x, y, r, b = parent
            local = raster_box(args["bbox_xywh_norm"], (r-x, b-y))
            box = [v+offset for v, offset in zip(local, (x, y, x, y))]
            if len(views) == 1 and box != initial_box:
                raise ValueError("First inspection does not reproduce the initial selection")
            if obs["observation_id"] in views or box != obs["bbox_xyxy_pixels"]:
                raise ValueError("Inspection coordinates disagree with requested region")
            path = session / obs["image_path"]
            if event["returned_images"] != [digest(path)] or digest(path) != obs["image_sha256"]:
                raise ValueError("Returned image hash mismatch")
            expected = scene.crop(box)
            expected.thumbnail((1600, 1600), Image.Resampling.LANCZOS)
            with Image.open(path) as actual:
                if actual.size != expected.size or ImageChops.difference(expected, actual).getbbox():
                    raise ValueError("Inspection pixels do not match")
            views[obs["observation_id"]] = box
            step.update(observation=obs["observation_id"], path="refinement/session/"+obs["image_path"],
                        metrics=metrics(box, target, scene.size))
        elif name == "texture_capture":
            candidate = event["capture"]
            ref = args["observation_id"]
            if (ref == "obs_0000" or ref != candidate["evidence_observation_id"]
                    or candidate["status"] != "pending"):
                raise ValueError("Unverified capture")
            verify_crop(scene, session, candidate, views[ref])
            captured[candidate["capture_id"]] = candidate
            step.update(observation=ref, capture=candidate["capture_id"])
        elif name == "texture_decide":
            key = args["capture_id"]
            if key not in captured or key != event["capture"]["capture_id"]:
                raise ValueError("Decision has no corresponding capture")
            if args["decision"] == "accept":
                accepted.add(key)
            else:
                accepted.discard(key)
            step.update(capture=key, decision=args["decision"])
        elif name == "texture_stop":
            stopped = args["outcome"] == "selected"
        else:
            raise ValueError("Unexpected tool")
        steps.append(step)
    if (not stopped or state["status"] != "stopped" or state["stop"]["outcome"] != "selected"
            or accepted != {capture["capture_id"]} or capture["status"] != "accepted"
            or capture not in state["captures"] or captured[capture["capture_id"]]["image_sha256"] != capture["image_sha256"]):
        raise ValueError("Final accepted capture is inconsistent with tool trace")
    verify_crop(scene, session, capture, views[capture["evidence_observation_id"]])
    return steps
