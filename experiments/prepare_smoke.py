"""Prepare deterministic image inputs for a small texture-search API smoke test.

This script makes no API calls. Profiles are synthetic instructions, not artist
annotations. Only overview images are generated; candidate close-ups are future
actions and are never presented as observations.
"""

from __future__ import annotations

import argparse
import hashlib
import html
import io
import json
import os
from pathlib import Path
import sys
import zipfile

from PIL import Image, ImageOps, __version__ as pillow_version


PROJECT_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_ARCHIVE = PROJECT_ROOT / "Patterns&Texture-20261126T142308Z-1-001.zip"
DEFAULT_OUTPUT = PROJECT_ROOT / "data" / "texture_smoke"
MEMBERS = (
    "Patterns&Texture/IMG_0032.JPG",
    "Patterns&Texture/IMG_3238.JPG",
)
MAX_EDGE = 1280
QUESTION = "下一步应该放大检查哪个区域？"
CREATIVE_GOAL = "从当前场景中寻找可用于艺术创作的纹理，先选择一个区域放大检查。"
PROFILES = (
    (
        "organic",
        ["偏好自然、不规则和有机的纹理结构。", "关注形态变化、疏密变化和非均匀的视觉节奏。"],
    ),
    (
        "geometric",
        ["偏好规则、几何和重复的纹理结构。", "关注平行线、周期排列和明确的方向性。"],
    ),
)
QUADRANTS = (
    ("top_left", "左上", (0.0, 0.0, 0.5, 0.5)),
    ("top_right", "右上", (0.5, 0.0, 0.5, 0.5)),
    ("bottom_left", "左下", (0.0, 0.5, 0.5, 0.5)),
    ("bottom_right", "右下", (0.5, 0.5, 0.5, 0.5)),
)
ORDERS = (("canonical", (0, 1, 2, 3)), ("rotate_1", (1, 2, 3, 0)))


def json_text(value: object) -> str:
    return json.dumps(value, ensure_ascii=False, indent=2) + "\n"


def relative_path(path: Path, start: Path) -> str:
    """Use file-relative paths, including when custom absolute paths are given."""
    try:
        return Path(os.path.relpath(path, start)).as_posix()
    except ValueError as exc:
        raise ValueError("Archive and output directory must be on the same drive.") from exc


