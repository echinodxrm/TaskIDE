"""Всё общение с Gemini и настройки."""
import base64
import hashlib
import json
import os
import re
from pathlib import Path

CONFIG = Path.home() / ".taskide.json"
KEY_FILE = Path(__file__).with_name("key.enc")  # ключ, зашифрованный паролем

_key = ""  # расшифрованный ключ живёт только в памяти
MODELS = ["gemini-4-hydrogen", "gemini-3.8-flash", "gemini-3.5-flash-lite"]

TIMEOUT = 15  # секунд

SYSTEM = (
    "Ты уверенный middle-разработчик и пишешь программы на Python по заданию пользователя. "
    "Пиши простой, надёжный и читаемый код без сложных паттернов и редких трюков. "
    "Используй обычные имена переменных (n, arr, ans, left, right, dp). "
    "Комментируй только неочевидную логику, на языке задания. Не добавляй шапки и заголовки. "
    "Проверяй граничные случаи, типы данных и сложность по времени и памяти. "
    "Отвечай кратко: только один блок кода ```python ... ``` без пояснений вокруг. "
    "Код должен быть полным и готовым к запуску. "
    "Используй только стандартную библиотеку, если задание не требует другого."
)


def load_config() -> dict:
    try:
        data = json.loads(CONFIG.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def save_config(data: dict) -> None:
    CONFIG.write_text(json.dumps(data), encoding="utf-8")
    try:
        CONFIG.chmod(0o600)  # настройки видны только владельцу (не на Windows)
    except OSError:
        pass


def api_key() -> str:
    return os.environ.get("GEMINI_API_KEY", "").strip() or _key


def has_key_file() -> bool:
    return KEY_FILE.is_file()


def _derive(password: str, salt: bytes) -> bytes:
    # scrypt специально медленный, чтобы пароль было трудно подобрать перебором
    return hashlib.scrypt(password.encode("utf-8"), salt=salt, n=2**15, r=8, p=1,
                          maxmem=64 * 1024 * 1024, dklen=32)


def encrypt_key(key: str, password: str) -> str:
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM

    salt, nonce = os.urandom(16), os.urandom(12)
    data = AESGCM(_derive(password, salt)).encrypt(nonce, key.encode("utf-8"), None)
    return json.dumps({k: base64.b64encode(v).decode() for k, v in
                       (("salt", salt), ("nonce", nonce), ("data", data))})


def unlock(password: str) -> bool:
    """Расшифровывает key.enc паролем. False, если пароль неверный."""
    global _key
    from cryptography.exceptions import InvalidTag
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM

    try:
        raw = json.loads(KEY_FILE.read_text(encoding="utf-8"))
        salt, nonce, data = (base64.b64decode(raw[k]) for k in ("salt", "nonce", "data"))
        _key = AESGCM(_derive(password, salt)).decrypt(nonce, data, None).decode("utf-8")
        return True
    except (InvalidTag, OSError, ValueError, KeyError, TypeError):
        return False


def extract_code(text: str) -> str:
    """Достаёт код из ответа, даже если модель добавила пояснения."""
    blocks = re.findall(r"```[\w+-]*[ \t]*\n(.*?)```", text, re.DOTALL)
    code = max(blocks, key=len) if blocks else text
    return code.strip() + "\n"


def build_prompt(task: str, code: str = "", error: str = "") -> str:
    parts = [f"Задание:\n{task or '(не указано)'}"]
    if code:
        parts.append(f"Текущий код:\n```python\n{code}\n```")
    if error:
        parts.append(f"При запуске была ошибка:\n{error}\nИсправь и верни весь код целиком.")
    elif code:
        parts.append("Доработай текущий код по заданию и верни весь код целиком.")
    return "\n\n".join(parts)


def ask_gemini(prompt: str, key: str, model: str) -> str:
    from google import genai  # импорт здесь, чтобы окно открывалось быстрее

    # без повторных попыток, иначе ожидание растянется дольше таймаута
    options = genai.types.HttpOptions(retry_options=genai.types.HttpRetryOptions(attempts=1))
    client = genai.Client(api_key=key, http_options=options)
    interaction = client.interactions.create(
        model=model,
        system_instruction=SYSTEM,
        input=prompt,
        store=False,  # не хранить переписку на сервере
        timeout=TIMEOUT,
    )
    text = interaction.output_text
    if not text:
        raise EmptyAnswer("Модель вернула пустой ответ. Попробуй ещё раз.")
    return extract_code(text)


def explain_error(e: Exception) -> str:
    """Короткое сообщение без стектрейсов, адресов и текста от сервера."""
    name = type(e).__name__.lower()
    code = getattr(e, "status_code", None) or getattr(e, "code", None)
    if "timeout" in name or code in (408, 504):
        return "Timeout"
    if code == 429:
        return "Кончился бесплатный лимит. Подожди или выбери другую модель в настройках."
    if code in (401, 403):
        return "Проверь API-ключ в переменной GEMINI_API_KEY."
    if code == 404:
        return "Такой модели нет. Выбери другую в настройках."
    if isinstance(e, EmptyAnswer):
        return str(e)
    return "Network error"


class EmptyAnswer(RuntimeError):
    pass
