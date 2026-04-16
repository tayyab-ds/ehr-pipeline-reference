import os
import boto3
import csv
import codecs
import re
import urllib.parse
import io
import pyodbc

# Ensure Lambda can find SQL Server ODBC shared libraries
os.environ["LD_LIBRARY_PATH"] = "/opt/microsoft/msodbcsql18/lib64:/opt/lib:/opt/lib64:/usr/lib:/usr/lib64"

DB_HOST = os.environ.get("DB_HOST")
DB_USER = os.environ.get("DB_USER")
DB_PASS = os.environ.get("DB_PASS")
DB_NAME = os.environ.get("DB_NAME")

s3_client = boto3.client("s3")

# ---------------------------------------------------------------------------
# Report-to-Table mapping
# ---------------------------------------------------------------------------
# Maps the beginning of a downloaded CSV filename to its target database table.
# Matching uses startswith() — the longest-matching key wins in practice.
#
# Replace these example entries with the report names used in your environment.
# Each target table must already exist in the database with columns matching
# the CSV structure (after column-name cleaning, see clean_sql_column below).
# ---------------------------------------------------------------------------
REPORT_TABLE_MAPPING = {
    "Report A - Daily Activity Summary": "analytics.ReportA_DailyActivity",
    "Report B - Transaction Detail": "analytics.ReportB_Transactions",
    "Report C - Financial Summary at Line Level": "analytics.ReportC_FinancialLine",
    "Report D - Financial Summary at Item Level": "analytics.ReportD_FinancialItem",
    "Report E - Event Details": "analytics.ReportE_Events",
    "Report F - Action Log": "analytics.ReportF_ActionLog",
    "Report G - Entity Demographics": "analytics.ReportG_Demographics",
    "Report H - Enrollment Status": "analytics.ReportH_Enrollments",
    "Report I - Structured Data Export": "analytics.ReportI_StructuredData",
    "Report J - Adjustments": "analytics.ReportJ_Adjustments",
    "Report K - Submission Report": "analytics.ReportK_Submissions",
}


def clean_sql_column(col):
    col = col.strip()
    col = re.sub(r"[^A-Za-z0-9_]", "_", col)
    col = re.sub(r"_+", "_", col)
    col = col.strip("_")
    col = col[:120]  # SQL Server max identifier length = 128
    if not col:
        col = "col"
    return col


def make_unique_columns(columns):
    seen = {}
    unique_cols = []
    for col in columns:
        if col not in seen:
            seen[col] = 1
            unique_cols.append(col)
        else:
            seen[col] += 1
            unique_cols.append(f"{col}_{seen[col]}")
    return unique_cols


def get_decoded_stream(bucket, s3_key):
    # First, get the object to read a small chunk for encoding detection
    response_for_detection = s3_client.get_object(Bucket=bucket, Key=s3_key)
    initial_bytes = response_for_detection["Body"].read(4096)  # Read first 4KB
    response_for_detection["Body"].close()

    detected_encoding = None

    if initial_bytes.startswith(codecs.BOM_UTF8):
        detected_encoding = 'utf-8-sig'
    elif initial_bytes.startswith(codecs.BOM_UTF16_LE) or initial_bytes.startswith(codecs.BOM_UTF16_BE):
        detected_encoding = 'utf-16'
    else:
        for enc in ['utf-8', 'utf-8-sig', 'cp1252', 'latin-1']:
            try:
                initial_bytes.decode(enc)
                detected_encoding = enc
                break
            except UnicodeDecodeError:
                pass

    if not detected_encoding:
        detected_encoding = "latin-1"  # Default fallback with error replacement

    # Now get the object again to create the full stream with the detected encoding
    response_full_stream = s3_client.get_object(Bucket=bucket, Key=s3_key)
    return io.TextIOWrapper(response_full_stream["Body"], encoding=detected_encoding, errors="replace", newline="")


