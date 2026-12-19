"""Adapt state parsing and digital crop transitions to MENTIS."""
from __future__ import annotations

from reproduction.support import UPSTREAM  # load the pinned package before mentis imports
from mentis import prompts
from mentis.engine import Branch, MentisEngine
from mentis.llm import LLMClient
from mentis.schema import ActionPlan, MentalState, WORLD_STATE_TEMPLATE, WorldState
from mentis.utils import append_jsonl


def make_brief(count):
    sequence = ", ".join(
        f"{2*i+1} = historical scene {i+1}, {2*i+2} = the artist's crop from that scene"
        for i in range(count)
    )
    return f"""Images in order: {sequence}, {2*count+1} = today's entire visible scene.
All historical selections belong to the same artist. Predict a single rectangular
selection of texture or visual pattern for creative use in the last image.
Only the last image is available for selection. The artist observes the scene.
Infer tentative preferences from the historical examples. Intentions are uncertain.
Boxes are [left, top, width, height] as fractions of the last image, origin at top left."""


QUESTION = "Which single crop of the last image would this artist most likely collect for creative use?"
PROPOSE = """
Propose four distinct plausible crop choices for this artist in the last image.
Cover different visual regions and scales. Each rectangle must be contained in the
image and have positive area. Describe only the visible contents in each crop,
in a short neutral phrase. Do not include scores, preferences, ranks or recommendations.
Return only JSON of the form {"candidates":[{"box":[x,y,w,h],"description":"..."}]}."""
STATE = """
Parse a joint physical-mental world state in JSON. Describe the visual structure,
texture, relative positions, and extent of the visible regions of the last image in
physical_state. Keep past images separate from the current scene. In mental_state
include the observer as Artist, with the current goal and tentative preferences,
identifying the supporting examples and uncertainty. Do not invent unseen detail.
Use the template keys. Use null for unknown facts and concise descriptions.
Template:
""" + prompts.as_json(WORLD_STATE_TEMPLATE)


class GroundedEngine(MentisEngine):
    """Preserve the exact crop action and let the model simulate its mental effects."""

    def __init__(self, settings, brief=""):
        super().__init__(settings)
        self.state_prompt = brief + STATE + """
This is the state BEFORE any selection. Do not supply crop coordinates, choose a
region or assume a particular decision. Record evidence and uncertainty only."""

    async def _parse_state(self, scene, stats):
        reply = await self.llm.json_call(prompt=self.state_prompt, schema=WorldState, scene=scene)
        stats.add(reply)
        return WorldState.model_validate(reply.data)

    async def _decompose_actions(self, sample, stats):
        return [ActionPlan(option_id=o.option_id, description=o.action_description,
                           physical_action=o.action_description, mental_action="")
                for o in sample.options]

    async def _simulate_branch(self, state, plan, stats):
        physical = state.physical_state.model_copy(deep=True)
        entities = physical.entity_and_attribute or {}
        objects = list(entities.get("objects") or [])
        objects.append({
            "intrinsic_property": {"appearance": "Hypothetical saved crop " + plan.option_id},
            "contextual_attributes": {"position": "artist's collection",
                                      "physical_condition": "saved in this branch only",
                                      "semantic_content": plan.description},
        })
        physical.entity_and_attribute = {**entities, "objects": objects}
        reply = await self.llm.json_call(
            prompt=prompts.mental_transition_prompt(
                state.physical_state.as_dict(), state.mental_state.as_dict(),
                plan.as_dict(), physical.as_dict()), schema=MentalState)
        stats.add(reply)
        mental = MentalState.model_validate(reply.data)
        return Branch(plan=plan, physical=physical, mental=mental,
                      successor=WorldState(physical_state=physical, mental_state=mental))


class MeasuredClient(LLMClient):
    stage = "propose"

    def __init__(self, settings, folder, image_count):
        super().__init__(settings)
        self.folder = folder
        self.image_count = image_count

    async def _chat(self, messages):
        content = messages[0]["content"]
        count = sum(item["type"] == "image_url" for item in content) if isinstance(content, list) else 0
        if count not in (0, self.image_count):
            raise ValueError("unexpected image count")
        raw, usage = await super()._chat(messages)
        info = {"stage": self.stage, "images": count, "usage": usage}
        append_jsonl(self.folder / "calls.jsonl", info)
        print(self.folder.name, self.stage, usage.get("total_tokens"), flush=True)
        return raw, usage
