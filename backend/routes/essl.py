from fastapi import APIRouter, HTTPException, Depends, UploadFile, File, Request, Response
from pydantic import BaseModel
from typing import List, Optional
from datetime import datetime, timezone
import uuid
import csv
import io
import logging

from database import db
from auth import get_current_user, require_permission
from helpers.audit import log_audit

logger = logging.getLogger(__name__)
router = APIRouter()


# ==================== MODELS ====================

class ESSLDeviceCreate(BaseModel):
    name: str
    ip_address: str
    port: int = 4370
    entity_id: str
    location: Optional[str] = None
    serial_number: Optional[str] = None
    protocol: Optional[str] = "zk"  # "zk" or "iclock_push"

class ESSLDeviceUpdate(BaseModel):
    name: Optional[str] = None
    ip_address: Optional[str] = None
    port: Optional[int] = None
    location: Optional[str] = None
    is_active: Optional[bool] = None

class EmployeeMappingCreate(BaseModel):
    device_id: str
    essl_user_id: str
    essl_user_name: Optional[str] = None
    employee_id: str

class EmployeeMappingBulk(BaseModel):
    device_id: str
    mappings: List[dict]  # [{essl_user_id, employee_id, essl_user_name?}]

class PunchRecord(BaseModel):
    essl_user_id: str
    timestamp: str  # ISO format or "YYYY-MM-DD HH:MM:SS"
    punch_type: Optional[int] = None  # 0=check-in, 1=check-out, or None

class PushAttendanceData(BaseModel):
    device_id: str
    records: List[PunchRecord]

class CSVSyncRequest(BaseModel):
    device_id: str


# ==================== DEVICE MANAGEMENT ====================

@router.get("/essl/devices")
async def get_essl_devices(entity_id: Optional[str] = None, current_user: dict = Depends(get_current_user)):
    """Get all ESSL devices, optionally filtered by entity."""
    if current_user.get("role") not in ("super_admin", "admin", "hr"):
        raise HTTPException(status_code=403, detail="Only HR/Admin can manage ESSL devices")
    query = {}
    if entity_id:
        query["entity_id"] = entity_id
    elif current_user.get("entity_id") and current_user.get("role") != "super_admin":
        query["entity_id"] = current_user["entity_id"]
    devices = await db.essl_devices.find(query, {"_id": 0}).to_list(100)
    return devices


@router.post("/essl/devices")
async def create_essl_device(data: ESSLDeviceCreate, current_user: dict = Depends(get_current_user)):
    """Register a new ESSL biometric device."""
    if current_user.get("role") not in ("super_admin", "admin", "hr"):
        raise HTTPException(status_code=403, detail="Only HR/Admin can manage ESSL devices")
    device = {
        "device_id": f"essl_{uuid.uuid4().hex[:8]}",
        "name": data.name,
        "ip_address": data.ip_address,
        "port": data.port,
        "entity_id": data.entity_id,
        "location": data.location or "",
        "serial_number": data.serial_number or "",
        "protocol": data.protocol or "zk",
        "is_active": True,
        "last_sync": None,
        "total_synced": 0,
        "created_at": datetime.now(timezone.utc).isoformat(),
        "created_by": current_user["user_id"],
    }
    await db.essl_devices.insert_one(device)
    device.pop("_id", None)
    await log_audit(current_user, "create", "essl_device", device["device_id"], f"Registered ESSL device: {data.name} ({data.ip_address})")
    return device


@router.put("/essl/devices/{device_id}")
async def update_essl_device(device_id: str, data: ESSLDeviceUpdate, current_user: dict = Depends(get_current_user)):
    """Update an ESSL device configuration."""
    if current_user.get("role") not in ("super_admin", "admin", "hr"):
        raise HTTPException(status_code=403, detail="Only HR/Admin can manage ESSL devices")
    update = {k: v for k, v in data.model_dump().items() if v is not None}
    if not update:
        raise HTTPException(status_code=400, detail="No fields to update")
    result = await db.essl_devices.update_one({"device_id": device_id}, {"$set": update})
    if result.matched_count == 0:
        raise HTTPException(status_code=404, detail="Device not found")
    device = await db.essl_devices.find_one({"device_id": device_id}, {"_id": 0})
    return device


