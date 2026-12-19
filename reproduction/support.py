"""Bootstrap the pinned upstream imports and validate MENTIS records and traces."""
from __future__ import annotations

import math
import sys
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
UPSTREAM = ROOT / "external" / "mentis"
if not (UPSTREAM / "mentis" / "engine.py").is_file():
    raise RuntimeError("Missing upstream checkout. See README.md for setup.")
sys.path.insert(0, str(UPSTREAM))

from mentis.media import scene_from_story
from mentis.schema import Sample


def validate_records(records: list[dict[str, Any]], base_dir: Path) -> dict[str, int]:
    """Check inputs more strictly than upstream's permissive Pydantic models."""
    from PIL import Image

    if not records:
        raise ValueError("Input contains no records")
    ids: set[str] = set()
    images: set[str] = set()
    for record in records:
        sample = Sample.model_validate(record)
        if not sample.sample_id or sample.sample_id in ids:
            raise ValueError(f"Empty or duplicate sample_id: {sample.sample_id}")
        ids.add(sample.sample_id)
        option_ids = sample.option_ids()
        if len(option_ids) < 2 or any(not item.strip() for item in option_ids) or len(set(option_ids)) != len(option_ids):
            raise ValueError(f"{sample.sample_id}: require >=2 unique, nonempty option IDs")
        if not sample.target_agent.strip() or not sample.question.strip():
            raise ValueError(f"{sample.sample_id}: target_agent and question are required")
        if any(not option.action_description.strip() for option in sample.options):
            raise ValueError(f"{sample.sample_id}: empty action description")
        carriers = sum(bool(item) for item in (sample.story.text.strip(), sample.story.images, sample.story.video))
        if carriers != 1:
            raise ValueError(f"{sample.sample_id}: exactly one story carrier is required")
        scene = scene_from_story(sample.story.as_dict(), str(base_dir))
        if sample.modality and sample.modality != scene["modality"]:
            raise ValueError(f"{sample.sample_id}: modality disagrees with the story")
        for image_path in scene["image_paths"]:
            path = Path(image_path)
            if path.suffix.lower() not in {".jpg", ".jpeg", ".png"}:
                raise ValueError(f"Unsupported smoke-test image format: {path.suffix}")
            with Image.open(path) as image:
                image.verify()
            images.add(str(path.resolve()))
        if scene["video_path"]:
            raise ValueError("Video is outside this first reproduction stage")
    return {"records": len(records), "unique_images": len(images)}


def has_content(value: Any) -> bool:
    if isinstance(value, dict):
        return any(has_content(item) for item in value.values())
    if isinstance(value, list):
        return any(has_content(item) for item in value)
    if isinstance(value, str):
        return bool(value.strip())
    return value is not None


def inspect_output(output: dict[str, Any], record: dict[str, Any], system: str) -> list[str]:
    """Return structural concerns, independently of model-selected correctness."""
    result = output.get("result") or {}
    concerns: list[str] = []
    if result.get("status") != "success":
        return [f"prediction failed: {result.get('error_type', 'unknown')}"]
    valid = {option["option_id"] for option in record["options"]}
    if result.get("prediction") not in valid:
        concerns.append("prediction is not one of the supplied options")
    if system == "direct":
        return concerns
    for channel in ("physical_state", "mental_state"):
        if not has_content(result.get("current_state", {}).get(channel)):
            concerns.append(f"empty initial {channel}")
    for channel in ("physical_observation", "mental_observation"):
        if not has_content(result.get("target_observation", {}).get(channel)):
            concerns.append(f"empty {channel}")
    plan_ids = [item.get("option_id") for item in result.get("candidate_actions", [])]
    if len(plan_ids) != len(valid) or set(plan_ids) != valid:
        concerns.append("action plans do not cover every input option exactly once")
    for field in ("successor_states", "score_table"):
        if set(result.get(field, {})) != valid:
            concerns.append(f"{field} does not cover every option; inspect failed branches")
    for option_id, successor in result.get("successor_states", {}).items():
        for channel in ("physical_state", "mental_state"):
            if not has_content(successor.get(channel)):
                concerns.append(f"{option_id}: empty successor {channel}")
    score_vectors = []
    ranks = []
    for option_id, score in result.get("score_table", {}).items():
        if not has_content(score.get("reasoning")):
            concerns.append(f"{option_id}: empty score reasoning")
        vector = tuple(score.get(dimension) for dimension in
                       ("mentally_consistent", "physically_plausible", "socially_appropriate"))
        if any(not isinstance(value, (int, float)) or isinstance(value, bool)
               or not math.isfinite(value) or not 0 <= value <= 1 for value in vector):
            concerns.append(f"{option_id}: invalid score dimensions")
        else:
            score_vectors.append(vector)
        ranks.append(score.get("relative_rank"))
    if score_vectors and all(not any(vector) for vector in score_vectors):
        concerns.append("all branch dimensions are zero; manual review required")
    elif len(score_vectors) > 1 and len(set(score_vectors)) == 1:
        concerns.append("all branches have identical dimension scores; manual review required")
    expected_ranks = set(range(1, len(valid) + 1))
    if any(not isinstance(rank, int) or isinstance(rank, bool) for rank in ranks) or set(ranks) != expected_ranks:
        concerns.append("branch ranks must cover 1..N exactly once")
    ranking = result.get("decision_trace", {}).get("ranking") or []
    ranking_ids = [item.get("option_id") for item in ranking]
    if len(ranking_ids) != len(valid) or set(ranking_ids) != valid:
        concerns.append("decision ranking does not cover every option exactly once")
    elif ranking_ids[0] != result.get("prediction"):
        concerns.append("prediction disagrees with the top-ranked branch")
    score_table = result.get("score_table", {})
    if score_table and all(score.get("safety_veto") for score in score_table.values()):
        concerns.append("all branches were vetoed; manual review required")
    return concerns
