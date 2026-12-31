"""The sample: its Rego tests, what the v2 files change, and that it stays apart from the app."""
import json
import re
import subprocess
import unittest
from pathlib import Path
from unittest import mock

from test_server import server

SAMPLE = Path(__file__).resolve().parent.parent / "sample"
EXAMPLES = json.loads((SAMPLE / "examples.json").read_text())


def opa(*args):
    return subprocess.run(["opa", *args], cwd=SAMPLE, capture_output=True, text=True)


class Sample(unittest.TestCase):
    def setUp(self):
        server.write_capabilities()
        for name, folder in (("POLICIES", "policies"), ("DATA", "data")):
            patch = mock.patch.object(server, name, SAMPLE / folder)
            patch.start()
            self.addCleanup(patch.stop)

    def changes(self, **b):
        """Names of the examples that get another answer in version b."""
        answer = server.compare_versions({"input": EXAMPLES, "query": "data.maple.decision", "group_by": "input.user.job", "b": b})
        self.assertNotIn("error", answer)
        self.assertEqual(answer["inputs"], len(EXAMPLES))
        return {r["name"]: r["b"]["result"] for r in answer["results"]}

    def test_rego(self):
        run = opa("test", "policies", "data", "examples_test.rego", "examples:examples.json")
        self.assertEqual(run.returncode, 0, run.stdout + run.stderr)

    def test_format_and_strict_check(self):
        for args in (["fmt", "--fail", "--list", "."], ["check", "--strict", "policies", "examples_test.rego"],
                     ["check", "--strict", "policies/maple/main.rego", "policies/maple/lessons/policy.rego", "compare/gradebook_policy_v2.rego"]):
            run = opa(*args)
            self.assertEqual(run.returncode, 0, run.stdout + run.stderr)

    def test_policy_v2_lets_substitutes_in_and_forgets_the_contract(self):
        policy = (SAMPLE / "compare/gradebook_policy_v2.rego").read_text()
        changed = self.changes(policies={"maple/gradebook/policy.rego": policy})
        self.assertEqual({name: r["result"] and r["result"]["classes"] for name, r in changed.items()}, {
            "Substitute teacher: contract is valid": ["english-8a"],   # intended
            "Substitute teacher: contract is over": ["algebra-9a"],    # the mistake
        })

    def test_data_v2_gives_counselors_the_whole_school(self):
        rules = (SAMPLE / "compare/gradebook_data_v2.json").read_text()
        changed = self.changes(data={"gradebook/data.json": rules})
        self.assertEqual(list(changed), ["Counselor: sees grade 7 at their school"])
        self.assertEqual(changed["Counselor: sees grade 7 at their school"]["result"]["scope"], "school")

    def test_district(self):
        district = json.loads((SAMPLE / "data/district/data.json").read_text())
        self.assertEqual((len(district["schools"]), len(district["classes"])), (3, 12))
        for name, c in district["classes"].items():
            self.assertIn(c["grade_level"], district["schools"][c["school"]]["grade_levels"], name)
            self.assertIn(c["subject"], district["subjects"], name)

    def test_app_knows_nothing_about_the_sample(self):
        words = re.compile("maple|gradebook|lesson|teacher|counselor|principal|riverside|oak.street|lakeview", re.I)
        for file in server.APP.glob("*.*"):
            self.assertIsNone(words.search(file.read_text()), file.name)


if __name__ == "__main__":
    unittest.main()