@router.delete("/essl/devices/{device_id}")
async def delete_essl_device(device_id: str, current_user: dict = Depends(get_current_user)):
    """Remove an ESSL device."""
    if current_user.get("role") not in ("super_admin", "admin", "hr"):
        raise HTTPException(status_code=403, detail="Only HR/Admin can manage ESSL devices")
    result = await db.essl_devices.delete_one({"device_id": device_id})
    if result.deleted_count == 0:
        raise HTTPException(status_code=404, detail="Device not found")
    await db.essl_employee_map.delete_many({"device_id": device_id})
    await log_audit(current_user, "delete", "essl_device", device_id, f"Removed ESSL device: {device_id}")
    return {"message": "Device and its mappings deleted"}


@router.post("/essl/devices/{device_id}/test")
async def test_device_connection(device_id: str, current_user: dict = Depends(get_current_user)):
    """Test connection to an ESSL device using pyzk."""
    if current_user.get("role") not in ("super_admin", "admin", "hr"):
        raise HTTPException(status_code=403, detail="Only HR/Admin can manage ESSL devices")
    device = await db.essl_devices.find_one({"device_id": device_id}, {"_id": 0})
    if not device:
        raise HTTPException(status_code=404, detail="Device not found")
    try:
        from zk import ZK
        zk = ZK(device["ip_address"], port=device["port"], timeout=5)
        conn = zk.connect()
        fw = conn.get_firmware_version()
        serial = conn.get_serialnumber()
        user_count = len(conn.get_users())
        conn.disconnect()
        await db.essl_devices.update_one({"device_id": device_id}, {"$set": {"last_test": datetime.now(timezone.utc).isoformat(), "status": "online"}})
        return {"status": "connected", "firmware": fw, "serial": serial, "enrolled_users": user_count}
    except Exception as e:
        await db.essl_devices.update_one({"device_id": device_id}, {"$set": {"status": "offline"}})
        return {"status": "failed", "error": str(e), "hint": "Ensure the device is on the same network as the server and the IP/port are correct."}


# ==================== EMPLOYEE MAPPING ====================

@router.get("/essl/mappings")
async def get_employee_mappings(device_id: Optional[str] = None, current_user: dict = Depends(get_current_user)):
    """Get all ESSL user to HRMS employee mappings."""
    if current_user.get("role") not in ("super_admin", "admin", "hr"):
        raise HTTPException(status_code=403, detail="Only HR/Admin can manage mappings")
    query = {}
    if device_id:
        query["device_id"] = device_id
    mappings = await db.essl_employee_map.find(query, {"_id": 0}).to_list(5000)
    return mappings


@router.post("/essl/mappings")
async def create_employee_mapping(data: EmployeeMappingCreate, current_user: dict = Depends(get_current_user)):
    """Map an ESSL device user to an HRMS employee."""
    if current_user.get("role") not in ("super_admin", "admin", "hr"):
        raise HTTPException(status_code=403, detail="Only HR/Admin can manage mappings")
    # Validate employee exists
    emp = await db.employees.find_one({"employee_id": data.employee_id}, {"_id": 0})
    if not emp:
        raise HTTPException(status_code=404, detail="Employee not found in HRMS")
    # Check duplicate
    existing = await db.essl_employee_map.find_one({"device_id": data.device_id, "essl_user_id": data.essl_user_id}, {"_id": 0})
    if existing:
        raise HTTPException(status_code=400, detail="This ESSL user ID is already mapped on this device")
    mapping = {
        "map_id": f"map_{uuid.uuid4().hex[:8]}",
        "device_id": data.device_id,
        "essl_user_id": data.essl_user_id,
        "essl_user_name": data.essl_user_name or "",
        "employee_id": data.employee_id,
        "employee_name": f"{emp.get('first_name', '')} {emp.get('last_name', '')}".strip(),
        "created_at": datetime.now(timezone.utc).isoformat(),
    }
    await db.essl_employee_map.insert_one(mapping)
    mapping.pop("_id", None)
    return mapping


