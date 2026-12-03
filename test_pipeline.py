"""
Тести без ключів і без мережі. Запуск:
    PROTOCOL_MOCK=1 pytest -v test_pipeline.py
"""
import os

os.environ["PROTOCOL_MOCK"] = "1"

import io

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