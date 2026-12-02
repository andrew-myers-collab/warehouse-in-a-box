import unittest

from wib import adapters
from tests.helpers import fixture


class AdapterTests(unittest.TestCase):
    def test_gs1_sscc(self):
        self.assertEqual(adapters.parse_sscc(fixture("gs1_sscc.txt")),
                         ["002000000000000011", "002000000000000028", "002000000000000035"])

    def test_gs1_sscc_bad_output(self):
        with self.assertRaises(ValueError):
            adapters.parse_sscc("error: --prefix is required\n")

    def test_gs1_build(self):
        b = adapters.parse_build(fixture("gs1_build.txt"))
        self.assertEqual(b["hri"], "(01)12000000000012(10)DEMO-LOT-1001(17)271130(21)DEMO-SN-0042")
        self.assertTrue(b["raw"].startswith("0112000000000012"))
        with self.assertRaises(ValueError):
            adapters.parse_build("INVALID  AI (02) needs 14 digits\n")

    def test_gs1_validate(self):
        r = adapters.parse_validate(fixture("gs1_validate.txt"))
        self.assertEqual(r["summary"], {"lines": 7, "valid": 3, "invalid": 4})
        self.assertEqual([x["line"] for x in r["lines"]], [6, 9, 12, 15, 16, 17, 18])
        self.assertEqual(r["lines"][3]["problems"], ["RULE: AI (02) CONTENT requires AI (37)"])
        with self.assertRaises(ValueError):
            adapters.parse_validate("line   1  OK  (00)002000000000000011\n")  # no summary

    def test_hri_split(self):
        self.assertEqual(adapters.parse_hri("(00)002000000000000011(400)DEMO-ORD-1001(02)02000000001012(37)24"),
                         [("00", "002000000000000011"), ("400", "DEMO-ORD-1001"),
                          ("02", "02000000001012"), ("37", "24")])

    def test_node_plan(self):
        plan = adapters.parse_plan(fixture("pallet_plan.json"))
        self.assertEqual(len(plan["pallets"]), 10)
        self.assertEqual(plan["unplacedLines"], [{"line": 4, "order": "DEMO-ORD-1001", "item": "DEMO-SKU-H", "cases": 36}])
        for p in plan["pallets"]:
            self.assertEqual(p["cases"], sum(layer["cases"] for layer in p["layers"]))

    def test_node_plan_bad_output(self):
        for text in ("not json", '{"pallets": []}', '{"pallets": [{"id": "P1"}], "unplacedLines": []}'):
            with self.assertRaises(ValueError):
                adapters.parse_plan(text)

    def test_relay_metrics(self):
        m = adapters.parse_metrics(fixture("relay_metrics.txt"))
        self.assertEqual(m["relay_delivery_retries_total"], 10)
        self.assertEqual(m["relay_dead_lettered_total"], 2)
        self.assertEqual(m['relay_delivery_latency_seconds_count{target="wms"}'], 9)
        self.assertEqual(adapters.parse_metrics("# HELP x\nx_total 3\n"), {"x_total": 3.0})
        with self.assertRaises(ValueError):
            adapters.parse_metrics("<html>not metrics</html>")
