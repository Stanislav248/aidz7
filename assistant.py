import asyncio
import io
import json
import mimetypes
import os
import threading
import wave
from pathlib import Path
from tkinter import filedialog

import customtkinter as ctk
import edge_tts
import pygame
import sounddevice as sd
from google import genai
from google.genai import types

ROOT = Path(__file__).parent
SETTINGS_FILE = ROOT / "settings.json"
HISTORY_FILE = ROOT / "history.json"
AUDIO_FILE = ROOT / "reply.mp3"
MODEL = "gemini-3.8-flash"
RATE = 16000
VOICES = {
    "Українська": {"Жіночий": "uk-UA-PolinaNeural", "Чоловічий": "uk-UA-OstapNeural"},
    "English": {"Жіночий": "en-US-AriaNeural", "Чоловічий": "en-US-GuyNeural"},
}
STYLES = {
    "Дружній": "Відповідай тепло й дружньо.",
    "Офіційний": "Відповідай ввічливо та офіційно.",
    "Короткий": "Відповідай дуже коротко.",
    "Детальний": "Відповідай детально, з прикладами.",
}
DEFAULTS = {"name": "Користувач", "voice": "Жіночий", "language": "Українська", "style": "Дружній", "speak": True}


def load_json(path, default):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (FileNotFoundError, json.JSONDecodeError):
        return default


def save_json(path, data):
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")


def api_key():
    key_file = ROOT / "api_key.txt"
    if key_file.exists():
        return key_file.read_text(encoding="utf-8-sig").strip()
    return os.getenv("GEMINI_API_KEY", "")


def ask_gemini(contents, instruction=None):
    client = genai.Client(api_key=api_key())
    config = types.GenerateContentConfig(system_instruction=instruction)
    return client.models.generate_content(model=MODEL, contents=contents, config=config).text or "Немає відповіді."


def file_part(path):
    suffix = path.suffix.lower()
    if suffix in (".txt", ".csv"):
        data = path.read_bytes()
        try:
            text = data.decode("utf-8-sig")
        except UnicodeDecodeError:
            text = data.decode("cp1251", errors="replace")
        return types.Part.from_text(text=f"Файл {path.name}:\n{text}")
    mime = mimetypes.guess_type(path.name)[0] or "image/jpeg"
    return types.Part.from_bytes(data=path.read_bytes(), mime_type=mime)


