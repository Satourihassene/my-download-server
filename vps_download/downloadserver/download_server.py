import os
import json
import glob
import re
import hashlib
from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse
from dotenv import load_dotenv

ENV_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), ".env")
load_dotenv(ENV_FILE)

DOWNLOAD_SERVER_PORT = int(os.getenv("DOWNLOAD_SERVER_PORT", "8003"))
RELEASES_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), os.getenv("RELEASES_DIR", "releases"))

app = FastAPI(title="Skills Connect Download & Update Server", version="2.2.0")

def compute_sha256(filepath: str) -> str:
    h = hashlib.sha256()
    with open(filepath, "rb") as f:
        while chunk := f.read(65536):
            h.update(chunk)
    return h.hexdigest().lower()

@app.get("/health")
def health_check():
    return {"status": "ok", "service": "downloadserver"}

@app.get("/api/releases/latest")
def get_latest_release():
    latest_json_path = os.path.join(RELEASES_DIR, "latest.json")
    target_filename = None
    target_version = "2.2.0"

    # 1. Check if latest.json exists and points to a valid release
    if os.path.exists(latest_json_path):
        try:
            with open(latest_json_path, "r", encoding="utf-8-sig") as f:
                data = json.load(f)
            candidate = data.get("filename")
            if candidate and os.path.isfile(os.path.join(RELEASES_DIR, candidate)):
                target_filename = candidate
                target_version = data.get("version", "2.2.0")
        except Exception as e:
            print(f"[DOWNLOAD NOTICE] Error parsing latest.json ({e}). Falling back to filesystem scan.")

    # 2. Filesystem scan fallback: pick newest SkillsConnect_v*.zip
    if not target_filename:
        zip_files = glob.glob(os.path.join(RELEASES_DIR, "SkillsConnect_v*.zip"))
        if zip_files:
            # Sort by modification time descending
            zip_files.sort(key=os.path.getmtime, reverse=True)
            newest_zip = zip_files[0]
            target_filename = os.path.basename(newest_zip)
            v_match = re.search(r"v(\d+\.\d+\.\d+)", target_filename)
            if v_match:
                target_version = v_match.group(1)

    if not target_filename:
        raise HTTPException(status_code=404, detail="No release package available.")

    filepath = os.path.join(RELEASES_DIR, target_filename)
    if not os.path.exists(filepath):
        raise HTTPException(status_code=404, detail="Release package file not found on disk.")

    sha256_hash = compute_sha256(filepath)
    size_bytes = os.path.getsize(filepath)

    return {
        "version": target_version,
        "filename": target_filename,
        "sha256": sha256_hash,
        "size_bytes": size_bytes,
        "download_url": f"/api/releases/download/{target_filename}"
    }

@app.get("/api/releases/download/{filename}")
def download_release(filename: str):
    # Path Traversal Prevention
    safe_releases_dir = os.path.abspath(RELEASES_DIR)
    target_path = os.path.abspath(os.path.join(safe_releases_dir, filename))

    if not target_path.startswith(safe_releases_dir) or not os.path.isfile(target_path):
        raise HTTPException(status_code=404, detail="File not found or access denied.")

    return FileResponse(
        path=target_path,
        filename=filename,
        media_type="application/zip"
    )

if __name__ == "__main__":
    import uvicorn
    print(f"Starting Download & Update Server on port {DOWNLOAD_SERVER_PORT}...")
    uvicorn.run(app, host="0.0.0.0", port=DOWNLOAD_SERVER_PORT)
