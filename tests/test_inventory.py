import json
import tempfile
import unittest
from pathlib import Path

from hotpart.inventory import InventoryError, Keyspace, Partition, Table, load_keyspace

HERE = Path(__file__).resolve().parent.parent


def write(payload):
    handle = tempfile.NamedTemporaryFile("w", suffix=".json", delete=False)
    json.dump(payload, handle)
    handle.close()
    return handle.name


def base():
    return {
        "growth_pct_per_month": 6.0,
        "horizon_months": 6,
        "tables": [
            {
                "name": "orders",
                "partitions": [
                    {"id": "p0", "keys": 300, "capacity": 1000},
                    {"id": "p1", "keys": 100, "capacity": 1000},
                ],
            }
        ],
    }


class SampleTests(unittest.TestCase):
    def test_reads_the_sample(self):
        keyspace = load_keyspace(HERE / "samples" / "keyspace.json")
        self.assertEqual(len(keyspace.tables), 3)
        self.assertEqual(keyspace.horizon_months, 6)
        self.assertEqual(keyspace.table("orders").total_keys, 968000)

    def test_the_growth_factor_compounds(self):
        keyspace = load_keyspace(write(base()))
        self.assertAlmostEqual(keyspace.growth_factor, 1.06 ** 6, places=6)

    def test_defaults_are_read(self):
        payload = {"tables": [{"name": "t", "partitions": [{"id": "p0", "keys": 1, "capacity": 10}]}]}
        keyspace = load_keyspace(write(payload))
        self.assertEqual(keyspace.growth_pct_per_month, 0.0)
        self.assertEqual(keyspace.horizon_months, 6)
        self.assertEqual(keyspace.growth_factor, 1.0)

    def test_a_table_lookup_misses_cleanly(self):
        self.assertIsNone(load_keyspace(write(base())).table("nothing"))


class DerivedTests(unittest.TestCase):
    def test_headroom_is_capacity_minus_keys(self):
        self.assertEqual(Partition("p", 300, 1000).headroom, 700)

    def test_totals_add_up(self):
        table = Table("t", (Partition("a", 300, 1000), Partition("b", 100, 500)))
        self.assertEqual(table.total_keys, 400)
        self.assertEqual(table.total_capacity, 1500)

    def test_mean_keys_divides_by_the_partitions(self):
        table = Table("t", (Partition("a", 300, 1000), Partition("b", 100, 1000)))
        self.assertAlmostEqual(table.mean_keys, 200.0)

    def test_skew_is_max_over_mean(self):
        table = Table("t", (Partition("a", 300, 1000), Partition("b", 100, 1000)))
        self.assertAlmostEqual(table.skew, 1.5)

    def test_an_empty_table_has_no_skew(self):
        self.assertEqual(Table("t", ()).skew, 0.0)

    def test_the_keyspace_is_made_of_records(self):
        self.assertIsInstance(load_keyspace(write(base())), Keyspace)


class RefusalTests(unittest.TestCase):
    def assert_refused(self, payload, fragment):
        with self.assertRaises(InventoryError) as caught:
            load_keyspace(write(payload))
        self.assertIn(fragment, str(caught.exception))

    def test_a_missing_tables_key_is_refused(self):
        payload = base()
        del payload["tables"]
        self.assert_refused(payload, "tables")

    def test_an_empty_table_list_is_refused(self):
        payload = base()
        payload["tables"] = []
        self.assert_refused(payload, "non-empty tables")

    def test_a_duplicate_table_is_refused(self):
        payload = base()
        payload["tables"].append(dict(payload["tables"][0]))
        self.assert_refused(payload, "appears twice")

    def test_an_empty_partition_list_is_refused(self):
        payload = base()
        payload["tables"][0]["partitions"] = []
        self.assert_refused(payload, "non-empty partitions")

    def test_a_duplicate_partition_id_is_refused(self):
        payload = base()
        payload["tables"][0]["partitions"].append({"id": "p0", "keys": 1, "capacity": 10})
        self.assert_refused(payload, "same id")

    def test_keys_above_capacity_are_refused(self):
        payload = base()
        payload["tables"][0]["partitions"][0]["keys"] = 2000
        self.assert_refused(payload, "sized for")

    def test_a_negative_growth_rate_is_refused(self):
        payload = base()
        payload["growth_pct_per_month"] = -1
        self.assert_refused(payload, "cannot be negative")

    def test_a_doubling_growth_rate_is_refused(self):
        payload = base()
        payload["growth_pct_per_month"] = 100
        self.assert_refused(payload, "doubling")

    def test_a_text_growth_rate_is_refused(self):
        payload = base()
        payload["growth_pct_per_month"] = "fast"
        self.assert_refused(payload, "not a number")

    def test_a_zero_horizon_is_refused(self):
        payload = base()
        payload["horizon_months"] = 0
        self.assert_refused(payload, "at least 1")

    def test_a_horizon_above_five_years_is_refused(self):
        payload = base()
        payload["horizon_months"] = 61
        self.assert_refused(payload, "planning horizon")

    def test_a_fractional_key_count_is_refused(self):
        payload = base()
        payload["tables"][0]["partitions"][0]["keys"] = 300.5
        self.assert_refused(payload, "whole number")

    def test_a_partition_without_a_capacity_is_refused(self):
        payload = base()
        del payload["tables"][0]["partitions"][0]["capacity"]
        self.assert_refused(payload, "capacity")

    def test_a_partition_that_is_not_an_object_is_refused(self):
        payload = base()
        payload["tables"][0]["partitions"] = ["p0"]
        self.assert_refused(payload, "must be a JSON object")

    def test_a_blank_table_name_is_refused(self):
        payload = base()
        payload["tables"][0]["name"] = " "
        self.assert_refused(payload, "non-empty string")

    def test_a_top_level_list_is_refused(self):
        handle = tempfile.NamedTemporaryFile("w", suffix=".json", delete=False)
        handle.write("[]")
        handle.close()
        with self.assertRaises(InventoryError):
            load_keyspace(handle.name)

    def test_invalid_json_is_refused(self):
        handle = tempfile.NamedTemporaryFile("w", suffix=".json", delete=False)
        handle.write("{not json")
        handle.close()
        with self.assertRaises(InventoryError):
            load_keyspace(handle.name)

    def test_a_missing_file_raises(self):
        with self.assertRaises(FileNotFoundError):
            load_keyspace("/tmp/definitely-not-here-keyspace.json")


if __name__ == "__main__":
    unittest.main()
