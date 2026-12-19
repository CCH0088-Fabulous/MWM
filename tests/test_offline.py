"""Offline protocol checks for the pinned MENTIS pipeline.

Every model reply in this module is a hand-written fixture. Passing these tests
checks orchestration, schemas, media transport, and failure handling only; it
does not establish that any real model can infer an artist's choices.
"""

from __future__ import annotations

import base64
from copy import deepcopy
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch


PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from experiments.smoke import ArtistMentisEngine
from reproduction.support import UPSTREAM, inspect_output  # noqa: E402
from mentis.baseline import run_direct_sample  # noqa: E402
from mentis.config import Settings  # noqa: E402
from mentis.engine import MentisEngine  # noqa: E402
from mentis.llm import LLMClient  # noqa: E402
from mentis.schema import (  # noqa: E402
    MENTAL_STATE_TEMPLATE,
    PHYSICAL_STATE_TEMPLATE,
)
from mentis.utils import read_jsonl  # noqa: E402


# A real 2 x 2 JPEG stored inline so tests need neither Pillow nor project media.
JPEG_BYTES = base64.b64decode(
    "/9j/4AAQSkZJRgABAQAAAQABAAD/2wBDAAgGBgcGBQgHBwcJCQgKDBQNDAsLDBkSEw8UHRof"
    "Hh0aHBwgJC4nICIsIxwcKDcpLDAxNDQ0Hyc5PTgyPC4zNDL/2wBDAQkJCQwLDBgNDRgyIRwh"
    "MjIyMjIyMjIyMjIyMjIyMjIyMjIyMjIyMjIyMjIyMjIyMjIyMjIyMjIyMjIyMjIyMjIyMjIyMjL/"
    "wAARCAACAAIDASIAAhEBAxEB/8QAHwAAAQUBAQEBAQEAAAAAAAAAAAECAwQFBgcICQoL/8QAtRAA"
    "AgEDAwIEAwUFBAQAAAF9AQIDAAQRBRIhMUEGE1FhByJxFDKBkaEII0KxwRVS0fAkM2JyggkKFh"
    "cYGRolJicoKSo0NTY3ODk6Q0RFRkdISUpTVFVWV1hZWmNkZWZnaGlqc3R1dnd4eXqDhIWGh4iJ"
    "ipKTlJWWl5iZmqKjpKWmp6ipqrKztLW2t7i5usLDxMXGx8jJytLT1NXW19jZ2uHi4+Tl5ufo6e"
    "rx8vP09fb3+Pn6/8QAHwEAAwEBAQEBAQEBAQAAAAAAAAECAwQFBgcICQoL/8QAtREAAgECBAQDBA"
    "cFBAQAAQJ3AAECAxEEBSExBhJBUQdhcRMiMoEIFEKRobHBCSMzUvAVYnLRChYkNOEl8RcYGRomJy"
    "gpKjU2Nzg5OkNERUZHSElKU1RVVldYWVpjZGVmZ2hpanN0dXZ3eHl6goOEhYaHiImKkpOUlZaXmJ"
    "maoqOkpaanqKmqsrO0tba3uLm6wsPExcbHyMnK0tPU1dbX2Nna4uPk5ebn6Onq8vP09fb3+Pn6/9"
    "oADAMBAAIRAxEAPwDzmiiivTPOP//Z"
)


def fixture_world() -> dict:
    """Return populated, explicitly synthetic state used to test data flow."""
    physical = deepcopy(PHYSICAL_STATE_TEMPLATE)
    physical["entity_and_attribute"]["objects"][0]["intrinsic_property"][
        "appearance"
    ] = "synthetic protocol-test surface"
    physical["environment"]["place"] = "synthetic protocol-test room"
    mental = deepcopy(MENTAL_STATE_TEMPLATE)
    individual = mental["mental_entity_and_attribute"]["individual"][0]
    individual["identity_attributes"] = {"name": "Fixture Artist", "occupation": "artist"}
    individual["epistemic_state"]["beliefs"] = ["fixture belief; no model inference"]
    individual["motivational_state"]["goals"] = ["fixture goal"]
    individual["dispositional_state"]["preferences"] = ["fixture preference"]
    return {"physical_state": physical, "mental_state": mental}


