# Розгортання на хостингу

## 1. Підготовка
- Файли: protocol_pipeline.py, web_app.py, test_pipeline.py, check_gemini.py,
  requirements.txt, .gitignore, Шаблон_протоколу_кафедри.docx.
- Секретів у коді немає. Ключі задаються змінними середовища на хостингу.

## 2. Пароль для секретаря (хеш, не сам пароль)
Виконайте локально, підставивши свій пароль:

    python -c "from werkzeug.security import generate_password_hash as g; print(g('ПАРОЛЬ'))"

Результат (рядок виду pbkdf2:sha256:...) збережіть як ADMIN_PASSWORD_HASH.

## 3. Хостинг (наприклад, Render)
1. Залийте проєкт у приватний репозиторій GitHub.
2. Створіть Web Service з репозиторію.
3. Build command: pip install -r requirements.txt
4. Start command: gunicorn web_app:app --bind 0.0.0.0:$PORT
5. Змінні середовища (Environment):
   - GEMINI_API_KEY
   - FLASK_SECRET (довгий випадковий рядок)
   - ADMIN_USER (логін секретаря)
   - ADMIN_PASSWORD_HASH (з кроку 2)
   - SMTP_USER, SMTP_PASSWORD (пароль застосунку Gmail)

## Налаштування записів із Google Drive
- Для локальної папки, наприклад синхронізованої Google Drive для Windows, задайте
  `DRIVE_LOCAL_FOLDER` — повний шлях до папки із записами.
- Для читання через Google Drive API задайте `DRIVE_FOLDER_ID` і одне з:
  `GOOGLE_SERVICE_ACCOUNT_FILE` (шлях до JSON-ключа) або
  `GOOGLE_SERVICE_ACCOUNT_JSON` (вміст JSON-ключа).
- Поділіться папкою із записами з email сервісного акаунта, надавши йому доступ Viewer.
- Після зміни змінних середовища перезапустіть застосунок. На хостингу їх задають
  у налаштуваннях Environment сервісу.

## 4. Важливо знати
- Файли protocols/ на безкоштовному тарифі зникають після перезапуску.
  Для постійного зберігання підключіть диск (платно) або зберігайте docx у Google Drive.
- Безкоштовний сервіс засинає без активності; перший запит може йти 30–60 с.
- Не розміщуйте сайт без входу: логін обов'язковий, але тримайте ADMIN_PASSWORD_HASH у секреті.
