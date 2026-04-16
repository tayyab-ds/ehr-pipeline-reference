import json
import boto3
import email
import re
import os
from botocore.exceptions import ClientError

# AWS clients
s3 = boto3.client('s3')
stepfunctions = boto3.client('stepfunctions')

# Read Step Functions ARN from environment variable
STATE_MACHINE_ARN = os.environ.get("STATE_MACHINE_ARN")

# Domain of the reporting portal from which URLs are extracted
# Update this to match the portal your pipeline downloads from
PORTAL_DOMAIN = os.environ.get("PORTAL_DOMAIN", "reporting.example.com")


def lambda_handler(event, context):
    print(f"Received event: {json.dumps(event)}")

    if not STATE_MACHINE_ARN:
        raise EnvironmentError("STATE_MACHINE_ARN environment variable is not set")

    for record in event.get('Records', []):
        bucket_name = record['s3']['bucket']['name']
        object_key = record['s3']['object']['key']

        try:
            # 1. Get the email from S3
            response = s3.get_object(Bucket=bucket_name, Key=object_key)
            raw_email = response['Body'].read().decode('utf-8', errors='ignore')

            # 2. Parse the email
            msg = email.message_from_string(raw_email)
            report_url = None

            # Function to extract report URL from text or simple HTML
            def extract_report_url_from_text(text):
                text = text.replace('=\n', '')  # fix soft line breaks from quoted-printable
                urls = re.findall(r'https?://[^\s<>"]+', text)
                for url in urls:
                    if PORTAL_DOMAIN in url:
                        return url
                return None

            # Check multipart or single part
            if msg.is_multipart():
                for part in msg.walk():
                    ctype = part.get_content_type()
                    cdispo = str(part.get('Content-Disposition'))

                    if ctype in ['text/plain', 'text/html'] and 'attachment' not in cdispo:
                        body = part.get_payload(decode=True).decode('utf-8', errors='ignore')

                        # Use regex to extract href links if HTML
                        if ctype == 'text/html':
                            matches = re.findall(r'href=[\'"]?([^\'" >]+)', body)
                            for url in matches:
                                if PORTAL_DOMAIN in url:
                                    report_url = url
                                    break
                        else:
                            report_url = extract_report_url_from_text(body)

                    if report_url:
                        break
            else:
                body = msg.get_payload(decode=True).decode('utf-8', errors='ignore')
                report_url = extract_report_url_from_text(body)

            if not report_url:
                print(f"Warning: No report URL found in email {object_key}. Skipping execution.")
                continue

            print(f"Extracted report URL: {report_url}")

            # Remove :443 from URL
            report_url = re.sub(r':443(?=/)', '', report_url)

            print(f"Cleaned report URL: {report_url}")

            # 3. Start Step Functions execution
            input_payload = {
                "reportUrl": report_url,
                "emailS3Key": object_key
            }
            stepfunctions.start_execution(
                stateMachineArn=STATE_MACHINE_ARN,
                input=json.dumps(input_payload)
            )
            print(f"Started Step Functions execution for {object_key}")

            # 4. (Optional) Delete the processed email from the raw-emails bucket
            # s3.delete_object(Bucket=bucket_name, Key=object_key)
            # print(f"Deleted processed email {object_key} from S3.")

        except ClientError as e:
            print(f"S3 Client Error processing {object_key}: {e}")
            raise  # Re-raise to trigger Lambda retry/DLQ
        except Exception as e:
            print(f"Error processing {object_key}: {e}")
            raise  # Re-raise to trigger Lambda retry/DLQ

    return {
        'statusCode': 200,
        'body': json.dumps('Emails processed successfully!')
    }
