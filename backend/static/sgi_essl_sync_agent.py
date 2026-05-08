#!/usr/bin/env python3
"""
SGI HRMS - eTimeTrackLite Local Sync Agent
===========================================
This script runs on a machine INSIDE your campus network.
It pulls attendance data from your eTimeTrackLite server and pushes
it to the SGI HRMS cloud server.

Setup:
  1. Install Python 3.7+ on any campus machine
  2. pip install requests
  3. Edit the CONFIG section below with your details
  4. Run: python sgi_essl_sync_agent.py
  5. (Optional) Schedule as a cron job for auto-sync every 15 minutes

Usage:
  python sgi_essl_sync_agent.py                  # Sync today's data
  python sgi_essl_sync_agent.py --days 7          # Sync last 7 days
  python sgi_essl_sync_agent.py --csv /path/to/export.csv  # Upload a CSV file
  python sgi_essl_sync_agent.py --auto            # Run continuously (every 15 min)
"""

import requests
import json
import csv
import sys
import os
import time
import argparse
import logging
from datetime import datetime, timedelta
from io import StringIO

# ============================================================
# CONFIGURATION - EDIT THESE VALUES
# ============================================================

CONFIG = {
    # eTimeTrackLite Server (your campus network)
    "ETIMTRACK_IP": "172.168.63.74",
    "ETIMTRACK_PORT": 99,
    "ETIMTRACK_API_PORT": 3366,       # WebAPI service port (default 3366)
    "ETIMTRACK_USERNAME": "",          # eTimeTrackLite login username
    "ETIMTRACK_PASSWORD": "",          # eTimeTrackLite login password

    # SGI HRMS Cloud Server
    "HRMS_URL": "https://talent-pipeline-65.preview.emergentagent.com",
    "HRMS_EMAIL": "",                  # HR or Admin login email
    "HRMS_PASSWORD": "",               # HR or Admin login password

    # ESSL Device ID in HRMS (get this from HRMS > Attendance > ESSL Devices)
    "HRMS_DEVICE_ID": "",

    # Sync interval in minutes (for --auto mode)
    "SYNC_INTERVAL_MINUTES": 15,
}

# ============================================================
# DO NOT EDIT BELOW THIS LINE
# ============================================================

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
    handlers=[
        logging.StreamHandler(),
        logging.FileHandler("sgi_sync_agent.log"),
    ]
)
log = logging.getLogger("SGI-Sync")


def get_hrms_token():
    """Login to HRMS and get JWT token."""
    url = f"{CONFIG['HRMS_URL']}/api/auth/login"
    try:
        resp = requests.post(url, json={
            "email": CONFIG["HRMS_EMAIL"],
            "password": CONFIG["HRMS_PASSWORD"],
        }, timeout=15)
        if resp.status_code == 200:
            token = resp.json().get("access_token")
            log.info("HRMS login successful")
            return token
        else:
            log.error(f"HRMS login failed: {resp.status_code} {resp.text}")
            return None
    except Exception as e:
        log.error(f"HRMS connection error: {e}")
        return None


def push_to_hrms(token, records):
    """Push attendance records to HRMS cloud via Push API."""
    if not records:
        log.info("No records to push")
        return None

    url = f"{CONFIG['HRMS_URL']}/api/essl/push-attendance"
    headers = {"Authorization": f"Bearer {token}", "Content-Type": "application/json"}

    payload = {
        "device_id": CONFIG["HRMS_DEVICE_ID"],
        "records": [{"essl_user_id": str(r["user_id"]), "timestamp": r["timestamp"]} for r in records],
    }

    try:
        resp = requests.post(url, json=payload, headers=headers, timeout=30)
        if resp.status_code == 200:
            result = resp.json()
            log.info(f"Push successful: created={result.get('created',0)}, "
                     f"updated={result.get('updated',0)}, "
                     f"unmapped={len(result.get('unmapped_users',[]))}")
            if result.get("unmapped_users"):
                log.warning(f"Unmapped ESSL users: {result['unmapped_users']}")
            return result
        else:
            log.error(f"Push failed: {resp.status_code} {resp.text}")
            return None
    except Exception as e:
        log.error(f"Push error: {e}")
        return None


def fetch_from_etimetrack_api(start_date, end_date):
    """Fetch attendance logs from eTimeTrackLite WebAPI service."""
    base = f"http://{CONFIG['ETIMTRACK_IP']}:{CONFIG['ETIMTRACK_API_PORT']}"

    log.info(f"Trying eTimeTrackLite WebAPI at {base}...")

    try:
        # Try GetTransactionsLog endpoint
        url = f"{base}/WebAPIService.asmx/GetTransactionsLog"
        params = {
            "FromDate": start_date.strftime("%Y-%m-%d"),
            "ToDate": end_date.strftime("%Y-%m-%d"),
        }

        resp = requests.get(url, params=params, timeout=15,
                            auth=(CONFIG["ETIMTRACK_USERNAME"], CONFIG["ETIMTRACK_PASSWORD"]) if CONFIG["ETIMTRACK_USERNAME"] else None)

        if resp.status_code == 200:
            log.info(f"WebAPI response received ({len(resp.text)} bytes)")
            return parse_etimetrack_response(resp.text)
        else:
            log.warning(f"WebAPI returned {resp.status_code}")
            return None
    except requests.ConnectionError:
        log.warning(f"WebAPI port {CONFIG['ETIMTRACK_API_PORT']} not reachable")
        return None
    except Exception as e:
        log.warning(f"WebAPI error: {e}")
        return None


