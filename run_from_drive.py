import io
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

from google.oauth2 import service_account
from googleapiclient.discovery import build
from googleapiclient.http import MediaIoBaseDownload


def find_latest_file(pattern: str) -> Path | None:
    matches = list(Path(".").glob(pattern))
    if not matches:
        matches = list(Path(".").rglob(pattern))
    if not matches:
        return None
    return max(matches, key=lambda p: p.stat().st_mtime)


def main():
    sa_json = os.environ["GDRIVE_SERVICE_ACCOUNT_JSON"]
    folder_id = os.environ["GDRIVE_FOLDER_ID"].strip()

    creds_info = json.loads(sa_json)
    creds = service_account.Credentials.from_service_account_info(
        creds_info,
        scopes=["https://www.googleapis.com/auth/drive.readonly"],
    )
    service = build("drive", "v3", credentials=creds)

    query = f"'{folder_id}' in parents and name contains '.py' and trashed = false"
    results = service.files().list(
        q=query,
        orderBy="modifiedTime desc",
        fields="files(id, name, modifiedTime)",
    ).execute()
    files = results.get("files", [])
    if not files:
        print("No .py file found in Google Drive folder.")
        sys.exit(1)

    latest = files[0]
    print(f"Downloading latest script: {latest['name']} ({latest['modifiedTime']})")

    request = service.files().get_media(fileId=latest["id"])
    local_script = Path("screener_drive.py")
    buf = io.BytesIO()
    downloader = MediaIoBaseDownload(buf, request)
    done = False
    while not done:
        _, done = downloader.next_chunk()

    local_script.write_bytes(buf.getvalue())

    print("Running screener (Excel + HTML dashboard)...")
    subprocess.run([sys.executable, str(local_script)], check=True)

    latest_xlsx = find_latest_file("vcp_screener_results_*.xlsx")
    if latest_xlsx:
        shutil.copy2(latest_xlsx, Path("latest_results.xlsx"))
        print(f"Copied {latest_xlsx} -> latest_results.xlsx")
    else:
        print("Warning: No Excel output file found.")

    latest_html = find_latest_file("vcp_dashboard_*.html")
    if latest_html:
        shutil.copy2(latest_html, Path("index.html"))
        print(f"Copied {latest_html} -> index.html")
    else:
        print("Error: No vcp_dashboard_*.html found. Check that the Drive script is v21_2.")
        sys.exit(1)


if __name__ == "__main__":
    main()
