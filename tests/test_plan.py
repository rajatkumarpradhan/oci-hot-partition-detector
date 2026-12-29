import unittest
from pathlib import Path

from hotpart.inventory import Keyspace, Partition, Table, load_keyspace
from hotpart.plan import HOT_SKEW, analyse, project, rebalance

HERE = Path(__file__).resolve().parent.parent


def table(*pairs, name="orders"):
    return Table(name, tuple(Partition(ident, keys, cap) for ident, keys, cap in pairs))


def keyspace(tables=None, growth=0.0, horizon=6):
    return Keyspace(growth, horizon, tuple(tables or [table(("p0", 300, 1000), ("p1", 100, 1000))]))


def codes(plan):
    return sorted({finding.code for finding in plan.findings})


class ProjectionTests(unittest.TestCase):
    def test_projection_multiplies_the_keys(self):
        report = project(table(("p0", 100, 1000)), 2.0)
        self.assertEqual(report.projections[0].projected, 200)

    def test_projection_is_floored(self):
        report = project(table(("p0", 101, 1000)), 1.5)
        self.assertEqual(report.projections[0].projected, 151)

    def test_a_projection_past_capacity_is_marked(self):
        report = project(table(("p0", 100, 150)), 2.0)
        self.assertTrue(report.projections[0].over_capacity)

    def test_a_projection_under_capacity_is_not_marked(self):
        report = project(table(("p0", 100, 1000)), 2.0)
        self.assertFalse(report.projections[0].over_capacity)

    def test_the_total_projection_adds_the_partitions(self):
        report = project(table(("p0", 100, 1000), ("p1", 50, 1000)), 2.0)
        self.assertEqual(report.projected_total, 300)

    def test_a_table_over_capacity_is_marked(self):
        report = project(table(("p0", 100, 100), ("p1", 100, 100)), 1.1)
        self.assertTrue(report.over_capacity)

    def test_a_zero_factor_is_refused(self):
        with self.assertRaises(ValueError):
            project(table(("p0", 1, 10)), 0)

    def test_the_hottest_partition_is_reported(self):
        report = project(table(("p0", 100, 1000), ("p1", 400, 1000)), 1.0)
        self.assertEqual(report.hottest.partition.id, "p1")


