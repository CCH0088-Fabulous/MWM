"""Bounded, model-driven inspection of a frozen MWM prediction. No reference input."""
from __future__ import annotations

import argparse
import asyncio
import hashlib
import json
import sys

from project_paths import PATHS, cli_path
from .inputs import input_names
from mwm_texture import TextureSession, TextureToolbox, ToolResult

RULES = """You are making a final crop for the same artist, guided by a mental model
derived from the historical selections. The image shown is the full current scene.
Use the supplied tools one at a time. First inspect the provisional MWM rectangle
exactly, then examine the returned real pixels. You may adjust the crop using
texture_inspect up to two more times. Compare context, boundaries, scale, and
texture against the artist's goals. You may keep the initial framing unchanged.
Coordinates supplied to inspect are relative to the specified observation. Use
the initial overview ID for absolute normalized xywh. To collect, call
texture_capture with the ID of the inspected view you prefer. Confirm that
candidate with texture_decide, then texture_stop. Return one accepted crop.
Use brief visible evidence in Chinese in each reason. Never invent observation IDs."""


def append_jsonl(path, row):
    with path.open("a", encoding="utf-8") as stream:
        stream.write(json.dumps(row, ensure_ascii=False) + "\n")


def save_json(path, value):
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def allowed(session, inspected):
    captures = session.state["captures"]
    if any(c["status"] == "accepted" for c in captures):
        return {"texture_stop"}
    if any(c["status"] == "pending" for c in captures):
        return {"texture_decide"}
    names = {"texture_capture"} if inspected else set()
    if len(inspected) < 3:
        names.add("texture_inspect")
    return names


def dispatch(box, inspected, initial, call):
    """Reject unseen captures and preserve the initial hypothesis for comparison."""
    def reject(message):
        return ToolResult({"ok": False, "error": {"code": "invalid_step", "message": message}})

    if call.name not in allowed(box.session, inspected):
        return reject("Choose one of the tools currently available.")
    try:
        args = json.loads(call.arguments)
        if not isinstance(args, dict):
            raise ValueError
    except (TypeError, ValueError):
        return reject("Provide a JSON object.")
    if call.name == "texture_inspect" and not inspected:
        if args.get("observation_id") != initial["observation_id"] or args.get("bbox_xywh_norm") != initial["box"]:
            return reject("First inspect the exact provisional rectangle on the initial overview.")
    if call.name == "texture_capture" and args.get("observation_id") not in inspected:
        return reject("Choose an inspected observation ID, not the overview.")
    if call.name == "texture_stop" and args.get("outcome") != "selected":
        return reject("The accepted candidate should be marked selected.")
    result = box.invoke(call.name, call.arguments)
    if result.payload["ok"] and call.name == "texture_inspect":
        inspected.append(result.payload["observation"]["observation_id"])
    return result