@router.post("/essl/mappings/bulk")
async def bulk_create_mappings(data: EmployeeMappingBulk, current_user: dict = Depends(get_current_user)):
    """Bulk map ESSL users to HRMS employees."""
    if current_user.get("role") not in ("super_admin", "admin", "hr"):
        raise HTTPException(status_code=403, detail="Only HR/Admin can manage mappings")
    results = {"created": 0, "skipped": 0, "errors": []}
    for m in data.mappings:
        essl_uid = str(m.get("essl_user_id", "")).strip()
        emp_id = str(m.get("employee_id", "")).strip()
        if not essl_uid or not emp_id:
            results["errors"].append("Missing essl_user_id or employee_id")
            continue
        emp = await db.employees.find_one({"employee_id": emp_id}, {"_id": 0})
        if not emp:
            results["errors"].append(f"Employee {emp_id} not found")
            continue
        existing = await db.essl_employee_map.find_one({"device_id": data.device_id, "essl_user_id": essl_uid}, {"_id": 0})
        if existing:
            results["skipped"] += 1
            continue
        mapping = {
            "map_id": f"map_{uuid.uuid4().hex[:8]}",
            "device_id": data.device_id,
            "essl_user_id": essl_uid,
            "essl_user_name": m.get("essl_user_name", ""),
            "employee_id": emp_id,
            "employee_name": f"{emp.get('first_name', '')} {emp.get('last_name', '')}".strip(),
            "created_at": datetime.now(timezone.utc).isoformat(),
        }
        await db.essl_employee_map.insert_one(mapping)
        results["created"] += 1
    return results


@router.delete("/essl/mappings/{map_id}")
async def delete_mapping(map_id: str, current_user: dict = Depends(get_current_user)):
    """Remove an employee mapping."""
    if current_user.get("role") not in ("super_admin", "admin", "hr"):
        raise HTTPException(status_code=403, detail="Only HR/Admin can manage mappings")
    result = await db.essl_employee_map.delete_one({"map_id": map_id})
    if result.deleted_count == 0:
        raise HTTPException(status_code=404, detail="Mapping not found")
    return {"message": "Mapping deleted"}


# ==================== FETCH DEVICE USERS (for mapping UI) ====================

@router.get("/essl/devices/{device_id}/users")
async def fetch_device_users(device_id: str, current_user: dict = Depends(get_current_user)):
    """Fetch enrolled users from the ESSL device (requires network access)."""
    if current_user.get("role") not in ("super_admin", "admin", "hr"):
        raise HTTPException(status_code=403, detail="Only HR/Admin can manage ESSL devices")
    device = await db.essl_devices.find_one({"device_id": device_id}, {"_id": 0})
    if not device:
        raise HTTPException(status_code=404, detail="Device not found")
    try:
        from zk import ZK
        zk = ZK(device["ip_address"], port=device["port"], timeout=5)
        conn = zk.connect()
        conn.disable_device()
        users = conn.get_users()
        conn.enable_device()
        conn.disconnect()
        user_list = [{"uid": u.uid, "user_id": str(u.user_id), "name": u.name, "privilege": u.privilege} for u in users]
        return {"device_id": device_id, "users": user_list, "count": len(user_list)}
    except Exception as e:
        return {"device_id": device_id, "users": [], "count": 0, "error": str(e),
                "hint": "Device not reachable. Use manual mapping or CSV upload instead."}


# ==================== SYNC ATTENDANCE FROM DEVICE ====================