class Assistant(ctk.CTk):
    def __init__(self):
        super().__init__()
        self.title("AI-асистент")
        self.geometry("900x620")
        self.settings = {**DEFAULTS, **load_json(SETTINGS_FILE, {})}
        self.history = load_json(HISTORY_FILE, [])
        self.attachment = None
        self.stream = None
        self.frames = []
        self.busy = False
        pygame.mixer.init()
        self.build()
        self.show_history()

    def build(self):
        side = ctk.CTkFrame(self, width=220)
        side.pack(side="left", fill="y", padx=10, pady=10)
        ctk.CTkLabel(side, text="Налаштування", font=("", 18, "bold")).pack(pady=10)
        ctk.CTkLabel(side, text="Ваше ім'я").pack()
        self.name = ctk.CTkEntry(side, width=190)
        self.name.insert(0, self.settings["name"])
        self.name.pack(padx=10)
        self.menus = {}
        options = [("voice", "Голос", ["Жіночий", "Чоловічий"]), ("language", "Мова", list(VOICES)), ("style", "Стиль відповідей", list(STYLES))]
        for key, label, values in options:
            ctk.CTkLabel(side, text=label).pack(pady=(10, 0))
            menu = ctk.CTkOptionMenu(side, values=values, width=190, command=lambda _: self.save_settings())
            menu.set(self.settings[key])
            menu.pack()
            self.menus[key] = menu
        self.speak = ctk.CTkSwitch(side, text="Озвучувати", command=self.save_settings)
        if self.settings["speak"]:
            self.speak.select()
        self.speak.pack(pady=15)
        ctk.CTkButton(side, text="Зупинити голос", command=pygame.mixer.music.stop).pack(pady=5)
        ctk.CTkButton(side, text="Новий чат", command=self.new_chat).pack(pady=5)
        ctk.CTkButton(side, text="Зберегти чат у TXT", command=self.export_chat).pack(pady=5)

        self.chat = ctk.CTkTextbox(self, wrap="word", font=("", 15), state="disabled")
        self.chat.pack(fill="both", expand=True, padx=(0, 10), pady=(10, 5))
        self.status = ctk.CTkLabel(self, text="", anchor="w")
        self.status.pack(fill="x", padx=(0, 10))
        bottom = ctk.CTkFrame(self, fg_color="transparent")
        bottom.pack(fill="x", padx=(0, 10), pady=10)
        ctk.CTkButton(bottom, text="Файл", width=60, command=self.attach).pack(side="left")
        ctk.CTkButton(bottom, text="✕", width=30, command=self.detach).pack(side="left", padx=4)
        self.mic = ctk.CTkButton(bottom, text="🎤 Запис", width=90, command=self.toggle_mic)
        self.mic.pack(side="left")
        self.entry = ctk.CTkEntry(bottom, placeholder_text="Напишіть повідомлення…")
        self.entry.pack(side="left", fill="x", expand=True, padx=6)
        self.entry.bind("<Return>", lambda _: self.send())
        ctk.CTkButton(bottom, text="Надіслати", width=90, command=self.send).pack(side="left")

    def save_settings(self):
        self.settings = {key: menu.get() for key, menu in self.menus.items()}
        self.settings["name"] = self.name.get().strip() or "Користувач"
        self.settings["speak"] = bool(self.speak.get())
        save_json(SETTINGS_FILE, self.settings)

    def write(self, role, text):
        who = self.settings["name"] if role == "user" else "Асистент"
        self.chat.configure(state="normal")
        self.chat.insert("end", f"{who}: {text}\n\n")
        self.chat.configure(state="disabled")
        self.chat.see("end")

    def show_history(self):
        self.chat.configure(state="normal")
        self.chat.delete("1.0", "end")
        self.chat.configure(state="disabled")
        for message in self.history:
            self.write(message["role"], message["text"])

    def new_chat(self):
        if self.busy:
            return
        if self.history:
            self.export_chat()
        self.history = []
        save_json(HISTORY_FILE, self.history)
        self.detach()
        self.show_history()

    def export_chat(self):
        path = filedialog.asksaveasfilename(defaultextension=".txt", filetypes=[("Text", "*.txt")])
        if path:
            Path(path).write_text(self.chat.get("1.0", "end"), encoding="utf-8")

    def attach(self):
        path = filedialog.askopenfilename(filetypes=[("Документи та зображення", "*.txt *.csv *.pdf *.png *.jpg *.jpeg *.webp")])
        if path:
            self.attachment = Path(path)
            self.status.configure(text=f"Прикріплено: {self.attachment.name}")

    def detach(self):
        self.attachment = None
        self.status.configure(text="")

    def run(self, work, done):
        self.busy = True
        self.status.configure(text="Обробляю…")

        def task():
            try:
                result = work()
                self.after(0, lambda: finish(result))
            except Exception as error:
                message = f"Помилка: {error}"
                self.after(0, lambda: fail(message))

        def finish(result):
            self.busy = False
            self.status.configure(text=f"Прикріплено: {self.attachment.name}" if self.attachment else "")
            done(result)

        def fail(message):
            self.busy = False
            self.status.configure(text=message[:120])

        threading.Thread(target=task, daemon=True).start()

    def send(self):
        text = self.entry.get().strip()
        if not text or self.busy:
            return
        self.save_settings()
        settings = dict(self.settings)
        history = self.history[-20:]
        attachment = self.attachment

        def work():
            contents = [types.Content(role=m["role"], parts=[types.Part.from_text(text=m["text"])]) for m in history]
            parts = [file_part(attachment)] if attachment else []
            parts.append(types.Part.from_text(text=text))
            contents.append(types.Content(role="user", parts=parts))
            instruction = (f"Ти голосовий асистент. Користувача звати {settings['name']}. "
                           f"Мова відповіді: {settings['language']}. {STYLES[settings['style']]} "
                           "Пиши без Markdown-розмітки.")
            return ask_gemini(contents, instruction)

        def done(reply):
            self.entry.delete(0, "end")
            self.history += [{"role": "user", "text": text}, {"role": "model", "text": reply}]
            save_json(HISTORY_FILE, self.history)
            self.write("user", text)
            self.write("model", reply)
            if settings["speak"]:
                voice = VOICES[settings["language"]][settings["voice"]]
                threading.Thread(target=self.say, args=(reply, voice), daemon=True).start()

        self.run(work, done)

    def say(self, text, voice):
        try:
            pygame.mixer.music.stop()
            pygame.mixer.music.unload()
            asyncio.run(edge_tts.Communicate(text, voice).save(str(AUDIO_FILE)))
            pygame.mixer.music.load(str(AUDIO_FILE))
            pygame.mixer.music.play()
        except Exception as error:
            message = f"Не вдалося озвучити: {error}"
            self.after(0, lambda: self.status.configure(text=message[:120]))

    def toggle_mic(self):
        if self.stream:
            self.stream.stop()
            self.stream.close()
            self.stream = None
            self.mic.configure(text="🎤 Запис")
            self.recognize(b"".join(self.frames))
        elif not self.busy:
            pygame.mixer.music.stop()
            self.frames = []
            try:
                self.stream = sd.RawInputStream(samplerate=RATE, channels=1, dtype="int16",
                                                callback=lambda data, *_: self.frames.append(bytes(data)))
                self.stream.start()
            except Exception as error:
                self.stream = None
                self.status.configure(text=f"Мікрофон недоступний: {error}"[:120])
                return
            self.mic.configure(text="⏹ Стоп")

    def recognize(self, audio):
        if not audio or self.busy:
            return
        buffer = io.BytesIO()
        with wave.open(buffer, "wb") as wav:
            wav.setnchannels(1)
            wav.setsampwidth(2)
            wav.setframerate(RATE)
            wav.writeframes(audio)

        def work():
            part = types.Part.from_bytes(data=buffer.getvalue(), mime_type="audio/wav")
            return ask_gemini([part, "Запиши дослівно, що сказано. Поверни лише текст."])

        def done(text):
            self.entry.delete(0, "end")
            self.entry.insert(0, text.strip())
            self.send()

        self.run(work, done)


if __name__ == "__main__":
    Assistant().mainloop()
