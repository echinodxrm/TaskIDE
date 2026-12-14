"""Запускает обычный Python IDLE и добавляет в него генерацию кода через Gemini."""
import queue
import sys
import threading
import tkinter as tk
import webbrowser
from tkinter import messagebox, simpledialog, ttk

from . import ai

MARK = "# ======== Код от Gemini ========"


def split_editor(content: str):
    """Делит текст редактора на задание (до метки) и код (после метки)."""
    if MARK in content:
        task, code = content.split(MARK, 1)
    else:
        task, code = content, ""
    lines = []
    for line in task.strip().splitlines():
        s = line.strip()
        if s.startswith("#"):
            s = s[1:].strip()
        lines.append(s)
    return "\n".join(lines).strip(), code.strip()


def as_comment(task: str) -> str:
    return "\n".join(f"# {line}".rstrip() for line in task.splitlines())


def last_error(shell_text: str) -> str:
    """Последняя ошибка из окна Shell (после последнего перезапуска)."""
    part = shell_text.rsplit("RESTART", 1)[-1]
    start = part.rfind("Traceback (most recent call last)")
    if start < 0:
        return ""
    return part[start:].split("\n>>>", 1)[0].strip()[-4000:]


class KeyDialog(tk.Toplevel):
    def __init__(self, parent):
        super().__init__(parent)
        self.title("Ключ Gemini")
        self.transient(parent)
        self.resizable(False, False)
        cfg = ai.load_config()
        frame = ttk.Frame(self, padding=12)
        frame.pack(fill="both")
        ttk.Label(frame, text="API-ключ берётся из переменной GEMINI_API_KEY:").grid(
            row=0, column=0, sticky="w")
        if ai.api_key():
            status = "Ключ найден."
        elif ai.has_key_file():
            status = "Ключ зашифрован, пароль спросят при первом запросе."
        else:
            status = "Не задана. Задай и перезапусти TaskIDE."
        ttk.Label(frame, text=status).grid(row=1, column=0, sticky="w", pady=(2, 4))
        link = ttk.Label(frame, text="Получить бесплатный ключ", foreground="blue", cursor="hand2")
        link.grid(row=2, column=0, sticky="w")
        link.bind("<Button-1>", lambda e: webbrowser.open("https://aistudio.google.com/apikey"))
        ttk.Label(frame, text="Модель:").grid(row=3, column=0, sticky="w", pady=(10, 0))
        self.model = ttk.Combobox(frame, values=ai.MODELS, width=44)
        self.model.set(cfg.get("model", ai.MODELS[0]))
        self.model.grid(row=4, column=0, columnspan=2, pady=2)
        buttons = ttk.Frame(frame)
        buttons.grid(row=5, column=0, columnspan=2, sticky="e", pady=(10, 0))
        ttk.Button(buttons, text="OK", command=self.ok).pack(side="left", padx=4)
        ttk.Button(buttons, text="Отмена", command=self.destroy).pack(side="left")
        self.bind("<Return>", lambda e: self.ok())
        self.bind("<Escape>", lambda e: self.destroy())
        self.model.focus_set()
        self.grab_set()
        self.wait_window()

    def ok(self):
        ai.save_config({"model": self.model.get().strip() or ai.MODELS[0]})
        self.destroy()