async def _process_punch_records(device_id: str, raw_records: list, current_user: dict):
    """Process raw punch records: group by employee+date, compute first-in/last-out, create attendance."""
    # Get mappings for this device
    mappings = await db.essl_employee_map.find({"device_id": device_id}, {"_id": 0}).to_list(5000)
    essl_to_emp = {m["essl_user_id"]: m for m in mappings}

    # Group punches by (employee_id, date)
    from collections import defaultdict
    punch_groups = defaultdict(list)
    unmapped_users = set()

    for rec in raw_records:
        essl_uid = str(rec.get("essl_user_id", "")).strip()
        ts_str = rec.get("timestamp", "")
        if not essl_uid or not ts_str:
            continue
        mapping = essl_to_emp.get(essl_uid)
        if not mapping:
            unmapped_users.add(essl_uid)
            continue
        try:
            if isinstance(ts_str, datetime):
                ts = ts_str
            else:
                # Try common formats
                for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%dT%H:%M:%S", "%d/%m/%Y %H:%M:%S", "%d-%m-%Y %H:%M:%S", "%Y-%m-%d %H:%M"):
                    try:
                        ts = datetime.strptime(ts_str, fmt)
                        break
                    except ValueError:
                        continue
                else:
                    continue
            date_str = ts.strftime("%Y-%m-%d")
            time_str = ts.strftime("%H:%M:%S")
            punch_groups[(mapping["employee_id"], date_str)].append(time_str)
        except Exception:
            continue

    # Get device entity_id
    device = await db.essl_devices.find_one({"device_id": device_id}, {"_id": 0})
    entity_id = device.get("entity_id", "") if device else ""

    # Get geofence config for late marking
    geofence = await db.geofence_configs.find_one({"entity_id": entity_id}, {"_id": 0})
    work_start = "09:00"
    grace_min = 10
    if geofence and geofence.get("enabled"):
        work_start = geofence.get("work_start_time", "09:00")
        grace_min = geofence.get("grace_period", 10)

    results = {"created": 0, "updated": 0, "skipped": 0, "unmapped_users": list(unmapped_users), "errors": []}

    for (emp_id, date_str), times in punch_groups.items():
        times.sort()
        first_in = times[0]
        last_out = times[-1] if len(times) > 1 else None

        # Calculate work hours
        work_hours = 0
        if first_in and last_out and first_in != last_out:
            try:
                ci = datetime.strptime(first_in, "%H:%M:%S")
                co = datetime.strptime(last_out, "%H:%M:%S")
                work_hours = round((co - ci).seconds / 3600, 2)
            except Exception:
                pass

        # Late marking
        late = False
        try:
            from datetime import timedelta as td
            start_dt = datetime.strptime(work_start, "%H:%M")
            grace_dt = start_dt + td(minutes=grace_min)
            checkin_dt = datetime.strptime(first_in[:5], "%H:%M")
            if checkin_dt > grace_dt:
                late = True
        except Exception:
            pass

        # Determine status
        status = "present"
        if work_hours > 0 and work_hours < 4:
            status = "half_day"

        # Overtime (beyond 8 hours)
        overtime = round(max(0, work_hours - 8), 2) if work_hours > 8 else 0

        # Check existing attendance
        existing = await db.attendance.find_one({"employee_id": emp_id, "date": date_str}, {"_id": 0})
        if existing:
            # Update if ESSL data has more info
            update_fields = {
                "check_in": first_in,
                "attendance_type": "essl_biometric",
                "marked_by": current_user.get("user_id", "system"),
                "essl_punch_count": len(times),
                "essl_all_punches": times,
                "overtime_hours": overtime,
            }
            if last_out:
                update_fields["check_out"] = last_out
                update_fields["work_hours"] = work_hours
                update_fields["status"] = status
            update_fields["late_mark"] = late
            await db.attendance.update_one({"attendance_id": existing["attendance_id"]}, {"$set": update_fields})
            results["updated"] += 1
        else:
            # Create new attendance
            att_id = f"att_{uuid.uuid4().hex[:10]}"
            att_record = {
                "attendance_id": att_id,
                "employee_id": emp_id,
                "entity_id": entity_id,
                "date": date_str,
                "check_in": first_in,
                "check_out": last_out,
                "status": status,
                "attendance_type": "essl_biometric",
                "late_mark": late,
                "work_hours": work_hours,
                "overtime_hours": overtime,
                "essl_punch_count": len(times),
                "essl_all_punches": times,
                "marked_by": current_user.get("user_id", "system"),
                "remarks": f"Synced from ESSL device {device_id}",
                "created_at": datetime.now(timezone.utc).isoformat(),
            }
            await db.attendance.insert_one(att_record)
            results["created"] += 1

    # Update device sync stats
    await db.essl_devices.update_one(
        {"device_id": device_id},
        {"$set": {"last_sync": datetime.now(timezone.utc).isoformat()},
         "$inc": {"total_synced": results["created"] + results["updated"]}}
    )

    # Log sync
    sync_log = {
        "sync_id": f"sync_{uuid.uuid4().hex[:8]}",
        "device_id": device_id,
        "entity_id": entity_id,
        "synced_by": current_user.get("user_id", "system"),
        "synced_at": datetime.now(timezone.utc).isoformat(),
        "raw_records": len(raw_records),
        "created": results["created"],
        "updated": results["updated"],
        "unmapped": len(results["unmapped_users"]),
        "errors": len(results["errors"]),
    }
    await db.essl_sync_logs.insert_one(sync_log)

    return results


