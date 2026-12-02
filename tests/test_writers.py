import unittest

from wib import edi
from tests.helpers import ITEMS, x12val


def order(defect=False):
    return {"order": "DEMO-ORD-1009", "customer": "Umbrella Labs", "defect": defect,
            "lines": [{"item": "DEMO-SKU-A", "qty": 12}, {"item": "DEMO-SKU-B", "qty": 5}]}


LINES_945 = [{"item": "DEMO-SKU-A", "ordered": 12, "shipped": 12},
             {"item": "DEMO-SKU-H", "ordered": 7, "shipped": 0}]


class WriterTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.x12 = x12val()

    def test_clean_940_has_no_findings(self):
        self.assertEqual(self.x12.validate([("a.940", edi.write_940(order(), 11))]), [])

    def test_planted_w76_error_is_found(self):
        findings = self.x12.validate([("b.940", edi.write_940(order(defect=True), 12))])
        self.assertEqual([f.rule for f in findings], ["QTY001"])
        ack, statuses = self.x12.ack.build_997("b.940", edi.write_940(order(defect=True), 12), control=1)
        self.assertEqual(statuses, ["R"])
        self.assertIn("AK9*R", ack)

    def test_isa_is_106_characters(self):
        for text in (edi.write_940(order(), 13), edi.write_945("DEMO-ORD-1009", "Umbrella Labs",
                                                               "DEMO-CARRIER-A", LINES_945, 78.0, 14)):
            self.assertEqual(len(text.split("~")[0]) + 1, 106)

    def test_clean_945_has_no_findings(self):
        text = edi.write_945("DEMO-ORD-1009", "Umbrella Labs", "DEMO-CARRIER-A", LINES_945, 78.0, 15)
        self.assertEqual(self.x12.validate([("c.945", text)]), [])

    def test_mandatory_segments_and_elements(self):
        specs, segs_spec = self.x12.validator.SET_SPECS, self.x12.validator.SEGMENT_SPECS
        docs = {"940": edi.write_940(order(), 16),
                "945": edi.write_945("DEMO-ORD-1009", "Umbrella Labs", "DEMO-CARRIER-B", LINES_945, 1.0, 17)}
        for set_id, text in docs.items():
            segs = edi.segments(text)
            self.assertTrue(set(specs[set_id]["required"]) <= {s[0] for s in segs}, set_id)
            for s in segs:
                for pos in segs_spec.get(s[0], ((), ()))[0]:
                    self.assertTrue(s[pos].strip(), f"{s[0]}{pos:02d} empty in {set_id}")

    def test_945_round_trip_and_difference(self):
        text = edi.write_945("DEMO-ORD-1009", "Umbrella Labs", "DEMO-CARRIER-A", LINES_945, 78.0, 18)
        info = edi.read_945(text)
        self.assertEqual(info["carrier"], "DEMO-CARRIER-A")
        self.assertEqual(info["lines"]["DEMO-SKU-H"], {"ordered": 7, "shipped": 0, "diff": 7})
        self.assertIn("W12*CP*7*0*7*CS**VN*DEMO-SKU-H", text)
        self.assertIn("W03*12*78.0*KG", text)
        self.assertEqual(edi.read_940(edi.write_940(order(), 19))[2], [("DEMO-SKU-A", 12), ("DEMO-SKU-B", 5)])
