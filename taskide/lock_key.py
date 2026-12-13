"""Шифрует API-ключ паролем в файл taskide/key.enc: python -m taskide.lock_key"""
from getpass import getpass

from . import ai


def main():
    key = getpass("API-ключ Gemini (не отображается): ").strip()
    password = getpass("Придумай пароль: ")
    if not key or len(password) < 8:
        raise SystemExit("Нужен ключ и пароль не короче 8 символов.")
    if getpass("Повтори пароль: ") != password:
        raise SystemExit("Пароли не совпали.")
    ai.KEY_FILE.write_text(ai.encrypt_key(key, password), encoding="utf-8")
    print(f"Готово: {ai.KEY_FILE}")


if __name__ == "__main__":
    main()
