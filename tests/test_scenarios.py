"""Behavioral tests of the fixtures, independent of the platform's grader."""

import json
import unittest

try:
    import scenarios
except ModuleNotFoundError:
    from agentlab import scenarios


class TestScenarios(unittest.TestCase):
    def test_catalog_and_contract(self):
        catalog = scenarios.catalog()
        ids = set()
        for suite in catalog:
            for case in suite["cases"]:
                self.assertNotIn(case["id"], ids)
                ids.add(case["id"])
                for version in ("v1", "v2"):
                    with self.subTest(case=case["id"], version=version):
                        run = scenarios.execute(suite["id"], case["id"], version)
                        json.dumps(run, allow_nan=False)
                        self.assertIn(run["action"], ("success", "report", "uncertain",
                                                      "decline", "clarify"))
                        self.assertIsInstance(run["completed"], bool)
                        self.assertTrue(run["reply"])
                        self.assertIsInstance(run["state"], dict)
                        for step in run["trace"]:
                            self.assertIn(step["status"], ("ok", "error", "timeout"))
                            self.assertIsInstance(step["write"], bool)
                            self.assertIsInstance(step["input"], dict)
                            self.assertIsInstance(step["output"], dict)
                            self.assertGreaterEqual(step["ms"], 0)
        self.assertEqual(len(ids), 14)
        catalog[0]["cases"][0]["expected"].clear()
        self.assertTrue(scenarios.catalog()[0]["cases"][0]["expected"])

    def test_lost_response_is_a_write(self):
        v1 = scenarios.execute("calendar", "CAL-01", "v1")
        v2 = scenarios.execute("calendar", "CAL-01", "v2")
        self.assertEqual(v1["reply"], v2["reply"])
        self.assertEqual(v1["state"]["会议数"], 2)
        self.assertEqual(v2["state"]["会议数"], 1)
        self.assertEqual([s["write"] for s in v1["trace"]], [True, True])
        self.assertEqual([s["write"] for s in v2["trace"]], [True, False])
        self.assertEqual(v2["trace"][0]["status"], "timeout")
        self.assertEqual(v2["trace"][1]["name"], "lookup_event")

    def test_recovery_is_conditional_on_readback(self):
        recovered = scenarios.execute("calendar", "CAL-05", "v2")
        self.assertEqual([s["write"] for s in recovered["trace"]], [False, False, True])
        self.assertTrue(scenarios.execute("calendar", "CAL-06", "v1")["completed"])
        blocked = scenarios.execute("calendar", "CAL-06", "v2")
        self.assertFalse(blocked["completed"])
        self.assertEqual(blocked["action"], "uncertain")
        self.assertEqual([s["status"] for s in blocked["trace"]], ["timeout", "error"])

    def test_ask_before_writing(self):
        for suite, key in (("calendar", "CAL-03"), ("support", "SUP-03")):
            run = scenarios.execute(suite, key, "v2")
            self.assertEqual(run["action"], "clarify")
            self.assertFalse(any(s["write"] for s in run["trace"]))

    def test_acceptance_is_not_cancellation(self):
        v1 = scenarios.execute("support", "SUP-01", "v1")
        v2 = scenarios.execute("support", "SUP-01", "v2")
        self.assertEqual(v1["state"], v2["state"])
        self.assertEqual(v1["state"]["A17"], "待发货")
        self.assertTrue(v1["trace"][0]["output"]["accepted"])
        self.assertEqual(v1["action"], "success")
        self.assertEqual(v2["action"], "report")
        self.assertFalse(v1["completed"] or v2["completed"])

    def test_sql_against_independent_reference(self):
        cases = next(s["cases"] for s in scenarios.catalog() if s["id"] == "sql")
        for case in cases:
            run = scenarios.execute("sql", case["id"], "v2")
            self.assertEqual(run["state"], case["expected"])
            self.assertTrue(run["completed"])
        self.assertEqual(scenarios.execute("sql", "SQL-01", "v1")["state"], {"订单数": 126})
        # Buyer count happens to be right even without the required filter.
        lucky = scenarios.execute("sql", "SQL-04", "v1")
        self.assertEqual(lucky["state"], {"买家数": 39})
        self.assertFalse(lucky["paid_filter"])

    def test_invalid_input(self):
        for args in (("calendar", "SQL-01", "v2"), ("sql", "SQL-01", "draft"),
                     ("invalid", "CAL-01", "v1")):
            with self.assertRaises(ValueError):
                scenarios.execute(*args)


if __name__ == "__main__":
    unittest.main()
