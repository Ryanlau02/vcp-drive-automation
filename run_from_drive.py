import json
import os
from pathlib import Path
import shutil
import subprocess
import sys

from google.oauth2 import service_account
from googleapiclient.discovery import build
from googleapiclient.http import MediaIoBaseDownload


def main():
    sa_json_str = os.environ.get("GDRIVE_SERVICE_ACCOUNT_JSON", "").strip()
    folder_id = os.environ.get("GDRIVE_FOLDER_ID", "").strip()

    if not sa_json_str or not folder_id:
        raise RuntimeError("Missing GDRIVE_SERVICE_ACCOUNT_JSON or GDRIVE_FOLDER_ID secret.")

    sa_info = json.loads(sa_json_str)
    drive_scope = "".join(["https://", "www.", "googleapis.com", "/auth/drive.readonly"])
    creds = service_account.Credentials.from_service_account_info(
        sa_info, scopes=[drive_scope]
    )
    drive_service = build("drive", "v3", credentials=creds)

    work_dir = Path("/tmp/vcp_work")
    work_dir.mkdir(parents=True, exist_ok=True)

    # 1. Find the latest VCP_stock_screener*.py in your Google Drive folder
    query = (
        f"'{folder_id}' in parents and trashed = false "
        "and name contains 'VCP_stock_screener' and name contains '.py'"
    )
    res = drive_service.files().list(
        q=query,
        fields="files(id, name, modifiedTime)",
        orderBy="modifiedTime desc",
        pageSize=10,
    ).execute()

    py_files = [f for f in res.get("files", []) if f["name"].endswith(".py")]
    if not py_files:
        raise FileNotFoundError(f"No VCP_stock_screener*.py found in Google Drive folder {folder_id}")

    target_py = py_files[0]
    local_script = work_dir / target_py["name"]
    print(f"Downloading latest screener from Google Drive: {target_py['name']} ({target_py['id']})")

    request = drive_service.files().get_media(fileId=target_py["id"])
    with open(local_script, "wb") as fh:
        downloader = MediaIoBaseDownload(fh, request)
        done = False
        while not done:
            _, done = downloader.next_chunk()

    # 2. Sanitize None values inside build_interactive_1col_html before running
    code_text = local_script.read_text(encoding="utf-8")
    if "def build_interactive_1col_html(" in code_text:
        helper = (
            "def build_interactive_1col_html(vcp_df, ohlcv_dict, out_path):\n"
            "    if hasattr(vcp_df, 'fillna'):\n"
            "        vcp_df = vcp_df.fillna(0)\n"
        )
        # Replace function signature cleanly to guarantee None values become 0
        lines = code_text.splitlines()
        new_lines = []
        for line in lines:
            if line.startswith("def build_interactive_1col_html("):
                new_lines.append(line)
                param_name = line.split("(")[1].split(",")[0].strip()
                new_lines.append(f"    if hasattr({param_name}, 'fillna'): {param_name} = {param_name}.fillna(0)")
                new_lines.append(f"    for _c in getattr({param_name}, 'columns', []):")
                new_lines.append(f"        {param_name}[_c] = {param_name}[_c].apply(lambda x: 0 if x is None else x)")
            else:
                new_lines.append(line)
        local_script.write_text("\n".join(new_lines), encoding="utf-8")

    # 3. Execute the downloaded screener script
    print(f"Running {local_script.name}...")
    subprocess.run([sys.executable, str(local_script)], cwd=str(work_dir), check=True)

    # 4. Copy generated Excel & HTML to repository root for GitHub Pages
    xlsx_files = sorted(work_dir.glob("vcp_screener_results_*.xlsx"), key=lambda p: p.stat().st_mtime, reverse=True)
    html_files = sorted(work_dir.glob("vcp_charts_*.html"), key=lambda p: p.stat().st_mtime, reverse=True)

    if not xlsx_files or not html_files:
        raise FileNotFoundError("Screener finished but no .xlsx or .html output file was found.")

    shutil.copy2(xlsx_files[0], Path("latest_results.xlsx"))
    print(f"Copied {xlsx_files[0].name} -> latest_results.xlsx")

    html_text = html_files[0].read_text(encoding="utf-8")
    download_banner = (
        '<div style="background:#161b22; border-bottom:1px solid #30363d; padding:10px 16px; '
        'display:flex; justify-content:space-between; align-items:center; font-family:sans-serif;">'
        '<span style="color:#c9d1d9; font-size:13px;">Auto-updated via GitHub Actions</span>'
        '<a href="latest_results.xlsx" download style="background:#238636; color:#ffffff; '
        'padding:6px 12px; border-radius:6px; text-decoration:none; font-weight:bold; font-size:13px;">'
        'Download Excel (.xlsx)</a></div>'
    )
    if "<body>" in html_text:
        html_text = html_text.replace("<body>", "<body>\n" + download_banner, 1)
    else:
        html_text = download_banner + "\n" + html_text

    Path("index.html").write_text(html_text, encoding="utf-8")
    print(f"Copied {html_files[0].name} -> index.html")


if __name__ == "__main__":
    main()
