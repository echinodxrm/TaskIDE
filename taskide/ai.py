"""Всё общение с Gemini и настройки."""
import base64
import hashlib
import json
import os
import re
import subprocess
import sys
import tempfile
import time
from pathlib import Path

CONFIG = Path.home() / ".taskide.json"
KEY_FILE = Path(__file__).with_name("key.enc")  # ключ, зашифрованный паролем

_key = ""  # расшифрованный ключ живёт только в памяти
MODELS = ["gemini-4-hydrogen", "gemini-3.8-flash", "gemini-3.5-flash-lite"]

TIMEOUT = 180  # секунд на один запрос: на длинных задачах модели думают долго
RETRIES = 4  # попыток, если связь оборвалась
RUN_TIMEOUT = 5  # секунд на прогон примера

SYSTEM = (
    "Ты сильный олимпиадный программист и пишешь решения на Python 3 по заданию пользователя. "
    "Код должен быть простым, правильным и сразу проходить пример из задания.\n"
    "Правила:\n"
    "1. Ввод читай только через input(), по одной строке за вызов, например: "
    "n, m, k = map(int, input().split()). НИКОГДА не используй sys.stdin.read(), "
    "sys.stdin.readline() и open(): программа запускается в IDLE, и там они зависают. "
    "Даже если в задании написано «входной файл», читай через input().\n"
    "2. В input() не пиши подсказок, выводи через print() только ответ, без лишнего текста.\n"
    "3. Смотри на ограничения: при числах до 10^9 и больше нельзя перебирать циклом, "
    "нужна формула (математика, gcd/lcm, включения-исключения, бинпоиск и т.п.). "
    "Целые числа в Python не переполняются, не используй float для больших чисел.\n"
    "4. Пользуйся стандартной библиотекой: math.gcd, math.lcm, math.isqrt, collections, itertools, bisect.\n"
    "5. Структура: функция solve() и в конце if __name__ == \"__main__\": solve(). "
    "Отступы 4 пробела, обычные короткие имена (n, m, k, arr, ans).\n"
    "6. Без лишних функций и классов. Комментарии только к неочевидной логике, на языке задания.\n"
    "7. Перед ответом мысленно прогони код на примере из задания и убедись, что вывод совпадает.\n"
    "Отвечай только одним блоком кода ```python ... ``` без пояснений."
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


_IN = re.compile(r"^(?:\w{1,3}\.\s*)?(?:in|input|ввод|входные данные|пример входных данных|"
                 r"пример ввода|стандартный ввод)\s*:?$", re.I)
_OUT = re.compile(r"^(?:\w{1,3}\.\s*)?(?:out|output|вывод|выходные данные|пример выходных данных|"
                  r"пример вывода|стандартный вывод)\s*:?$", re.I)
_STOP = re.compile(r"^(?:пример|мысал|example|sample|примечание|пояснение|note)", re.I)
_BAD_INPUT = re.compile(r"sys\.stdin\.read(?:lines)?\(|open\(\s*0|in\s+sys\.stdin\b")


def find_examples(task: str) -> list:
    """Достаёт из задания пары (ввод, вывод) примеров. Пусто, если не нашлось."""
    pairs, inp, out, mode = [], [], [], None

    def flush():
        if inp and out:
            pairs.append(("\n".join(inp).strip() + "\n", "\n".join(out).strip()))

    for line in task.splitlines():
        s = line.strip()
        if _IN.match(s):
            flush()
            inp, out, mode = [], [], "in"
        elif _OUT.match(s) and mode == "in":
            mode = "out"
        elif _STOP.match(s) and mode == "out":
            flush()
            inp, out, mode = [], [], None
        elif mode == "in":
            inp.append(s)
        elif mode == "out":
            out.append(s)
    flush()
    return [(i, o) for i, o in pairs if i.strip() and o]


def _same(got: str, want: str) -> bool:
    a, b = got.split(), want.split()
    if len(a) != len(b):
        return False
    for x, y in zip(a, b):
        if x == y:
            continue
        try:
            if abs(float(x) - float(y)) > 1e-6:
                return False
        except ValueError:
            return False
    return True


def _python() -> str:
    exe = Path(sys.executable)
    if exe.name.lower() == "pythonw.exe":  # без консоли не будет stdout
        exe = exe.with_name("python.exe")
    return str(exe)


def check_code(code: str, examples: list) -> str:
    """Проверяет код на примерах. Пустая строка, если всё хорошо, иначе описание проблемы."""
    if _BAD_INPUT.search(code):
        return ("Код читает ввод через sys.stdin.read()/open(0)/цикл по sys.stdin. "
                "В IDLE это зависает. Читай ввод только через input().")
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / "solution.py"
        path.write_text(code, encoding="utf-8")
        for inp, want in examples:
            try:
                res = subprocess.run([_python(), "-I", str(path)], input=inp, capture_output=True,
                                     text=True, encoding="utf-8", errors="replace",
                                     timeout=RUN_TIMEOUT,
                                     creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            except subprocess.TimeoutExpired:
                return (f"На примере программа не завершилась за {RUN_TIMEOUT} секунд "
                        f"(зациклилась или ждёт лишний ввод).\nВвод:\n{inp}")
            except OSError:
                return ""  # не удалось запустить Python, проверку пропускаем
            if res.returncode != 0:
                return f"На примере программа упала.\nВвод:\n{inp}\nОшибка:\n{res.stderr[-2000:]}"
            if not _same(res.stdout, want):
                return (f"Неверный ответ на примере из задания.\nВвод:\n{inp}\n"
                        f"Ожидалось:\n{want}\nПрограмма вывела:\n{res.stdout.strip()[:2000]}")
    return ""


def _retryable(e: Exception) -> bool:
    """Стоит ли повторить запрос: обрыв сети, таймаут или сбой на стороне сервера."""
    if isinstance(e, (EmptyAnswer, OSError)):
        return True
    code = getattr(e, "status_code", None) or getattr(e, "code", None)
    if code in (408, 500, 502, 503, 504):
        return True
    if isinstance(code, int):
        return False  # 400, 401, 403, 404, 429: повтор не поможет
    name = type(e).__name__.lower()
    return any(w in name for w in ("timeout", "connect", "network", "read", "protocol",
                                   "transport", "socket", "ssl", "remote"))


def ask_retry(prompt: str, key: str, model: str, status=None) -> str:
    """ask_gemini, но при плохом интернете пробует ещё раз с паузой."""
    for attempt in range(1, RETRIES + 1):
        try:
            return ask_gemini(prompt, key, model)
        except Exception as e:
            if attempt == RETRIES or not _retryable(e):
                raise
            wait = 3 * attempt
            if status:
                status(f"нет связи, повтор {attempt + 1}/{RETRIES} через {wait} с…")
            time.sleep(wait)


def generate(task: str, prompt: str, key: str, model: str, fixes: int = 2, status=None):
    """Пишет код и сам проверяет его на примерах из задания.
    Возвращает (код, проблема); проблема пустая, если код прошёл проверку."""
    examples = find_examples(task)
    code = ask_retry(prompt, key, model, status)
    for attempt in range(fixes + 1):
        if status and examples:
            status("проверяю на примере…")
        problem = check_code(code, examples)
        if not problem or attempt == fixes:
            return code, problem
        if status:
            status(f"код не прошёл пример, исправляю ({attempt + 1}/{fixes})…")
        try:
            code = ask_retry(build_prompt(task, code, problem), key, model, status)
        except Exception as e:  # уже есть код, отдаём его, а не ошибку
            return code, problem + "\n\nИсправить не получилось: " + explain_error(e)
    return code, problem


def build_prompt(task: str, code: str = "", error: str = "") -> str:
    parts = [f"Задание:\n{task or '(не указано)'}"]
    if code:
        parts.append(f"Текущий код:\n```python\n{code}\n```")
    if error:
        parts.append(f"Проблема с этим кодом:\n{error}\nНайди причину, исправь и верни весь код целиком.")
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
