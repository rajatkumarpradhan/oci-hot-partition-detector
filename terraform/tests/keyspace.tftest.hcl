# The provider is mocked, so the plan runs without credentials or a tenancy.
mock_provider "oci" {}

variables {
  tenancy_ocid   = "ocid1.tenancy.oc1..aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa"
  region         = "ap-mumbai-1"
  compartment_id = "ocid1.compartment.oc1..aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa"
}

run "plans_a_table_with_a_storage_alarm" {
  command = plan

  assert {
    condition     = oci_nosql_table.this.name == "orders"
    error_message = "the table keeps the default name."
  }

  assert {
    condition     = output.alarm_threshold_gb == 20
    error_message = "80% of 25 GB is 20 GB."
  }

  assert {
    condition     = oci_nosql_table.this.table_limits[0].max_storage_in_gbs == 25
    error_message = "the storage limit is carried into the table."
  }
}

run "a_larger_table_moves_the_alarm" {
  command = plan

  variables {
    max_storage_in_gbs   = 100
    alarm_at_storage_pct = 0.5
  }

  assert {
    condition     = output.alarm_threshold_gb == 50
    error_message = "half of 100 GB is 50 GB."
  }

  assert {
    condition     = output.ddl == "CREATE TABLE IF NOT EXISTS orders (id LONG, payload JSON, PRIMARY KEY(SHARD(id)))"
    error_message = "the DDL names the table from the variable."
  }
}

run "a_table_name_with_a_dash_is_refused" {
  command = plan

  variables {
    table_name = "order-events"
  }

  expect_failures = [var.table_name]
}

run "zero_read_units_is_refused" {
  command = plan

  variables {
    max_read_units = 0
  }

  expect_failures = [var.max_read_units]
}

run "write_units_above_the_ceiling_are_refused" {
  command = plan

  variables {
    max_write_units = 50001
  }

  expect_failures = [var.max_write_units]
}

run "zero_storage_is_refused" {
  command = plan

  variables {
    max_storage_in_gbs = 0
  }

  expect_failures = [var.max_storage_in_gbs]
}

run "an_unknown_capacity_mode_is_refused" {
  command = plan

  variables {
    capacity_mode = "BURST"
  }

  expect_failures = [var.capacity_mode]
}

run "an_alarm_fraction_above_one_is_refused" {
  command = plan

  variables {
    alarm_at_storage_pct = 1.2
  }

  expect_failures = [var.alarm_at_storage_pct]
}

run "a_compartment_that_is_not_an_ocid_is_refused" {
  command = plan

  variables {
    compartment_id = "data"
  }

  expect_failures = [var.compartment_id]
}
