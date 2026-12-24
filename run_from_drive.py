import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys

from google.oauth2 import service_account
from googleapiclient.discovery import build
from googleapiclient.http import MediaIoBaseDownload


def patch_html_builder(code_text: str) -> str:
    idx = code_text.find("def build_interactive_1col_html(")
    if idx == -1:
        return code_text

    helper = "def _sf(v):\n    return 0.0 if v is None else v\n\n"
    before = code_text[:idx]
    after = code_text[idx:]
    end_idx = after.find("\ndef ", 10)
    func_body = after if end_idx == -1 else after[:end_idx]
    rest = "" if end_idx == -1 else after[end_idx:]

    patched_body = re.sub(
        r"\{([^{}:]+):([^{}]+f)\}",
        r"{_sf(\1):\2}",
        func_body,
    )
    return before + helper + patched_body + rest


def fix_chart_scaling_and_gap(html_text: str) -> str:
    # 1. Prevent 0/null SMA200 values on early bars from dragging minPrice down to 0
    # Covers both Math.min/max and conditional checks (if (b.sma200 !== null) / if (v != null))
    html_text = re.sub(
        r"\b(b\.sma\d+|sma\d+)\s*!==\s*null\b",
        r"\1 !== null && \1 > 0",
        html_text,
    )
    html_text = re.sub(
        r"\b(b\.sma\d+|sma\d+)\s*!=\s*null\b",
        r"\1 != null && \1 > 0",
        html_text,
    )

    # 2. Tighten gap between price area and volume bars (expand price area to 78% height)
    for old_ratio in ["* 0.62", "* 0.64", "* 0.65", "* 0.66", "* 0.68", "* 0.70", "* 0.72"]:
        html_text = html_text.replace(old_ratio, "* 0.78")

    # 3. Also clamp minP so it can never drop below 85% of the lowest visible candle low
    html_text = re.sub(
        r"(const\s+pad\s*=\s*\(maxP\s*-\s*minP\)\s*\*\s*[0-9.]+;)",
        r"const _lows = visible.map(x => x.l).filter(v => v > 0); "
        r"if (_lows.length) { const _minL = Math.min(..._lows); if (minP < _minL * 0.85) minP = _minL; }\n      \1",
        html_text,
    )
    html_text = re.sub(
        r"(let\s+pad\s*=\s*\(maxPrice\s*-\s*minPrice\)\s*\*\s*[0-9.]+;)",
        r"const _lows = visible.map(x => x.l).filter(v => v > 0); "
        r"if (_lows.length) { const _minL = Math.min(..._lows); if (minPrice < _minL * 0.85) minPrice = _minL; }\n      \1",
        html_text,
    )
    return html_text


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

    # 2. Wrap float format expressions in build_interactive_1col_html against None
    code_text = local_script.read_text(encoding="utf-8")
    local_script.write_text(patch_html_builder(code_text), encoding="utf-8")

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

    # Sanitize invalid JSON tokens (NaN, Infinity) and prevent null .toFixed(2) crashes
    html_text = re.sub(r"\bNaN\b", "null", html_text)
    html_text = re.sub(r"-?\bInfinity\b", "null", html_text)
    html_text = html_text.replace(".toFixed(2)", "?.toFixed(2) ?? '0.00'")

    # Fix dynamic price Y-axis scaling on zoom and tighten gap above volume bars
    html_text = fix_chart_scaling_and_gap(html_text)

    # Cap mobile devicePixelRatio so Android Chrome renders all 12+ canvases smoothly
    html_text = html_text.replace(
        "window.devicePixelRatio || 1",
        "Math.min(window.devicePixelRatio || 1, 1.75)",
    )
    html_text = html_text.replace(
        "window.devicePixelRatio||1",
        "Math.min(window.devicePixelRatio || 1, 1.75)",
    )

    redraw_script = """
<script>
(function() {
  function refreshVisibleCanvases() {
    window.dispatchEvent(new Event('resize'));
  }
  window.addEventListener('load', function() {
    setTimeout(refreshVisibleCanvases, 300);
    setTimeout(refreshVisibleCanvases, 1000);
  });
  let scrollTimer = null;
  window.addEventListener('scroll', function() {
    clearTimeout(scrollTimer);
    scrollTimer = setTimeout(refreshVisibleCanvases, 120);
  }, { passive: true });
})();
</script>
"""
    if "</body>" in html_text:
        html_text = html_text.replace("</body>", redraw_script + "\n</body>", 1)
    else:
        html_text += redraw_script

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