class TaskAI:
    """Расширение IDLE: пункты в меню Run и Options."""

    menudefs = [
        ("run", [None,
                 ("Сгенерировать код  (Ctrl+Enter)", "<<generate-code>>"),
                 ("Исправить ошибку", "<<fix-code>>")]),
        ("options", [None, ("Ключ Gemini...", "<<gemini-key>>"),
                     ("Белый текст  (F9)", "<<white-text>>")]),
    ]

    def __init__(self, editwin):
        self.editwin = editwin
        self.text = editwin.text
        self.busy = False
        self.results = queue.Queue()
        # прямая привязка: иначе IDLE ещё и вставляет перевод строки
        for seq in ("<Control-Key-Return>", "<Control-Key-KP_Enter>"):
            self.text.bind(seq, self.generate_code_event)
        self.saved_colors = None  # цвета текста, пока он белый
        self.text.bind("<Key-F9>", self.white_text_event)

    # ----- команды меню -----
    def gemini_key_event(self, event=None):
        KeyDialog(self.editwin.top)
        return "break"

    def generate_code_event(self, event=None):
        task, code = split_editor(self.text.get("1.0", "end-1c"))
        if not task:
            self.info("Напиши задание в этом окне, затем нажми Ctrl+Enter.")
            return "break"
        self.request(task, ai.build_prompt(task, code))
        return "break"

    def fix_code_event(self, event=None):
        task, code = split_editor(self.text.get("1.0", "end-1c"))
        shell = self.editwin.flist.pyshell
        error = last_error(shell.text.get("1.0", "end-1c")) if shell else ""
        if not code:
            self.info("Сначала сгенерируй код (Ctrl+Enter).")
        elif not error:
            self.info("В окне Shell нет ошибки. Запусти программу (F5) и, если она упадёт, "
                      "нажми «Исправить ошибку».")
        else:
            self.request(task, ai.build_prompt(task, code, error))
        return "break"

    def white_text_event(self, event=None):
        """F9: весь текст в окне белый, повторное F9 возвращает цвета."""
        t = self.text
        if self.saved_colors is None:
            self.saved_colors = {"": t.cget("foreground")}
            for tag in t.tag_names():
                if tag != "sel":  # выделение оставляем видимым
                    self.saved_colors[tag] = t.tag_cget(tag, "foreground")
                    t.tag_configure(tag, foreground="white")
            t.config(foreground="white")
        else:
            for tag, color in self.saved_colors.items():
                if tag:
                    t.tag_configure(tag, foreground=color)
                else:
                    t.config(foreground=color)
            self.saved_colors = None
        return "break"

    # ----- работа с Gemini -----
    def request(self, task, prompt):
        if self.busy:
            return
        if not ai.api_key() and ai.has_key_file():
            self.unlock_key()
        elif not ai.api_key():
            KeyDialog(self.editwin.top)
        key = ai.api_key()
        if not key:
            return
        model = ai.load_config().get("model", ai.MODELS[0])
        self.busy = True
        self.task = task
        self.model = model
        self.editwin.top.title(f"{model} пишет код…")
        self.text.config(cursor="watch")

        def work():
            try:
                status = lambda msg: self.results.put(("status", msg))
                self.results.put(("ok", ai.generate(task, prompt, key, model, status=status)))
            except Exception as e:  # любую ошибку показываем пользователю
                self.results.put(("error", ai.explain_error(e)))

        threading.Thread(target=work, daemon=True).start()
        self.text.after(100, self.poll)

    def poll(self):
        try:
            kind, value = self.results.get_nowait()
        except queue.Empty:
            self.text.after(100, self.poll)
            return
        if kind == "status":  # промежуточное сообщение, ждём дальше
            self.editwin.top.title(f"{self.model}: {value}")
            self.text.after(100, self.poll)
            return
        self.busy = False
        self.text.config(cursor="xterm")
        self.editwin.saved_change_hook()  # вернуть обычный заголовок окна
        if kind == "error":
            messagebox.showerror("Gemini", value, parent=self.editwin.top)
            return
        code, problem = value
        new = f"{as_comment(self.task)}\n\n{MARK}\n{code}"
        undo = self.editwin.undo
        undo.undo_block_start()  # чтобы Ctrl+Z вернул прежний текст одним шагом
        try:
            self.text.delete("1.0", "end")
            self.text.insert("1.0", new)
        finally:
            undo.undo_block_stop()
        self.text.mark_set("insert", "1.0")
        self.text.see("insert")
        if problem:
            messagebox.showwarning("TaskIDE", "Код не прошёл пример из задания:\n\n"
                                   + problem[:1500], parent=self.editwin.top)

    def unlock_key(self):
        while True:
            password = simpledialog.askstring("TaskIDE", "Пароль от ключа:", show="*",
                                              parent=self.editwin.top)
            if not password or ai.unlock(password):
                return
            messagebox.showerror("TaskIDE", "Неверный пароль.", parent=self.editwin.top)

    def info(self, message):
        messagebox.showinfo("TaskIDE", message, parent=self.editwin.top)


def register():
    """Подключает TaskAI к IDLE, не трогая настройки самого IDLE."""
    from idlelib.config import idleConf

    sys.modules.setdefault("TaskAI", sys.modules[__name__])
    cfg = idleConf.defaultCfg["extensions"]
    if not cfg.has_section("TaskAI"):
        cfg.add_section("TaskAI")
        cfg.set("TaskAI", "enable", "True")
        cfg.set("TaskAI", "enable_shell", "False")
        cfg.add_section("TaskAI_bindings")
        cfg.set("TaskAI_bindings", "generate-code", "")
        cfg.set("TaskAI_bindings", "fix-code", "")
        cfg.set("TaskAI_bindings", "gemini-key", "")
        cfg.set("TaskAI_bindings", "white-text", "")


def main():
    try:
        from idlelib import pyshell
    except ImportError:
        sys.exit("Не найден IDLE. На Linux установи его: sudo apt install idle3 python3-tk")
    register()
    # -e: окно редактора, -i: окно Shell; остальное (имена файлов) как у IDLE
    sys.argv = [sys.argv[0], "-e", "-i", *sys.argv[1:]]
    pyshell.main()