class ProtocolFixture:
    """Route upstream task prompts to deterministic, schema-valid fake replies."""

    def __init__(self, winner: str = "A", fail_physical: set[str] | None = None):
        self.winner = winner
        self.fail_physical = fail_physical or set()
        self.requests: list[dict] = []

    @staticmethod
    def prompt_from(messages: list[dict]) -> str:
        content = messages[0]["content"]
        if isinstance(content, str):
            return content
        return "\n".join(part["text"] for part in content if part["type"] == "text")

    def reply(self, messages: list[dict]) -> tuple[str, dict]:
        prompt = self.prompt_from(messages)
        self.requests.append({"prompt": prompt, "messages": deepcopy(messages)})
        task = prompt.splitlines()[0]
        state = fixture_world()
        if "Return exactly one JSON key: choice." in prompt:
            payload = {"choice": self.winner}
        elif task.startswith("Task:") and "Parse" in task:
            payload = state
        elif task == "Task: Render the target agent's first-person observation from the world state":
            payload = {
                "physical_observation": state["physical_state"],
                "mental_observation": state["mental_state"],
            }
        elif task == "Task: Decompose candidate actions into physical and mental components":
            options = json.loads(prompt.rsplit("\nActions:\n", 1)[1])
            payload = {
                "actions": [
                    {
                        "option_id": option["option_id"],
                        "physical_action": "fixture execution " + option["option_id"],
                        "mental_action": "fixture intention " + option["option_id"],
                    }
                    for option in options
                ]
            }
        elif task == "Task: Predict the physical state transition for one candidate action":
            action = json.loads(prompt.rsplit("\nPhysical component of the action:\n", 1)[1])
            if action["option_id"] in self.fail_physical:
                raise RuntimeError("intentional fixture branch failure: " + action["option_id"])
            payload = state["physical_state"]
            payload["environment"]["place"] = "fixture successor " + action["option_id"]
        elif task == "Task: Predict the mental state transition for one candidate action":
            payload = state["mental_state"]
        elif task == "Task: Evaluate imagined action branches":
            branches = json.loads(prompt.rsplit("\nBranches:\n", 1)[1])
            option_ids = [branch["option_id"] for branch in branches]
            winner = self.winner if self.winner in option_ids else sorted(option_ids)[0]
            ranking = [winner] + [option_id for option_id in option_ids if option_id != winner]
            payload = {
                "scores": [
                    {
                        "option_id": option_id,
                        "mentally_consistent": 1.0 if option_id == winner else 0.25,
                        "physically_plausible": 1.0,
                        "socially_appropriate": 1.0,
                        "safety_veto": False,
                        "relative_rank": ranking.index(option_id) + 1,
                        "reasoning": "fixed protocol fixture, not a model judgment",
                    }
                    for option_id in option_ids
                ]
            }
        else:
            raise AssertionError("Unexpected upstream task in offline test: " + task)
        return json.dumps(payload), {"prompt_tokens": 2, "completion_tokens": 1, "total_tokens": 3}