def fetch_from_etimetrack_web(start_date, end_date):
    """Fetch attendance by scraping eTimeTrackLite web interface."""
    base = f"http://{CONFIG['ETIMTRACK_IP']}:{CONFIG['ETIMTRACK_PORT']}"

    log.info(f"Trying eTimeTrackLite web UI at {base}...")

    session = requests.Session()
    try:
        # Try to access the web interface
        resp = session.get(f"{base}/iclock/", timeout=10)
        log.info(f"Web UI accessible (status {resp.status_code})")

        # Try login
        if CONFIG["ETIMTRACK_USERNAME"]:
            login_data = {
                "username": CONFIG["ETIMTRACK_USERNAME"],
                "password": CONFIG["ETIMTRACK_PASSWORD"],
            }
            resp = session.post(f"{base}/iclock/login/", data=login_data, timeout=10)
            if resp.status_code in (200, 302):
                log.info("Web login successful")

        # Try to access device log / attendance export
        export_url = f"{base}/iclock/api/transactions/"
        params = {
            "start_date": start_date.strftime("%Y-%m-%d"),
            "end_date": end_date.strftime("%Y-%m-%d"),
            "format": "json",
        }
        resp = session.get(export_url, params=params, timeout=15)

        if resp.status_code == 200:
            try:
                data = resp.json()
                return parse_json_transactions(data)
            except json.JSONDecodeError:
                return parse_html_transactions(resp.text)

        # Try alternate endpoint
        alt_url = f"{base}/iclock/cdata"
        resp = session.get(alt_url, params={"SN": "all", "table": "ATTLOG"}, timeout=10)
        if resp.status_code == 200 and resp.text.strip():
            return parse_attlog_text(resp.text)

        log.warning("Could not fetch data from web UI")
        return None

    except Exception as e:
        log.warning(f"Web UI error: {e}")
        return None


def parse_etimetrack_response(text):
    """Parse eTimeTrackLite WebAPI XML/JSON response."""
    records = []
    try:
        # Try JSON first
        data = json.loads(text)
        if isinstance(data, list):
            for item in data:
                uid = str(item.get("UserID") or item.get("userid") or item.get("EnrollNumber") or item.get("empcode") or "")
                ts = item.get("DateTimeRecord") or item.get("datetime") or item.get("punchtime") or item.get("LogDate") or ""
                if uid and ts:
                    records.append({"user_id": uid, "timestamp": str(ts)})
        elif isinstance(data, dict) and "data" in data:
            return parse_etimetrack_response(json.dumps(data["data"]))
    except json.JSONDecodeError:
        # Try XML parsing
        import re
        # Look for patterns like <UserID>123</UserID><DateTimeRecord>2026-04-11 08:30:00</DateTimeRecord>
        user_ids = re.findall(r'<(?:UserID|EnrollNumber|empcode)>(.*?)</(?:UserID|EnrollNumber|empcode)>', text)
        timestamps = re.findall(r'<(?:DateTimeRecord|LogDate|datetime|punchtime)>(.*?)</(?:DateTimeRecord|LogDate|datetime|punchtime)>', text)
        for uid, ts in zip(user_ids, timestamps):
            records.append({"user_id": uid.strip(), "timestamp": ts.strip()})

    log.info(f"Parsed {len(records)} records from WebAPI response")
    return records if records else None


def parse_json_transactions(data):
    """Parse JSON transaction data."""
    records = []
    items = data if isinstance(data, list) else data.get("data", data.get("results", []))
    for item in items:
        uid = str(item.get("emp_code") or item.get("user_id") or item.get("pin") or "")
        ts = item.get("punch_time") or item.get("att_time") or item.get("datetime") or ""
        if uid and ts:
            records.append({"user_id": uid, "timestamp": str(ts)})
    log.info(f"Parsed {len(records)} records from JSON")
    return records if records else None


def parse_attlog_text(text):
    """Parse raw ATTLOG text format (tab-separated)."""
    records = []
    for line in text.strip().split("\n"):
        line = line.strip()
        if not line:
            continue
        parts = line.split("\t")
        if len(parts) >= 2:
            records.append({"user_id": parts[0].strip(), "timestamp": parts[1].strip()})
    log.info(f"Parsed {len(records)} records from ATTLOG text")
    return records if records else None