def file_sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as source:
        for block in iter(lambda: source.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def region_id(scene_id: str, bbox: tuple[float, ...]) -> str:
    """A region keeps its identity when its option letter/order changes."""
    return scene_id + ":xywh:" + ",".join(f"{coordinate:.3f}" for coordinate in bbox)


def prepare_image(raw: bytes) -> tuple[bytes, dict[str, object]]:
    with Image.open(io.BytesIO(raw)) as source:
        source.load()
        original_size = list(source.size)
        orientation = source.getexif().get(274, 1)
        overview = ImageOps.exif_transpose(source).convert("RGB")
        oriented_size = list(overview.size)
        overview.thumbnail((MAX_EDGE, MAX_EDGE), Image.Resampling.LANCZOS)
        result = io.BytesIO()
        overview.save(
            result,
            format="JPEG",
            quality=90,
            subsampling=0,
            optimize=False,
            progressive=False,
            exif=b"",
        )
        encoded = result.getvalue()
        details = {
            "original_sha256": hashlib.sha256(raw).hexdigest(),
            "original_size_wh": original_size,
            "original_exif_orientation": orientation,
            "oriented_size_wh": oriented_size,
            "observation_size_wh": list(overview.size),
            "observation_sha256": hashlib.sha256(encoded).hexdigest(),
        }
        overview.close()
        return encoded, details


def build_records(scene_id: str, image_path: str) -> list[dict[str, object]]:
    records = []
    for profile_id, preferences in PROFILES:
        artist_id = f"synthetic_artist_{profile_id}"
        context = {
            "artist_id": artist_id,
            "creative_goal": CREATIVE_GOAL,
            "known_preferences": preferences,
            "observation_constraints": [
                "当前只观察到所附的概览图。",
                "放大检查后才能获得局部观察；这些局部内容目前尚未被观察。",
                "仅依据已观察内容决策，并保留不确定性；不能把预测当作新观察。",
            ],
            "history": [],
        }
        for order_id, order in ORDERS:
            options = []
            regions_by_option = {}
            for letter, quadrant_index in zip("ABCD", order):
                quadrant, quadrant_name, bbox = QUADRANTS[quadrant_index]
                stable_id = region_id(scene_id, bbox)
                options.append(
                    {
                        "option_id": letter,
                        "action_description": (
                            f"放大检查概览图的{quadrant_name}象限；"
                            f"region_id={stable_id}，"
                            f"归一化 bbox_xywh={json.dumps(bbox)}。"
                            "这是获取后续局部观察的请求，尚不采集或采用该区域。"
                        ),
                    }
                )
                regions_by_option[letter] = {
                    "region_id": stable_id,
                    "quadrant": quadrant,
                    "bbox_xywh_norm": list(bbox),
                }
            records.append(
                {
                    "sample_id": f"{scene_id}__{profile_id}__{order_id}",
                    "modality": "image",
                    "domain": "artist_fieldwork",
                    "domain_category": "texture_discovery",
                    "scene": scene_id,
                    "scene_category": "texture_search_next_action",
                    "num_of_characters": 1,
                    "target_agent": artist_id,
                    "question": QUESTION,
                    "options": options,
                    "story": {
                        "text": "",
                        "images": [image_path],
                        "video": None,
                        "scene_context": json.dumps(context, ensure_ascii=False),
                    },
                    "_texture_meta": {
                        "scene_id": scene_id,
                        "profile_id": profile_id,
                        "order_id": order_id,
                        "regions_by_option": regions_by_option,
                        "label_source": "synthetic_profile",
                        "human_label": None,
                    },
                }
            )
    return records


def preview_html(images: list[dict[str, object]]) -> str:
    cards = []
    for image in images:
        scene_id = str(image["scene_id"])
        boxes = []
        for quadrant, name, bbox in QUADRANTS:
            x, y, width, height = (value * 100 for value in bbox)
            boxes.append(
                f'<span class="box" title="{html.escape(region_id(scene_id, bbox))}" '
                f'style="left:{x:g}%;top:{y:g}%;width:{width:g}%;height:{height:g}%">'
                f'<b>{html.escape(name)}</b></span>'
            )
        profiles = []
        for profile_id, preferences in PROFILES:
            preference_html = "".join(f"<li>{html.escape(item)}</li>" for item in preferences)
            profiles.append(
                f"<div><strong>{html.escape(profile_id)}（合成画像）</strong>"
                f"<ul>{preference_html}</ul></div>"
            )
        order_rows = []
        for order_id, order in ORDERS:
            mapping = "；".join(
                f"{letter}={QUADRANTS[index][1]}" for letter, index in zip("ABCD", order)
            )
            order_rows.append(f"<li>{html.escape(order_id)}：{html.escape(mapping)}</li>")
        cards.append(
            f"<article><h2>{html.escape(scene_id)}</h2>"
            f'<div class="overview"><img src="{html.escape(str(image["observation_path"]))}" '
            f'alt="{html.escape(scene_id)} 概览图">{"".join(boxes)}</div>'
            f'<div class="profiles">{"".join(profiles)}</div>'
            f'<p>两份画像使用相同选区与选项描述；顺序控制仅重新分配选项字母。</p>'
            f'<ul>{"".join(order_rows)}</ul></article>'
        )
    return """<!doctype html>
<html lang="zh-CN"><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>纹理搜寻：API 前实验输入</title>
<style>
body{font:16px/1.6 system-ui,sans-serif;max-width:1000px;margin:32px auto;padding:0 20px;color:#20242c}
article{margin:32px 0;padding:20px;background:#f5f6f8;border-radius:12px}
.overview{position:relative;max-width:700px;margin:auto;line-height:0}
img{display:block;width:100%;height:auto}.box{position:absolute;box-sizing:border-box;border:2px dashed #ff4646}
.box b{display:inline-block;color:white;background:#922929;padding:4px 8px;font-size:13px;line-height:1.2}
.profiles{display:grid;grid-template-columns:repeat(auto-fit,minmax(240px,1fr));gap:20px;margin-top:20px}
code{overflow-wrap:anywhere}
</style>
<h1>纹理搜寻实验输入预览</h1>
<p>共 2 张概览 × 2 份合成画像 × 2 种候选顺序，共 8 条输入。
没有真实艺术家标签、预期胜者或模型推理结果。红框仅用于本地预览，发送给模型的图片没有红框。</p>
<p>动作是“下一步放大检查”，不是决定采用。尚未生成或提供任何候选局部图。
画像测试只能检查条件化，不能证明真实艺术家的偏好或过程已被模拟。</p>
""" + "\n".join(cards) + "\n</html>\n"


def prepare(archive_path: Path, output_dir: Path) -> dict[str, object]:
    archive_path = archive_path.resolve()
    output_dir = output_dir.resolve()
    source_relative_path = relative_path(archive_path, output_dir)
    prepared_images = []
    observations = []
    records = []
    with zipfile.ZipFile(archive_path) as archive:
        names = archive.namelist()
        missing = [member for member in MEMBERS if member not in names]
        duplicate = [member for member in MEMBERS if names.count(member) > 1]
        if missing or duplicate:
            raise ValueError(f"Archive member check failed: missing={missing}, duplicate={duplicate}")
        # Validate both exact member names before reading or writing any output.
        for member in MEMBERS:
            scene_id = Path(member).stem
            image_path = f"media/{scene_id}_overview.jpg"
            encoded, details = prepare_image(archive.read(member))
            image_info = {
                "scene_id": scene_id,
                "source_member": member,
                "observation_path": image_path,
                **details,
            }
            prepared_images.append(image_info)
            observations.append((image_path, encoded))
            records.extend(build_records(scene_id, image_path))

    manifest = {
        "schema_version": 1,
        "purpose": "texture_search_synthetic_profile_smoke",
        "description": (
            "两张真实场景概览上的合成偏好条件化与候选顺序控制实验。"
            "不含真实艺术家标签或预期胜者；不构成艺术家行为模拟有效性的证据。"
        ),
        "source_archive": {
            "path": source_relative_path,
            "sha256": file_sha256(archive_path),
        },
        "image_processing": {
            "pillow_version": pillow_version,
            "exif_transpose": True,
            "max_edge": MAX_EDGE,
            "allow_upscale": False,
            "jpeg_quality": 90,
            "jpeg_subsampling": 0,
            "metadata_removed": True,
            "candidate_closeups_generated": False,
        },
        "images": prepared_images,
        "profiles": [
            {"profile_id": profile_id, "known_preferences": preferences, "synthetic": True}
            for profile_id, preferences in PROFILES
        ],
        "candidate_orders": [
            {"order_id": order_id, "quadrants": [QUADRANTS[index][0] for index in order]}
            for order_id, order in ORDERS
        ],
        "sample_count": len(records),
        "sample_ids": [record["sample_id"] for record in records],
        "samples_path": "samples.jsonl",
        "preview_path": "index.html",
        "label_source": "synthetic_profile",
        "human_labels_present": False,
        "api_calls_made": 0,
    }
    samples_text = "".join(json.dumps(record, ensure_ascii=False) + "\n" for record in records)
    manifest_text = json_text(manifest)
    preview_text = preview_html(prepared_images)

    # All input decoding, member checks, and serialization finish before writing.
    (output_dir / "media").mkdir(parents=True, exist_ok=True)
    for image_path, encoded in observations:
        (output_dir / image_path).write_bytes(encoded)
    (output_dir / "samples.jsonl").write_text(samples_text, encoding="utf-8", newline="\n")
    (output_dir / "manifest.json").write_text(manifest_text, encoding="utf-8", newline="\n")
    (output_dir / "index.html").write_text(preview_text, encoding="utf-8", newline="\n")
    return manifest


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--archive", type=Path, default=DEFAULT_ARCHIVE)
    parser.add_argument("--output-dir", type=Path, default=DEFAULT_OUTPUT)
    args = parser.parse_args(argv)
    try:
        manifest = prepare(args.archive, args.output_dir)
    except (OSError, ValueError, zipfile.BadZipFile) as exc:
        parser.error(str(exc))
    print(
        json.dumps(
            {
                "output_dir": str(args.output_dir.resolve()),
                "images": len(manifest["images"]),
                "samples": manifest["sample_count"],
                "api_calls_made": 0,
            },
            ensure_ascii=False,
        )
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