class HotTests(unittest.TestCase):
    def test_a_partition_over_twice_the_mean_is_high(self):
        plan = analyse(keyspace([table(("p0", 900, 10000), ("p1", 50, 10000), ("p2", 50, 10000))]))
        self.assertIn("HPT001", codes(plan))
        self.assertEqual([f.severity for f in plan.findings if f.code == "HPT001"], ["high"])

    def test_a_partition_at_exactly_twice_the_mean_is_not_hot(self):
        plan = analyse(keyspace([table(("p0", 600, 10000), ("p1", 300, 10000), ("p2", 300, 10000))]))
        self.assertNotIn("HPT001", codes(plan))

    def test_a_partition_past_capacity_at_the_horizon_is_high(self):
        plan = analyse(keyspace([table(("p0", 100, 100), ("p1", 10, 1000))], growth=10.0, horizon=12))
        self.assertIn("HPT002", codes(plan))

    def test_a_partition_with_room_is_not_flagged(self):
        plan = analyse(keyspace([table(("p0", 100, 10000), ("p1", 100, 10000))], growth=1.0, horizon=6))
        self.assertNotIn("HPT002", codes(plan))

    def test_a_table_past_its_total_capacity_is_medium(self):
        plan = analyse(keyspace([table(("p0", 100, 100), ("p1", 100, 100))], growth=5.0, horizon=12))
        self.assertIn("HPT003", codes(plan))

    def test_a_nearly_empty_partition_is_low(self):
        plan = analyse(keyspace([table(("p0", 1000, 10000), ("p1", 1000, 10000), ("p2", 50, 10000))]))
        self.assertIn("HPT004", codes(plan))
        self.assertEqual([f.severity for f in plan.findings if f.code == "HPT004"], ["low"])

    def test_an_evenly_used_table_has_no_idle_finding(self):
        plan = analyse(keyspace([table(("p0", 100, 10000), ("p1", 100, 10000))]))
        self.assertNotIn("HPT004", codes(plan))

    def test_an_imbalanced_table_without_a_hot_partition_is_medium(self):
        plan = analyse(keyspace([table(("p0", 200, 10000), ("p1", 100, 10000), ("p2", 100, 10000))]))
        self.assertIn("HPT005", codes(plan))

    def test_a_hot_table_does_not_also_report_imbalance(self):
        plan = analyse(keyspace([table(("p0", 900, 10000), ("p1", 50, 10000), ("p2", 50, 10000))]))
        self.assertNotIn("HPT005", codes(plan))

    def test_a_clean_keyspace_has_no_findings(self):
        plan = analyse(keyspace([table(("p0", 100, 10000), ("p1", 100, 10000))]))
        self.assertEqual(plan.findings, ())
        self.assertEqual(plan.counts, {"low": 0, "medium": 0, "high": 0})

    def test_findings_are_sorted_by_severity(self):
        plan = analyse(keyspace([table(("p0", 900, 10000), ("p1", 50, 10000), ("p2", 50, 10000))]))
        order = [f.severity for f in plan.findings]
        self.assertEqual(order, sorted(order, key=lambda s: {"high": 0, "medium": 1, "low": 2}[s]))

    def test_at_or_above_keeps_the_floor(self):
        plan = analyse(keyspace([table(("p0", 900, 10000), ("p1", 50, 10000), ("p2", 50, 10000))]))
        self.assertTrue(all(f.severity == "high" for f in plan.at_or_above("high")))

    def test_the_growth_factor_comes_from_the_keyspace(self):
        plan = analyse(keyspace(growth=10.0, horizon=3))
        self.assertAlmostEqual(plan.growth_factor, 1.1 ** 3, places=6)

    def test_the_dictionary_carries_the_tables(self):
        payload = analyse(keyspace()).as_dict()
        self.assertEqual(payload["tables"][0]["table"], "orders")
        self.assertEqual(payload["horizon_months"], 6)

    def test_the_sample_reports_the_expected_findings(self):
        plan = analyse(load_keyspace(HERE / "samples" / "keyspace.json"))
        self.assertEqual(codes(plan), ["HPT001", "HPT002", "HPT003", "HPT004"])
        self.assertEqual(plan.counts, {"low": 1, "medium": 1, "high": 4})


class RebalanceTests(unittest.TestCase):
    def test_a_balanced_table_needs_no_moves(self):
        self.assertEqual(rebalance(table(("p0", 100, 1000), ("p1", 100, 1000))), ())

    def test_a_skewed_table_moves_keys_off_the_full_partition(self):
        moves = rebalance(table(("p0", 400, 1000), ("p1", 100, 1000), ("p2", 100, 1000)))
        self.assertTrue(moves)
        self.assertTrue(all(move.source == "p0" for move in moves))

    def test_the_moves_even_the_table_out(self):
        base = table(("p0", 400, 1000), ("p1", 100, 1000), ("p2", 100, 1000))
        target = base.total_keys // 3
        after = {part.id: part.keys for part in base.partitions}
        for move in rebalance(base):
            after[move.source] -= move.keys
            after[move.destination] += move.keys
        self.assertTrue(all(keys <= target + 1 for keys in after.values()))

    def test_moves_never_ask_for_more_than_the_surplus(self):
        moves = rebalance(table(("p0", 400, 1000), ("p1", 100, 1000), ("p2", 100, 1000)))
        self.assertEqual(sum(move.keys for move in moves), 200)

    def test_a_single_partition_table_cannot_be_rebalanced(self):
        self.assertEqual(rebalance(table(("p0", 400, 1000))), ())

    def test_the_hot_threshold_is_two(self):
        self.assertEqual(HOT_SKEW, 2.0)


if __name__ == "__main__":
    unittest.main()
