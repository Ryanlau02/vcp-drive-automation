import os
import io
import json
import shutil
import subprocess
import sys
from pathlib import Path

from google.oauth2 import service_account
from googleapiclient.discovery import build
from googleapiclient.http import MediaIoBaseDownload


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

    print("Running screener (Excel only)...")
    subprocess.run([sys.executable, str(local_script)], check=True)

    xlsx_files = sorted(Path(".").glob("vcp_screener_results_*.xlsx"), key=lambda p: p.stat().st_mtime, reverse=True)
    if xlsx_files:
        shutil.copy2(xlsx_files[0], Path("latest_results.xlsx"))
        print(f"Copied {xlsx_files[0].name} -> latest_results.xlsx")
    else:
        print("Warning: No Excel output file found.")


if __name__ == "__main__":
    main()