@router.post("/essl/devices/{device_id}/sync")
async def sync_from_device(device_id: str, current_user: dict = Depends(get_current_user)):
    """Pull attendance logs directly from ESSL device and process them."""
    if current_user.get("role") not in ("super_admin", "admin", "hr"):
        raise HTTPException(status_code=403, detail="Only HR/Admin can sync")
    device = await db.essl_devices.find_one({"device_id": device_id}, {"_id": 0})
    if not device:
        raise HTTPException(status_code=404, detail="Device not found")
    try:
        from zk import ZK
        zk = ZK(device["ip_address"], port=device["port"], timeout=10)
        conn = zk.connect()
        conn.disable_device()
        attendances = conn.get_attendance()
        conn.enable_device()
        conn.disconnect()

        raw_records = []
        for att in attendances:
            raw_records.append({
                "essl_user_id": str(att.user_id),
                "timestamp": att.timestamp.strftime("%Y-%m-%d %H:%M:%S") if hasattr(att.timestamp, 'strftime') else str(att.timestamp),
                "punch_type": att.punch if hasattr(att, 'punch') else None,
            })

        results = await _process_punch_records(device_id, raw_records, current_user)
        results["source"] = "direct_device"
        results["total_raw_punches"] = len(raw_records)
        await log_audit(current_user, "essl_sync", "attendance", device_id, f"Synced {len(raw_records)} punches from device")
        return results
    except Exception as e:
        return {"status": "failed", "error": str(e),
                "hint": "Device not reachable from server. Use 'Push Data' or 'CSV Upload' instead."}


# ==================== PUSH API (for local sync agent) ====================

@router.post("/essl/push-attendance")
async def push_attendance_data(data: PushAttendanceData, current_user: dict = Depends(get_current_user)):
    """Receive attendance data pushed from a local agent or external system."""
    if current_user.get("role") not in ("super_admin", "admin", "hr"):
        raise HTTPException(status_code=403, detail="Only HR/Admin can push data")
    device = await db.essl_devices.find_one({"device_id": data.device_id}, {"_id": 0})
    if not device:
        raise HTTPException(status_code=404, detail="Device not found")
    raw_records = [{"essl_user_id": r.essl_user_id, "timestamp": r.timestamp, "punch_type": r.punch_type} for r in data.records]
    results = await _process_punch_records(data.device_id, raw_records, current_user)
    results["source"] = "push_api"
    results["total_raw_punches"] = len(raw_records)
    await log_audit(current_user, "essl_push", "attendance", data.device_id, f"Pushed {len(raw_records)} records")
    return results


# ==================== CSV UPLOAD ====================

