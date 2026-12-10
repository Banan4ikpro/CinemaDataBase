import json
import os
import subprocess
from datetime import datetime, timedelta, timezone
from pathlib import Path

import requests

from app.config import settings

BACKUP_LOG_FILE = Path("backup_log.jsonl")
RETENTION_DAYS = 7
YADISK_API = "https://cloud-api.yandex.net/v1/disk/resources"


def _write_log(entry: dict) -> None:
    with BACKUP_LOG_FILE.open("a", encoding="utf-8") as f:
        f.write(json.dumps(entry, ensure_ascii=False) + "\n")


def get_backup_logs(limit: int = 50) -> list[dict]:
    if not BACKUP_LOG_FILE.exists():
        return []
    lines = BACKUP_LOG_FILE.read_text(encoding="utf-8").strip().splitlines()
    return [json.loads(line) for line in lines[-limit:]][::-1]


def run_backup(triggered_by: str = "scheduler") -> dict:
    """
    pg_dump => загрузка по HTTPS на Яндекс.Диск => ротация копий старше 7 дней => запись в журнал.
    """
    timestamp = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S")
    filename = f"cinema_db_backup_{timestamp}.sql"
    local_tmp = Path(filename)

    env = os.environ.copy()
    env["PGPASSWORD"] = settings.POSTGRES_PASSWORD

    cmd = [
        settings.PG_DUMP_PATH,
        "-h", settings.DB_HOST,
        "-p", str(settings.DB_PORT),
        "-U", settings.POSTGRES_USER,
        "-d", settings.POSTGRES_DB,
        "-F", "p",
        "-f", str(local_tmp),
    ]

    log_entry = {
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "triggered_by": triggered_by,
        "filename": filename,
        "status": "FAILED",
        "deleted_old_backups": [],
        "error": None,
    }

    try:
        if not settings.YADISK_TOKEN:
            raise RuntimeError("Не задан YADISK_TOKEN в файле .env")

        result = subprocess.run(cmd, env=env, capture_output=True, text=True, check=False)
        if result.returncode != 0:
            raise RuntimeError(f"Ошибка pg_dump: {result.stderr.strip()}")

        headers = {"Authorization": f"OAuth {settings.YADISK_TOKEN}"}
        folder = settings.YADISK_BACKUP_FOLDER

        requests.put(YADISK_API, headers=headers, params={"path": folder}, timeout=15)

        remote_path = f"{folder}/{filename}"
        resp = requests.get(
            f"{YADISK_API}/upload",
            headers=headers,
            params={"path": remote_path, "overwrite": "true"},
            timeout=15,
        )
        resp.raise_for_status()
        upload_url = resp.json()["href"]

        with local_tmp.open("rb") as f:
            put_resp = requests.put(upload_url, data=f, timeout=60)
            put_resp.raise_for_status()

        cutoff = datetime.now(timezone.utc) - timedelta(days=RETENTION_DAYS)
        list_resp = requests.get(
            YADISK_API,
            headers=headers,
            params={"path": folder, "limit": 100},
            timeout=15,
        )
        deleted = []
        if list_resp.status_code == 200:
            items = list_resp.json().get("_embedded", {}).get("items", [])
            for item in items:
                created_dt = datetime.fromisoformat(item["created"].replace("Z", "+00:00"))
                if created_dt < cutoff:
                    requests.delete(
                        YADISK_API,
                        headers=headers,
                        params={"path": item["path"], "permanently": "true"},
                        timeout=15,
                    )
                    deleted.append(item["name"])

        log_entry["status"] = "SUCCESS"
        log_entry["deleted_old_backups"] = deleted

    except Exception as exc:
        log_entry["error"] = str(exc)
    finally:
        if local_tmp.exists():
            local_tmp.unlink()
        _write_log(log_entry)

    return log_entry