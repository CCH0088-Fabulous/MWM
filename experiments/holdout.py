"""Run one artist crop prediction with a specified history. No evaluation data is read."""
from __future__ import annotations

import argparse
import asyncio
import hashlib
import json
import random
import sys
from datetime import datetime, timezone
from pathlib import Path

from pydantic import BaseModel, ConfigDict, Field, model_validator

from project_paths import PATHS, cli_path, display_path
from .inputs import BASE, input_names, prepare_inputs
from .engine import GroundedEngine, MeasuredClient, PROPOSE, QUESTION, make_brief
from reproduction.support import inspect_output, validate_records
from mentis.baseline import run_direct_sample
from mentis.config import load_env_file, load_settings, require_api_key
from mentis.utils import save_json
from mwm_texture import TextureSession, TextureToolbox


class Candidate(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    box: list[float] = Field(min_length=4, max_length=4)
    description: str = Field(min_length=1, max_length=500)

    @model_validator(mode="after")
    def valid_box(self):
        x, y, w, h = self.box
        if not (0 <= x < 1 and 0 <= y < 1 and 0 < w <= 1-x+1e-10 and 0 < h <= 1-y+1e-10):
            raise ValueError("invalid normalized box")
        if x+w > 1:
            self.box[2] = 1-x
        if y+h > 1:
            self.box[3] = 1-y
        return self


class Proposals(BaseModel):
    model_config = ConfigDict(extra="forbid")
    candidates: list[Candidate] = Field(min_length=4, max_length=4)

    @model_validator(mode="after")
    def distinct(self):
        if len({tuple(c.box) for c in self.candidates}) != 4:
            raise ValueError("repeated candidate boxes")
        return self


def collect(session, candidate):
    toolbox = TextureToolbox(session)
    initial = toolbox.invoke("texture_observe", {}).payload["observation"]
    selected = toolbox.invoke("texture_inspect", {
        "observation_id": initial["observation_id"], "bbox_xywh_norm": candidate["box"],
        "reason": "Execute the predicted one-step selection on the original scene.",
    }).payload
    if not selected["ok"]:
        raise RuntimeError("crop execution failed")
    result = toolbox.invoke("texture_capture", {
        "observation_id": selected["observation"]["observation_id"],
        "reason": "Freeze predicted crop for independent evaluation.",
    }).payload
    if not result["ok"]:
        raise RuntimeError("capture failed")
    return result["capture"]


async def predict(folder, model, recheck=None, pair=3, history=(1, 2)):
    load_env_file(PATHS.env_file)
    require_api_key()
    folder.mkdir(parents=True, exist_ok=False)
    settings = load_settings(PATHS.model_config)
    settings.model = model
    files = prepare_inputs(BASE, folder, pair, history)
    brief = make_brief(len(history))
    hashes = [hashlib.sha256(Path(p).read_bytes()).hexdigest() for p in files]
    engine = GroundedEngine(settings, brief)
    if recheck:
        previous = json.loads((recheck / "protocol.json").read_text(encoding="utf-8"))
        if previous["input_hashes"] != hashes or previous["model"] != model:
            raise ValueError("Recheck requires the original model and unchanged inputs")
    save_json(folder / "protocol.json", {
        "model": model, "pair": pair, "inputs": list(input_names(pair, history)), "input_hashes": hashes,
        "recheck_of": recheck.name if recheck else None,
        "engine": type(engine).__name__, "history": list(history), "scene_file": Path(files[-1]).name,
        "brief": brief, "proposal_prompt": brief + PROPOSE, "state_prompt": engine.state_prompt,
        "question": QUESTION, "weights": settings.score_weights, "shuffle_seed": 42,
    })
    llm = engine.llm = MeasuredClient(settings, folder, len(files))
    try:
        if recheck:
            choices = json.loads((recheck / "candidates.json").read_text(encoding="utf-8"))
            if list(choices) != list("ABCD"):
                raise ValueError("Recheck requires the four frozen options")
            Proposals.model_validate({"candidates": list(choices.values())})
        else:
            proposal = await llm.json_call(prompt=brief + PROPOSE, scene={"image_paths": files}, schema=Proposals)
            candidates = proposal.data["candidates"]
            random.Random(42).shuffle(candidates)
            choices = dict(zip("ABCD", candidates))
        save_json(folder / "candidates.json", choices)
        record = {
            "sample_id": "artist_holdout", "modality": "image", "target_agent": "Artist",
            "story": {"images": files, "scene_context": brief}, "question": QUESTION,
            "options": [{"option_id": key, "action_description":
                         f"Select and save this crop of the last image: {c['description']}. "
                         f"Normalized xywh: {c['box']}."} for key, c in choices.items()],
        }
        validate_records([record], folder)
        predictions = {}
        for system in (("mentis",) if recheck else ("mentis", "direct")):
            llm.stage = system
            output = (await engine.run_sample(record, str(folder)) if system == "mentis"
                      else await run_direct_sample(llm, record, str(folder)))
            result = output["result"]
            if result["status"] != "success":
                raise RuntimeError(f"{system} failed: {result.get('error_type')}")
            concerns = inspect_output(output, record, system)
            save_json(folder / f"{system}.json", result)
            key = result["prediction"]
            with TextureSession(files[-1], folder / system, max_actions=2) as session:
                capture = collect(session, choices[key])
            predictions[system] = {"choice": key, "capture": capture, "concerns": concerns}
            print(system, key, capture["bbox_xyxy_pixels"], concerns, flush=True)
        save_json(folder / "predictions.json", predictions)
    finally:
        if llm._client is not None:
            await llm._client.close()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--model", default="gpt-6-luna")
    parser.add_argument("--pair", type=int, choices=(3, 4), default=3)
    parser.add_argument("--recheck", type=cli_path, help="Re-use frozen proposals and ground the physical transitions")
    parser.add_argument("--run", action="store_true", help="Make live API requests")
    args = parser.parse_args()
    if not args.run:
        parser.error("pass --run to enable model calls")
    folder = PATHS.outputs / "azmiruss_holdout" / datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
    print(display_path(folder), flush=True)
    try:
        asyncio.run(predict(folder, args.model, args.recheck, args.pair))
    except Exception as exc:
        # Avoid persisting provider errors that may contain credentials or image data.
        print(type(exc).__name__, getattr(exc, "status_code", None), getattr(exc, "code", None),
              str(exc) if type(exc) is RuntimeError else "", file=sys.stderr)
        raise SystemExit(1)
