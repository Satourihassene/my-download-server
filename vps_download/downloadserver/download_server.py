import hashlib
import json
import os
import pathlib
import time
import urllib.parse
import urllib.request
from fastapi import FastAPI, HTTPException, Request, Response
from fastapi.responses import FileResponse

app = FastAPI(title="satlibskill Download Server", version="3.1.8")

BASE_DIR = pathlib.Path(__file__).resolve().parent
RELEASES_DIR = BASE_DIR / "releases"
ALLOWED_FILES = {"satlibskill_latest.zip", "satlibskill_v2.2.zip"}
BASE_AGENT_REPO = "Satourihassene/base-agent"
BASE_AGENT_MANIFEST_URL = os.getenv(
    "BASE_AGENT_MANIFEST_URL",
    "https://raw.githubusercontent.com/Satourihassene/base-agent/main/releases/agent_latest.json",
).strip()
_ALLOWED_AGENT_HOSTS = {"raw.githubusercontent.com", "github.com"}
_AGENT_CACHE: dict = {"ts": 0.0, "data": None}


def _parse_semver(ver: str) -> tuple:
    parts = []
    for tok in str(ver or "").strip().lstrip("vV").split(".")[:3]:
        digits = "".join(ch for ch in tok if ch.isdigit())
        parts.append(int(digits) if digits else 0)
    while len(parts) < 3:
        parts.append(0)
    return tuple(parts)


def _is_allowed_agent_url(url: str) -> bool:
    try:
        p = urllib.parse.urlparse(str(url or "").strip())
    except Exception:
        return False
    return (
        p.scheme.lower() == "https"
        and p.username is None
        and p.password is None
        and (p.hostname or "").lower() in _ALLOWED_AGENT_HOSTS
    )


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
    payload["base_agent_repo"] = BASE_AGENT_REPO
    payload["agent_manifest_endpoint"] = "/api/agent/releases/latest"
    if manifest.get("agent_model"):
        payload["agent_model"] = manifest["agent_model"]
    if "agent_lora" in manifest:
        payload["agent_lora"] = manifest["agent_lora"]
    return payload


@app.get("/api/agent/releases/latest")
def get_agent_latest_release(response: Response):
    response.headers["Cache-Control"] = "no-store"
    now = time.time()
    agent_doc = None
    if isinstance(_AGENT_CACHE.get("data"), dict) and (now - float(_AGENT_CACHE.get("ts", 0.0))) < 60.0:
        agent_doc = _AGENT_CACHE["data"]

    if agent_doc is None and _is_allowed_agent_url(BASE_AGENT_MANIFEST_URL):
        try:
            req = urllib.request.Request(
                BASE_AGENT_MANIFEST_URL,
                headers={"User-Agent": "satlibskill-download-server/3.1.8", "Accept": "application/json"},
            )
            with urllib.request.urlopen(req, timeout=6.0) as resp:
                if resp.status == 200:
                    parsed = json.loads(resp.read().decode("utf-8"))
                    if isinstance(parsed, dict) and parsed.get("agent_version") and parsed.get("signature_ed25519"):
                        agent_doc = parsed
                        _AGENT_CACHE["ts"] = now
                        _AGENT_CACHE["data"] = parsed
        except Exception:
            agent_doc = None

    if agent_doc is None:
        fallback_path = RELEASES_DIR / "agent_latest.json"
        if fallback_path.exists():
            try:
                parsed = json.loads(fallback_path.read_text(encoding="utf-8"))
                if isinstance(parsed, dict) and parsed.get("agent_version") and parsed.get("signature_ed25519"):
                    agent_doc = parsed
            except Exception:
                agent_doc = None

    if agent_doc is None:
        raise HTTPException(status_code=503, detail="base-agent manifest temporarily unavailable.")

    # Golden Rule enforcement: Base version must satisfy min_required_base_version
    try:
        base_manifest = _load_manifest()
        base_ver = str(base_manifest.get("version") or "0.0.0")
        min_req_base = str(agent_doc.get("min_required_base_version") or "0.0.0")
        if _parse_semver(base_ver) < _parse_semver(min_req_base):
            raise HTTPException(
                status_code=426,
                detail=f"Base version {base_ver} is below min_required_base_version {min_req_base}.",
            )
    except HTTPException:
        raise
    except Exception:
        pass

    return agent_doc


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
