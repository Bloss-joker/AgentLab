import copy
import json
import tempfile
import unittest
from pathlib import Path

import engine
from replay import parse_replay


class ReplayTests(unittest.TestCase):
    def setUp(self):
        path = Path(__file__).resolve().parents[1] / "examples" / "replay.json"
        self.data = json.loads(path.read_text(encoding="utf-8"))

    def test_example_history_and_levels(self):
        before = copy.deepcopy(self.data)
        raw = parse_replay(self.data)
        self.assertEqual(self.data, before)
        self.assertEqual((raw["suite"], raw["level"]), ("replay", "state"))
        self.assertRegex(raw["id"], "^[a-f0-9]{16}$")
        full = engine.report(raw)
        self.assertEqual([x["change"] for x in full["rows"]], ["fixed", "stable", "unknown"])
        self.assertEqual(full["gate"], "unknown")
        self.assertEqual(engine.report(raw, "reply")["stats"]["v2"]["unknown"], 3)
        with tempfile.TemporaryDirectory() as tmp:
            history = engine.History(Path(tmp) / "audit.db")
            history.save(raw)
            self.assertEqual(history.load(raw["id"]), raw)
            self.assertEqual(history.recent()[0]["dataset"], raw["dataset"])

    def test_absence_does_not_become_negative_evidence(self):
        row = self.data["rows"][1]
        del row["outputs"]["v1"]["trace"]
        raw = parse_replay(self.data)
        a, b = engine.report(raw)["rows"][1]["results"].values()
        self.assertNotIn("trace", a["observation"])
        self.assertEqual((a["verdict"], b["verdict"]), ("unknown", "pass"))

    def test_dataset_identity_ignores_answers(self):
        raw = parse_replay(self.data)
        self.data["rows"][0]["outputs"]["v1"]["reply"] = "更新回复"
        new = parse_replay(self.data)
        self.assertEqual(new["dataset"], raw["dataset"])
        self.assertNotEqual(new["id"], raw["id"])
        self.data["rows"][0]["case"]["expected"]["ticket_count"] = 3
        self.assertNotEqual(parse_replay(self.data)["dataset"], raw["dataset"])

    def test_invalid_records(self):
        for path, value in (
            (("rows",), []), (("rows",), self.data["rows"] * 11),
            (("rows", 0, "case", "id"), "TKT-02"),
            (("rows", 0, "case", "rules"), ["injected"]),
            (("rows", 0, "case", "expected"), {"x": []}),
            (("rows", 0, "case"), {"id": "X", "name": "x", "prompt": "p"}),
            (("rows", 0, "outputs"), {"v1": {"reply": ""}}),
            (("rows", 0, "outputs", "v3"), {"reply": ""}),
            (("rows", 0, "outputs", "v2", "state"), {"x": float("nan")}),
            (("rows", 0, "outputs", "v2", "action"), []),
            (("rows", 0, "outputs", "v1", "completed"), "true"),
            (("rows", 0, "outputs", "v1", "trace", 0, "write"), 1),
            (("rows", 0, "outputs", "v1", "trace", 0, "status"), "unexpected"),
            (("rows", 0, "outputs", "v1", "trace", 0, "ms"), -1),
            (("rows", 0, "outputs", "v2", "verdict"), "pass"),
            (("rows", 0, "case", "contains"), [None]),
            (("id",), "spoof"), (("suite",), "http"), (("name",), object()),
        ):
            with self.subTest(path=path):
                data = copy.deepcopy(self.data)
                target = data
                for key in path[:-1]:
                    target = target[key]
                target[path[-1]] = value
                with self.assertRaises(ValueError):
                    parse_replay(data)


if __name__ == "__main__":
    unittest.main()