@router.post("/essl/upload-csv/{device_id}")
async def upload_csv_attendance(device_id: str, file: UploadFile = File(...), current_user: dict = Depends(get_current_user)):
    """Upload attendance CSV exported from ESSL software (eTimeTrackLite, eSSL format)."""
    if current_user.get("role") not in ("super_admin", "admin", "hr"):
        raise HTTPException(status_code=403, detail="Only HR/Admin can upload")
    device = await db.essl_devices.find_one({"device_id": device_id}, {"_id": 0})
    if not device:
        raise HTTPException(status_code=404, detail="Device not found")

    content = await file.read()
    text = content.decode("utf-8", errors="ignore")
    reader = csv.reader(io.StringIO(text))

    raw_records = []
    header = None
    for row in reader:
        if not header:
            header = [h.strip().lower() for h in row]
            continue
        if len(row) < 2:
            continue
        record = {}
        for i, val in enumerate(row):
            if i < len(header):
                record[header[i]] = val.strip()

        # Detect columns: common ESSL CSV formats
        essl_uid = record.get("user id") or record.get("userid") or record.get("enrollment no") or record.get("enrollno") or record.get("emp id") or record.get("empid") or record.get("id") or ""
        timestamp = record.get("date time") or record.get("datetime") or record.get("punch time") or record.get("punchtime") or record.get("timestamp") or record.get("time") or ""
        # Some formats have separate date and time columns
        if not timestamp:
            date_val = record.get("date") or record.get("att date") or ""
            time_val = record.get("time") or record.get("att time") or record.get("punch time") or ""
            if date_val and time_val:
                timestamp = f"{date_val} {time_val}"

        if essl_uid and timestamp:
            raw_records.append({"essl_user_id": str(essl_uid).strip(), "timestamp": timestamp})

    if not raw_records:
        raise HTTPException(status_code=400, detail="No valid records found in CSV. Expected columns: User ID/Enrollment No + Date Time/Timestamp")

    results = await _process_punch_records(device_id, raw_records, current_user)
    results["source"] = "csv_upload"
    results["total_raw_punches"] = len(raw_records)
    results["filename"] = file.filename
    await log_audit(current_user, "essl_csv_upload", "attendance", device_id, f"Uploaded CSV with {len(raw_records)} records")
    return results


# ==================== SYNC LOGS ====================

@router.get("/essl/sync-logs")
async def get_sync_logs(device_id: Optional[str] = None, current_user: dict = Depends(get_current_user)):
    """Get ESSL sync history."""
    if current_user.get("role") not in ("super_admin", "admin", "hr"):
        raise HTTPException(status_code=403, detail="Only HR/Admin can view sync logs")
    query = {}
    if device_id:
        query["device_id"] = device_id
    logs = await db.essl_sync_logs.find(query, {"_id": 0}).sort("synced_at", -1).to_list(100)
    return logs


# ==================== DOWNLOAD SYNC AGENT ====================

@router.get("/essl/download-sync-agent")
async def download_sync_agent(current_user: dict = Depends(get_current_user)):
    """Download the local sync agent Python script."""
    if current_user.get("role") not in ("super_admin", "admin", "hr"):
        raise HTTPException(status_code=403, detail="Only HR/Admin can download")
    import os
    script_path = os.path.join(os.path.dirname(os.path.dirname(__file__)), "static", "sgi_essl_sync_agent.py")
    if not os.path.exists(script_path):
        raise HTTPException(status_code=404, detail="Sync agent script not found")
    from fastapi.responses import FileResponse
    return FileResponse(script_path, media_type="text/x-python", filename="sgi_essl_sync_agent.py")


# ==================== ICLOCK PUSH PROTOCOL (No Auth - Device pushes data) ====================
# ESSL/ZKTeco devices use this protocol to PUSH attendance data to the server.
# The device is configured with our server URL and pushes data automatically.

