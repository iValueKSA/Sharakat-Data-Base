"""PostgreSQL logical backups with checksums and tiered local retention."""
from __future__ import annotations
import hashlib, json, os, re, subprocess, uuid
from datetime import datetime, timezone
from pathlib import Path
from sqlalchemy.engine import make_url


SCHEDULED_ORIGIN="نسخة مجدولة"
START_ORIGIN="نسخة قبل التحديث"
MANUAL_ORIGIN="نسخة يدوية"


def default_backup_dir() -> str:
    """BACKUP_DIR when it is set; otherwise the runtime's own backup folder. Empty only when neither exists."""
    configured=os.getenv("BACKUP_DIR","").strip()
    if configured:
        return configured
    try:
        from sharakat_runtime.home import layout
        return str(layout().backups_dir)
    except Exception:  # noqa: BLE001 - no runtime layout (tests, direct commands): nothing to fall back to
        return ""


def backup_record(*,backup_id:str,started_at:str,completed_at:str,size_bytes:int,storage_location:str,sha256:str,origin:str) -> dict:
    """The one record format for every database backup (scheduled and taken before an upgrade)."""
    return {"backup_id":backup_id,"started_at":started_at,"completed_at":completed_at,"size_bytes":size_bytes,
            "status":"SUCCESS","storage_location":storage_location,"sha256":sha256,"origin":origin}


def list_backup_records(directory) -> list[dict]:
    """Every SUCCESS record in the backup folder, newest first (by completed_at)."""
    if not directory:
        return []
    records=[]
    try:
        paths=list(Path(directory).glob("*.json"))
    except OSError:
        return []
    for path in paths:
        try:data=json.loads(path.read_text(encoding="utf-8"))
        except (OSError,ValueError):continue
        if isinstance(data,dict) and data.get("status")=="SUCCESS" and data.get("completed_at"):
            records.append(data)
    return sorted(records,key=lambda item:item["completed_at"],reverse=True)


def backup_postgres(origin:str=SCHEDULED_ORIGIN) -> dict:
    database_url=os.getenv("DATABASE_URL","")
    if not database_url.startswith(("postgresql://","postgresql+psycopg://")):
        raise RuntimeError("PostgreSQL backup requires a PostgreSQL DATABASE_URL")
    url=make_url(database_url)
    configured=default_backup_dir()
    if not configured:
        # Fail closed: no relative default (it would land inside the working directory / repository).
        raise RuntimeError("BACKUP_DIR is not set; refusing to write a backup to an implicit folder")
    directory=Path(configured);directory.mkdir(parents=True,exist_ok=True)
    started=datetime.now(timezone.utc);backup_id=started.strftime("%Y%m%dT%H%M%SZ")+"-"+uuid.uuid4().hex[:8]
    output=directory/f"{backup_id}.dump";metadata=directory/f"{backup_id}.json"
    env=os.environ.copy()
    if url.password is not None:env["PGPASSWORD"]=url.password
    args=["pg_dump","--format=custom","--no-owner","--no-acl","--host",url.host or "localhost","--port",str(url.port or 5432),"--username",url.username or "postgres","--dbname",url.database or "postgres","--file",str(output)]
    try:
        subprocess.run(args,env=env,check=True,timeout=int(os.getenv("BACKUP_TIMEOUT_SECONDS","7200")),capture_output=True,text=True)
        digest=hashlib.sha256(output.read_bytes()).hexdigest();completed=datetime.now(timezone.utc)
        record=backup_record(backup_id=backup_id,started_at=started.isoformat(),completed_at=completed.isoformat(),size_bytes=output.stat().st_size,storage_location=str(output),sha256=digest,origin=origin)
        metadata.write_text(json.dumps(record,indent=2),encoding="utf-8")
        apply_retention(directory)
        return record
    except Exception:
        output.unlink(missing_ok=True);metadata.unlink(missing_ok=True)
        raise


def apply_retention(directory: Path) -> None:
    """Retain the newest configured daily, weekly, and monthly restore points."""
    daily=int(os.getenv("BACKUP_RETAIN_DAILY","7"));weekly=int(os.getenv("BACKUP_RETAIN_WEEKLY","4"));monthly=int(os.getenv("BACKUP_RETAIN_MONTHLY","3"))
    # Only this module's own backups ("<UTC timestamp>-<id>.dump"). Other dumps in the
    # folder, e.g. pre-migration "db-<timestamp>-<revision>.dump", are never pruned here.
    files=sorted((p for p in directory.glob("*.dump") if re.match(r"^\d{8}T\d{6}Z-",p.name)),reverse=True);keep=set()
    for path in files[:daily]:keep.add(path.name)
    seen_weeks=set();seen_months=set()
    for path in files:
        stamp=path.name[:16]
        try:day=datetime.strptime(stamp,"%Y%m%dT%H%M%SZ").replace(tzinfo=timezone.utc)
        except ValueError:continue
        week=day.isocalendar()[:2];month=(day.year,day.month)
        if week not in seen_weeks and len(seen_weeks)<weekly:keep.add(path.name);seen_weeks.add(week)
        if month not in seen_months and len(seen_months)<monthly:keep.add(path.name);seen_months.add(month)
    for path in files:
        if path.name not in keep:
            path.unlink(missing_ok=True);path.with_suffix(".json").unlink(missing_ok=True)
