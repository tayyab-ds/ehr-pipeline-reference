# Report Downloader — Docker Image

Containerized browser automation for authenticating to a web reporting portal and downloading CSV reports. Runs on **AWS ECS Fargate**, triggered by AWS Step Functions.

## What This Does

1. Receives a **report URL** as a CLI argument (passed via ECS task definition override)
2. Launches a headless Chromium browser via Playwright
3. Navigates to the URL, submits credentials (from environment variables)
4. Waits for the download to start (up to 2 minutes)
5. Saves the CSV to `/tmp` and uploads it to S3 under `raw_csvs/<filename>`
6. Retries up to 3 times with exponential backoff on transient failures

On unrecoverable failures (e.g., authentication error), the script exits with code 1 so Step Functions sees the task failure.

## Base Image

```
mcr.microsoft.com/playwright/python:v1.58.0-jammy
```

Microsoft's official Playwright Python image comes with Chromium, Firefox, WebKit, and all OS-level browser dependencies pre-installed.

## Build Instructions

### 1. Build the image locally

```bash
cd docker-report-downloader
docker build -t report-downloader:latest .
```

### 2. Test locally (optional)

```bash
docker run --rm \
  -e USER_ID="<username>" \
  -e PASSWORD="<password>" \
  -e S3_BUCKET_NAME="raw-csv-bucket" \
  -e AWS_ACCESS_KEY_ID="..." \
  -e AWS_SECRET_ACCESS_KEY="..." \
  -e AWS_DEFAULT_REGION="us-east-1" \
  report-downloader:latest \
  "https://reporting.example.com/report/..."
```

> Local testing uses IAM user credentials. In Fargate, the task role provides credentials automatically — no keys needed.

### 3. Push to Amazon ECR

Replace `<account-id>` and `<region>` with your own values.

```bash
# Tag the image
docker tag report-downloader:latest \
  <account-id>.dkr.ecr.<region>.amazonaws.com/report-downloader:latest

# Authenticate Docker to ECR
aws ecr get-login-password --region <region> | \
  docker login --username AWS --password-stdin \
  <account-id>.dkr.ecr.<region>.amazonaws.com

# Push
docker push <account-id>.dkr.ecr.<region>.amazonaws.com/report-downloader:latest
```

### 4. Update the ECS service (if needed)

If the task definition uses the `:latest` tag, new tasks will pick up the image automatically. If it pins a specific tag, update the task definition to point at the new image tag.

## Environment Variables

| Variable | Source | Description |
|---|---|---|
| `USER_ID` | Secrets Manager → ECS task def | Portal username |
| `PASSWORD` | Secrets Manager → ECS task def | Portal password |
| `S3_BUCKET_NAME` | ECS task def | Target S3 bucket for downloaded CSVs |

## CLI Arguments

The script takes **one positional argument**: the report URL.

```bash
python run_automation.py "https://reporting.example.com/report/..."
```

This argument is supplied by Step Functions via the `containerOverrides.command` field in the ECS `RunTask` call.

## ECS Fargate Configuration

| Setting | Value |
|---|---|
| Cluster | `ehr-automation-cluster` |
| Task Definition | `report-downloader-task` |
| CPU | 1 vCPU (1024 units) |
| Memory | 2 GB |
| Network Mode | `awsvpc` |
| Launch Type | Fargate |

## IAM: ECS Task Role Permissions

The **task role** (not the execution role) needs:
- `s3:PutObject` on `<bucket>/raw_csvs/*` and `<bucket>/debug/*`
- `secretsmanager:GetSecretValue` on the portal credentials secret (if fetched directly; typically injected via task def)

## Retry Behavior

The script has **two layers of retry**:

1. **Inside the container** — 3 attempts with exponential backoff (5s, 10s, 20s) on Playwright timeouts
2. **Step Functions** — 3 retries with exponential backoff (30s, 60s, 120s) on task failure

An authentication failure (detected by `error` in the post-login URL) causes the script to exit immediately without retrying — credentials need to be fixed, not retried.

## Debugging

The `upload_debug_file` helper can push screenshots or page HTML to `s3://<bucket>/debug/` during development. The CloudWatch log group for task output is whatever you wire up in the task definition — typically:

```
/ecs/report-downloader-task
```

## Portal-Specific Customization

The script currently uses hardcoded selectors (`#username`, `#password`, `#loginButton`) that match a common portal login form. For a different portal:

1. Inspect the login page DOM
2. Update the selectors in `run_automation.py`
3. If the flow has additional steps (MFA, captchas, intermediate pages), extend the script accordingly
4. Rebuild and push the image
