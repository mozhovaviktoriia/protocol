import os
import sys
import time

from google import genai

MODEL = "gemini-3.1-flash-lite"

key = os.environ.get("GEMINI_API_KEY")
if not key:
    sys.exit("GEMINI_API_KEY не задано. Встановіть змінну і спробуйте ще раз.")

client = genai.Client(api_key=key)

r = client.models.generate_content(model=MODEL, contents="Відповідь одним словом: працює.")
print("Текст OK:", r.text.strip())

if len(sys.argv) > 1:
    f = client.files.upload(file=sys.argv[1])
    while f.state.name == "PROCESSING":
        time.sleep(5)
        f = client.files.get(name=f.name)
    if f.state.name != "ACTIVE":
        sys.exit(f"Файл не оброблено: {f.state.name}")
    r = client.models.generate_content(
        model=MODEL,
        contents=["Опиши одним реченням українською, про що йдеться у записі.", f],
    )
    print("Файл OK:", r.text.strip())