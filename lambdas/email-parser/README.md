# Lambda: Email Parser

**Function name:** `EmailParser`
**Runtime:** Python 3.x
**Trigger:** S3 `ObjectCreated:*` event on the raw-emails bucket

## Purpose

Parses incoming report-notification emails stored in S3 by AWS SES, extracts the download URL pointing to the reporting portal, and starts a Step Functions execution that orchestrates the download.

## Flow

1. Triggered when SES drops a new raw email object into the raw-emails bucket
2. Reads the email body (supports both multipart MIME and single-part messages)
3. Scans text and HTML parts for URLs matching the configured `PORTAL_DOMAIN`
4. Strips the `:443` port suffix if present (some portals include it redundantly)
5. Starts a Step Functions execution on the configured state machine, passing:
   ```json
   {
     "reportUrl": "https://reporting.example.com/...",
     "emailS3Key": "incoming/<message-id>"
   }
   ```

## Environment Variables

| Variable | Required | Description |
|---|---|---|
| `STATE_MACHINE_ARN` | Yes | ARN of the Step Functions state machine to trigger |
| `PORTAL_DOMAIN` | No | Domain filter for URL extraction. Defaults to `reporting.example.com`. Set this to the domain of your actual reporting portal. |

## IAM Permissions Required

- `s3:GetObject` on the raw-emails bucket
- `states:StartExecution` on the target Step Functions state machine
- Standard CloudWatch Logs permissions (`logs:CreateLogGroup`, `logs:CreateLogStream`, `logs:PutLogEvents`)

## Deployment

### Option 1 — AWS Console (inline edit)

1. Open the Lambda console
2. Select your Email Parser function
3. Replace the code with the contents of `lambda_function.py`
4. Set the `STATE_MACHINE_ARN` and `PORTAL_DOMAIN` environment variables
5. Click **Deploy**

### Option 2 — ZIP upload via AWS CLI

```bash
cd lambdas/email-parser
zip -r function.zip lambda_function.py
aws lambda update-function-code \
  --function-name EmailParser \
  --zip-file fileb://function.zip
```

### Dependencies

This function uses only Python standard library modules and `boto3` (included in the Lambda runtime). **No `requirements.txt` is needed** and no Lambda layers are required.

## Testing

Trigger a test invocation by uploading a sample raw email to the raw-emails bucket, or construct a test event that mimics an S3 ObjectCreated notification.

## Logs

Look for these messages in CloudWatch:

| Log message | Meaning |
|---|---|
| `Extracted report URL: ...` | URL extraction succeeded |
| `Cleaned report URL: ...` | Port suffix stripped, URL ready |
| `Started Step Functions execution for ...` | Handoff to orchestrator complete |
| `Warning: No report URL found in email ...` | No URL matched `PORTAL_DOMAIN` — check email format or domain setting |
