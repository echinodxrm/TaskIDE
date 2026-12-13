# TaskIDE

Это обычный Python IDLE, только в окне редактора пишешь задание, а код пишет Gemini.

## Установка

Нужен Python 3.10 или новее с IDLE (на Windows и macOS он уже есть,
на Linux: `sudo apt install idle3 python3-tk`). В папке проекта:

    pip install pipx
    pipx ensurepath
    pipx install .

Открой новый терминал и запусти `taskide`. Можно сразу открыть файл: `taskide main.py`.

## Как пользоваться

1. Получи ключ на https://aistudio.google.com/apikey и задай переменную окружения `GEMINI_API_KEY`
   (Windows: `setx GEMINI_API_KEY "ключ"`, Linux/macOS: `export GEMINI_API_KEY="ключ"`), затем открой новый терминал.
   Модель выбирается в Options → «Ключ Gemini...».
2. В окне редактора напиши задание и нажми Ctrl+Enter (или Run → «Сгенерировать код»).
   Задание останется сверху комментарием, код появится под ним.
3. F5 запускает программу в Shell, как в IDLE.
4. Если программа упала: Run → «Исправить ошибку».
5. Чтобы доработать код, допиши задание сверху и снова нажми Ctrl+Enter.

## Ключ в репозитории (зашифрованный)

Чтобы ставить TaskIDE на любой компьютер прямо с GitHub, ключ хранится в `taskide/key.enc`,
зашифрованный паролем. Один раз на своём компьютере:

    python -m taskide.lock_key
    git add taskide/key.enc
    git commit -m "key"
    git push

На другом компьютере:

    git clone https://github.com/echinodxrm/TaskIDE.git
    cd TaskIDE
    pip install pipx
    pipx ensurepath
    pipx install .

При первом запросе TaskIDE спросит пароль. Расшифрованный ключ хранится только в памяти.
Если задана переменная `GEMINI_API_KEY`, пароль не спрашивается.

Пароль нужен длинный: файл лежит на GitHub, и слабый пароль можно подобрать.
Если пароль или ключ утёк, удали ключ в AI Studio, создай новый и снова запусти `lock_key`.

Ключ в открытом виде на диск не записывается; в `.taskide.json` хранится только выбранная модель.
Запрос ждёт ответа 15 секунд.
Не пиши в задании пароли и личные данные: на бесплатном тарифе Google может использовать запросы.
