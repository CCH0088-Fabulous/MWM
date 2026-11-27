"""Run offline preflight/plans, or explicitly start a small real-API experiment."""
from __future__ import annotations

import argparse
import asyncio
import importlib.metadata
import json
import os
import platform
import shutil
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path
from uuid import uuid4

from mentis_support import ArtistMentisEngine, ROOT, UPSTREAM, inspect_output, validate_records
from mentis.baseline import run_direct_sample
from mentis.config import load_env_file, load_settings
from mentis.engine import MentisEngine
from mentis.evaluate import evaluate
from mentis.utils import append_jsonl, read_jsonl, save_json


def upstream_commit() -> str:
    return subprocess.check_output(["git", "-C", str(UPSTREAM), "rev-parse", "HEAD"], text=True).strip()


def suite_path(suite: str) -> Path:
    if suite == "official":
        return UPSTREAM / "data" / "examples.jsonl"
    return ROOT / "data" / "texture_smoke" / "samples.jsonl"


def select_records(args: argparse.Namespace) -> tuple[Path, list[dict]]:
    path = suite_path(args.suite)
    if not path.is_file():
        raise ValueError(f"Missing {path}. Run scripts/prepare_texture_smoke.py first.")
    records = read_jsonl(path)
    if args.sample_id:
        wanted = set(args.sample_id)
        found = {str(record["sample_id"]) for record in records}
        if wanted - found:
            raise ValueError(f"Unknown sample IDs: {sorted(wanted - found)}")
        records = [record for record in records if record["sample_id"] in wanted]
    if args.limit < 1:
        raise ValueError("--limit must be >= 1")
    records = records[:args.limit]
    validate_records(records, path.parent, texture=args.suite == "texture")
    return path, records


def systems_for(args: argparse.Namespace) -> list[str]:
    return ["direct", "mentis"] if args.system == "both" else [args.system]


def describe_plan(args: argparse.Namespace, records: list[dict]) -> dict:
    calls = {system: sum(1 if system == "direct" else 4 + 2 * len(row["options"]) for row in records)
             for system in systems_for(args)}
    return {
        "mode": "offline_plan_no_api",
        "suite": args.suite,
        "engine": "unmodified_upstream" if args.suite == "official" else "artist_briefing_adapter",
        "sample_ids": [row["sample_id"] for row in records],
        "model": args.model or os.environ.get("MWM_MODEL") or "NOT_CONFIGURED",
        "nominal_calls_without_retries_or_fallback": calls,
        "nominal_total": sum(calls.values()),
        "notes": [
            "Action-decomposition fallback and SDK retries can increase actual requests.",
            "Upstream stats can undercount failed calls; use provider billing for actual cost.",
            "Texture inputs are synthetic preference controls without artist ground truth.",
        ],
    }


def check_environment() -> int:
    issues: list[str] = []
    expected = json.loads((ROOT / "reproduction" / "upstream.json").read_text(encoding="utf-8"))
    commit = upstream_commit()
    dirty = subprocess.check_output(["git", "-C", str(UPSTREAM), "status", "--porcelain"], text=True).strip()
    if commit != expected["commit"] or dirty:
        issues.append("Upstream checkout differs from the pinned, unmodified source")
    dependencies = {}
    for name in ("openai", "pydantic", "PyYAML", "Pillow"):
        try:
            dependencies[name] = importlib.metadata.version(name)
        except importlib.metadata.PackageNotFoundError:
            dependencies[name] = "MISSING"
            issues.append(f"Missing dependency: {name}")
    suites = {}
    for suite in ("official", "texture"):
        path = suite_path(suite)
        try:
            suites[suite] = validate_records(read_jsonl(path), path.parent, texture=suite == "texture")
        except Exception as exc:
            issues.append(f"{suite}: {exc}")
    report = {
        "mode": "offline_preflight_no_api",
        "python": platform.python_version(),
        "executable": sys.executable,
        "upstream_commit": commit,
        "upstream_unmodified": not bool(dirty),
        "dependencies": dependencies,
        "suites": suites,
        "api_key_present": bool(os.environ.get("OPENAI_API_KEY", "").strip()),
        "model_configured": bool(os.environ.get("MWM_MODEL", "").strip()),
        "ffmpeg_present": bool(shutil.which("ffmpeg")),
        "ffmpeg_required_for_this_stage": False,
        "issues": issues,
    }
    save_json(ROOT / "outputs" / "offline" / "preflight.json", report)
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 1 if issues else 0


