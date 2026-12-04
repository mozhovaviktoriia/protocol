"""
Заготовка: запис зустрічі -> протокол (Gemini) -> docx за шаблоном -> лист і Telegram.

Встановлення:
    pip install google-genai python-docx requests
    ffmpeg (потрібен лише якщо подаєте mp4/mov/mkv)

Налаштування (змінні середовища):
    GEMINI_API_KEY   ключ з aistudio.google.com
    SMTP_USER        адреса Gmail/Workspace, з якої йде лист
    SMTP_PASSWORD    пароль застосунку (App Password), не звичайний пароль
    TG_BOT_TOKEN     токен бота (необов'язково)
    TG_CHAT_ID       id групи (необов'язково)

Запуск:
    python protocol_pipeline.py запис.mp3 --date 02.12.2026 --to a@x.ua b@x.ua
    python protocol_pipeline.py транскрипт.txt --date 02.12.2026 --no-send
"""
import argparse
import copy
import os
import shutil
import smtplib
import subprocess
import time
from datetime import date, datetime
from email.message import EmailMessage
from pathlib import Path

import requests
from docx import Document
from docx.oxml import OxmlElement
from docx.text.paragraph import Paragraph
from google import genai

MODEL = "gemini-3.1-flash-lite"          # модель, яка працювала в тесті
TEMPLATE = Path("Шаблон_протоколу_кафедри.docx")
OUT_DIR = Path("protocols")
VIDEO_EXT = {".mp4", ".mov", ".mkv"}

PROMPT = (
    "Це запис зустрічі українською мовою. Склади протокол:\n"
    "1. Ключові теми\n"
    "2. Прийняті рішення\n"
    "3. Завдання з відповідальними (хто, що, до коли)\n"
    "Пиши імена тільки якщо вони прямо звучать у записі. Якщо не зрозуміло, "
    "хто що сказав, познач: «виконавець не визначено». Якщо чогось немає в записі, "
    "так і напиши. Не використовуй markdown: без решіток, зірочок і знаків списку, "
    "пиши звичайним текстом."
)


def to_audio(path: Path) -> Path:
    """Відео -> mp3 через ffmpeg, якщо ffmpeg встановлено.
    Якщо ffmpeg немає, відео йде в Gemini як є (Gemini приймає mp4 напряму)."""
    if path.suffix.lower() not in VIDEO_EXT:
        return path
    if os.environ.get("PROTOCOL_MOCK") or shutil.which("ffmpeg") is None:
        return path
    out = path.with_suffix(".mp3")
    subprocess.run(
        ["ffmpeg", "-y", "-i", str(path), "-vn",
         "-c:a", "libmp3lame", "-b:a", "192k", "-ar", "44100", str(out)],
        check=True,
    )
    return out


MOCK_PROTOCOL = (
    "Ключові теми\nТестова тема зустрічі.\n\n"
    "Прийняті рішення\nПринято тестове рішення.\n\n"
    "Завдання з відповідальними\nВиконавець не визначено: підготувати тестовий звіт."
)


MIME_BY_EXT = {
    ".mp4": "video/mp4", ".mov": "video/quicktime", ".mkv": "video/x-matroska",
    ".mp3": "audio/mpeg", ".wav": "audio/wav", ".m4a": "audio/mp4",
}


def sniff_mime(path: Path) -> str:
    """Визначає тип за першими байтами файлу, якщо розширення немає або невідоме."""
    with open(path, "rb") as fh:
        head = fh.read(12)
    if head[4:8] == b"ftyp":
        return "video/mp4"
    if head[:4] == b"\x1a\x45\xdf\xa3":
        return "video/x-matroska"
    if head[:3] == b"ID3" or head[:2] in (b"\xff\xfb", b"\xff\xf3", b"\xff\xf2"):
        return "audio/mpeg"
    if head[:4] == b"RIFF" and head[8:12] == b"WAVE":
        return "audio/wav"
    raise ValueError(f"Непідтримуваний формат файлу: {path.name}")


def mime_for(path: Path) -> str:
    """Явний MIME-тип: спочатку за розширенням, інакше за вмістом файлу."""
    ext = path.suffix.lower()
    if ext in MIME_BY_EXT:
        return MIME_BY_EXT[ext]
    return sniff_mime(path)


