# EHR Report Pipeline — Technical Documentation

## End-to-End Reference & Operations Manual

**Environment:** Amazon Web Services (SES / ECS Fargate / Lambda / RDS SQL Server)
**Data Source:** External reporting portal (authenticated web UI, email-delivered report links)

---

## Executive Summary

This document describes a cloud-native ETL pipeline that automates the extraction and ingestion of reports from a web-based reporting portal into a centralized SQL Server database. By orchestrating email-triggered automation with browser-based report downloads, the system eliminates manual data collection and provides a reliable foundation for analytics.

This document is intended as a technical reference for the pipeline's architecture, operational maintenance, and troubleshooting procedures — useful for data engineers, cloud administrators, and analysts responsible for ensuring the integrity and availability of ingested data.

### Core Objectives

- **Automated ingestion** — Email-triggered pipeline that detects report notifications and initiates downloads
- **Browser automation** — Playwright-based extraction handles authenticated portal access
- **Schema enforcement** — Strict validation ensures CSV structure matches database schema before insertion
- **Fault tolerance** — Multi-layer retry logic and error handling via Step Functions orchestration
- **Secure credential management** — Centralized secret storage with runtime injection

---

## Table of Contents

1. [End-to-End Pipeline Overview](#end-to-end-pipeline-overview)
2. [Data Ingestion Layer](#data-ingestion-layer)
3. [Orchestration and Execution](#orchestration-and-execution)
4. [Storage and Transformation Strategy](#storage-and-transformation-strategy)
5. [Database Ingestion Layer](#database-ingestion-layer)
6. [Monitoring and Alerting](#monitoring-and-alerting)
7. [Common Pipeline Errors and Troubleshooting](#common-pipeline-errors-and-troubleshooting)
8. [Diagnostic Checklist for Administrators](#diagnostic-checklist-for-administrators)
9. [SLA — Service Level Agreements](#sla--service-level-agreements)
10. [Out of Scope Items](#out-of-scope-items)
11. [Operational Runbook](#operational-runbook)
12. [Planned Enhancements](#planned-enhancements)
13. [Resource Inventory](#resource-inventory)

---

## End-to-End Pipeline Overview

The system is a modular ETL (Extract, Transform, Load) pipeline that moves report data from an external reporting portal into a SQL Server database. It uses an event-driven approach where email notifications trigger automated browser-based extraction, followed by schema-validated database ingestion.

![Pipeline Architecture](architecture-diagram.jpg)

*Figure 1: End-to-end pipeline architecture showing Phase 1 (Email to CSV) and Phase 2 (CSV to Database)*

---

## Data Ingestion Layer

The ingestion process is event-driven, triggered by report notification emails from the upstream reporting system.

### Email Reception (AWS SES)

AWS Simple Email Service (SES) is configured to receive emails sent to a designated address. When an email arrives, SES stores the raw email content in an S3 bucket, which triggers downstream automation.

**Email flow:**
- The external system sends a report notification to the designated address
- SES validates the domain and stores the raw MIME-formatted email
- S3 event notification triggers the Email Parser Lambda

### URL Extraction (Email Parser Lambda)

A dedicated Lambda function processes incoming emails to extract report download URLs.

**Processing logic:**
- Retrieves the raw email from the raw-emails bucket
- Parses MIME content to extract the plain text or HTML body
- Applies regex pattern matching to identify report URLs (filtered by configured portal domain)
- Initiates a Step Functions execution with the extracted URL as the payload

The extracted URL is passed to the orchestration layer, which coordinates the browser automation task.

---

## Orchestration and Execution

AWS Step Functions acts as the central command center. It triggers ECS Fargate tasks, manages retries for transient failures, and provides a visual interface for monitoring pipeline health.

### Step Functions State Machine

The state machine coordinates the entire extraction process:

- **Task triggering** — Launches ECS Fargate tasks with report URL parameters
- **Retry logic** — Exponential backoff (30s initial, 2× backoff, 3 max attempts)
- **Error handling** — Catches task failures and timeouts for alerting
- **State tracking** — Maintains execution history for audit and debugging

### ECS Fargate Execution

The Playwright automation runs in a containerized environment:

| Configuration | Value |
|---|---|
| Cluster | `ehr-automation-cluster` |
| Task Definition | `report-downloader-task` |
| CPU | 1 vCPU |
| Memory | 2 GB |
| Container Image | `report-downloader:latest` |

The Python script handles authentication, navigates the reporting portal, manages download timeouts, and performs the initial file staging to S3. Credentials are injected at runtime from AWS Secrets Manager — no sensitive data is stored in code or configuration.

---

## Storage and Transformation Strategy

Extracted data moves through a two-stage storage process within AWS.

### S3 Bucket: Raw Emails

Stores incoming email files in their original MIME format for audit and reprocessing capability.

| Attribute | Value |
|---|---|
| Bucket | `s3-raw-emails` |
| Prefix | `incoming/` |
| Trigger | Email Parser Lambda |
| Lifecycle | Archive/delete after successful processing |

### S3 Bucket: Raw CSVs

Stores downloaded CSV reports before database ingestion.

| Attribute | Value |
|---|---|
| Bucket | `raw-csv-bucket` |
| Format | Tab-delimited CSV files |
| Trigger | CSV-to-Database Lambda |
| Lifecycle | Retained for reprocessing and audit trail |

---

## Database Ingestion Layer

The final stage transitions from raw CSV storage to structured relational data via the CSV-to-Database Lambda.

### Lambda Function: CSV to Database

Triggered by S3 object creation events in the raw-csv bucket. Validates and loads data into SQL Server RDS.

**Runtime configuration:**
- Runtime: Python 3.x
- Database driver: ODBC 18 for SQL Server (`/opt/microsoft/msodbcsql18`)
- Trigger: `s3:ObjectCreated:*` on the raw-csv bucket

### File-to-Table Mapping

The Lambda maintains a dictionary mapping report filename prefixes to target database tables in the `analytics` schema. Example entries:

| Report Name Prefix | Target Table |
|---|---|
| Report A - Daily Activity Summary | `analytics.ReportA_DailyActivity` |
| Report B - Transaction Detail | `analytics.ReportB_Transactions` |
| Report E - Event Details | `analytics.ReportE_Events` |
| Report H - Enrollment Status | `analytics.ReportH_Enrollments` |

*Additional mappings are defined for each report type handled by the pipeline.*

### File Encoding Detection

The Lambda handles various CSV encodings in this priority order:

1. UTF-8 BOM (`utf-8-sig`)
2. UTF-16 BOM (LE or BE)
3. UTF-8
4. CP1252 (Windows)
5. Latin-1 (fallback with error replacement)

This ensures reliable parsing regardless of how the upstream system exports the report.

### Column Name Cleaning

CSV column headers are sanitized before database operations:

**Cleaning rules:**
- Strip leading/trailing whitespace
- Replace non-alphanumeric characters with underscores
- Collapse multiple consecutive underscores
- Truncate to 120 characters (SQL Server max identifier = 128)
- Suffix duplicate column names with a numeric index

**Example:**

```
"Patient Name (Full)" → "Patient_Name_Full"
"Date/Time"           → "Date_Time"
"ID"                  → "ID" (first), "ID_2" (second occurrence)
```

### Schema Enforcement

The Lambda performs strict schema validation by comparing CSV columns against the target database table.

**Validation process:**
1. Query `INFORMATION_SCHEMA.COLUMNS` for target table structure
2. Compare cleaned CSV columns against the database column order
3. Fail immediately if a mismatch is detected

**Failure behavior:**
If schema validation fails, the function:
- Logs the specific mismatch (CSV columns vs DB columns)
- Returns an error status with a detailed message
- Does **not** truncate or modify the database table
- Allows Lambda retry mechanisms to handle transient issues

```
ERROR: CSV schema does not match table analytics.ReportE_Events.
CSV columns: ['Entity_ID', 'Visit_Date', 'Provider', 'New_Column']
DB columns:  ['Entity_ID', 'Visit_Date', 'Provider']
```

This fail-fast approach ensures that upstream schema changes are detected immediately rather than causing silent data corruption.

### Truncate and Load Strategy

The pipeline uses a truncate-and-load pattern for data refresh:

1. **Verify table exists** — check `OBJECT_ID` to confirm target table presence
2. **Validate schema** — compare CSV structure against database schema
3. **Truncate table** — clear existing data with `TRUNCATE TABLE`
4. **Batch insert** — load rows in batches of 500 using `fast_executemany`
5. **Handle row variations** — pad short rows with `NULL`, trim excess columns
6. **Convert empty strings** — replace empty values with `NULL` for database consistency
7. **Commit transaction** — finalize the database changes

**Batch processing:**
- Batch size: 500 rows per `executemany` call
- Uses `cursor.fast_executemany = True` for optimized bulk inserts
- Final partial batch processed after loop completion

---

## Monitoring and Alerting

A critical risk in any data pipeline is a silent failure — ingestion halts but no immediate error surfaces downstream. Multiple monitoring layers mitigate this.

### CloudWatch Log Groups

| Component | Log Group |
|---|---|
| Email Parser Lambda | `/aws/lambda/EmailParser` |
| CSV-to-Database Lambda | `/aws/lambda/csv_to_database` |
| ECS Fargate Tasks | `/ecs/report-downloader-task` |
| Step Functions | `/aws/step-functions/EHRReportPipeline` |

### Key Log Messages

The CSV-to-Database Lambda emits structured log messages for monitoring:

| Log Pattern | Meaning |
|---|---|
| `Processing S3 object with original key: ...` | Lambda triggered successfully |
| `CSV Columns: [...]` | File parsed, columns extracted |
| `Matched '...' with mapping '...' -> ...` | File-to-table mapping resolved |
| `Truncating table ...` | Schema validated, starting load |
| `SUCCESS: Data loaded into table ...` | Load completed successfully |
| `ERROR: No table mapping found for file ...` | Unknown report type |
| `ERROR: CSV schema does not match table ...` | Schema validation failed |
| `ERROR: Target table ... does not exist` | Database table missing |

### Key Metrics

| Metric | Source | Alert Threshold |
|---|---|---|
| Lambda errors | CloudWatch | > 0 errors in 5 min window |
| Lambda duration | CloudWatch | > 30s (Parser), > 5 min (Loader) |
| Step Functions failed | CloudWatch | > 0 failures |
| ECS task failures | CloudWatch | > 0 failures |
| Schema validation failures | Lambda logs | > 0 occurrences |

---

## Common Pipeline Errors and Troubleshooting

### Email and Trigger Errors

| Error | Cause | Resolution |
|---|---|---|
| No Lambda invocation after email | SES receipt rule inactive | Verify SES rule in AWS Console |
| URL extraction failure | Email format changed | Update regex pattern or `PORTAL_DOMAIN` env var |
| S3 trigger not firing | Event notification misconfigured | Check S3 bucket event settings |

### Browser Automation Errors

| Error | Cause | Resolution |
|---|---|---|
| Authentication failure | Credentials expired/rotated | Update Secrets Manager |
| Download timeout | Large report or portal slowdown | Increase timeout in Playwright script |
| Element not found | Portal UI changed | Update selectors in automation script |

### Schema and Mapping Errors

| Error | Cause | Resolution |
|---|---|---|
| No table mapping found for file | New report type or filename changed | Add mapping to `REPORT_TABLE_MAPPING` |
| CSV schema does not match table | Upstream added/removed columns | Update database schema and Lambda |
| Target table does not exist | Table dropped or renamed | Recreate table in SQL Server |

### Database Connection Errors

| Error | Cause | Resolution |
|---|---|---|
| ODBC connection failed | RDS unreachable or credentials wrong | Verify VPC config and Secrets Manager |
| Truncate/Insert failed | Table locked or permissions issue | Check concurrent processes, verify grants |
| Timeout during insert | Large dataset or network latency | Increase Lambda timeout, check RDS performance |

---

## Diagnostic Checklist for Administrators

### Phase 1 Diagnostics: Email to CSV

**Step 1 — Verify email reception**
- Check raw-emails bucket for new objects
- Confirm SES receipt rule is active
- Verify domain verification status in SES

**Step 2 — Verify Lambda Parser execution**
- Check CloudWatch Logs for the Email Parser
- Look for "No report URL found" warnings
- Confirm a Step Functions execution was started

**Step 3 — Verify Step Functions execution**
- Navigate to the Step Functions console
- Check execution status (Running / Succeeded / Failed)
- Review execution input/output for each state

**Step 4 — Verify ECS task completion**
- Check the ECS cluster for recent task runs
- Review the task-stopped reason if failed
- Examine CloudWatch Logs for container output

**Step 5 — Verify CSV in S3**
- Check the raw-csv bucket for new files
- Confirm file size is reasonable (not 0 bytes)
- Download and spot-check CSV content

### Phase 2 Diagnostics: CSV to Database

**Step 1 — Verify Lambda trigger**
- Confirm S3 event notification on the raw-csv bucket
- Check CloudWatch Logs for Loader invocation
- Verify Lambda has VPC configuration for RDS access

**Step 2 — Diagnose mapping issues**
- Check logs for "No table mapping found" message
- Verify filename matches a key in `REPORT_TABLE_MAPPING`
- Note: Mapping uses `startswith()` matching, not exact match

**Step 3 — Diagnose schema validation**
- Check logs for "CSV schema does not match" message
- Compare logged CSV columns vs DB columns
- Identify added/removed/renamed columns

**Step 4 — Verify database state**
- Connect to SQL Server RDS
- Query target table: `SELECT COUNT(*) FROM analytics.[TableName]`
- Verify data freshness: `SELECT TOP 10 * FROM analytics.[TableName]`

---

## SLA — Service Level Agreements

### Data Freshness & Availability

**Pipeline trigger.** The pipeline is event-driven, triggered by incoming report notification emails. Processing begins within **1 minute** of email receipt.

**End-to-end processing time.** From email receipt to database availability:

- Email parsing: < 30 seconds
- Step Functions orchestration: < 1 minute
- Playwright download: 2–5 minutes (varies by report size)
- Schema validation & DB load: < 2 minutes
- **Total: < 10 minutes** under normal conditions

### Pipeline Reliability

**Retry policy:**
- Step Functions: 3 retries with exponential backoff (30s, 60s, 120s)
- Lambda functions: 2 automatic retries on failure
- ECS tasks: managed by Step Functions retry configuration

**Maximum concurrent executions.** Multiple report emails can be processed concurrently, limited by:
- ECS Fargate task limits
- Lambda concurrency settings
- Database connection availability

### Data Quality & Integrity

**Schema validation.** 100% of incoming CSVs are validated against the database schema before insertion. Files failing validation are rejected with detailed error logging.

**Data completeness.** Truncate-and-load ensures target tables reflect the complete contents of the most recent report with **0% partial loads**.

**Duplicate prevention.** Row padding and trimming logic ensures consistent column counts, preventing insert failures from malformed rows.

### Incident Detection & Response

- **MTTD (Mean Time to Detect):** CloudWatch Logs and Lambda error metrics enable detection within **5 minutes** of failure
- **MTTR (Mean Time to Recover):**
  - Transient failures (API timeouts, network issues): automatic recovery via retry logic
  - Configuration issues: **30–60 minutes** for manual intervention
  - Schema changes: **1–4 hours** depending on complexity

---

## Out of Scope Items

The current iteration prioritizes reliable extraction and validated ingestion. The following are out of scope for this reference version.

### Real-time Streaming
Designed for event-driven batch processing triggered by email notifications. Sub-second synchronization is not supported — business requirements favor completeness and validation over instantaneous updates.

### Historical Data Retention
The truncate-and-load strategy replaces data with each report. Historical trending and time-series analysis would require slowly changing dimensions or append-only tables in a future version.

### Multi-Report Correlation
Each report type is processed independently. Cross-report joins are deferred to downstream analytics.

### Incremental Loading
All loads are full refreshes. Delta loading is not implemented because the upstream reports do not provide reliable change timestamps.

### Failed File Quarantine
Files that fail validation remain in the raw-csv bucket. Automatic movement to a `failed/` prefix for manual review is a planned enhancement.

---

## Operational Runbook

### Deploying Playwright Script Updates

```bash
# 1. Build a new Docker image
docker build -t report-downloader .

# 2. Tag for ECR
docker tag report-downloader:latest \
  <account-id>.dkr.ecr.<region>.amazonaws.com/report-downloader:latest

# 3. Login to ECR
aws ecr get-login-password --region <region> | \
  docker login --username AWS --password-stdin \
  <account-id>.dkr.ecr.<region>.amazonaws.com

# 4. Push to ECR
docker push <account-id>.dkr.ecr.<region>.amazonaws.com/report-downloader:latest
```

### Updating Lambda Functions

1. Navigate to the Lambda console
2. Select the target function (Email Parser or CSV-to-Database)
3. Edit code inline or upload a new deployment package
4. Click **Deploy**
5. Test with a sample event

### Adding a New Report Type

1. **Identify the filename prefix** of the new report
2. **Create the target table** in SQL Server:
   ```sql
   CREATE TABLE analytics.NewReportTable (
       Column1 NVARCHAR(MAX),
       Column2 NVARCHAR(MAX)
       -- Add columns matching CSV structure
   );
   ```
3. **Update the mapping dictionary** in the CSV-to-Database Lambda:
   ```python
   REPORT_TABLE_MAPPING = {
       # ... existing mappings ...
       "New Report Prefix": "analytics.NewReportTable",
   }
   ```
4. **Deploy the updated Lambda**
5. **Test with a sample file**

### Handling Schema Changes

When the upstream system modifies a report format:

1. Download a sample of the new report format
2. Compare columns against the existing database table
3. Alter the database table:
   ```sql
   ALTER TABLE analytics.ReportE_Events ADD NewColumn NVARCHAR(MAX);
   -- or recreate the table for column removal
   ```
4. Verify column order matches CSV (`ORDER BY ORDINAL_POSITION`)
5. Reprocess the failed file by re-uploading it to the raw-csv bucket

### Manual Pipeline Trigger

To manually trigger Phase 1 (for testing or retry):

```bash
aws stepfunctions start-execution \
  --state-machine-arn arn:aws:states:<region>:<account-id>:stateMachine:EHRReportPipeline \
  --input '{"reportUrl": "https://reporting.example.com/report/...", "emailS3Key": "manual-test"}'
```

To manually trigger Phase 2 (reprocess a CSV):

```bash
# Simply re-upload the file to trigger the Lambda
aws s3 cp local-file.csv s3://raw-csv-bucket/report-name.csv
```

### Disaster Recovery

| Scenario | Recovery Steps |
|---|---|
| Lambda deleted | Redeploy from source code; reconfigure S3 trigger |
| ECS cluster deleted | Recreate cluster; update Step Functions task ARN |
| S3 bucket deleted | Recreate with the same name; verify event notifications |
| RDS failure | Restore from automated backup; verify connectivity |
| Table dropped | Recreate from DDL; reprocess latest CSV from S3 |

---

## Planned Enhancements

### SNS Alerting Integration

A proactive alerting framework using Amazon SNS would provide immediate notifications for pipeline failures.

**Planned architecture:**
```
[Lambda Error] → [CloudWatch Alarm] → [SNS Topic] → [Email / Slack Notification]
```

**Notification triggers:**
- Lambda function errors (both Email Parser and CSV-to-Database)
- Step Functions execution failures
- ECS task failures
- Schema validation failures

**Alert content.** Alerts would be action-oriented, containing:
- Failed component name
- Error message and stack trace
- S3 object key (for reprocessing)
- Timestamp and execution ID
- Direct link to CloudWatch Logs

---

## Resource Inventory

| Resource Type | Name |
|---|---|
| S3 Raw Emails Bucket | `s3-raw-emails` |
| S3 Raw CSVs Bucket | `raw-csv-bucket` |
| Lambda (Parser) | `EmailParser` |
| Lambda (DB Load) | `csv_to_database` |
| Step Functions State Machine | `EHRReportPipeline` |
| ECS Cluster | `ehr-automation-cluster` |
| Task Definition | `report-downloader-task` |
| ECR Repository | `report-downloader` |
| Database | Amazon RDS SQL Server |
| Schema | `analytics` |
