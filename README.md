# oci-hot-partition-detector

Projects a table's partitions forward and names the ones that will fill first, so the split happens before the writes start failing.

A table of eight partitions looks healthy in the console until you notice one of them holds 3.5 times the mean. That partition is the first to hit its limit, and at six percent growth a month it gets there in about two quarters. This tool reads a keyspace inventory, projects every partition to a horizon, reports the hot ones, and works out the key moves that even the table out. It does not read the table itself.

## What it reports

```
$ python -m hotpart.cli samples/keyspace.json --fail-on high
growth 6.0% per month over 6 months, so every partition is 1.42 times its size now

orders: 968000 keys now, 1373123 at the horizon, 4000000 of capacity, skew 3.47
  p0          420000 now    595778 at the horizon of    500000 capacity OVER
  p1           98000 now    139014 at the horizon of    500000 capacity
  ...
  p7            8000 now     11348 at the horizon of    500000 capacity
sessions: 800000 keys now, 1134814 at the horizon, 1000000 of capacity, skew 1.00
  s0          400000 now    567407 at the horizon of    500000 capacity OVER
  s1          400000 now    567407 at the horizon of    500000 capacity OVER
audit: 360000 keys now, 510664 at the horizon, 4000000 of capacity, skew 1.11

rebalancing 7 move(s) to even out the tables above a 1.5 skew:
  orders: 23000 keys from p0 to p1
  orders: 26000 keys from p0 to p2
  ...

6 finding(s):
  high   HPT001  orders/p0: holds 420000 keys against an even share of 121000, 3.5 times the mean, so it fills first
  high   HPT002  orders/p0: reaches 595778 keys in 6 months against a capacity of 500000, 95778 over
  high   HPT002  sessions/s0: reaches 567407 keys in 6 months against a capacity of 500000, 67407 over
  high   HPT002  sessions/s1: reaches 567407 keys in 6 months against a capacity of 500000, 67407 over
  medium HPT003  sessions: reaches 1134814 keys in 6 months against 1000000 of total capacity
  low    HPT004  orders/p7: holds 8000 keys against an even share of 121000, so it is paying for capacity it never uses
```

Exit codes: `0` nothing at or above `--fail-on`, `2` something is, `1` the inventory could not be read.

## The arithmetic

```
growth_factor  = (1 + growth_pct_per_month / 100) ** horizon_months
projected      = floor(keys * growth_factor)
skew           = max(keys) / mean(keys)
target         = total_keys // partitions
move(source)   = min(keys above target at the source, room below target at the destination)
```

The rebalance moves keys off every partition above the even split onto every partition below it, until each one is at the split or within one key of it. A partition already under its share never gives anything up, and the moves are reported per pair so the count is what a reshard actually has to move.

## Rules

| Code | Severity | What it catches |
| --- | --- | --- |
| HPT001 | high | A partition holding more than twice its even share |
| HPT002 | high | A partition reaching its capacity inside the horizon |
| HPT003 | medium | A table reaching its total capacity inside the horizon |
| HPT004 | low | A partition holding under a fifth of its even share |
| HPT005 | medium | A table imbalanced between 1.5 and 2 times the mean, with no single hot partition |

## The input

```json
{
  "growth_pct_per_month": 6.0,
  "horizon_months": 6,
  "tables": [
    {
      "name": "orders",
      "partitions": [
        {"id": "p0", "keys": 420000, "capacity": 500000},
        {"id": "p1", "keys": 98000, "capacity": 500000}
      ]
    }
  ]
}
```

`--json` prints the whole result as JSON. A partition already holding more keys than its capacity, a negative or hundred-percent growth rate, a horizon outside one month to five years, a duplicate table or partition id, and an empty partition list all stop the run: those are inventory mistakes, not findings.

## Terraform

`terraform/` creates the table the partitions live in, with the storage limit the projections are compared against, plus a notification topic and an alarm that fires at a share of that limit.

```
cd terraform
terraform init -backend=false
terraform validate
terraform test
```

`terraform test` runs nine cases against a mocked provider: two plans (a 25 GB table with an alarm at 20 GB, and a 100 GB table with the alarm at half) and seven refusals (a table name with a dash, zero read units, write units above the ceiling, zero storage, an unknown capacity mode, an alarm fraction above one, and a compartment that is not an OCID).

## Deployment status

**Not deployed.** Nothing in `terraform/` has been applied to a tenancy. CI plans against a mocked provider only, so there are no credentials and no OCI account involved. The keyspace in `samples/` is fictional and no table described here exists anywhere.

## Limits

- Growth is one compounding rate for every partition. A table where one partition grows at four times the rate of the rest needs the rate per partition, and this tool would under-report it.
- Keys are counted, not bytes. A partition of large documents can hit its storage limit long before it hits a key limit.
- The projection is a straight line through the compounding rate. A launch, a migration or a backfill is not in the model.
- Rebalancing is arithmetic on key counts. Whether a move can happen online, what it costs to copy, and how long the target partition stays hot while it absorbs the keys are all outside what this tool knows.
- The tool never reads the table, so `keys` and `capacity` are whatever the inventory says they are.
