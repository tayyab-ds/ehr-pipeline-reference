import os
import sys
import time
import datetime
import boto3
from playwright.sync_api import sync_playwright, TimeoutError as PlaywrightTimeoutError

# Environment variables
USER_ID = os.environ.get("USER_ID")
PASSWORD = os.environ.get("PASSWORD")
S3_BUCKET_NAME = os.environ.get("S3_BUCKET_NAME")

if len(sys.argv) < 2:
    print("Error: No URL provided.", flush=True)
    sys.exit(1)

REPORT_URL = sys.argv[1]

MAX_RETRIES = 3
INITIAL_RETRY_DELAY = 5

s3 = boto3.client('s3')


def upload_debug_file(file_path, s3_key):
    """Upload a debug artifact to the debug/ prefix in the target S3 bucket."""
    try:
        s3.upload_file(file_path, S3_BUCKET_NAME, f"debug/{s3_key}")
        print(f"[DEBUG] Uploaded {s3_key} to S3", flush=True)
    except Exception as e:
        print(f"[DEBUG ERROR] Failed to upload {s3_key}: {e}", flush=True)


def run_automation():
    timestamp = datetime.datetime.now().strftime("%Y-%m-%d_%H-%M-%S")
    print(f"Starting automation for: {REPORT_URL}", flush=True)

    for attempt in range(MAX_RETRIES):
        print(f"\nAttempt {attempt + 1} of {MAX_RETRIES}", flush=True)

        with sync_playwright() as p:
            browser = None
            try:
                browser = p.chromium.launch(headless=True)
                context = browser.new_context(accept_downloads=True)
                page = context.new_page()

                # STEP 1: Open page
                print("Opening page...", flush=True)
                page.goto(REPORT_URL, timeout=60000)
                print(f"Current URL after load: {page.url}", flush=True)

                # STEP 2: Fill credentials
                print("Filling credentials...", flush=True)
                page.fill("#username", USER_ID)
                page.fill("#password", PASSWORD)

                # STEP 3: Prepare download listener BEFORE login
                print("Waiting for download event...", flush=True)
                with page.expect_download(timeout=120000) as download_info:
                    page.click("#loginButton")
                download_promise = download_info.value

                # STEP 4: Wait for download
                download = download_promise

                print("Download triggered!", flush=True)

                file_path = os.path.join("/tmp", download.suggested_filename)
                download.save_as(file_path)

                print(f"Saved file: {file_path}", flush=True)

                # Upload file to S3
                filename = os.path.basename(file_path)
                s3.upload_file(file_path, S3_BUCKET_NAME, f"raw_csvs/{filename}")

                print(f"[SUCCESS] Uploaded CSV to S3: {filename}", flush=True)

                return

            except PlaywrightTimeoutError:
                print("[ERROR] Download timeout occurred.", flush=True)

                # Check login failure
                if "error" in page.url.lower():
                    print("Login failed (error in URL). Not retrying.", flush=True)
                    break
                else:
                    print("Retrying due to timeout...", flush=True)

            except Exception as e:
                print(f"[ERROR] Unexpected error: {e}", flush=True)

            finally:
                if browser:
                    browser.close()

        # Retry logic
        if attempt < MAX_RETRIES - 1:
            delay = INITIAL_RETRY_DELAY * (2 ** attempt)
            print(f"Retrying in {delay} seconds...", flush=True)
            time.sleep(delay)
        else:
            print("All attempts failed.", flush=True)
            sys.exit(1)

    sys.exit(1)


if __name__ == "__main__":
    run_automation()