def parse_html_transactions(html):
    """Try to extract data from HTML table."""
    import re
    records = []
    rows = re.findall(r'<tr[^>]*>(.*?)</tr>', html, re.DOTALL)
    for row in rows:
        cells = re.findall(r'<td[^>]*>(.*?)</td>', row, re.DOTALL)
        if len(cells) >= 2:
            uid = cells[0].strip()
            ts = cells[1].strip() if len(cells) > 1 else ""
            if uid and ts and any(c.isdigit() for c in uid):
                records.append({"user_id": uid, "timestamp": ts})
    log.info(f"Parsed {len(records)} records from HTML")
    return records if records else None


def parse_csv_file(filepath):
    """Parse a CSV file exported from eTimeTrackLite."""
    records = []
    with open(filepath, "r", encoding="utf-8-sig") as f:
        reader = csv.reader(f)
        header = None
        for row in reader:
            if not header:
                header = [h.strip().lower() for h in row]
                continue
            if len(row) < 2:
                continue
            record = {}
            for i, val in enumerate(row):
                if i < len(header):
                    record[header[i]] = val.strip()

            # Detect columns
            uid = (record.get("user id") or record.get("userid") or
                   record.get("enrollment no") or record.get("enrollno") or
                   record.get("emp id") or record.get("empid") or
                   record.get("emp code") or record.get("empcode") or
                   record.get("id") or record.get("pin") or "")

            timestamp = (record.get("date time") or record.get("datetime") or
                         record.get("punch time") or record.get("punchtime") or
                         record.get("timestamp") or record.get("log date") or "")

            if not timestamp:
                date_val = record.get("date") or record.get("att date") or ""
                time_val = record.get("time") or record.get("att time") or record.get("in time") or ""
                if date_val and time_val:
                    timestamp = f"{date_val} {time_val}"

            if uid and timestamp:
                records.append({"user_id": uid, "timestamp": timestamp})

    log.info(f"Parsed {len(records)} records from CSV: {filepath}")
    return records


def sync_attendance(days=1, csv_file=None):
    """Main sync function."""
    log.info("=" * 60)
    log.info(f"SGI HRMS Sync Agent - Starting sync")
    log.info("=" * 60)

    # Validate config
    if not CONFIG["HRMS_URL"] or not CONFIG["HRMS_EMAIL"]:
        log.error("HRMS_URL and HRMS_EMAIL must be configured!")
        return False
    if not CONFIG["HRMS_DEVICE_ID"]:
        log.error("HRMS_DEVICE_ID must be configured! Get it from HRMS > Attendance > ESSL Devices")
        return False

    # Step 1: Get HRMS token
    token = get_hrms_token()
    if not token:
        log.error("Cannot proceed without HRMS authentication")
        return False

    # Step 2: Get attendance data
    records = None

    if csv_file:
        # CSV file mode
        log.info(f"Reading CSV file: {csv_file}")
        records = parse_csv_file(csv_file)
    else:
        # Fetch from eTimeTrackLite
        end_date = datetime.now()
        start_date = end_date - timedelta(days=days)
        log.info(f"Fetching data from {start_date.date()} to {end_date.date()}")

        # Try WebAPI first
        records = fetch_from_etimetrack_api(start_date, end_date)

        # Fallback to web interface
        if not records:
            records = fetch_from_etimetrack_web(start_date, end_date)

        if not records:
            log.warning("Could not fetch data from eTimeTrackLite automatically.")
            log.info("FALLBACK: Please export CSV from eTimeTrackLite and run:")
            log.info(f"  python {sys.argv[0]} --csv /path/to/export.csv")
            return False

    # Step 3: Push to HRMS
    log.info(f"Pushing {len(records)} records to HRMS...")
    result = push_to_hrms(token, records)

    if result:
        log.info("Sync completed successfully!")
        return True
    else:
        log.error("Sync failed")
        return False


def auto_sync():
    """Run sync continuously at configured interval."""
    interval = CONFIG["SYNC_INTERVAL_MINUTES"] * 60
    log.info(f"Auto-sync mode: running every {CONFIG['SYNC_INTERVAL_MINUTES']} minutes")
    while True:
        try:
            sync_attendance(days=1)
        except Exception as e:
            log.error(f"Sync error: {e}")
        log.info(f"Next sync in {CONFIG['SYNC_INTERVAL_MINUTES']} minutes...")
        time.sleep(interval)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="SGI HRMS - eTimeTrackLite Sync Agent")
    parser.add_argument("--days", type=int, default=1, help="Number of days to sync (default: 1)")
    parser.add_argument("--csv", type=str, help="Path to CSV file exported from eTimeTrackLite")
    parser.add_argument("--auto", action="store_true", help="Run continuously at configured interval")
    parser.add_argument("--config", action="store_true", help="Show current configuration")
    args = parser.parse_args()

    if args.config:
        print("\nCurrent Configuration:")
        for k, v in CONFIG.items():
            if "PASSWORD" in k and v:
                print(f"  {k}: {'*' * len(v)}")
            else:
                print(f"  {k}: {v or '(not set)'}")
        print()
        sys.exit(0)

    if args.auto:
        auto_sync()
    else:
        success = sync_attendance(days=args.days, csv_file=args.csv)
        sys.exit(0 if success else 1)
