import copy
import unittest

from wib import rules


def good():
    """A hand-built result of a clean run: 2 accepted orders, 1 held, 3 pallets, 1 unplaced line."""
    return {
        "failed": [],
        "held": {"DEMO-ORD-1003": ["QTY001"]},
        "accepted": {"DEMO-ORD-1001": {"DEMO-SKU-A": 30, "DEMO-SKU-H": 4}, "DEMO-ORD-1002": {"DEMO-SKU-B": 10, "DEMO-SKU-C": 6}},
        "pick": [("DEMO-ORD-1001", "DEMO-SKU-A", 30), ("DEMO-ORD-1001", "DEMO-SKU-H", 4),
                 ("DEMO-ORD-1002", "DEMO-SKU-B", 10), ("DEMO-ORD-1002", "DEMO-SKU-C", 6)],
        "plan": {"pallets": [
            {"id": "P1", "orders": ["DEMO-ORD-1001"], "cases": 24, "layers": [
                {"order": "DEMO-ORD-1001", "item": "DEMO-SKU-A", "cases": 12},
                {"order": "DEMO-ORD-1001", "item": "DEMO-SKU-A", "cases": 12}]},
            {"id": "P2", "orders": ["DEMO-ORD-1001"], "cases": 6, "layers": [
                {"order": "DEMO-ORD-1001", "item": "DEMO-SKU-A", "cases": 6}]},
            {"id": "P3", "orders": ["DEMO-ORD-1002"], "cases": 16, "layers": [
                {"order": "DEMO-ORD-1002", "item": "DEMO-SKU-B", "cases": 10},
                {"order": "DEMO-ORD-1002", "item": "DEMO-SKU-C", "cases": 6}]}],
            "unplacedLines": [{"line": 2, "order": "DEMO-ORD-1001", "item": "DEMO-SKU-H", "cases": 4}]},
        "labels": [
            {"pallet": "P1", "order": "DEMO-ORD-1001", "sscc": "002000000000000011",
             "hri": "(00)002000000000000011(400)DEMO-ORD-1001(02)02000000001012(37)24"},
            {"pallet": "P2", "order": "DEMO-ORD-1001", "sscc": "002000000000000028",
             "hri": "(00)002000000000000028(400)DEMO-ORD-1001(02)02000000001012(37)6"},
            {"pallet": "P3", "order": "DEMO-ORD-1002", "sscc": "002000000000000035",
             "hri": "(00)002000000000000035(400)DEMO-ORD-1002"}],
        "e945": {"DEMO-ORD-1001": {"DEMO-SKU-A": {"ordered": 30, "shipped": 30, "diff": 0},
                                   "DEMO-SKU-H": {"ordered": 4, "shipped": 0, "diff": 4}},
                 "DEMO-ORD-1002": {"DEMO-SKU-B": {"ordered": 10, "shipped": 10, "diff": 0},
                                   "DEMO-SKU-C": {"ordered": 6, "shipped": 6, "diff": 0}}},
        "events": [{"event_id": "DEMO-SHP-1001", "lines": [{"sku": "DEMO-SKU-A", "qty": 30}]},
                   {"event_id": "DEMO-SHP-1002", "lines": [{"sku": "DEMO-SKU-B", "qty": 10}, {"sku": "DEMO-SKU-C", "qty": 6}]}],
        "received": [{"key": "DEMO-SHP-1001", "status": 503}, {"key": "DEMO-SHP-1002", "status": 503},
                     {"key": "DEMO-SHP-1001", "status": 200}, {"key": "DEMO-SHP-1002", "status": 200}],
    }


class RuleTests(unittest.TestCase):
    def assertRule(self, fn, res, status):
        got, message = fn(res)
        self.assertEqual(got, status, message)

    def test_good_run_holds_every_rule(self):
        self.assertEqual({c["status"] for c in rules.check_all(good())}, {rules.HELD})

    def test_xchk001_case_flow(self):
        res = good()
        res["pick"][0] = ("DEMO-ORD-1001", "DEMO-SKU-A", 29)
        self.assertRule(rules.xchk001, res, rules.FIRED)
        res = good()
        res["plan"]["unplacedLines"] = []
        self.assertRule(rules.xchk001, res, rules.FIRED)
        del res["plan"]
        self.assertRule(rules.xchk001, res, rules.SKIPPED)

    def test_xchk002_label_count_and_repeats(self):
        res = good()
        res["labels"].pop()
        self.assertRule(rules.xchk002, res, rules.FIRED)
        res = good()
        res["labels"][1]["sscc"] = res["labels"][0]["sscc"]
        self.assertRule(rules.xchk002, res, rules.FIRED)

    def test_xchk003_label_counts(self):
        res = good()
        res["labels"][0]["hri"] = res["labels"][0]["hri"].replace("(37)24", "(37)23")
        self.assertRule(rules.xchk003, res, rules.FIRED)

    def test_xchk004_945_against_plan(self):
        res = good()
        res["e945"]["DEMO-ORD-1002"]["DEMO-SKU-C"]["shipped"] = 5
        self.assertRule(rules.xchk004, res, rules.FIRED)
        res = good()
        res["e945"]["DEMO-ORD-1001"]["DEMO-SKU-H"]["diff"] = 0
        self.assertRule(rules.xchk004, res, rules.FIRED)

    def test_xchk005_events(self):
        res = good()
        res["events"][1]["lines"][1]["qty"] = 7
        self.assertRule(rules.xchk005, res, rules.FIRED)
        res = good()
        res["received"] = res["received"][:3]
        self.assertRule(rules.xchk005, res, rules.FIRED)

    def test_xchk006_duplicate_delivery(self):
        res = good()
        res["received"].append({"key": "DEMO-SHP-1001", "status": 200})
        self.assertRule(rules.xchk006, res, rules.FIRED)
        res = good()
        res["received"].append({"key": "DEMO-SHP-1001", "status": 503})  # a retry is not a duplicate
        self.assertRule(rules.xchk006, res, rules.HELD)

    def test_xchk007_held_order_leaks(self):
        for key, change in [("pick", lambda r: r["pick"].append(("DEMO-ORD-1003", "DEMO-SKU-A", 1))),
                            ("e945", lambda r: r["e945"].update({"DEMO-ORD-1003": {}})),
                            ("events", lambda r: r["events"].append({"event_id": "DEMO-SHP-1003", "lines": []}))]:
            res = copy.deepcopy(good())
            change(res)
            status, message = rules.xchk007(res)
            self.assertEqual(status, rules.FIRED, key)

    def test_stg001_stage_failure(self):
        res = good()
        res["failed"].append(("wave", "`node pallet_plan.js` exited 1: boom"))
        status, message = rules.stg001(res)
        self.assertEqual(status, rules.FIRED)
        self.assertIn("wave", message)