class OfflinePipelineTests(unittest.IsolatedAsyncioTestCase):
    @staticmethod
    def settings() -> Settings:
        return Settings(
            model="offline-protocol-fixture",
            max_retries=0,
            schema_retries=0,
            branch_concurrency=4,
            retry_initial_delay_seconds=0,
            retry_max_delay_seconds=0,
        )

    async def run_fixture(
        self,
        fixture: ProtocolFixture,
        record: dict,
        *,
        engine_type: type[MentisEngine] = MentisEngine,
        base_dir: str = "",
        direct: bool = False,
    ) -> dict:
        async def fake_chat(client: LLMClient, messages: list[dict]) -> tuple[str, dict]:
            return fixture.reply(messages)

        with (
            patch.object(LLMClient, "_chat", new=fake_chat),
            patch.object(
                LLMClient,
                "_get_client",
                side_effect=AssertionError("Network/API client is forbidden in offline tests"),
            ) as api_client,
        ):
            engine = engine_type(self.settings())
            if direct:
                output = await run_direct_sample(engine.llm, record, base_dir)
            else:
                output = await engine.run_sample(record, base_dir)
            api_client.assert_not_called()
        return output

    async def test_official_demo_pipelines_preserve_all_stages(self):
        samples = read_jsonl(UPSTREAM / "data" / "examples.jsonl")
        self.assertEqual({sample["sample_id"] for sample in samples}, {"demo_1", "demo_2"})
        for sample in samples:
            with self.subTest(sample_id=sample["sample_id"]):
                fixture = ProtocolFixture(winner=sample["answer"])
                output = await self.run_fixture(fixture, sample)
                result = output["result"]
                self.assertEqual(result["status"], "success", result)
                self.assertEqual(inspect_output(output, sample, "mentis"), [])
                self.assertEqual(result["prediction"], sample["answer"])
                self.assertEqual(len(fixture.requests), 12)
                self.assertEqual(result["stats"]["llm_calls"], 12)
                self.assertEqual(result["stats"]["tokens"]["total_tokens"], 36)
                self.assertNotIn("answer", output)
                option_ids = {option["option_id"] for option in sample["options"]}
                self.assertEqual({action["option_id"] for action in result["candidate_actions"]}, option_ids)
                self.assertEqual(set(result["successor_states"]), option_ids)
                self.assertEqual(set(result["score_table"]), option_ids)
                self.assertEqual(len(result["decision_trace"]["ranking"]), len(option_ids))
                self.assertEqual(result["decision_trace"]["ranking"][0]["option_id"], sample["answer"])
                self.assertEqual(result["current_state"], fixture_world())
                self.assertEqual(
                    result["target_observation"]["mental_observation"],
                    fixture_world()["mental_state"],
                )
                for option_id, successor in result["successor_states"].items():
                    self.assertEqual(
                        successor["physical_state"]["environment"]["place"],
                        "fixture successor " + option_id,
                    )

    async def test_direct_is_one_call_and_gold_is_never_prompted(self):
        sample = deepcopy(read_jsonl(UPSTREAM / "data" / "examples.jsonl")[0])
        marker = "GOLD_MUST_NEVER_REACH_MODEL_81d7b91f"
        sample["answer"] = marker
        sample["golden_answer"] = marker
        sample["_evaluation_note"] = marker
        sample["expected_choice_for_evaluation"] = marker
        for direct in (False, True):
            with self.subTest(direct=direct):
                fixture = ProtocolFixture(winner="A")
                output = await self.run_fixture(fixture, sample, direct=direct)
                self.assertEqual(output["result"]["status"], "success", output)
                self.assertEqual(len(fixture.requests), 1 if direct else 12)
                self.assertEqual(output["result"]["stats"]["llm_calls"], 1 if direct else 12)
                self.assertTrue(fixture.requests)
                for request in fixture.requests:
                    self.assertNotIn(marker, request["prompt"])
                self.assertNotIn("answer", output)
                self.assertNotIn("golden_answer", output)
                self.assertNotIn("_evaluation_note", output)

    async def test_one_failed_branch_continues_with_surviving_options(self):
        sample = read_jsonl(UPSTREAM / "data" / "examples.jsonl")[0]
        fixture = ProtocolFixture(winner="A", fail_physical={"A"})
        output = await self.run_fixture(fixture, sample)
        result = output["result"]
        self.assertEqual(result["status"], "success", result)
        self.assertEqual(result["prediction"], "B")
        self.assertEqual(result["decision_trace"]["failed_branch_options"], ["A"])
        self.assertEqual(set(result["successor_states"]), {"B", "C", "D"})
        self.assertEqual(set(result["score_table"]), {"B", "C", "D"})
        self.assertEqual(len(fixture.requests), 11)

    async def test_all_failed_branches_report_failure(self):
        sample = read_jsonl(UPSTREAM / "data" / "examples.jsonl")[0]
        fixture = ProtocolFixture(fail_physical={"A", "B", "C", "D"})
        output = await self.run_fixture(fixture, sample)
        result = output["result"]
        self.assertEqual(result["status"], "failed", result)
        self.assertEqual(result["prediction"], "")
        self.assertEqual(result["error_type"], "BranchExecutionError")
        self.assertIn("intentional fixture branch failure", result["error_message"])
        self.assertEqual(len(fixture.requests), 7)
        self.assertFalse(any("Task: Evaluate imagined action branches" in r["prompt"] for r in fixture.requests))

    async def test_inspection_rejects_empty_successors_and_default_scores(self):
        class EmptyBranchFixture(ProtocolFixture):
            def reply(self, messages: list[dict]) -> tuple[str, dict]:
                raw, usage = super().reply(messages)
                task = self.prompt_from(messages).splitlines()[0]
                if task == "Task: Predict the physical state transition for one candidate action":
                    payload = {
                        "entity_and_attribute": None,
                        "relations": None,
                        "environment": None,
                    }
                elif task == "Task: Predict the mental state transition for one candidate action":
                    payload = {
                        "mental_entity_and_attribute": None,
                        "relations": None,
                        "atmosphere_of_environment": None,
                    }
                elif task == "Task: Evaluate imagined action branches":
                    payload = {
                        "scores": [
                            {"option_id": score["option_id"]}
                            for score in json.loads(raw)["scores"]
                        ]
                    }
                else:
                    return raw, usage
                return json.dumps(payload), usage

        sample = read_jsonl(UPSTREAM / "data" / "examples.jsonl")[0]
        fixture = EmptyBranchFixture()
        output = await self.run_fixture(fixture, sample)
        # Upstream accepts these schema-valid defaults and reports success.
        # The independent smoke inspection must not mistake that for usable
        # branch simulation and evaluation.
        self.assertEqual(output["result"]["status"], "success", output)
        self.assertEqual(output["result"]["current_state"], fixture_world())
        self.assertTrue(inspect_output(output, sample, "mentis"))
        self.assertEqual(len(fixture.requests), 12)

    async def test_image_transport_and_artist_briefing_match_direct_input(self):
        briefing = {
            "artist_id": "protocol_artist_91e7",
            "creative_goal": "find irregular rock grain for a monochrome print",
            "known_preferences": ["prefer dense irregular marks", "avoid smooth sky"],
            "history": ["the preceding smooth region was rejected"],
        }
        unused_text_marker = "IMAGE_MODE_STORY_TEXT_IS_NOT_A_NARRATIVE_739f"
        sample = deepcopy(read_jsonl(UPSTREAM / "data" / "examples.jsonl")[0])
        sample["sample_id"] = "image_protocol_fixture"
        sample["modality"] = "image"
        sample["target_agent"] = "protocol_artist_91e7, the artist holding the camera"
        sample["question"] = "Which observation action should the artist take next?"
        sample["story"] = {
            "text": unused_text_marker,
            "images": ["tiny-fixture.jpg"],
            "scene_context": json.dumps(briefing),
        }
        with tempfile.TemporaryDirectory(prefix="mwm-offline-test-") as temporary:
            (Path(temporary) / "tiny-fixture.jpg").write_bytes(JPEG_BYTES)
            prompts = {}
            for label, engine_type, direct in (
                ("original", MentisEngine, False),
                ("adapted", ArtistMentisEngine, False),
                ("direct", MentisEngine, True),
            ):
                with self.subTest(system=label):
                    fixture = ProtocolFixture()
                    output = await self.run_fixture(
                        fixture,
                        sample,
                        engine_type=engine_type,
                        base_dir=temporary,
                        direct=direct,
                    )
                    self.assertEqual(output["result"]["status"], "success", output)
                    first = fixture.requests[0]
                    prompts[label] = first["prompt"]
                    content = first["messages"][0]["content"]
                    self.assertIsInstance(content, list)
                    images = [part for part in content if part["type"] == "image_url"]
                    self.assertEqual(len(images), 1)
                    data_url = images[0]["image_url"]["url"]
                    self.assertTrue(data_url.startswith("data:image/jpeg;base64,"))
                    self.assertEqual(base64.b64decode(data_url.split(",", 1)[1]), JPEG_BYTES)
                    self.assertNotIn(unused_text_marker, first["prompt"])

        # Verify the original path still has upstream semantics and the adapter
        # explicitly changes them for the same image/context, without altering
        # the direct baseline's artist briefing.
        self.assertIn("scene_context only anchors identities", prompts["original"])
        self.assertNotEqual(prompts["original"], prompts["adapted"])
        self.assertNotIn("scene_context only anchors identities", prompts["adapted"])
        direct_scene = json.loads(
            prompts["direct"].split("\nScene:\n", 1)[1].split("\nQuestion:\n", 1)[0]
        )
        self.assertEqual(json.loads(direct_scene["scene_context"]), briefing)
        for value in (
            briefing["artist_id"],
            briefing["creative_goal"],
            *briefing["known_preferences"],
            *briefing["history"],
        ):
            self.assertIn(value, prompts["adapted"])
            self.assertIn(value, prompts["direct"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
