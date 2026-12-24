import io
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
from google.oauth2 import service_account
from googleapiclient.discovery import build
from googleapiclient.http import MediaIoBaseDownload

SCOPES=["https://googleapis.com" + "/auth/drive.readonly"]


def get_drive_service():
    creds_json = os.environ.get("GDRIVE_SERVICE_ACCOUNT_JSON", "").strip()
    if not creds_json:
        raise RuntimeError("Missing GDRIVE_SERVICE_ACCOUNT_JSON secret.")
    info = json.loads(creds_json)
    creds = service_account.Credentials.from_service_account_info(info, scopes=SCOPES)
    return build("drive", "v3", credentials=creds)

def find_latest_screener_script(service, folder_id: str) -> dict:
    query = (
        f"'{folder_id}' in parents and trashed = false "
        "and name contains 'VCP_stock_screener' and name contains '.py'"
    )
    res = service.files().list(
        q=query,
        fields="files(id, name, modifiedTime)",
        orderBy="modifiedTime desc",
        pageSize=10,
    ).execute()
    files = res.get("files", [])
    if not files:
        raise FileNotFoundError(
            f"No VCP_stock_screener*.py file found in Drive folder {folder_id}."
        )
    return files[0]

def download_file(service, file_id: str, dest_path: Path):
    request = service.files().get_media(fileId=file_id)
    with open(dest_path, "wb") as fh:
        downloader = MediaIoBaseDownload(fh, request)
        done = False
        while not done:
            _, done = downloader.next_chunk()

def main():
    folder_id = os.environ.get("GDRIVE_FOLDER_ID", "").strip()
    if not folder_id:
        raise RuntimeError("Missing GDRIVE_FOLDER_ID secret.")

    work_dir = Path("work_run").resolve()
    if work_dir.exists():
        shutil.rmtree(work_dir)
    work_dir.mkdir(parents=True, exist_ok=True)

    service = get_drive_service()
    script_meta = find_latest_screener_script(service, folder_id)
    script_name = script_meta["name"]
    local_script = work_dir / script_name

    print(f"Downloading latest script from Drive: {script_name} (modified {script_meta['modifiedTime']})")
    download_file(service, script_meta["id"], local_script)

    print(f"Running {script_name}...")
    subprocess.run([sys.executable, str(local_script)], cwd=str(work_dir), check=True)

    xlsx_files = sorted(work_dir.glob("vcp_screener_results_*.xlsx"))
    html_files = sorted(work_dir.glob("vcp_charts_*.html"))

    if not xlsx_files:
        raise RuntimeError("Screener finished, but no Excel file was generated.")
    latest_xlsx = xlsx_files[-1]
    shutil.copy2(latest_xlsx, Path("latest_results.xlsx"))
    print(f"Copied {latest_xlsx.name} -> latest_results.xlsx")

    if html_files:
        latest_html = html_files[-1]
        html_text = latest_html.read_text(encoding="utf-8")
        download_banner = (
            '<div style="background:#161b22;border-bottom:1px solid #30363d;'
            'padding:10px 16px;text-align:center;font-family:sans-serif;">'
            '<a href="latest_results.xlsx" download '
            'style="display:inline-block;background:#238636;color:#ffffff;'
            'padding:8px 16px;border-radius:6px;text-decoration:none;'
            'font-weight:bold;font-size:14px;">'
            'Download Excel Results (latest_results.xlsx)</a></div>'
        )
        if "<body>" in html_text:
            html_text = html_text.replace("<body>", "<body>\n" + download_banner, 1)
        else:
            html_text = download_banner + "\n" + html_text
        Path("index.html").write_text(html_text, encoding="utf-8")
        print(f"Copied {latest_html.name} -> index.html (with Excel download button)")
    else:
        Path("index.html").write_text(
            "<html><body style='background:#0d1117;color:#c9d1d9;font-family:sans-serif;padding:24px;'>"
            "<h2>No VCP matches today</h2>"
            "<p><a href='latest_results.xlsx' style='color:#58a6ff;'>Download Excel Results</a></p>"
            "</body></html>",
            encoding="utf-8",
        )
        print("No HTML chart file generated; wrote fallback index.html")

if __name__ == "__main__":
    main()