@router.get("/iclock/cdata")
async def iclock_cdata_get(request: Request, SN: str = "", options: str = ""):
    """ICLOCK handshake - device registers itself and gets push options."""
    if not SN:
        return Response(content="ERROR: No SN", media_type="text/plain")

    logger.info(f"ICLOCK handshake from device SN={SN}, IP={request.client.host}")

    # Find or auto-register device by serial number
    device = await db.essl_devices.find_one({"serial_number": SN}, {"_id": 0})
    if not device:
        # Auto-register unknown device
        device = {
            "device_id": f"essl_{uuid.uuid4().hex[:8]}",
            "name": f"Auto-registered ({SN})",
            "ip_address": request.client.host if request.client else "unknown",
            "port": 0,
            "serial_number": SN,
            "entity_id": "",
            "location": "",
            "is_active": True,
            "last_sync": None,
            "total_synced": 0,
            "protocol": "iclock_push",
            "created_at": datetime.now(timezone.utc).isoformat(),
            "created_by": "auto",
        }
        await db.essl_devices.insert_one(device)
        device.pop("_id", None)
        logger.info(f"Auto-registered new ESSL device: SN={SN}")

    # Update last seen
    await db.essl_devices.update_one(
        {"serial_number": SN},
        {"$set": {"last_seen": datetime.now(timezone.utc).isoformat(), "status": "online", "ip_address": request.client.host if request.client else device.get("ip_address", "")}}
    )

    # Respond with PUSH OPTIONS that tell the device how to push data
    stamp = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S")
    push_options = (
        f"GET OPTION FROM: {SN}\r\n"
        f"ATTLOGStamp={stamp}\r\n"
        f"OPERLOGStamp={stamp}\r\n"
        f"ATTPHOTOStamp=None\r\n"
        f"ErrorDelay=30\r\n"
        f"Delay=10\r\n"
        f"TransTimes=00:00;14:05\r\n"
        f"TransInterval=1\r\n"
        f"TransFlag=TransData AttLog\tOpLog\r\n"
        f"Realtime=1\r\n"
        f"Encrypt=0\r\n"
        f"ServerVer=2.4.1\r\n"
        f"PushProtVer=2.4.1\r\n"
    )

    return Response(content=push_options, media_type="text/plain")


@router.post("/iclock/cdata")
async def iclock_cdata_post(request: Request, SN: str = "", table: str = "", Stamp: str = ""):
    """ICLOCK data receiver - device pushes attendance (ATTLOG), user (OPERLOG), etc."""
    raw_body = await request.body()
    body_text = raw_body.decode("utf-8", errors="ignore").strip()

    logger.info(f"ICLOCK POST from SN={SN}, table={table}, Stamp={Stamp}, body_length={len(body_text)}")

    if not SN:
        return Response(content="OK", media_type="text/plain")

    # Find device by serial number
    device = await db.essl_devices.find_one({"serial_number": SN}, {"_id": 0})
    if not device:
        # Auto-register
        device = {
            "device_id": f"essl_{uuid.uuid4().hex[:8]}",
            "name": f"Auto ({SN})",
            "ip_address": request.client.host if request.client else "unknown",
            "port": 0,
            "serial_number": SN,
            "entity_id": "",
            "location": "",
            "is_active": True,
            "last_sync": None,
            "total_synced": 0,
            "protocol": "iclock_push",
            "created_at": datetime.now(timezone.utc).isoformat(),
            "created_by": "auto",
        }
        await db.essl_devices.insert_one(device)
        device.pop("_id", None)

    device_id = device["device_id"]

    if table.upper() == "ATTLOG" and body_text:
        # Parse ATTLOG: each line is tab-separated: PIN\tDateTime\tStatus\tVerify\tWorkCode\t...
        raw_records = []
        lines = body_text.strip().split("\n")
        for line in lines:
            line = line.strip()
            if not line:
                continue
            parts = line.split("\t")
            if len(parts) >= 2:
                essl_uid = parts[0].strip()
                timestamp = parts[1].strip()
                punch_status = parts[2].strip() if len(parts) > 2 else "0"
                raw_records.append({
                    "essl_user_id": essl_uid,
                    "timestamp": timestamp,
                    "punch_type": int(punch_status) if punch_status.isdigit() else 0,
                })

        if raw_records:
            # Process using existing sync engine
            system_user = {"user_id": "iclock_push", "role": "system"}
            results = await _process_punch_records(device_id, raw_records, system_user)
            logger.info(f"ICLOCK ATTLOG processed: {len(raw_records)} punches -> created={results['created']}, updated={results['updated']}, unmapped={len(results.get('unmapped_users', []))}")

        # Store raw log for debugging
        await db.essl_raw_logs.insert_one({
            "log_id": f"raw_{uuid.uuid4().hex[:8]}",
            "device_id": device_id,
            "serial_number": SN,
            "table": table,
            "raw_data": body_text,
            "records_count": len(raw_records) if raw_records else 0,
            "received_at": datetime.now(timezone.utc).isoformat(),
        })

    elif table.upper() == "OPERLOG" and body_text:
        # Store user/fingerprint data for reference
        await db.essl_raw_logs.insert_one({
            "log_id": f"raw_{uuid.uuid4().hex[:8]}",
            "device_id": device_id,
            "serial_number": SN,
            "table": "OPERLOG",
            "raw_data": body_text,
            "received_at": datetime.now(timezone.utc).isoformat(),
        })

        # Parse USER data to help with mapping
        lines = body_text.strip().split("\n")
        for line in lines:
            if line.startswith("USER"):
                # Parse: USER PIN=123\tName=John\tPri=0\tPasswd=\tCard=\tGrp=0\tTZ=...
                user_data = {}
                parts = line.split("\t")
                for part in parts:
                    if "=" in part:
                        key, val = part.split("=", 1)
                        key = key.strip().replace("USER ", "")
                        user_data[key.lower()] = val.strip()
                if user_data.get("pin"):
                    await db.essl_device_users.update_one(
                        {"device_id": device_id, "pin": user_data["pin"]},
                        {"$set": {
                            "pin": user_data["pin"],
                            "name": user_data.get("name", ""),
                            "device_id": device_id,
                            "serial_number": SN,
                            "updated_at": datetime.now(timezone.utc).isoformat(),
                        }},
                        upsert=True
                    )

    # Update device last sync
    await db.essl_devices.update_one(
        {"serial_number": SN},
        {"$set": {"last_sync": datetime.now(timezone.utc).isoformat(), "status": "online"}}
    )

    return Response(content="OK", media_type="text/plain")


