"""Four independent, three-example prediction runs. Scoring is offline."""
import argparse
import asyncio
import json
from datetime import datetime, timezone

from project_paths import PATHS, cli_path, display_path
from .inputs import BASE, PAIRS, fold_history, input_names


def plan():
    return [{"pair": i, "history": list(fold_history(i)),
             "inputs": list(input_names(i, fold_history(i)))} for i in PAIRS]


async def run(output, model, tools):
    from .holdout import predict

    folds = plan()
    for fold in folds:
        for name in fold["inputs"]:
            if not (BASE / name).is_file():
                raise FileNotFoundError(name)
    output.mkdir(parents=True, exist_ok=False)
    manifest = {"model": model, "tools": tools, "folds": folds}
    (output / "plan.json").write_text(json.dumps(manifest, indent=2), encoding="utf-8")

    async def one(fold):
        folder = output / f"pair{fold['pair']}"
        try:
            await predict(folder, model, pair=fold["pair"], history=fold["history"])
            if tools:
                from .refine import refine
                await refine(folder)
        except Exception as exc:
            # Keep independent folds running; do not print provider payloads or keys.
            print(folder.name, type(exc).__name__, getattr(exc, "status_code", None),
                  getattr(exc, "code", None), flush=True)
            return False
        return True

    results = await asyncio.gather(*(one(fold) for fold in folds))
    if not all(results):
        raise SystemExit("Incomplete experiment. Check fold artifacts before scoring.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--model", default="gpt-6-luna")
    parser.add_argument("--run", action="store_true", help="Enable live model calls")
    parser.add_argument("--tools", action="store_true", help="Also inspect and refine MWM predictions")
    parser.add_argument("--output", type=cli_path, default=PATHS.outputs / "loo" /
                        datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ"))
    args = parser.parse_args()
    if not args.run:
        print(json.dumps(plan(), indent=2))
    else:
        print(display_path(args.output), flush=True)
        asyncio.run(run(args.output, args.model, args.tools))
