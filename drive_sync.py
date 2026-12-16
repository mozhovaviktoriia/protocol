"""
Синхронізація з Google Drive: знаходить нові записи в папці, обробляє їх
і веде журнал (journal.json), щоб не обробляти один файл двічі.

Змінні середовища:
    GOOGLE_SERVICE_ACCOUNT_FILE   шлях до JSON-ключа сервісного акаунта (локально)
    GOOGLE_SERVICE_ACCOUNT_JSON   вміст ключа одним рядком (для хостингу, за бажанням)
    DRIVE_FOLDER_ID               ID папки із записами (останній фрагмент URL папки)
    DRIVE_PROTOCOLS_FOLDER_ID     необов'язково: папка, куди вивантажувати docx

Папку із записами і папку протоколів треба розшарити на email сервісного акаунта
(для записів достатньо Viewer, для протоколів потрібен Editor).
"""
import hashlib
import json
import os
import threading
from datetime import datetime, timezone
from pathlib import Path

import protocol_pipeline as pp

JOURNAL = Path("journal.json")
UPLOADS = Path("uploads")
DOCX_MIME = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
LOCAL_EXT = {".mp4", ".mov", ".mkv", ".mp3", ".wav", ".m4a"}

_lock = threading.Lock()
_state = {"running": False, "last_error": ""}


def _service():
    from google.oauth2 import service_account
    from googleapiclient.discovery import build

    scopes = ["https://www.googleapis.com/auth/drive"]
    if os.environ.get("GOOGLE_SERVICE_ACCOUNT_JSON"):
        info = json.loads(os.environ["GOOGLE_SERVICE_ACCOUNT_JSON"])
        creds = service_account.Credentials.from_service_account_info(info, scopes=scopes)
    else:
        creds = service_account.Credentials.from_service_account_file(
            os.environ["GOOGLE_SERVICE_ACCOUNT_FILE"], scopes=scopes)
    return build("drive", "v3", credentials=creds, cache_discovery=False)


def list_media(folder_id: str) -> list[dict]:
    """Відео та аудіо у папці (Google Docs-транскрипти сюди не потрапляють)."""
    svc = _service()
    q = (f"'{folder_id}' in parents and trashed = false and "
         "(mimeType contains 'video/' or mimeType contains 'audio/')")
    files, token = [], None
    while True:
        resp = svc.files().list(
            q=q, fields="nextPageToken, files(id,name,mimeType,createdTime)",
            pageSize=100, orderBy="createdTime", pageToken=token).execute()
        files += resp.get("files", [])
        token = resp.get("nextPageToken")
        if not token:
            return files


def list_local(folder: str) -> list[dict]:
    """Локальна папка (наприклад, синхронізована Google Drive для Windows)."""
    base = Path(folder)
    files = []
    for path in sorted(base.rglob("*")):
        if not path.is_file():
            continue
        suffix = path.suffix.lower()
        if suffix not in LOCAL_EXT:
            if suffix:
                continue
            try:
                pp.mime_for(path)
            except ValueError:
                continue
        mtime = datetime.fromtimestamp(path.stat().st_mtime, tz=timezone.utc)
        files.append({
            "id": hashlib.sha1(str(path.resolve()).encode("utf-8")).hexdigest()[:16],
            "name": path.name,
            "createdTime": mtime.isoformat(),
            "path": str(path),
        })
    return files


def list_files(folder: str) -> list[dict]:
    """Вибирає джерело: локальна папка, якщо задано DRIVE_LOCAL_FOLDER, інакше Drive API."""
    local = os.environ.get("DRIVE_LOCAL_FOLDER")
    if local:
        return list_local(local)
    return list_media(folder)


def fetch(f: dict) -> Path:
    """Повертає шлях до файлу на диску: для локальних файлів сам файл, для Drive — копія."""
    if "path" in f:
        return Path(f["path"])
    return download(f["id"], f["name"])


def download(file_id: str, name: str) -> Path:
    from googleapiclient.http import MediaIoBaseDownload

    UPLOADS.mkdir(exist_ok=True)
    dest = UPLOADS / f"{file_id}_{Path(name).name}"
    request = _service().files().get_media(fileId=file_id)
    with open(dest, "wb") as fh:
        downloader = MediaIoBaseDownload(fh, request)
        done = False
        while not done:
            _, done = downloader.next_chunk()
    return dest


def upload_protocol(path: Path, folder_id: str) -> str | None:
    from googleapiclient.http import MediaFileUpload

    media = MediaFileUpload(str(path), mimetype=DOCX_MIME)
    created = _service().files().create(
        body={"name": path.name, "parents": [folder_id]},
        media_body=media, fields="id,webViewLink").execute()
    return created.get("webViewLink")


def load_journal() -> dict:
    if JOURNAL.exists():
        return json.loads(JOURNAL.read_text(encoding="utf-8"))
    return {}


def save_journal(journal: dict) -> None:
    JOURNAL.write_text(json.dumps(journal, ensure_ascii=False, indent=2), encoding="utf-8")


def _now() -> str:
    return datetime.now().strftime("%d.%m.%Y %H:%M")


def _date_from(created: str) -> str:
    if not created:
        return datetime.now().strftime("%d.%m.%Y")
    return datetime.fromisoformat(created.replace("Z", "+00:00")).strftime("%d.%m.%Y")


def process_new(folder_id: str) -> str:
    """Обробляє файли, яких ще немає в журналі зі статусом done. Помилкові повторюються."""
    if not _lock.acquire(blocking=False):
        return "Обробка вже виконується"
    _state["running"] = True
    _state["last_error"] = ""
    try:
        journal = load_journal()
        for f in list_files(folder_id):
            if journal.get(f["id"], {}).get("status") == "done":
                continue
            journal[f["id"]] = {"name": f["name"], "status": "processing",
                                "updated": _now()}
            save_journal(journal)
            try:
                src = fetch(f)
                audio = pp.to_audio(src)
                protocol = pp.make_protocol(audio)
                date_str = _date_from(f.get("createdTime", ""))
                pp.OUT_DIR.mkdir(exist_ok=True)
                out = pp.OUT_DIR / f"Протокол_{date_str.replace('.', '_')}_{f['id'][:6]}.docx"
                pp.fill_template(date_str, protocol, out)

                link = None
                protocols_folder = os.environ.get("DRIVE_PROTOCOLS_FOLDER_ID")
                if protocols_folder:
                    link = upload_protocol(out, protocols_folder)

                journal[f["id"]].update(status="done", protocol=out.name,
                                        drive_link=link, updated=_now())
            except Exception as exc:
                journal[f["id"]].update(status="error", error=str(exc), updated=_now())
                _state["last_error"] = f"{f['name']}: {exc}"
            save_journal(journal)
        return "Готово"
    finally:
        _state["running"] = False
        _lock.release()


def start_background(folder_id: str) -> bool:
    """Запускає обробку у фоні, щоб сторінка не висіла кілька хвилин."""
    if _state["running"]:
        return False
    threading.Thread(target=process_new, args=(folder_id,), daemon=True).start()
    return True


def status() -> dict:
    return {"running": _state["running"], "last_error": _state["last_error"],
            "journal": load_journal()}