async def execute(client, folder, model, session, candidate, mental):
    toolbox = TextureToolbox(session)
    overview = toolbox.invoke("texture_observe", {})
    first = overview.payload["observation"]
    initial = {"observation_id": first["observation_id"], "box": candidate["box"]}
    public = {"initial_overview": initial["observation_id"], "provisional_crop": candidate,
              "artist_state_before_selection": mental}
    save_json(folder / "brief.json", {"instructions": RULES, "input": public, "model": model})
    history = [{"role": "user", "content": [
        {"type": "input_text", "text": json.dumps(public, ensure_ascii=False)},
        {"type": "input_image", "image_url": overview.images[0].data_url, "detail": "auto"}]}]
    inspected = []
    for turn in range(1, 10):
        tools = [t for t in toolbox.responses_tools() if t["name"] in allowed(session, inspected)]
        reply = await client.responses.create(
            model=model, instructions=RULES, input=history, tools=tools,
            parallel_tool_calls=False, tool_choice="required", store=False,
            reasoning={"effort": "low"}, max_output_tokens=1800)
        usage = reply.usage
        append_jsonl(folder / "calls.jsonl", {"stage": "refine", "turn": turn, "usage": {
            "prompt_tokens": usage.input_tokens, "completion_tokens": usage.output_tokens,
            "total_tokens": usage.total_tokens}})
        calls = [item for item in reply.output if item.type == "function_call"]
        if reply.status != "completed" or len(calls) != 1:
            raise RuntimeError("Expected one complete tool call")
        call = calls[0]
        result = dispatch(toolbox, inspected, initial, call)
        payload = result.payload
        append_jsonl(folder / "trace.jsonl", {
            "turn": turn, "call_id": call.call_id, "name": call.name, "arguments": call.arguments,
            "ok": payload["ok"], "error": payload.get("error"),
            "observation": payload.get("observation"), "capture": payload.get("capture"),
            "returned_images": [hashlib.sha256(im.data).hexdigest() for im in result.images]})
        print(turn, call.name, payload["ok"], usage.total_tokens, flush=True)
        if payload.get("state_changed") or payload.get("action_result"):
            raise RuntimeError("Tool transport or audit failure")
        if session.state["status"] == "stopped":
            accepted = [c for c in session.state["captures"] if c["status"] == "accepted"]
            if len(accepted) != 1 or accepted[0]["evidence_observation_id"] not in inspected:
                raise RuntimeError("Expected one accepted, inspected crop")
            return accepted[0]
        # Stateless API. Preserve the model's calls and real multimodal tool outputs.
        history.extend(reply.output)
        history.append(result.as_responses_output(call.call_id))
    raise RuntimeError("Tool turn limit reached without an accepted crop")


async def refine(run):
    from openai import AsyncOpenAI

    # The standalone CLI accepts the same two SDK settings as the experiment runner.
    import os
    config = PATHS.env_file
    if config.is_file():
        for line in config.read_text(encoding="utf-8-sig").splitlines():
            name, sep, value = line.partition("=")
            if sep and name.strip() in {"OPENAI_API_KEY", "OPENAI_BASE_URL"} and value.strip():
                os.environ.setdefault(name.strip(), value.strip().strip("'\""))
    if not os.environ.get("OPENAI_API_KEY", "").strip():
        raise SystemExit("Set OPENAI_API_KEY in the environment or the configured env file")

    def read(name):
        return json.loads((run / name).read_text(encoding="utf-8"))
    protocol = read("protocol.json")
    if protocol["inputs"] != list(input_names(protocol.get("pair", 3), protocol.get("history", [1, 2]))):
        raise ValueError("Unexpected source images")
    image = run / f"input{len(protocol['inputs'])}.png"
    if hashlib.sha256(image.read_bytes()).hexdigest() != protocol["input_hashes"][-1]:
        raise ValueError("Scene changed since prediction")
    frozen = read("predictions.json")["mentis"]
    candidate = read("candidates.json")[frozen["choice"]]
    mental = read("mentis.json")["current_state"]["mental_state"]
    folder = run / "refinement"
    folder.mkdir(exist_ok=False)
    with TextureSession(image, folder / "session", overview_max_edge=1600,
                        inspection_max_edge=1600, max_actions=8) as session:
        async with AsyncOpenAI(max_retries=0, timeout=120) as client:
            capture = await execute(client, folder, protocol["model"], session, candidate, mental)
        save_json(folder / "prediction.json", {"capture": capture, "initial_choice": frozen["choice"]})


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("run_dir", type=cli_path)
    parser.add_argument("--run", action="store_true", required=True)
    args = parser.parse_args()
    try:
        asyncio.run(refine(args.run_dir))
    except Exception as exc:
        print(type(exc).__name__, getattr(exc, "status_code", None), getattr(exc, "code", None),
              getattr(exc, "param", None), str(exc) if type(exc) is RuntimeError else "", file=sys.stderr)
        raise SystemExit(1)
