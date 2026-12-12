import hashlib
import json
import os
import pathlib
from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse

app = FastAPI(title="satlibskill Download Server", version="2.2.0")

BASE_DIR = pathlib.Path(__file__).resolve().parent
RELEASES_DIR = BASE_DIR / "releases"
ALLOWED_FILES = {"satlibskill_latest.zip", "satlibskill_v2.2.zip"}


def _load_manifest() -> dict:
    manifest_path = RELEASES_DIR / "latest.json"
    if manifest_path.exists():
        data = json.loads(manifest_path.read_text(encoding="utf-8"))
        if "sha256" in data and "size_bytes" in data:
            return data

    zip_path = RELEASES_DIR / "satlibskill_latest.zip"
    if not zip_path.exists():
        raise HTTPException(status_code=404, detail="Release package not found.")

    raw = zip_path.read_bytes()
    return {
        "app": "satlibskill",
        "version": "2.2.0",
        "filename": "satlibskill_latest.zip",
        "sha256": hashlib.sha256(raw).hexdigest(),
        "size_bytes": len(raw),
    }


@app.get("/health")
def health_check():
    return {"status": "ok", "service": "satlibskill-downloadserver"}


@app.get("/api/releases/latest")
def get_latest_release(request: Request):
    manifest = _load_manifest()
    base_url = os.getenv("DOWNLOAD_BASE_URL", "").strip().rstrip("/")
    if not base_url:
        base_url = str(request.base_url).rstrip("/")
        if (request.headers.get("x-forwarded-proto") == "https" or ".onrender.com" in base_url) and base_url.startswith("http://"):
            base_url = "https://" + base_url[len("http://"):]
    filename = manifest.get("filename", "satlibskill_latest.zip")
    existing_dl_url = str(manifest.get("download_url") or "").strip()
    if existing_dl_url.startswith("https://"):
        resolved_download_url = existing_dl_url
    else:
        resolved_download_url = f"{base_url}/downloads/{filename}"
    payload = {
        "app": manifest.get("app", "satlibskill"),
        "version": manifest.get("version", "2.4.0"),
        "critical": bool(manifest.get("critical", False)),
        "min_required_version": manifest.get("min_required_version", manifest.get("version", "2.4.0")),
        "filename": filename,
        "download_url": resolved_download_url,
        "sha256": manifest["sha256"],
        "size_bytes": manifest["size_bytes"],
    }
    if manifest.get("signature_alg") and manifest.get("ed25519_sig"):
        payload["signature_alg"] = manifest["signature_alg"]
        payload["ed25519_sig"] = manifest["ed25519_sig"]
    if manifest.get("agent_model"):
        payload["agent_model"] = manifest["agent_model"]
    if "agent_lora" in manifest:
        payload["agent_lora"] = manifest["agent_lora"]
    return payload


@app.get("/downloads/{filename}")
def download_release(filename: str):
    if filename not in ALLOWED_FILES or "/" in filename or "\\" in filename or ".." in filename:
        raise HTTPException(status_code=404, detail="Requested release file is not available.")
    target = (RELEASES_DIR / filename).resolve()
    if target.parent != RELEASES_DIR.resolve() or not target.is_file():
        raise HTTPException(status_code=404, detail="Release file missing on disk.")
    return FileResponse(path=str(target), media_type="application/zip", filename=filename)


if __name__ == "__main__":
    import uvicorn
    port = int(os.getenv("PORT", os.getenv("DOWNLOAD_SERVER_PORT", "8005")))
    uvicorn.run(app, host="0.0.0.0", port=port)
