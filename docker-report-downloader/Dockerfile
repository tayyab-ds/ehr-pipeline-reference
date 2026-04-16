# Use a base image with Playwright dependencies pre-installed
FROM mcr.microsoft.com/playwright/python:v1.58.0-jammy

# Set working directory
WORKDIR /app

# Copy the Playwright automation script
COPY run_automation.py .

# Install additional Python dependencies
RUN pip install --no-cache-dir boto3 playwright

# Entrypoint accepts the report URL as a CLI argument,
# typically passed via ECS task definition command override.
ENTRYPOINT ["python", "run_automation.py"]
