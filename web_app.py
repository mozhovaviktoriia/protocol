"""
Тестовий веб-інтерфейс: завантажити запис або текст -> отримати протокол у docx.

Запуск (тестовий режим, без Gemini і без пошти):
    PROTOCOL_MOCK=1 python web_app.py
    відкрити http://127.0.0.1:5000

Боєвий режим: без PROTOCOL_MOCK, з GEMINI_API_KEY і налаштованою поштою.
"""
import os
import uuid
from datetime import date
from pathlib import Path

from functools import wraps

from flask import Flask, flash, redirect, render_template_string, request, send_from_directory, session, url_for
from werkzeug.security import check_password_hash

import protocol_pipeline as pp

UPLOADS = Path("uploads")
UPLOADS.mkdir(exist_ok=True)

app = Flask(__name__)
app.secret_key = os.environ.get("FLASK_SECRET", "dev-only-change-me")
ADMIN_USER = os.environ.get("ADMIN_USER", "")
ADMIN_PASSWORD_HASH = os.environ.get("ADMIN_PASSWORD_HASH", "")
PUBLIC_URL = os.environ.get("PUBLIC_URL", "").rstrip("/")
TEST_MODE = bool(os.environ.get("PROTOCOL_MOCK"))

PAGE = """<!doctype html>
<html lang="uk"><head><meta charset="utf-8"><title>Протоколи кафедри</title>
<meta name="viewport" content="width=device-width, initial-scale=1">
<style>
  body { font-family: system-ui, sans-serif; background:#f4f5f8; margin:0; color:#222; }
  main { max-width: 720px; margin: 40px auto; background:#fff; padding: 28px 32px;
         border-radius: 12px; box-shadow: 0 2px 10px rgba(0,0,0,.06); }
  h1 { font-size: 22px; margin: 0 0 6px; }
  .test { background:#fff4d6; border:1px solid #f0c75e; padding:8px 12px; border-radius:8px;
          font-size: 14px; margin: 12px 0; }
  .err { background:#fde2e2; border:1px solid #e88; padding:8px 12px; border-radius:8px; margin:12px 0; }
  label { display:block; margin-top:14px; font-weight:600; font-size:14px; }
  input[type=text], input[type=file] { width:100%; box-sizing:border-box; padding:9px;
          border:1px solid #ccd; border-radius:8px; margin-top:6px; font-size:15px; }
  button { margin-top:20px; background:#5b4fd6; color:#fff; border:0; padding:11px 22px;
           border-radius:8px; font-size:15px; cursor:pointer; }
  button:hover { background:#4a40be; }
  .hint { color:#777; font-size:13px; margin-top:4px; }
  ul { padding-left: 18px; } li { margin: 6px 0; }
  a { color:#5b4fd6; }
  hr { border:0; border-top:1px solid #eee; margin:24px 0; }
</style></head>
<body><main>
  <h1>Протокол зустрічі</h1>
  <div class="hint">Запис (mp3, mp4) або текст транскрипта (.txt) -> протокол за шаблоном кафедри</div>
  {% if test_mode %}<div class="test">Тестовий режим: Gemini не викликається, протокол умовний, листи не надсилаються.</div>{% endif %}
  {% for msg in get_flashed_messages() %}<div class="err">{{ msg }}</div>{% endfor %}

  {% if result %}
    <h2 style="font-size:18px">Готово</h2>
    <p>Файл: <a href="{{ url_for('download', name=result) }}">{{ result }}</a></p>
    <pre style="background:#f7f7fa;padding:12px;border-radius:8px;white-space:pre-wrap;font-size:14px">{{ preview }}</pre>
    <p><a href="{{ url_for('index') }}">Створити ще один протокол</a></p>
  {% else %}
    <form method="post" action="{{ url_for('run') }}" enctype="multipart/form-data">
      <label>Файл запису або транскрипта
        <input type="file" name="source" accept=".mp3,.mp4,.mov,.mkv,.wav,.m4a,.txt" required>
      </label>
      <label>Дата зустрічі
        <input type="text" name="date" value="{{ today }}">
      </label>
      <label>Кому надіслати (через кому, необов'язково)
        <input type="text" name="to" placeholder="a@uni.ua, b@uni.ua">
        <div class="hint">Якщо порожньо, лист не надсилається.</div>
      </label>
      <button type="submit">Створити протокол</button>
    </form>
  {% endif %}

  {% if protocols %}
    <hr>
    <h2 style="font-size:16px">Попередні протоколи</h2>
    <ul>
      {% for p in protocols %}
        <li><a href="{{ url_for('download', name=p.name) }}">{{ p.name }}</a></li>
      {% endfor %}
    </ul>
  {% endif %}
</main></body></html>"""