async def run_api(args: argparse.Namespace, path: Path, records: list[dict]) -> int:
    # Validate credentials/model before constructing a client or writing run output.
    key = os.environ.get("OPENAI_API_KEY", "").strip()
    model = (args.model or os.environ.get("MWM_MODEL", "")).strip()
    if not key or key in {"your-openai-api-key", "sk-..."}:
        raise ValueError("API boundary reached: set OPENAI_API_KEY in the root .env locally.")
    if not model or model.startswith("__SET_"):
        raise ValueError("API boundary reached: set MWM_MODEL or pass --model with an available model.")
    settings = load_settings(ROOT / "configs" / "smoke.yaml")
    settings.model = model
    run_id = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ") + "_" + uuid4().hex[:8]
    run_dir = ROOT / "outputs" / "api" / (args.suite + "_" + run_id)
    manifest = describe_plan(args, records)
    manifest["mode"] = "real_api"
    manifest["upstream_commit"] = upstream_commit()
    manifest["config"] = {
        "model": model, "max_output_tokens": settings.max_output_tokens,
        "max_retries": settings.max_retries, "schema_retries": settings.schema_retries,
        "max_concurrent_requests": settings.max_concurrent_requests,
        "score_weights": settings.score_weights,
    }
    manifest["texture_metadata"] = {row["sample_id"]: row.get("_texture_meta") for row in records}
    save_json(run_dir / "manifest.json", manifest)
    concerns = []
    try:
        for system in systems_for(args):
            engine_class = ArtistMentisEngine if args.suite == "texture" else MentisEngine
            engine = engine_class(settings)
            outputs = []
            try:
                for record in records:
                    if system == "direct":
                        output = await run_direct_sample(engine.llm, record, str(path.parent))
                    else:
                        output = await engine.run_sample(record, str(path.parent))
                    findings = inspect_output(output, record, system)
                    output["structural_concerns"] = findings
                    outputs.append(output)
                    append_jsonl(run_dir / system / "predictions.jsonl", output)
                    if findings:
                        concerns.append({"system": system, "sample_id": record["sample_id"], "concerns": findings})
                    result = output["result"]
                    print(json.dumps({"system": system, "sample_id": record["sample_id"],
                                      "status": result["status"], "prediction": result.get("prediction"),
                                      "calls_reported_by_upstream": result.get("stats", {}).get("llm_calls"),
                                      "structural_concerns": findings}, ensure_ascii=False), flush=True)
                    # A failed API/structure smoke must not fan out into a larger experiment.
                    if findings:
                        save_json(run_dir / "concerns.json", concerns)
                        print(f"Stopped after failed smoke. Inspect {run_dir}")
                        return 1
                if args.suite == "official":
                    save_json(run_dir / system / "report.json", evaluate(outputs, records))
            finally:
                if engine.llm._client is not None:
                    await engine.llm._client.close()
    finally:
        save_json(run_dir / "concerns.json", concerns)
    print(f"Saved real API artifacts: {run_dir}")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("check", help="Offline environment/input checks; never calls an API")
    for name in ("plan", "run"):
        child = sub.add_parser(name, help="No API" if name == "plan" else "Make real API calls")
        child.add_argument("--suite", choices=("official", "texture"), default="official")
        child.add_argument("--system", choices=("direct", "mentis", "both"), default="both")
        child.add_argument("--limit", type=int, default=1)
        child.add_argument("--sample-id", action="append", default=[])
        child.add_argument("--model", default=None)
    args = parser.parse_args()
    load_env_file(ROOT / ".env")
    try:
        if args.command == "check":
            return check_environment()
        path, records = select_records(args)
        if args.command == "plan":
            print(json.dumps(describe_plan(args, records), ensure_ascii=False, indent=2))
            return 0
        return asyncio.run(run_api(args, path, records))
    except (ValueError, OSError) as exc:
        print(str(exc), file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
