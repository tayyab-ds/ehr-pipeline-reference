# EHR Report Ingestion Pipeline — AWS Reference

> A serverless, event-driven AWS data pipeline that automates the extraction of reports from an authenticated web portal and loads them into a SQL Server database. Built with Lambda, Step Functions, ECS Fargate, and Playwright.

This repository is a **reference implementation** intended as a portfolio / architectural example. All identifiers, credentials, report names, and account-specific details have been genericized. The code is **not connected to any live system** — it is provided to demonstrate the architecture and implementation patterns.

---

## What This Pipeline Does

Many healthcare and enterprise reporting systems don't expose APIs — they send an email with a link to a report hosted on a web portal that requires authentication. This pipeline automates that workflow end-to-end:

1. An email notification arrives with a report download link
2. The link is extracted and a browser automation task downloads the report
3. The downloaded CSV is validated and loaded into a SQL Server analytics database
4. All of this happens within ~10 minutes, with retries at every layer

The design handles the awkward parts: authenticated portals with no API, variable CSV encodings, schema drift detection, and transient network failures.

---

## Architecture

![Pipeline Architecture](docs/architecture-diagram.jpg)

The pipeline runs in two phases:

### Phase 1 — Email to CSV

1. An external reporting system sends a notification email with a report URL
2. **AWS SES** receives the email and stores the raw MIME message in an S3 bucket (`s3-raw-emails`)
3. S3 event triggers the **Email Parser Lambda**, which:
   - Parses the email (multipart MIME or plain text)
   - Extracts the report URL using regex against a configured portal domain
   - Starts a Step Functions execution with the URL as input
4. **AWS Step Functions** orchestrates the next step, launching an **ECS Fargate** task
5. The **Playwright container** authenticates to the portal, waits for the download, and writes the CSV to a second S3 bucket (`raw-csv-bucket`)

### Phase 2 — CSV to Database

1. CSV arrival in `raw-csv-bucket` triggers the **CSV-to-Database Lambda**
2. Lambda detects file encoding (handles UTF-8 BOM, UTF-16 BOM, CP1252, Latin-1)
3. Column names are cleaned for SQL Server compatibility (whitespace stripped, special chars replaced, duplicates suffixed)
4. The target table is resolved via a filename-prefix lookup dictionary
5. CSV column list is validated against the live DB schema — mismatch causes a fail-fast with detailed logging
6. On success: `TRUNCATE TABLE` then bulk-insert in batches of 500 rows using `pyodbc.fast_executemany`

---

## Repository Structure

```
ehr-pipeline-reference/
├── README.md                            # This file
├── .gitignore
├── docs/
│   ├── pipeline-documentation.md        # Full technical documentation
│   └── architecture-diagram.jpg         # Pipeline diagram
├── lambdas/
│   ├── email-parser/                    # Phase 1: parses emails, triggers Step Functions
│   │   ├── lambda_function.py
│   │   └── README.md
│   └── csv-to-database/                 # Phase 2: loads CSVs into SQL Server
│       ├── lambda_function.py
│       └── README.md
└── docker-report-downloader/            # Containerized Playwright automation (ECS Fargate)
    ├── Dockerfile
    ├── run_automation.py
    └── BUILD.md
```

---

## Components

| Component | Type | Purpose |
|---|---|---|
| [`lambdas/email-parser`](lambdas/email-parser) | AWS Lambda (Python) | Parses SES emails, extracts the report URL, starts Step Functions execution |
| [`docker-report-downloader`](docker-report-downloader) | ECS Fargate container | Authenticates to the reporting portal via Playwright, downloads the CSV, uploads to S3 |
| [`lambdas/csv-to-database`](lambdas/csv-to-database) | AWS Lambda (Python) | Validates CSV schema, truncates target table, bulk-loads data into SQL Server |

---

## AWS Resources Used

| Resource Type | Example Name |
|---|---|
| S3 Bucket — Raw Emails | `s3-raw-emails` |
| S3 Bucket — Raw CSVs | `raw-csv-bucket` |
| Lambda — Email Parser | `EmailParser` |
| Lambda — CSV Loader | `csv_to_database` |
| Step Functions State Machine | `EHRReportPipeline` |
| ECS Cluster | `ehr-automation-cluster` |
| ECS Task Definition | `report-downloader-task` |
| ECR Repository | `report-downloader` |
| Database | Amazon RDS SQL Server (schema: `analytics`) |

---

## Design Highlights

**Event-driven orchestration.** Nothing polls. The pipeline only runs when an email arrives, keeping cost near-zero at idle.

**Fail-fast schema validation.** The CSV-to-DB Lambda compares CSV column headers against the live DB schema *before* touching any data. If the source system adds or renames a column, the load halts with a detailed diff in CloudWatch — no silent data corruption.

**Truncate-and-load refresh.** Each report run fully replaces the contents of its target table. This matches the upstream system's behavior (it always exports the full dataset) and eliminates the need for change-tracking logic.

**Layered retries.** Step Functions retries the entire task three times with exponential backoff. The Playwright script retries page loads three times internally. Lambda retries twice automatically. Transient failures recover without intervention.

**Secure credential handling.** Portal credentials are stored in AWS Secrets Manager and injected at runtime into the ECS task. Nothing sensitive is baked into the container image or committed to source.

**Browser automation as a first-class citizen.** Running Playwright on Fargate (not Lambda) sidesteps the cold-start and package-size limits that would make this painful in Lambda.

---

## Environment Variables

### Email Parser Lambda

| Variable | Description |
|---|---|
| `STATE_MACHINE_ARN` | ARN of the Step Functions state machine to trigger |
| `PORTAL_DOMAIN` | Domain of the reporting portal to match URLs against (e.g. `reporting.example.com`) |

### CSV-to-Database Lambda

| Variable | Description |
|---|---|
| `DB_HOST` | SQL Server RDS endpoint |
| `DB_USER` | Database username |
| `DB_PASS` | Database password *(recommend Secrets Manager in production)* |
| `DB_NAME` | Target database name |

### Playwright Container

| Variable | Description |
|---|---|
| `USER_ID` | Portal username (sourced from Secrets Manager via ECS task definition) |
| `PASSWORD` | Portal password (sourced from Secrets Manager via ECS task definition) |
| `S3_BUCKET_NAME` | Target S3 bucket for downloaded CSVs |

The report URL is passed to the container as a **CLI argument**, supplied via the ECS task command override at runtime.

---

## Getting Started

Component-level READMEs cover the specifics:

- **Lambda deployment** — see [`lambdas/email-parser/README.md`](lambdas/email-parser/README.md) and [`lambdas/csv-to-database/README.md`](lambdas/csv-to-database/README.md)
- **Docker image build & push** — see [`docker-report-downloader/BUILD.md`](docker-report-downloader/BUILD.md)
- **Full operational documentation** — see [`docs/pipeline-documentation.md`](docs/pipeline-documentation.md) for runbook, monitoring, troubleshooting, and SLAs

---

## Notes on This Reference Copy

- All identifiers, report names, and account IDs are **generic placeholders** — replace with your own before any real deployment
- The Step Functions state machine definition, IAM policies, and infrastructure-as-code (CDK/Terraform/CloudFormation) are **not included** — the repo focuses on the application code
- No tests are included; this is a reference, not a production artifact

---

## License

MIT — see [LICENSE](LICENSE) if present.
