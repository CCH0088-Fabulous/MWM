"""Replay a fixed texture-search protocol offline; no model decisions or API calls."""
from __future__ import annotations

import argparse
from datetime import datetime, timezone
import html
import io
import json
import os
from pathlib import Path
import sys
from zipfile import ZipFile

from PIL import Image

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from mwm_texture import TextureSession
from mwm_texture.tools import TextureToolbox

ARCHIVE = ROOT / "Patterns&Texture-20261126T142308Z-1-001.zip"
MEMBER = "Patterns&Texture/IMG_0032.JPG"


def write_json(path: Path, value: object) -> None:
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def replay_html(steps: list[tuple[str, dict]], output_dir: Path) -> str:
    cards = []
    for number, (caption, payload) in enumerate(steps, 1):
        artifact = payload.get("observation") or payload.get("capture") or {}
        image_markup = ""
        if artifact.get("image_path"):
            image_path = Path(artifact["image_path"])
            if not image_path.is_absolute():
                image_path = output_dir / "session" / image_path
            source = Path(os.path.relpath(image_path, output_dir)).as_posix()
            image_markup = f'<img src="{html.escape(source, quote=True)}" alt="{html.escape(caption)}">'
        metadata = {key: artifact[key] for key in (
            "observation_id", "capture_id", "bbox_xywh_norm", "rendered_size_wh", "status"
        ) if key in artifact}
        metadata_markup = ""
        if metadata:
            metadata_markup = f'<pre>{html.escape(json.dumps(metadata, ensure_ascii=False, indent=2))}</pre>'
        cards.append(f"<article><h2>{number}. {html.escape(caption)}</h2>"
                     f"{image_markup}{metadata_markup}</article>")
    return """<!doctype html><html lang="zh-CN"><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>纹理搜索：固定动作回放</title><style>
body{font:16px/1.65 system-ui,sans-serif;max-width:880px;margin:32px auto;padding:0 20px;color:#20242c}
article{margin:24px 0;padding:20px;background:#f3f5f7;border-radius:12px}
img{display:block;max-width:100%;max-height:760px;margin:16px auto;object-fit:contain}
h2{font-size:20px}pre{font-size:12px;white-space:pre-wrap;overflow-wrap:anywhere;color:#586170}
</style><h1>纹理搜索：固定动作回放</h1>
<p>这是预先编写的动作演示，没有调用模型或 API。检查、忽略、采集与接受均由脚本指定，
用于验证操作能执行、观察有来源及过程可回放；这些选择不代表纹理质量或艺术家判断。</p>
""" + "\n".join(cards) + "\n</html>\n"


def run_demo(image: Path | None, output_dir: Path) -> dict:
    # Read and decode the selected input before creating a session or taking actions.
    if image is None:
        with ZipFile(ARCHIVE) as archive:
            if archive.namelist().count(MEMBER) != 1:
                raise ValueError(f"Expected exactly one archive member: {MEMBER}")
            raw = archive.read(MEMBER)
        source_info = {"archive": str(ARCHIVE), "member": MEMBER}
    else:
        raw = image.resolve().read_bytes()
        source_info = {"image": str(image.resolve())}
    with Image.open(io.BytesIO(raw)) as source:
        source.verify()
        source_format = source.format
    if source_format not in {"JPEG", "MPO", "PNG"}:
        raise ValueError("This demo accepts JPEG or PNG source images")
    output_dir = output_dir.resolve()
    output_dir.mkdir(parents=True, exist_ok=False)
    private_dir = output_dir / "source"
    private_dir.mkdir()
    source_path = private_dir / ("source.jpg" if source_format in {"JPEG", "MPO"} else "source.png")
    source_path.write_bytes(raw)
    steps: list[tuple[str, dict]] = []
    with (
        TextureSession(source_path, output_dir / "session", overview_max_edge=1280,
                       inspection_max_edge=1280, max_actions=12) as session,
        (output_dir / "tooltrace.jsonl").open("w", encoding="utf-8", newline="\n") as trace,
    ):
        toolbox = TextureToolbox(session)
        write_json(output_dir / "tooldefs.json", {
            "responses": toolbox.responses_tools(), "chat_completions": toolbox.chat_tools()
        })
        def invoke(name: str, args: dict, caption: str) -> dict:
            result = toolbox.invoke(name, args)
            payload = json.loads(json.dumps(result.payload, ensure_ascii=False))
            trace.write(json.dumps(payload, ensure_ascii=False) + "\n")
            trace.flush()
            steps.append((caption, payload))
            if not payload.get("ok"):
                raise RuntimeError(f"Scripted action failed: {name}; see {output_dir / 'tooltrace.jsonl'}")
            return payload

        overview = invoke("texture_observe", {}, "观察场景概览")["observation"]
        upper = invoke("texture_inspect", {
            "observation_id": overview["observation_id"], "bbox_xywh_norm": [0.5, 0.0, 0.5, 0.5],
            "reason": "脚本演示：检查右上区域以验证局部观察，不作艺术价值判断。"
        }, "检查右上区域")["observation"]
        invoke("texture_ignore", {
            "observation_id": upper["observation_id"], "bbox_xywh_norm": [0.0, 0.0, 1.0, 1.0],
            "reason": "脚本演示：将已检查区域标为忽略，仅验证记录行为，不表示该纹理不可用。"
        }, "记录忽略已检查区域")
        lower = invoke("texture_inspect", {
            "observation_id": overview["observation_id"], "bbox_xywh_norm": [0.5, 0.5, 0.5, 0.5],
            "reason": "脚本演示：返回概览检查右下区域，验证从同一来源获取另一局部观察。"
        }, "从原概览检查右下区域")["observation"]
        capture = invoke("texture_capture", {
            "observation_id": lower["observation_id"],
            "reason": "脚本演示：保存当前观察为待定候选，不据此评价素材质量。"
        }, "采集当前局部作为待定候选")["capture"]
        invoke("texture_decide", {
            "capture_id": capture["capture_id"], "decision": "accept",
            "reason": "脚本演示：预先指定接受以验证状态更新，不代表真实艺术家采用。"
        }, "记录接受该候选")
        final = invoke("texture_stop", {
            "outcome": "selected",
            "reason": "脚本演示：固定协议已完成并包含已接受候选，因此结束回放。"
        }, "结束搜索并保留选择记录")
    summary = {"scripted_no_model": True, "api_calls": 0, "source": source_info,
               "artifact_base_dir": "session",
               "tool_invocations": len(steps), "accepted_capture_id": capture["capture_id"],
               "final_state": final["state"],
               "scope": "Executable action replay only; no evidence of artistic selection quality."}
    write_json(output_dir / "summary.json", summary)
    (output_dir / "index.html").write_text(replay_html(steps, output_dir), encoding="utf-8")
    return summary


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--image", type=Path, help="Optional JPEG/PNG source instead of the exact ZIP member")
    parser.add_argument("--output-dir", type=Path, default=ROOT / "outputs" / "texture_tools" /
                        ("demo_" + datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S.%fZ")))
    args = parser.parse_args()
    run_demo(args.image, args.output_dir)
    print(json.dumps({"output_dir": str(args.output_dir.resolve()), "scripted_no_model": True,
                      "api_calls": 0}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