@router.get("/iclock/getrequest")
async def iclock_getrequest(SN: str = ""):
    """ICLOCK - device polls for pending commands."""
    if not SN:
        return Response(content="OK", media_type="text/plain")

    # Update last seen
    await db.essl_devices.update_one(
        {"serial_number": SN},
        {"$set": {"last_seen": datetime.now(timezone.utc).isoformat(), "status": "online"}}
    )

    # Check for pending commands
    cmd = await db.essl_commands.find_one({"serial_number": SN, "status": "pending"}, {"_id": 0})
    if cmd:
        await db.essl_commands.update_one({"cmd_id": cmd["cmd_id"]}, {"$set": {"status": "sent"}})
        return Response(content=f"C:{cmd['cmd_id']}:{cmd['command']}", media_type="text/plain")

    return Response(content="OK", media_type="text/plain")


@router.post("/iclock/devicecmd")
async def iclock_devicecmd(request: Request, SN: str = ""):
    """ICLOCK - device confirms command execution."""
    raw = await request.body()
    logger.info(f"ICLOCK devicecmd from SN={SN}: {raw.decode('utf-8', errors='ignore')}")
    return Response(content="OK", media_type="text/plain")


# ==================== DEVICE USERS (fetched via ICLOCK OPERLOG) ====================

@router.get("/essl/devices/{device_id}/enrolled-users")
async def get_device_enrolled_users(device_id: str, current_user: dict = Depends(get_current_user)):
    """Get users enrolled on the device (received via ICLOCK push)."""
    if current_user.get("role") not in ("super_admin", "admin", "hr"):
        raise HTTPException(status_code=403, detail="Only HR/Admin can view")
    users = await db.essl_device_users.find({"device_id": device_id}, {"_id": 0}).to_list(5000)
    return users


@router.get("/essl/raw-logs")
async def get_raw_logs(device_id: Optional[str] = None, limit: int = 50, current_user: dict = Depends(get_current_user)):
    """Get raw ICLOCK push logs for debugging."""
    if current_user.get("role") not in ("super_admin", "admin", "hr"):
        raise HTTPException(status_code=403, detail="Only HR/Admin can view")
    query = {}
    if device_id:
        query["device_id"] = device_id
    logs = await db.essl_raw_logs.find(query, {"_id": 0}).sort("received_at", -1).to_list(limit)
    return logs
