"""
Тести без ключів і без мережі. Запуск:
    PROTOCOL_MOCK=1 pytest -v test_pipeline.py
"""
import os

os.environ["PROTOCOL_MOCK"] = "1"

import io
from pathlib import Path

import pytest
from werkzeug.security import generate_password_hash
from docx import Document

import protocol_pipeline as pp
import web_app


def make_template(path):
    d = Document()
    d.add_paragraph("ПРОТОКОЛ")
    d.add_paragraph("Дата: {{дата}}")
    d.add_paragraph("{{протокол}}")
    d.add_paragraph("Голова – Тест")
    d.save(path)


@pytest.fixture
def env(tmp_path, monkeypatch):
    tpl = tmp_path / "tpl.docx"
    make_template(tpl)
    monkeypatch.setattr(pp, "TEMPLATE", tpl)
    monkeypatch.setattr(pp, "OUT_DIR", tmp_path / "protocols")
    monkeypatch.setattr(web_app, "UPLOADS", tmp_path / "uploads")
    (tmp_path / "uploads").mkdir()
    monkeypatch.setattr(web_app, "ADMIN_USER", "test")
    monkeypatch.setattr(web_app, "ADMIN_PASSWORD_HASH", generate_password_hash("pw"))
    return tmp_path


def test_mock_protocol_has_sections(env):
    src = env / "t.txt"
    src.write_text("тест", encoding="utf-8")
    protocol = pp.make_protocol(src)
    assert "Ключові теми" in protocol
    assert "Прийняті рішення" in protocol


def test_fill_template_replaces_tags(env):
    protocol = pp.MOCK_PROTOCOL
    out = pp.fill_template("02.12.2026", protocol, env / "out.docx")
    paragraphs = [p.text for p in Document(out).paragraphs]
    text = "\n".join(paragraphs)
    assert "02.12.2026" in text
    assert "{{" not in text and "}}" not in text
    assert "Прийняті рішення" in text
    assert "Голова – Тест" in text


def test_web_form_creates_protocol(env):
    client = web_app.app.test_client()
    client.post("/login", data={"username": "test", "password": "pw"})
    data = {
        "source": (io.BytesIO("тестовий транскрипт".encode("utf-8")), "t.txt"),
        "date": "02.12.2026",
        "to": "",
    }
    resp = client.post("/run", data=data, content_type="multipart/form-data", follow_redirects=True)
    assert resp.status_code == 200
    created = list((env / "protocols").glob("*.docx"))
    assert len(created) == 1
    assert created[0].name.encode("utf-8") in resp.data or "Готово".encode("utf-8") in resp.data


def test_anonymous_is_redirected_to_login(env):
    client = web_app.app.test_client()
    resp = client.get("/")
    assert resp.status_code == 302
    assert "/login" in resp.headers["Location"]


def test_home_page_does_not_show_drive_link(env):
    client = web_app.app.test_client()
    client.post("/login", data={"username": "test", "password": "pw"})

    resp = client.get("/")

    assert resp.status_code == 200
    assert "Записи з Google Drive".encode("utf-8") not in resp.data


def test_drive_page_explains_folder_configuration(env, monkeypatch):
    monkeypatch.delenv("DRIVE_LOCAL_FOLDER", raising=False)
    monkeypatch.delenv("DRIVE_FOLDER_ID", raising=False)
    client = web_app.app.test_client()
    client.post("/login", data={"username": "test", "password": "pw"})

    resp = client.get("/drive")

    assert resp.status_code == 200
    assert b"DRIVE_LOCAL_FOLDER" in resp.data
    assert b"DRIVE_FOLDER_ID" in resp.data


def test_drive_processes_new_and_skips_done(env, monkeypatch):
    import drive_sync as ds

    monkeypatch.setattr(ds, "JOURNAL", env / "journal.json")
    monkeypatch.setattr(ds, "UPLOADS", env / "uploads")
    monkeypatch.setattr(pp, "TEMPLATE", env / "tpl.docx")  # з фікстури env
    fake_files = [{"id": "abc123", "name": "meet-rec.mp4", "createdTime": "2026-12-02T20:43:22Z"}]
    monkeypatch.setattr(ds, "list_media", lambda folder: fake_files)
    downloads = []

    def fake_download(file_id, name):
        downloads.append(file_id)
        path = env / f"{file_id}.mp4"
        path.write_bytes(b"fake")
        return path

    monkeypatch.setattr(ds, "download", fake_download)
    monkeypatch.setattr(ds, "upload_protocol", lambda path, folder: None)

    assert ds.process_new("folder") == "Готово"
    journal = ds.load_journal()
    assert journal["abc123"]["status"] == "done"
    assert journal["abc123"]["protocol"].endswith(".docx")
    assert (pp.OUT_DIR / journal["abc123"]["protocol"]).exists()

    ds.process_new("folder")  # другий запуск не має скачувати файл знову
    assert downloads == ["abc123"]


def test_local_folder_is_processed(env, monkeypatch, tmp_path):
    import drive_sync as ds

    rec = tmp_path / "Записи" / "Meet"
    rec.mkdir(parents=True)
    (rec / "zustrich.mp3").write_bytes(b"fake audio")
    (rec / "notes.txt").write_text("не відео", encoding="utf-8")  # має ігноруватись
    monkeypatch.setattr(ds, "JOURNAL", env / "journal_local.json")
    monkeypatch.setenv("DRIVE_LOCAL_FOLDER", str(rec.parent))

    files = ds.list_files(str(rec.parent))
    assert [f["name"] for f in files] == ["zustrich.mp3"]
    assert ds.process_new("ignored") == "Готово"
    journal = ds.load_journal()
    (entry,) = journal.values()
    assert entry["status"] == "done"
    assert (pp.OUT_DIR / entry["protocol"]).exists()


def test_local_folder_finds_extensionless_media(tmp_path):
    import drive_sync as ds

    folder = tmp_path / "Записи" / "Meet"
    folder.mkdir(parents=True)
    video = folder / "qpp-trbj-dap (2026-12-02 17 11 GMT)"
    video.write_bytes(b"\x00\x00\x00\x20ftypisom" + b"\x00" * 32)
    (folder / "desktop.ini").write_text("metadata", encoding="utf-8")
    (folder / "meeting-notes.gdoc").write_bytes(b"Google Docs placeholder")

    files = ds.list_local(str(folder.parent))

    assert [f["name"] for f in files] == [video.name]


def test_mime_for_known_and_unknown_formats(tmp_path):
    assert pp.mime_for(Path("запис.MP4")) == "video/mp4"
    assert pp.mime_for(Path("a.mp3")) == "audio/mpeg"
    docx = tmp_path / "a.docx"
    docx.write_bytes(b"not media")
    with pytest.raises(ValueError):
        pp.mime_for(docx)


def test_mime_sniffed_when_no_extension(tmp_path):
    video = tmp_path / "qpp-trbj-dap (2026-12-02 17 11 GMT)"
    video.write_bytes(b"\x00\x00\x00\x20ftypisom" + b"\x00" * 32)
    assert pp.mime_for(video) == "video/mp4"
    unknown = tmp_path / "noname"
    unknown.write_bytes(b"hello world, plain text")
    with pytest.raises(ValueError):
        pp.mime_for(unknown)