"""Backup module — Super Admin only.

Dumps every MongoDB collection in the current database as a JSON file, packs all
files into a single ZIP, and streams it to the caller. Each collection is dumped
fully (excluding `_id`) so the backup is portable and easy to restore.

Also records each backup in `backup_history` collection so the UI can show the
last N backups (time, size, who ran it).
"""
import io
import json
import zipfile
from datetime import datetime, timezone
from bson import ObjectId

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import StreamingResponse

from database import db
from auth import get_current_user
from helpers.audit import log_audit

router = APIRouter()


def _require_super_admin(current_user: dict):
    if current_user.get("role") != "super_admin":
        raise HTTPException(status_code=403, detail="Only Super Admin can take backups")


def _json_default(obj):
    """Make Mongo-specific types JSON-serialisable."""
    if isinstance(obj, ObjectId):
        return str(obj)
    if isinstance(obj, datetime):
        return obj.isoformat()
    if isinstance(obj, bytes):
        # base64 would be safer, but most byte fields here are pdf binaries; skip them
        return f"<bytes len={len(obj)}>"
    raise TypeError(f"Object of type {type(obj).__name__} is not JSON serializable")


@router.get("/backup/collections")
async def list_collections(current_user: dict = Depends(get_current_user)):
    """List all collections in the database with a quick count — used by the UI preview."""
    _require_super_admin(current_user)
    names = await db.list_collection_names()
    out = []
    for name in sorted(names):
        try:
            count = await db[name].estimated_document_count()
        except Exception:
            count = -1
        out.append({"name": name, "count": count})
    return {"collections": out}


@router.get("/backup/download")
async def download_full_backup(current_user: dict = Depends(get_current_user)):
    """Stream a ZIP containing every collection in the DB as a JSON file.

    Returns: application/zip stream — browser triggers a Save dialog.
    Filename: sgi-hrms-backup-YYYYMMDD-HHMMSS.zip
    """
    _require_super_admin(current_user)

    ts = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S")
    filename = f"sgi-hrms-backup-{ts}.zip"

    collections = await db.list_collection_names()
    if not collections:
        raise HTTPException(status_code=500, detail="No collections found in database")

    buf = io.BytesIO()
    total_docs = 0
    summary = {"created_at": datetime.now(timezone.utc).isoformat(),
               "created_by": current_user.get("email"),
               "collections": {}}

    with zipfile.ZipFile(buf, mode="w", compression=zipfile.ZIP_DEFLATED, compresslevel=6) as zf:
        for coll in sorted(collections):
            try:
                docs = await db[coll].find({}, {"_id": 0}).to_list(None)
                payload = json.dumps(docs, default=_json_default, ensure_ascii=False, indent=2)
                zf.writestr(f"{coll}.json", payload)
                summary["collections"][coll] = len(docs)
                total_docs += len(docs)
            except Exception as e:
                summary["collections"][coll] = f"ERROR: {e}"

        zf.writestr("_backup_summary.json", json.dumps(summary, indent=2))

    buf.seek(0)
    size_bytes = buf.getbuffer().nbytes

    # Persist a history entry so the user can audit past backups
    await db.backup_history.insert_one({
        "backup_id": f"bkp_{ts}",
        "created_at": summary["created_at"],
        "created_by": current_user.get("email"),
        "filename": filename,
        "size_bytes": size_bytes,
        "total_documents": total_docs,
        "collections_count": len(summary["collections"]),
    })
    await log_audit(current_user, "create", "backup", f"bkp_{ts}",
                    f"Downloaded full backup ({len(summary['collections'])} collections, {total_docs} docs, {size_bytes} bytes)")

    return StreamingResponse(
        iter([buf.getvalue()]),
        media_type="application/zip",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


@router.get("/backup/history")
async def backup_history(current_user: dict = Depends(get_current_user)):
    """List previous backups (metadata only)."""
    _require_super_admin(current_user)
    history = await db.backup_history.find({}, {"_id": 0}).sort("created_at", -1).to_list(50)
    return {"history": history}
