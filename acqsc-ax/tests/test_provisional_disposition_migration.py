"""Verify removal of provisional-disposition fixed guidance."""

import unittest

from app.prompt_loader import PromptBundleLoader
from app.subagents.fixed_responses import get_subagent_fixed_response
from app.subagents.prompt_loader import SubagentPromptLoader
from app.subagents.router import _create_output_model


class ProvisionalDispositionMigrationTests(unittest.TestCase):
    def test_removed_guidance_is_not_loadable_or_registered(self) -> None:
        bundle = SubagentPromptLoader().load_one(directory="qualification")
        self.assertNotIn("scenarios/03_fixed_guidance.md", bundle.files)
        self.assertNotIn("PROVISIONAL_DISPOSITION_GUIDANCE", bundle.system_prompt)
        self.assertNotIn("가처분", PromptBundleLoader().load().system_prompt)
        self.assertIsNone(get_subagent_fixed_response(
            "QUALIFICATION", "PROVISIONAL_DISPOSITION_GUIDANCE"
        ))
        details = {d["code"] for s in bundle.manifest["scenarios"] for d in s["details"]}
        self.assertEqual(details, {
            "NEW_MEMBER_QUALIFICATION", "FOREIGNER_QUALIFICATION",
            "MINOR_QUALIFICATION", "FAMILY_CARD_ISSUANCE_QUALIFICATION",
        })

    def test_structured_output_rejects_removed_guidance(self) -> None:
        bundle = SubagentPromptLoader().load_one(directory="qualification")
        model = _create_output_model(bundle)
        with self.assertRaises(ValueError):
            model.model_validate({"status": "MATCHED", "matches": [{
                "scenario_code": "QUALIFICATION_FIXED_GUIDANCE",
                "detail_scenario_code": "PROVISIONAL_DISPOSITION_GUIDANCE",
                "parameters": {"member_category": None, "rag_query": None, "keywords": None},
            }]})


if __name__ == "__main__":
    unittest.main()
