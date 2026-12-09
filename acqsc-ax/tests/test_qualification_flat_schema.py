"""자격기준의 균일 스키마와 선택 후 파라미터 정리를 검증한다."""
import unittest

from app.subagents.prompt_loader import SubagentPromptLoader
from app.subagents.router import _create_output_model, _normalize_parameters


class QualificationFlatSchemaTests(unittest.TestCase):
    def test_all_details_use_same_parameter_schema(self):
        bundle = SubagentPromptLoader().load_one(directory="qualification")
        model = _create_output_model(bundle)
        schema = model.model_json_schema()
        items = schema["properties"]["matches"]["items"]
        self.assertNotIn("oneOf", items)
        self.assertNotIn("discriminator", items)
        self.assertEqual(len(schema["$defs"]["QUALIFICATIONFlatMatch"]["properties"]["detail_scenario_code"]["enum"]), 5)
        matches = []
        for scenario in bundle.manifest["scenarios"]:
            for detail in scenario["details"]:
                params = {"member_category": None, "rag_query": None, "keywords": None}
                if "rag_query" in detail["parameters"]:
                    params.update(rag_query=detail["name"], keywords=["자격기준"])
                selected = model.model_validate({"status": "MATCHED", "matches": [{
                    "scenario_code": scenario["code"], "detail_scenario_code": detail["code"],
                    "parameters": params,
                }]}).matches[0]
                normalized = _normalize_parameters(raw=selected.parameters.model_dump(), manifest=bundle.manifest, detail=detail)
                self.assertEqual(set(normalized), set(detail["parameters"]))
                if not detail["parameters"]:
                    self.assertEqual(normalized, {})
                elif "member_category" in detail["parameters"]:
                    self.assertEqual(normalized["member_category"], detail["parameter_defaults"]["member_category"])
                matches.append(selected.model_dump())
        self.assertEqual(len(model.model_validate({"status": "MATCHED", "matches": matches[:2]}).matches), 2)
        with self.assertRaises(ValueError):
            model.model_validate({"status": "MATCHED", "matches": []})