def lambda_handler(event, context):
    bucket = event["Records"][0]["s3"]["bucket"]["name"]
    original_s3_key = urllib.parse.unquote_plus(
        event["Records"][0]["s3"]["object"]["key"]
    )

    processed_key_for_filename = original_s3_key

    print(f"Processing S3 object with original key: {original_s3_key}")
    print(f"Key after URL decoding for filename matching: {processed_key_for_filename}")

    file_stream = None
    try:
        file_stream = get_decoded_stream(bucket, original_s3_key)

        reader = csv.reader(file_stream, delimiter="\t")
        header = next(reader)

        clean_columns = make_unique_columns([clean_sql_column(col) for col in header])

        print("CSV Columns:", clean_columns)

        filename = processed_key_for_filename.split("/")[-1].replace(".csv", "").strip()

        table_name = None
        matched_key = None

        for report_name, mapped_table in REPORT_TABLE_MAPPING.items():
            if filename.startswith(report_name):
                table_name = mapped_table
                matched_key = report_name
                break

        if not table_name:
            raise ValueError(f"No table mapping found for file {filename}")

        print(f"Matched '{filename}' with mapping '{matched_key}' -> {table_name}")

        schema_name, base_table_name = table_name.split(".")

        print(f"Target table: {schema_name}.{base_table_name}")

        conn_str = (
            "DRIVER=/opt/microsoft/msodbcsql18/lib64/libmsodbcsql-18.5.so.1.1;"
            f"SERVER={DB_HOST};"
            "PORT=1433;"
            f"DATABASE={DB_NAME};"
            f"UID={DB_USER};"
            f"PWD={DB_PASS};"
            "TrustServerCertificate=yes;"
        )

        conn = pyodbc.connect(conn_str)
        cursor = conn.cursor()
        cursor.fast_executemany = True

        cursor.execute("SELECT OBJECT_ID(?, 'U')", (f"{schema_name}.{base_table_name}",))
        result = cursor.fetchone()
        table_exists = result[0] is not None

        if not table_exists:
            raise ValueError(f"Target table {schema_name}.{base_table_name} does not exist in the database.")

        cursor.execute(
            """
            SELECT COLUMN_NAME
            FROM INFORMATION_SCHEMA.COLUMNS
            WHERE TABLE_SCHEMA = ? AND TABLE_NAME = ?
            ORDER BY ORDINAL_POSITION
            """,
            (schema_name, base_table_name),
        )

        db_columns = [row[0] for row in cursor.fetchall()]

        print("DB Columns:", db_columns)

        if clean_columns != db_columns:
            raise ValueError(
                f"CSV schema does not match table {schema_name}.{base_table_name}. "
                f"CSV columns: {clean_columns} | DB columns: {db_columns}"
            )

        print(f"Truncating table {schema_name}.{base_table_name}")

        cursor.execute(f"TRUNCATE TABLE [{schema_name}].[{base_table_name}]")
        conn.commit()

        placeholders = ", ".join(["?" for _ in clean_columns])
        insert_cols = ", ".join([f"[{c}]" for c in clean_columns])

        insert_query = f"""
        INSERT INTO [{schema_name}].[{base_table_name}] ({insert_cols})
        VALUES ({placeholders})
        """

        batch = []
        for row in reader:
            if len(row) < len(clean_columns):
                row += [None] * (len(clean_columns) - len(row))
            elif len(row) > len(clean_columns):
                row = row[: len(clean_columns)]

            processed_row = [val if val.strip() != "" else None for val in row]
            batch.append(processed_row)

            if len(batch) >= 500:
                cursor.executemany(insert_query, batch)
                batch = []

        if batch:
            cursor.executemany(insert_query, batch)

        conn.commit()

        cursor.close()
        conn.close()

        print(f"SUCCESS: Data loaded into table {schema_name}.{base_table_name}")

        return {
            "status": "success",
            "table": f"{schema_name}.{base_table_name}"
        }

    except Exception as e:
        print(f"ERROR: {e}")
        return {
            "status": "error",
            "message": str(e)
        }
    finally:
        if file_stream:
            file_stream.close()