LOGIN_PAGE = """<!doctype html><html lang="uk"><head><meta charset="utf-8"><title>Вхід</title>
<meta name="viewport" content="width=device-width, initial-scale=1">
<style>
body { font-family: system-ui, sans-serif; background:#f4f5f8; display:flex; justify-content:center; padding-top:80px; }
form { background:#fff; padding:28px; border-radius:12px; width:320px; box-shadow:0 2px 10px rgba(0,0,0,.06); }
input { width:100%; box-sizing:border-box; padding:9px; margin:6px 0 14px; border:1px solid #ccd; border-radius:8px; }
button { width:100%; background:#5b4fd6; color:#fff; border:0; padding:10px; border-radius:8px; cursor:pointer; }
.err { color:#b00; font-size:14px; margin-bottom:10px; }
</style></head><body>
<form method="post"><h1 style="font-size:20px;margin-top:0">Вхід</h1>
{% if error %}<div class="err">{{ error }}</div>{% endif %}
<label>Логін</label><input name="username" autofocus>
<label>Пароль</label><input name="password" type="password">
<button type="submit">Увійти</button></form></body></html>"""


def login_required(view):
    @wraps(view)
    def wrapper(*args, **kwargs):
        if not session.get("auth"):
            return redirect(url_for("login"))
        return view(*args, **kwargs)
    return wrapper


@app.route("/login", methods=["GET", "POST"])
def login():
    error = None
    if request.method == "POST":
        user = request.form.get("username", "")
        pwd = request.form.get("password", "")
        if ADMIN_USER and ADMIN_PASSWORD_HASH and user == ADMIN_USER \
                and check_password_hash(ADMIN_PASSWORD_HASH, pwd):
            session["auth"] = True
            return redirect(url_for("index"))
        error = "Невірний логін або пароль."
    return render_template_string(LOGIN_PAGE, error=error)


@app.get("/logout")
def logout():
    session.clear()
    return redirect(url_for("login"))


def list_protocols():
    pp.OUT_DIR.mkdir(exist_ok=True)
    return sorted(pp.OUT_DIR.glob("*.docx"), key=lambda f: f.stat().st_mtime, reverse=True)[:20]


def render(result=None, preview=""):
    return render_template_string(
        PAGE, test_mode=TEST_MODE, today=date.today().strftime("%d.%m.%Y"),
        protocols=list_protocols(), result=result, preview=preview,
    )


@app.get("/")
@login_required
def index():
    return render()


@app.post("/run")
@login_required
def run():
    f = request.files.get("source")
    if not f or not f.filename:
        flash("Оберіть файл.")
        return redirect(url_for("index"))

    suffix = Path(f.filename).suffix.lower()
    src = UPLOADS / f"{uuid.uuid4().hex}{suffix}"
    f.save(src)

    doc_date = (request.form.get("date") or date.today().strftime("%d.%m.%Y")).strip()
    recipients = [x.strip() for x in request.form.get("to", "").replace(";", ",").split(",") if x.strip()]

    try:
        pp.OUT_DIR.mkdir(exist_ok=True)
        audio = pp.to_audio(src)
        protocol = pp.make_protocol(audio)
        out = pp.OUT_DIR / f"Протокол_{doc_date.replace('.', '_')}_{uuid.uuid4().hex[:6]}.docx"
        pp.fill_template(doc_date, protocol, out)

    except Exception as exc:  # помилка обробки: показуємо на сторінці
        flash(f"Помилка: {exc}")
        return redirect(url_for("index"))

    # Пошта не має блокувати результат: документ уже створено
    if recipients and not TEST_MODE:
        try:
            pp.send_email(recipients, out, f"Протокол зустрічі {doc_date}")
            flash(f"Лист надіслано: {', '.join(recipients)}")
        except KeyError as exc:
            flash(f"Лист не надіслано: не задано змінну {exc}. Протокол збережено.")
        except Exception as exc:
            flash(f"Лист не надіслано: {exc}. Протокол збережено.")

    if not TEST_MODE:
        try:
            link = f"{PUBLIC_URL}/files/{out.name}" if PUBLIC_URL else out.name
            pp.send_telegram(f"Протокол зустрічі {doc_date} готовий. Перегляньте: {link}")
        except Exception as exc:
            flash(f"Telegram не надіслано: {exc}")

    return render(result=out.name, preview=protocol)


@app.get("/files/<path:name>")
@login_required
def download(name):
    return send_from_directory(pp.OUT_DIR.resolve(), name, as_attachment=True)


if __name__ == "__main__":
    app.run(debug=TEST_MODE, port=8000)