def make_protocol(path: Path) -> str:
    """Повертає текст протоколу. Текстовий транскрипт іде напряму, аудіо через Files API."""
    if os.environ.get("PROTOCOL_MOCK"):          # тестовий режим: без Gemini
        return MOCK_PROTOCOL
    client = genai.Client(api_key=os.environ["GEMINI_API_KEY"])

    if path.suffix.lower() == ".txt":
        content = [PROMPT + "\n\nТранскрипт:\n" + path.read_text(encoding="utf-8")]
    else:
        uploaded = client.files.upload(file=str(path), config={"mime_type": mime_for(path)})
        while uploaded.state.name == "PROCESSING":   # чекаємо, поки файл обробиться
            time.sleep(5)
            uploaded = client.files.get(name=uploaded.name)
        content = [PROMPT, uploaded]

    # 503/429 означають перевантаження моделі: чекаємо і повторюємо запит
    delay = 30
    for attempt in range(1, 6):
        try:
            response = client.models.generate_content(model=MODEL, contents=content)
            return response.text.strip()
        except Exception as exc:
            busy = any(code in str(exc) for code in ("503", "429", "UNAVAILABLE", "RESOURCE_EXHAUSTED"))
            if not busy or attempt == 5:
                raise
            time.sleep(delay)
            delay *= 2


def set_text(par: Paragraph, text: str) -> None:
    """Міняє текст абзацу, зберігаючи перший run (форматування першого слова)."""
    if par.runs:
        par.runs[0].text = text
        for r in par.runs[1:]:
            r.text = ""
    else:
        par.add_run(text)


def insert_after(par: Paragraph, text: str) -> Paragraph:
    new_p = OxmlElement("w:p")
    par._p.addnext(new_p)
    np = Paragraph(new_p, par._parent)
    np.add_run(text)
    return np


def fill_template(date_str: str, protocol: str, out_path: Path) -> Path:
    doc = Document(TEMPLATE)
    for par in list(doc.paragraphs):
        if "{{дата}}" in par.text:
            set_text(par, par.text.replace("{{дата}}", date_str))
        if "{{протокол}}" in par.text:
            lines = [ln.strip() for ln in protocol.splitlines()]
            set_text(par, lines[0] if lines else "")
            anchor = par
            for ln in lines[1:]:
                anchor = insert_after(anchor, ln)
    doc.save(out_path)
    return out_path


def send_email(to: list[str], attachment: Path, subject: str) -> None:
    user = os.environ["SMTP_USER"]
    msg = EmailMessage()
    msg["From"] = user
    msg["To"] = ", ".join(to)
    msg["Subject"] = subject
    msg.set_content(
        "Вітаю! Надсилаю протокол зустрічі для перегляду перед підписанням. "
        "Файл у вкладенні."
    )
    msg.add_attachment(
        attachment.read_bytes(),
        maintype="application",
        subtype="vnd.openxmlformats-officedocument.wordprocessingml.document",
        filename=attachment.name,
    )
    with smtplib.SMTP_SSL("smtp.gmail.com", 465) as smtp:
        smtp.login(user, os.environ["SMTP_PASSWORD"])
        smtp.send_message(msg)


def send_telegram_document(path: Path, caption: str) -> None:
    """Надсилає файл (docx) у групу. Без TG_BOT_TOKEN/TG_CHAT_ID нічого не робить."""
    token = os.environ.get("TG_BOT_TOKEN")
    chat = os.environ.get("TG_CHAT_ID")
    if not token or not chat:
        return
    with open(path, "rb") as fh:
        requests.post(
            f"https://api.telegram.org/bot{token}/sendDocument",
            data={"chat_id": chat, "caption": caption},
            files={"document": (path.name, fh)},
            timeout=60,
        ).raise_for_status()


def send_telegram(text: str) -> None:
    token = os.environ.get("TG_BOT_TOKEN")
    chat = os.environ.get("TG_CHAT_ID")
    if not token or not chat:
        return
    requests.post(
        f"https://api.telegram.org/bot{token}/sendMessage",
        data={"chat_id": chat, "text": text},
        timeout=30,
    )


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("source", type=Path, help="mp3/mp4/wav або .txt з транскриптом")
    ap.add_argument("--date", default=date.today().strftime("%d.%m.%Y"))
    ap.add_argument("--to", nargs="*", default=[], help="адреси для розсилки")
    ap.add_argument("--no-send", action="store_true", help="лише створити файл")
    args = ap.parse_args()

    OUT_DIR.mkdir(exist_ok=True)
    audio = to_audio(args.source)
    protocol = make_protocol(audio)

    stamp = datetime.now().strftime("%H%M%S")
    out = OUT_DIR / f"Протокол_{args.date.replace('.', '_')}_{stamp}.docx"
    fill_template(args.date, protocol, out)
    print(f"Готово: {out}")

    if not args.no_send:
        if args.to:
            send_email(args.to, out, f"Протокол зустрічі {args.date}")
            print("Лист надіслано:", ", ".join(args.to))
        send_telegram(f"Протокол зустрічі {args.date} створено. Перегляньте на пошті.")


if __name__ == "__main__":
    main()