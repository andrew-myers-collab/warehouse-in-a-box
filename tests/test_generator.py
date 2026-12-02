import unittest

from wib import edi
from tests.helpers import ITEMS


class GeneratorTests(unittest.TestCase):
    def test_seed_is_repeatable(self):
        self.assertEqual(edi.generate(6, 7, ITEMS), edi.generate(6, 7, ITEMS))
        self.assertNotEqual(edi.generate(6, 7, ITEMS), edi.generate(6, 8, ITEMS))

    def test_line_counts(self):
        orders = edi.generate(20, 3, ITEMS)
        self.assertEqual(len(orders), 20)
        for o in orders:
            self.assertTrue(2 <= len(o["lines"]) <= 5, o)
            self.assertEqual(len({line["item"] for line in o["lines"]}), len(o["lines"]))
        self.assertIn(edi.OVERSIZE_ITEM, [line["item"] for line in orders[0]["lines"]])

    def test_planted_defect_on_order_3_only(self):
        orders = edi.generate(6, 7, ITEMS)
        self.assertEqual([o["order"] for o in orders if o["defect"]], ["DEMO-ORD-1003"])
        segs = edi.segments(edi.write_940(orders[2], 1))
        w01 = sum(int(s[1]) for s in segs if s[0] == "W01")
        w76 = int(next(s[1] for s in segs if s[0] == "W76"))
        self.assertEqual(w76, w01 + 1)

    def test_pick_list_header_exact(self):
        self.assertEqual(",".join(edi.PICK_HEADER), "order,item,qty,length_cm,width_cm,height_cm,weight_kg")

    def test_pick_list_leaves_out_held_order(self):
        orders = edi.generate(6, 7, ITEMS)
        accepted = [edi.write_940(o, k) for k, o in enumerate(orders) if not o["defect"]]
        rows = edi.pick_rows(accepted, ITEMS)
        self.assertNotIn("DEMO-ORD-1003", {r[0] for r in rows})
        self.assertEqual(len(rows), sum(len(o["lines"]) for o in orders if not o["defect"]))
        self.assertEqual(rows[0][3:], [ITEMS[rows[0][1]][k] for k in edi.PICK_HEADER[3:]])
