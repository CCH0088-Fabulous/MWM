"""Run the legacy synthetic artist-briefing experiment after preparing its inputs."""
import json
from typing import Any

from project_paths import PATHS
from reproduction.run import main
from reproduction.support import validate_records
from mentis import prompts
from mentis.engine import MentisEngine, RunStats
from mentis.schema import WORLD_STATE_TEMPLATE, WorldState


class ArtistMentisEngine(MentisEngine):
    """Inject known artist context before state/observation/branch prediction."""

    async def _parse_state(self, scene: dict[str, Any], stats: RunStats) -> WorldState:
        if scene.get("modality") != "image":
            raise ValueError("The artist adapter currently supports image inputs only")
        briefing = json.loads(scene.get("scene_context") or "{}")
        if not isinstance(briefing, dict) or not briefing.get("artist_id"):
            raise ValueError("Texture input must supply a public JSON artist briefing")
        prompt = (
            prompts.header("Parse the scene into a joint physical-mental world state")
            + "Artist fieldwork adaptation: the attached image is the artist's current "
            "overview, not a sequence of character interactions. The artist is the "
            "observer and need not appear in the photograph. The public briefing below "
            "is explicit task information already known to the artist. Use its stated "
            "goal, preferences, observation constraints and history when constructing "
            "the artist's mental state. Do not infer preferences from the photograph. "
            "Use the image for physical facts. Keep unobserved fine texture, future zoom "
            "results and unknown emotions null; do not invent new observations. "
            "Do not use any question, candidate options or labels to construct this state. "
            "Preserve the strict template keys and return only physical_state and "
            "mental_state. Arrays are examples of item shape and may vary in length.\n"
            + f"Strict state template:\n{prompts.as_json(WORLD_STATE_TEMPLATE)}\n"
            + f"Public artist briefing:\n{prompts.as_json(briefing)}"
        )
        reply = await self.llm.json_call(prompt=prompt, schema=WorldState, scene=scene)
        stats.add(reply)
        return WorldState.model_validate(reply.data)


def validate_texture(records, base_dir):
    counts = validate_records(records, base_dir)
    for record in records:
        if not record["story"].get("images") or record.get("answer"):
            raise ValueError("Synthetic fixtures require an image and no gold answer")
        briefing = json.loads(record["story"]["scene_context"])
        if (not isinstance(briefing, dict) or not briefing.get("known_preferences")
                or briefing.get("artist_id") != record["target_agent"]):
            raise ValueError("Invalid public briefing or artist identity")
    return counts


if __name__ == "__main__":
    raise SystemExit(main(suite="texture", engine=ArtistMentisEngine, validator=validate_texture,
                          metadata_key="_texture_meta", source=PATHS.smoke_data / "samples.jsonl"))
