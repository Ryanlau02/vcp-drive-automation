import glob
import io
import json
import os
from pathlib import Path
import subprocess
import sys

from google.oauth2 import service_account
from googleapiclient.discovery import build
from googleapiclient.http import MediaFileUpload, MediaIoBaseDownload

# --- Read credentials & folder ID from GitHub Actions Secrets ---
SA_JSON_STR = os.environ.get("GDRIVE_SERVICE_ACCOUNT_JSON", "").strip()
FOLDER_ID = os.environ.get("GDRIVE_FOLDER_ID", "").strip()
SCRIPT_NAME = os.environ.get("SCRIPT_NAME", "VCP_stock_screener-v19.py").strip()

if not SA_JSON_STR or not FOLDER_ID:
    raise RuntimeError("Missing GDRIVE_SERVICE_ACCOUNT_JSON or GDRIVE_FOLDER_ID environment variables.")

creds_info = json.loads(SA_JSON_STR)
creds = service_account.Credentials.from_service_account_info(
    creds_info,
    scopes=["https://www.googleapis.com/auth/drive"],
)
drive_service = build("drive", "v3", credentials=creds)


def find_script_in_folder(folder_id: str, target_name: str) -> dict:
    # 1. Try exact script name first
    q_exact = f"'{folder_id}' in parents and name = '{target_name}' and trashed = false"
    res = drive_service.files().list(
        q=q_exact,
        fields="files(id, name, modifiedTime)",
        orderBy="modifiedTime desc",
    ).execute()
    files = res.get("files", [])
    if files:
        return files[0]

    # 2. Fallback: find the most recently modified VCP_stock_screener*.py in that folder
    q_fallback = f"'{folder_id}' in parents and name contains 'VCP_stock_screener' and name contains '.py' and trashed = false"
    res_fb = drive_service.files().list(
        q=q_fallback,
        fields="files(id, name, modifiedTime)",
        orderBy="modifiedTime desc",
    ).execute()
    fb_files = res_fb.get("files", [])
    if fb_files:
        return fb_files[0]

    raise FileNotFoundError(f"Could not find {target_name} inside Google Drive folder {folder_id}.")


def download_file(file_id: str, dest_path: Path) -> None:
    request = drive_service.files().get_media(fileId=file_id)
    with io.FileIO(dest_path, "wb") as fh:
        downloader = MediaIoBaseDownload(fh, request)
        done = False
        while not done:
            _, done = downloader.next_chunk()


def upload_or_replace_file(local_path: Path, folder_id: str, mime_type: str) -> str:
    q = f"'{folder_id}' in parents and name = '{local_path.name}' and trashed = false"
    existing = drive_service.files().list(q=q, fields="files(id, name)").execute().get("files", [])

    media = MediaFileUpload(str(local_path), mimetype=mime_type, resumable=True)
    if existing:
        file_id = existing[0]["id"]
        updated = drive_service.files().update(fileId=file_id, media_body=media).execute()
        return updated["id"]
    else:
        meta = {"name": local_path.name, "parents": [folder_id]}
        created = drive_service.files().create(body=meta, media_body=media, fields="id").execute()
        return created["id"]


def main() -> None:
    work_dir = Path("drive_workspace")
    work_dir.mkdir(exist_ok=True)

    # 1. Download latest Python screener script from your Google Drive folder
    script_meta = find_script_in_folder(FOLDER_ID, SCRIPT_NAME)
    local_script = work_dir / script_meta["name"]
    print(f"Downloading {script_meta['name']} (modified {script_meta['modifiedTime']}) from Google Drive...")
    download_file(script_meta["id"], local_script)

    # 2. Run the downloaded script (outputs .xlsx and .html into work_dir via BASE_DIR = Path(__file__).resolve().parent)
    print(f"Executing {local_script.name}...")
    subprocess.run([sys.executable, str(local_script)], check=True)

    # 3. Upload newly generated Excel and HTML files back to Google Drive
    xlsx_files = sorted(glob.glob(str(work_dir / "vcp_screener_results_*.xlsx")))
    html_files = sorted(glob.glob(str(work_dir / "vcp_charts_*.html")))

    if not xlsx_files and not html_files:
        print("Warning: No output .xlsx or .html files were generated.")
        return

    for x_path_str in xlsx_files:
        x_path = Path(x_path_str)
        fid = upload_or_replace_file(
            x_path,
            FOLDER_ID,
            "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        )
        print(f"Uploaded Excel to Google Drive: {x_path.name} (ID: {fid})")

    for h_path_str in html_files:
        h_path = Path(h_path_str)
        fid = upload_or_replace_file(
            h_path,
            FOLDER_ID,
            "text/html",
        )
        print(f"Uploaded HTML chart report to Google Drive: {h_path.name} (ID: {fid})")


if __name__ == "__main__":
    main()
