# Lambda: CSV to Database Loader

**Function name:** `csv_to_database`
**Runtime:** Python 3.x
**Trigger:** S3 `ObjectCreated:*` event on the raw-csv bucket

## Purpose

Loads downloaded CSV reports into Amazon RDS SQL Server. Performs encoding detection, column name sanitization, strict schema validation, and a truncate-and-load refresh of the target analytics table.

## Flow

1. Triggered when a CSV lands in the raw-csv bucket
2. Detects file encoding (UTF-8 BOM → UTF-16 BOM → UTF-8 → CP1252 → Latin-1)
3. Parses CSV (tab-delimited) and cleans column names:
   - Strips whitespace
   - Replaces non-alphanumeric characters with underscores
   - Collapses repeated underscores
   - Truncates to 120 characters (SQL Server identifier limit is 128)
   - Suffixes duplicates (`ID`, `ID_2`, …)
4. Looks up the target table in `REPORT_TABLE_MAPPING` via `filename.startswith()`
5. Validates CSV column list matches DB column list **exactly** (order-sensitive)
6. If validated: `TRUNCATE TABLE` then bulk insert in batches of 500 rows via `fast_executemany`
7. If mismatch: logs the diff and returns an error without modifying the table

## Environment Variables

| Variable | Description |
|---|---|
| `DB_HOST` | SQL Server RDS endpoint (hostname only, port is hardcoded as 1433) |
| `DB_USER` | Database username |
| `DB_PASS` | Database password *(recommend migrating to Secrets Manager)* |
| `DB_NAME` | Target database name |

## Dependencies

This Lambda requires the **Microsoft ODBC Driver 18 for SQL Server** and `pyodbc`, which are **not** included in the standard Lambda runtime. These must be provided via a Lambda Layer.

The code expects the ODBC driver at:
```
/opt/microsoft/msodbcsql18/lib64/libmsodbcsql-18.5.so.1.1
```

### Layer contents

- `pyodbc` (compiled for Lambda's Amazon Linux environment)
- Microsoft ODBC Driver 18 shared libraries under `/opt/microsoft/msodbcsql18/`
- Any dependent shared libraries (libssl, libcrypto, etc.)

`LD_LIBRARY_PATH` is set at the top of `lambda_function.py` to ensure these libraries are discovered at runtime.

## IAM Permissions Required

- `s3:GetObject` on the raw-csv bucket
- VPC networking permissions if the Lambda runs in a VPC to reach RDS:
  - `ec2:CreateNetworkInterface`, `ec2:DescribeNetworkInterfaces`, `ec2:DeleteNetworkInterface`
- Standard CloudWatch Logs permissions

## VPC Configuration

The Lambda **must be deployed in a VPC** with network access to the RDS instance. Ensure:
- Subnets have a route to the RDS endpoint
- The Lambda's security group is allowed inbound on port 1433 of the RDS security group
- A NAT Gateway or VPC endpoint is available for S3 access (S3 is outside the VPC)

## Report-to-Table Mapping

The `REPORT_TABLE_MAPPING` dictionary in the code maps CSV filename prefixes to target tables in the `analytics` schema. The provided entries are **examples** — replace them with your actual report names.

To add a new report type:

1. Create the target table in SQL Server with columns matching the CSV (after column-name cleaning)
2. Add a new entry to `REPORT_TABLE_MAPPING` in the Lambda code
3. Redeploy the function

## Deployment

### Option 1 — AWS Console (inline edit)

1. Open the Lambda console
2. Select your CSV-to-Database function
3. Replace the code with the contents of `lambda_function.py`
4. Click **Deploy**

### Option 2 — ZIP upload via AWS CLI

```bash
cd lambdas/csv-to-database
zip -r function.zip lambda_function.py
aws lambda update-function-code \
  --function-name csv_to_database \
  --zip-file fileb://function.zip
```

> The Lambda Layer (containing `pyodbc` + ODBC driver) is managed separately and is not redeployed when the function code changes.

## Recommended Timeout & Memory

- **Timeout:** 5 minutes (large CSVs need time to batch-insert)
- **Memory:** 1024 MB or higher (pyodbc + CSV parsing is memory-intensive)

## Logs

Key log patterns to watch for in CloudWatch:

| Log message | Meaning |
|---|---|
| `Processing S3 object with original key: ...` | Lambda triggered |
| `CSV Columns: [...]` | File parsed successfully |
| `Matched '...' with mapping '...' -> ...` | File-to-table lookup succeeded |
| `Truncating table ...` | Schema validated, load starting |
| `SUCCESS: Data loaded into table ...` | Complete |
| `ERROR: No table mapping found for file ...` | Unrecognized report type |
| `ERROR: CSV schema does not match table ...` | Column list mismatch — see logged diff |
| `ERROR: Target table ... does not exist` | DB table missing |
