terraform {
  required_version = ">= 1.9.0"
  required_providers {
    oci = {
      source  = "oracle/oci"
      version = ">= 6.0.0"
    }
  }
}

provider "oci" {
  tenancy_ocid = var.tenancy_ocid
  region       = var.region
}

variable "tenancy_ocid" {
  description = "Tenancy OCID. Only needed for a real plan or apply."
  type        = string

  validation {
    condition     = startswith(var.tenancy_ocid, "ocid1.tenancy.")
    error_message = "the tenancy OCID must start with ocid1.tenancy."
  }
}

variable "region" {
  description = "Region identifier, for example ap-mumbai-1."
  type        = string
}

variable "compartment_id" {
  description = "Compartment for the table and the alarm."
  type        = string

  validation {
    condition     = startswith(var.compartment_id, "ocid1.")
    error_message = "the compartment id must look like an OCID."
  }
}

variable "table_name" {
  description = "Table name. Letters, digits and underscores."
  type        = string
  default     = "orders"

  validation {
    condition     = can(regex("^[A-Za-z][A-Za-z0-9_]{0,254}$", var.table_name))
    error_message = "the table name is letters, digits and underscores and starts with a letter."
  }
}

variable "capacity_mode" {
  description = "PROVISIONED, ON_DEMAND or CAPACITY."
  type        = string
  default     = "PROVISIONED"

  validation {
    condition     = contains(["PROVISIONED", "ON_DEMAND", "CAPACITY"], var.capacity_mode)
    error_message = "the capacity mode is PROVISIONED, ON_DEMAND or CAPACITY."
  }
}

variable "max_read_units" {
  description = "Read units the table may use."
  type        = number
  default     = 50

  validation {
    condition     = var.max_read_units >= 1 && var.max_read_units <= 50000
    error_message = "read units are between 1 and 50000."
  }
}

variable "max_write_units" {
  description = "Write units the table may use."
  type        = number
  default     = 50

  validation {
    condition     = var.max_write_units >= 1 && var.max_write_units <= 50000
    error_message = "write units are between 1 and 50000."
  }
}

variable "max_storage_in_gbs" {
  description = "Storage the table may use."
  type        = number
  default     = 25

  validation {
    condition     = var.max_storage_in_gbs >= 1 && var.max_storage_in_gbs <= 8192
    error_message = "storage is between 1 and 8192 GB."
  }
}

variable "alarm_at_storage_pct" {
  description = "Share of the storage limit at which the alarm fires."
  type        = number
  default     = 0.8

  validation {
    condition     = var.alarm_at_storage_pct > 0 && var.alarm_at_storage_pct < 1
    error_message = "the alarm threshold is a fraction between zero and one."
  }
}

locals {
  ddl             = "CREATE TABLE IF NOT EXISTS ${var.table_name} (id LONG, payload JSON, PRIMARY KEY(SHARD(id)))"
  alarm_threshold = floor(var.max_storage_in_gbs * var.alarm_at_storage_pct)
}

# The table the partitions live in. The storage limit is the number the plan
# compares every partition projection against.
resource "oci_nosql_table" "this" {
  compartment_id = var.compartment_id
  name           = var.table_name
  ddl_statement  = local.ddl

  table_limits {
    capacity_mode      = var.capacity_mode
    max_read_units     = var.max_read_units
    max_write_units    = var.max_write_units
    max_storage_in_gbs = var.max_storage_in_gbs
  }

  freeform_tags = {
    managed_by = "hot-partition-detector"
  }
}

resource "oci_ons_notification_topic" "storage" {
  compartment_id = var.compartment_id
  name           = "${var.table_name}-storage"

  freeform_tags = {
    managed_by = "hot-partition-detector"
  }
}

# Fires before the table reaches the limit the projections were run against,
# so a partition that fills early is noticed while there is still room to move.
resource "oci_monitoring_alarm" "storage" {
  compartment_id               = var.compartment_id
  display_name                 = "${var.table_name} storage above ${local.alarm_threshold} GB"
  is_enabled                   = true
  metric_compartment_id        = var.compartment_id
  namespace                    = "oci_nosql"
  query                        = "StorageGB[5m].max() > ${local.alarm_threshold}"
  severity                     = "WARNING"
  destinations                 = [oci_ons_notification_topic.storage.topic_id]
  body                         = "Storage on ${var.table_name} is above ${local.alarm_threshold} of ${var.max_storage_in_gbs} GB."
  repeat_notification_duration = "PT1H"

  freeform_tags = {
    managed_by = "hot-partition-detector"
  }
}

output "table_id" {
  description = "OCID of the table."
  value       = oci_nosql_table.this.id
}

output "ddl" {
  description = "Statement the table was created with."
  value       = local.ddl
}

output "alarm_threshold_gb" {
  description = "Storage in GB at which the alarm fires."
  value       = local.alarm_threshold
}

output "topic_id" {
  description = "Topic the alarm notifies."
  value       = oci_ons_notification_topic.storage.topic_id
}
