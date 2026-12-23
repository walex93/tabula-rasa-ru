import ctypes
import os
import re
import shutil
import sys
import threading
import tkinter as tk
from tkinter import filedialog, messagebox, ttk
import zipfile

AUTHOR = "walex"
APP_TITLE = f"Tabula Rasa 1.16.5.0 — Русификатор by {AUTHOR}"
PAYLOAD_NAME = "payload.zip"
ICON_NAME = "app_icon.ico"
TARGET_ZIP_REL = os.path.join("data", "game.zip")
TARGET_XML_REL = os.path.join("data", "xml", "Tabula_Rasa_UI_EXPORT.xml")
BAK_SUFFIX = ".ru_bak"

FONT_ATTR_RE = re.compile(r'(faceName\s*=\s*["\'])MS UI Gothic(["\'])', re.IGNORECASE)
TAHOMA_ATTR_RE = re.compile(r'faceName\s*=\s*["\']Tahoma["\']', re.IGNORECASE)

# Палитра в духе интерфейса Tabula Rasa
C_BG = "#090e17"
C_HEADER = "#0d1626"
C_PANEL = "#101a2a"
C_PANEL_BORDER = "#1f3550"
C_INPUT_BG = "#070c14"
C_LOG_BG = "#060a11"
C_FOOTER = "#070b12"
C_PRIMARY = "#0284c7"
C_PRIMARY_HOVER = "#0ea5e9"
C_PRIMARY_PRESS = "#0369a1"
C_ACCENT = "#38bdf8"
C_ACCENT_SOFT = "#0d2538"
C_ACCENT_BORDER = "#1f5a7a"
C_SEC = "#162336"
C_SEC_HOVER = "#20334f"
C_DISABLED_BG = "#111a28"
C_DISABLED_FG = "#51657c"
C_TEXT = "#e6eef8"
C_MUTED = "#7e96b2"
C_OK = "#4ade80"
C_WARN = "#fbbf24"
C_ERR = "#f87171"


def enable_dpi_awareness() -> None:
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(1)
    except Exception:
        try:
            ctypes.windll.user32.SetProcessDPIAware()
        except Exception:
            pass


def apply_dark_titlebar(root: tk.Tk) -> None:
    try:
        root.update_idletasks()
        hwnd = ctypes.windll.user32.GetParent(root.winfo_id()) or root.winfo_id()
        value = ctypes.c_int(1)
        for attr in (20, 19):  # Windows 11 / 10 (1809+)
            res = ctypes.windll.dwmapi.DwmSetWindowAttribute(
                hwnd, attr, ctypes.byref(value), ctypes.sizeof(value)
            )
            if res == 0:
                break
    except Exception:
        pass


def resource_path(name: str) -> str:
    base = getattr(sys, "_MEIPASS", os.path.dirname(os.path.abspath(__file__)))
    return os.path.join(base, name)


def has_game_files(folder: str) -> bool:
    return (
        bool(folder)
        and os.path.isfile(os.path.join(folder, TARGET_ZIP_REL))
        and os.path.isfile(os.path.join(folder, TARGET_XML_REL))
    )


def has_backups(folder: str) -> bool:
    return (
        bool(folder)
        and (
            os.path.isfile(os.path.join(folder, TARGET_ZIP_REL + BAK_SUFFIX))
            or os.path.isfile(os.path.join(folder, TARGET_XML_REL + BAK_SUFFIX))
        )
    )


def detect_game_dir() -> str:
    app_dir = (
        os.path.dirname(sys.executable)
        if getattr(sys, "frozen", False)
        else os.path.dirname(os.path.abspath(__file__))
    )
    for cand in (app_dir, os.getcwd(), os.path.dirname(app_dir)):
        if has_game_files(cand):
            return cand
    return app_dir


def check_writable(path: str) -> None:
    try:
        with open(path, "r+b"):
            pass
    except PermissionError as exc:
        raise RuntimeError(
            f"Нет доступа на запись к файлу:\n{path}\n\n"
            "Закройте игру Tabula Rasa. Если игра установлена в Program Files, "
            "запустите установщик от имени администратора."
        ) from exc


def decode_preserve_meta(raw: bytes):
    if raw.startswith(b"\xef\xbb\xbf"):
        return raw[3:].decode("utf-8"), "utf-8", b"\xef\xbb\xbf"
    if raw.startswith(b"\xff\xfe"):
        return raw[2:].decode("utf-16-le"), "utf-16-le", b"\xff\xfe"
    if raw.startswith(b"\xfe\xff"):
        return raw[2:].decode("utf-16-be"), "utf-16-be", b"\xfe\xff"
    try:
        return raw.decode("utf-8"), "utf-8", b""
    except UnicodeDecodeError:
        return raw.decode("cp1251"), "cp1251", b""


def atomic_write_bytes(path: str, data: bytes) -> None:
    tmp = path + ".ru_tmp"
    try:
        with open(tmp, "wb") as f:
            f.write(data)
        os.replace(tmp, path)
    except Exception:
        if os.path.exists(tmp):
            try:
                os.remove(tmp)
            except OSError:
                pass
        raise


def patch_ui_xml(xml_path: str, log_cb) -> int:
    raw = open(xml_path, "rb").read()
    text, enc, bom = decode_preserve_meta(raw)
    new_text, count = FONT_ATTR_RE.subn(r"\1Tahoma\2", text)
    if count > 0:
        atomic_write_bytes(xml_path, bom + new_text.encode(enc))
        log_cb(f"[OK] Шрифт в XML обновлён (MS UI Gothic → Tahoma): {count} замен(ы)")
    elif TAHOMA_ATTR_RE.search(text):
        log_cb("[INFO] В XML шрифт Tahoma уже прописан.")
    else:
        if "ms ui gothic" in text.lower():
            log_cb("[!] Найдено 'MS UI Gothic' вне faceName=... — проверьте шрифт вручную.")
        else:
            log_cb("[!] В XML не найдены ни MS UI Gothic, ни Tahoma — файл не изменён.")
    return count


def patch_game_zip(game_zip: str, payload_zip: str, log_cb, prog_cb, status_cb) -> int:
    free = shutil.disk_usage(os.path.dirname(game_zip)).free
    needed = os.path.getsize(game_zip) + 50 * 1024 * 1024
    if free < needed:
        raise RuntimeError("Недостаточно свободного места на диске для пересборки game.zip.")

    tmp_zip = game_zip + ".ru_tmp"
    try:
        with zipfile.ZipFile(payload_zip, "r") as pld:
            payload_infos = [
                i for i in pld.infolist()
                if not i.is_dir()
                and i.filename.replace("\\", "/").lower().startswith("generated/client/language/english/")
                and i.filename.lower().endswith(".py")
            ]
            if not payload_infos:
                raise RuntimeError("Встроенный payload.zip пуст или повреждён.")

            expected_py = set()
            skip_names = set()
            for pi in payload_infos:
                low = pi.filename.replace("\\", "/").lower()
                stem = low[:-3]
                expected_py.add(low)
                skip_names.update((stem + ".py", stem + ".pyc", stem + ".pyo"))

            removed = 0
            status_cb("Пересборка архива game.zip...")
            with zipfile.ZipFile(game_zip, "r") as src, zipfile.ZipFile(
                tmp_zip, "w", allowZip64=True
            ) as dst:
                src_infos = src.infolist()
                total = len(src_infos) + len(payload_infos)
                done = 0

                for info in src_infos:
                    norm_low = info.filename.replace("\\", "/").lower()
                    if norm_low in skip_names:
                        removed += 1
                    else:
                        dt = info.date_time
                        if dt[0] < 1980:
                            dt = (1980, 1, 1, 0, 0, 0)
                        out_info = zipfile.ZipInfo(filename=info.filename, date_time=dt)
                        out_info.compress_type = info.compress_type
                        out_info.external_attr = info.external_attr
                        out_info.create_system = info.create_system
                        out_info.comment = info.comment
                        dst.writestr(out_info, src.read(info))
                    done += 1
                    if done % 150 == 0 or done == total:
                        prog_cb(int(done * 88 / max(total, 1)))

                for pi in payload_infos:
                    norm = pi.filename.replace("\\", "/")
                    dt = pi.date_time
                    if dt[0] < 1980:
                        dt = (1980, 1, 1, 0, 0, 0)
                    out_info = zipfile.ZipInfo(filename=norm, date_time=dt)
                    out_info.compress_type = zipfile.ZIP_STORED
                    out_info.external_attr = 0o644 << 16
                    dst.writestr(out_info, pld.read(pi))
                    done += 1
                    if done % 10 == 0 or done == total:
                        prog_cb(int(done * 88 / max(total, 1)))

        status_cb("Проверка целостности game.zip...")
        prog_cb(92)
        log_cb(f"[INFO] Проверка целостности архива (заменено старых записей: {removed})...")
        with zipfile.ZipFile(tmp_zip, "r") as chk:
            bad = chk.testzip()
            if bad is not None:
                raise RuntimeError(f"Ошибка целостности в архиве на файле: {bad}")
            chk_names = {n.replace("\\", "/").lower() for n in chk.namelist()}
            missing = [p for p in expected_py if p not in chk_names]
            if missing:
                raise RuntimeError(f"Не попали словари: {missing[:5]}")
        prog_cb(97)

        os.replace(tmp_zip, game_zip)
        log_cb(f"[OK] game.zip обновлён ({len(payload_infos)} словарей, ZIP_STORED).")
        return len(payload_infos)
    except Exception:
        if os.path.exists(tmp_zip):
            try:
                os.remove(tmp_zip)
            except OSError:
                pass
        raise


class FlatButton(tk.Button):
    def __init__(
        self,
        parent,
        text,
        command,
        bg,
        hover_bg,
        fg,
        active_bg=None,
        border_color=None,
        font=("Segoe UI", 9, "bold"),
        padx=14,
        pady=8,
        **kwargs,
    ):
        self._bg_normal = bg
        self._bg_hover = hover_bg
        self._fg_normal = fg
        self._border_normal = border_color or bg
        super().__init__(
            parent,
            text=text,
            command=command,
            bg=bg,
            fg=fg,
            activebackground=active_bg or hover_bg,
            activeforeground=fg,
            disabledforeground=C_DISABLED_FG,
            relief="flat",
            bd=0,
            highlightthickness=1 if border_color else 0,
            highlightbackground=self._border_normal,
            highlightcolor=self._border_normal,
            cursor="hand2",
            font=font,
            padx=padx,
            pady=pady,
            **kwargs,
        )
        self.bind("<Enter>", self._on_enter)
        self.bind("<Leave>", self._on_leave)

    def _on_enter(self, _event=None):
        if str(self["state"]) == "normal":
            self.configure(bg=self._bg_hover)

    def _on_leave(self, _event=None):
        if str(self["state"]) == "normal":
            self.configure(bg=self._bg_normal)

    def set_enabled(self, enabled: bool) -> None:
        if enabled:
            self.configure(
                state="normal",
                bg=self._bg_normal,
                fg=self._fg_normal,
                cursor="hand2",
                highlightbackground=self._border_normal,
            )
        else:
            self.configure(
                state="disabled",
                bg=C_DISABLED_BG,
                fg=C_DISABLED_FG,
                cursor="arrow",
                highlightbackground=C_PANEL_BORDER,
            )


class InstallerApp:
    def __init__(self, root: tk.Tk) -> None:
        self.root = root
        self.root.title(APP_TITLE)
        self.root.configure(bg=C_BG)
        self.root.resizable(False, False)

        icon_p = resource_path(ICON_NAME)
        if os.path.isfile(icon_p):
            try:
                self.root.iconbitmap(icon_p)
            except Exception:
                pass

        try:
            self.scale = max(1.0, self.root.winfo_fpixels("1i") / 96.0)
        except Exception:
            self.scale = 1.0

        self.dir_var = tk.StringVar(value=detect_game_dir())
        self.status_var = tk.StringVar(value="Готов к установке")
        self.pct_var = tk.StringVar(value="0%")
        self.busy = False

        self._setup_styles()
        self._build_header()
        self._build_body()
        self._build_footer()
        self._fit_and_center()
        apply_dark_titlebar(self.root)

        self.log(f"[INFO] Установщик локализации Tabula Rasa 1.16.5.0 (сборка: {AUTHOR})")
        self.log("Перед запуском установки полностью закройте клиент игры.")
        self.dir_var.trace_add("write", lambda *_: self._refresh_dir_status())
        self._refresh_dir_status()

    def _setup_styles(self) -> None:
        style = ttk.Style()
        try:
            style.theme_use("clam")
        except Exception:
            pass
        style.configure(
            "TR.Horizontal.TProgressbar",
            troughcolor=C_LOG_BG,
            background=C_ACCENT,
            bordercolor=C_PANEL_BORDER,
            lightcolor=C_ACCENT,
            darkcolor=C_PRIMARY,
            thickness=max(8, int(8 * self.scale)),
        )
        style.configure(
            "TR.Vertical.TScrollbar",
            troughcolor=C_LOG_BG,
            background="#223752",
            bordercolor=C_LOG_BG,
            arrowcolor=C_MUTED,
            darkcolor="#223752",
            lightcolor="#223752",
            gripcount=0,
        )
        style.map(
            "TR.Vertical.TScrollbar",
            background=[("active", "#325178"), ("pressed", C_PRIMARY)],
        )

    def _build_header(self) -> None:
        # Верхняя светящаяся полоса
        tk.Frame(self.root, bg=C_ACCENT, height=max(3, int(3 * self.scale))).pack(fill="x")

        header = tk.Frame(self.root, bg=C_HEADER, padx=20, pady=15)
        header.pack(fill="x")

        # Векторная эмблема TR на Canvas
        s = int(50 * self.scale)
        emblem = tk.Canvas(header, width=s, height=s, bg=C_HEADER, highlightthickness=0, bd=0)
        emblem.pack(side="left", padx=(0, 14))
        pts = [
            0.18 * s, 0.04 * s,
            0.82 * s, 0.04 * s,
            0.96 * s, 0.18 * s,
            0.96 * s, 0.82 * s,
            0.82 * s, 0.96 * s,
            0.18 * s, 0.96 * s,
            0.04 * s, 0.82 * s,
            0.04 * s, 0.18 * s,
        ]
        emblem.create_polygon(pts, fill="#0b1d33", outline=C_ACCENT, width=max(2, int(2 * self.scale)))
        emblem.create_text(
            s / 2, s / 2 + 1, text="TR", fill="#eaf6ff", font=("Segoe UI", 15, "bold")
        )

        # Заголовок и подзаголовок
        title_box = tk.Frame(header, bg=C_HEADER)
        title_box.pack(side="left", fill="y")
        tk.Label(
            title_box,
            text="TABULA RASA",
            bg=C_HEADER,
            fg="#f4f9ff",
            font=("Segoe UI", 17, "bold"),
        ).pack(anchor="w")
        tk.Label(
            title_box,
            text="РУССКАЯ ЛОКАЛИЗАЦИЯ  •  ВЕРСИЯ КЛИЕНТА 1.16.5.0",
            bg=C_HEADER,
            fg=C_ACCENT,
            font=("Segoe UI", 8, "bold"),
        ).pack(anchor="w", pady=(1, 0))

        # Бейдж автора walex справа
        badge = tk.Frame(
            header,
            bg=C_ACCENT_SOFT,
            highlightthickness=1,
            highlightbackground=C_ACCENT_BORDER,
            padx=12,
            pady=5,
        )
        badge.pack(side="right", anchor="center")
        tk.Label(
            badge,
            text="СБОРКА",
            bg=C_ACCENT_SOFT,
            fg=C_MUTED,
            font=("Segoe UI", 7, "bold"),
        ).pack(anchor="center")
        tk.Label(
            badge,
            text=f"by {AUTHOR}",
            bg=C_ACCENT_SOFT,
            fg="#7dd3fc",
            font=("Segoe UI", 10, "bold"),
        ).pack(anchor="center")

        # Нижняя линия под шапкой с левым циановым акцентом
        sep = tk.Frame(self.root, bg=C_PANEL_BORDER, height=1)
        sep.pack(fill="x")
        tk.Frame(sep, bg=C_ACCENT, width=int(160 * self.scale), height=1).pack(side="left")

    def _build_body(self) -> None:
        body = tk.Frame(self.root, bg=C_BG, padx=20, pady=15)
        body.pack(fill="both", expand=True)

        # Карточка выбора папки
        card_dir = tk.Frame(
            body,
            bg=C_PANEL,
            highlightthickness=1,
            highlightbackground=C_PANEL_BORDER,
            padx=14,
            pady=12,
        )
        card_dir.pack(fill="x")

        tk.Label(
            card_dir,
            text="ПАПКА КЛИЕНТА ИГРЫ",
            bg=C_PANEL,
            fg=C_MUTED,
            font=("Segoe UI", 8, "bold"),
        ).pack(anchor="w", pady=(0, 6))

        path_row = tk.Frame(card_dir, bg=C_PANEL)
        path_row.pack(fill="x")

        self.entry = tk.Entry(
            path_row,
            textvariable=self.dir_var,
            bg=C_INPUT_BG,
            fg=C_TEXT,
            insertbackground=C_ACCENT,
            disabledbackground=C_DISABLED_BG,
            disabledforeground=C_DISABLED_FG,
            relief="flat",
            bd=0,
            highlightthickness=1,
            highlightbackground="#243c59",
            highlightcolor=C_ACCENT,
            font=("Consolas", 9),
        )
        self.entry.pack(side="left", fill="x", expand=True, ipady=7, padx=(0, 8))

        self.browse_btn = FlatButton(
            path_row,
            text="Обзор...",
            command=self.on_browse,
            bg=C_SEC,
            hover_bg=C_SEC_HOVER,
            fg=C_TEXT,
            border_color="#2a4566",
            font=("Segoe UI", 9, "bold"),
            padx=14,
            pady=5,
        )
        self.browse_btn.pack(side="right")

        self.dir_status_lbl = tk.Label(
            card_dir,
            text="",
            bg=C_PANEL,
            fg=C_MUTED,
            font=("Segoe UI", 8),
        )
        self.dir_status_lbl.pack(anchor="w", pady=(7, 0))

        # Ряд основных кнопок
        btn_row = tk.Frame(body, bg=C_BG)
        btn_row.pack(fill="x", pady=(14, 12))

        self.install_btn = FlatButton(
            btn_row,
            text="УСТАНОВИТЬ РУСИФИКАТОР",
            command=self.on_install,
            bg=C_PRIMARY,
            hover_bg=C_PRIMARY_HOVER,
            active_bg=C_PRIMARY_PRESS,
            fg="#ffffff",
            border_color=C_ACCENT,
            font=("Segoe UI", 10, "bold"),
            padx=18,
            pady=10,
        )
        self.install_btn.pack(side="left", fill="x", expand=True, padx=(0, 10))

        self.restore_btn = FlatButton(
            btn_row,
            text="Откатить к оригиналу",
            command=self.on_restore,
            bg=C_SEC,
            hover_bg=C_SEC_HOVER,
            fg=C_TEXT,
            border_color="#2a4566",
            font=("Segoe UI", 9, "bold"),
            padx=16,
            pady=10,
        )
        self.restore_btn.pack(side="right")

        # Прогресс-бар с подписью и процентами
        prog_hdr = tk.Frame(body, bg=C_BG)
        prog_hdr.pack(fill="x", pady=(0, 4))
        tk.Label(
            prog_hdr,
            textvariable=self.status_var,
            bg=C_BG,
            fg=C_TEXT,
            font=("Segoe UI", 8, "bold"),
        ).pack(side="left")
        tk.Label(
            prog_hdr,
            textvariable=self.pct_var,
            bg=C_BG,
            fg=C_ACCENT,
            font=("Consolas", 9, "bold"),
        ).pack(side="right")

        self.progress = ttk.Progressbar(
            body, style="TR.Horizontal.TProgressbar", mode="determinate", maximum=100
        )
        self.progress.pack(fill="x", pady=(0, 12))

        # Карточка журнала
        log_hdr = tk.Frame(body, bg=C_BG)
        log_hdr.pack(fill="x", pady=(0, 4))
        tk.Label(
            log_hdr,
            text="ЖУРНАЛ ОПЕРАЦИЙ",
            bg=C_BG,
            fg=C_MUTED,
            font=("Segoe UI", 8, "bold"),
        ).pack(side="left")
        tk.Label(
            log_hdr,
            text="Перед патчем закройте игру",
            bg=C_BG,
            fg="#5a728d",
            font=("Segoe UI", 8),
        ).pack(side="right")

        log_frame = tk.Frame(
            body,
            bg=C_LOG_BG,
            highlightthickness=1,
            highlightbackground=C_PANEL_BORDER,
        )
        log_frame.pack(fill="both", expand=True)

        scroll = ttk.Scrollbar(log_frame, style="TR.Vertical.TScrollbar", orient="vertical")
        scroll.pack(side="right", fill="y")

        self.log_box = tk.Text(
            log_frame,
            width=70,
            height=10,
            bg=C_LOG_BG,
            fg="#cbd5e1",
            insertbackground=C_ACCENT,
            selectbackground="#1d4ed8",
            relief="flat",
            bd=0,
            padx=10,
            pady=8,
            wrap="word",
            state="disabled",
            font=("Consolas", 9),
            yscrollcommand=scroll.set,
        )
        self.log_box.pack(side="left", fill="both", expand=True)
        scroll.configure(command=self.log_box.yview)

        self.log_box.tag_configure("ok", foreground=C_OK)
        self.log_box.tag_configure("info", foreground=C_ACCENT)
        self.log_box.tag_configure("warn", foreground=C_WARN)
        self.log_box.tag_configure("err", foreground=C_ERR)
        self.log_box.tag_configure("normal", foreground="#cbd5e1")

    def _build_footer(self) -> None:
        tk.Frame(self.root, bg=C_PANEL_BORDER, height=1).pack(fill="x")
        footer = tk.Frame(self.root, bg=C_FOOTER, padx=20, pady=8)
        footer.pack(fill="x")

        left = tk.Frame(footer, bg=C_FOOTER)
        left.pack(side="left")
        tk.Label(
            left,
            text="Локализация и установщик: ",
            bg=C_FOOTER,
            fg=C_MUTED,
            font=("Segoe UI", 8),
        ).pack(side="left")
        tk.Label(
            left,
            text=AUTHOR,
            bg=C_FOOTER,
            fg=C_ACCENT,
            font=("Segoe UI", 8, "bold"),
        ).pack(side="left")

        tk.Label(
            footer,
            text="Язык в настройках игры: English",
            bg=C_FOOTER,
            fg="#5f7791",
            font=("Segoe UI", 8),
        ).pack(side="right")

    def _fit_and_center(self) -> None:
        self.root.update_idletasks()
        sw = self.root.winfo_screenwidth()
        sh = self.root.winfo_screenheight()
        w = min(max(int(640 * self.scale), self.root.winfo_reqwidth()), sw - 40)
        h = min(self.root.winfo_reqheight(), sh - 60)
        x = max(0, (sw - w) // 2)
        y = max(0, (sh - h) // 2)
        self.root.geometry(f"{w}x{h}+{x}+{y}")

    def _refresh_dir_status(self) -> None:
        gd = self.dir_var.get().strip()
        if has_game_files(gd):
            if has_backups(gd):
                self.dir_status_lbl.configure(
                    text="● Клиент найден (game.zip и UI XML)  •  есть резервная копия для отката",
                    fg=C_OK,
                )
            else:
                self.dir_status_lbl.configure(
                    text="● Клиент найден: game.zip и Tabula_Rasa_UI_EXPORT.xml на месте",
                    fg=C_OK,
                )
        else:
            self.dir_status_lbl.configure(
                text="● Укажите корневую папку Tabula Rasa 1.16.5.0 (с подпапкой data)",
                fg=C_WARN,
            )
        if not self.busy:
            self.restore_btn.set_enabled(has_backups(gd))

    def log(self, msg: str) -> None:
        if msg.startswith("[OK]"):
            tag = "ok"
        elif msg.startswith("[INFO]"):
            tag = "info"
        elif msg.startswith("[!]"):
            tag = "warn"
        elif msg.startswith("[ERR]"):
            tag = "err"
        else:
            tag = "normal"

        def _append():
            self.log_box.configure(state="normal")
            self.log_box.insert("end", msg + "\n", tag)
            self.log_box.see("end")
            self.log_box.configure(state="disabled")

        self.root.after(0, _append)

    def set_progress(self, val: int) -> None:
        clamped = max(0, min(100, int(val)))
        self.root.after(
            0,
            lambda: (self.progress.configure(value=clamped), self.pct_var.set(f"{clamped}%")),
        )

    def set_status(self, text: str) -> None:
        self.root.after(0, lambda: self.status_var.set(text))

    def set_busy(self, busy: bool) -> None:
        self.busy = busy

        def _apply():
            self.install_btn.set_enabled(not busy)
            self.browse_btn.set_enabled(not busy)
            self.entry.configure(state="disabled" if busy else "normal")
            if busy:
                self.restore_btn.set_enabled(False)
            else:
                self._refresh_dir_status()

        self.root.after(0, _apply)

    def on_browse(self) -> None:
        chosen = filedialog.askdirectory(
            title="Выберите папку Tabula Rasa 1.16.5.0",
            initialdir=self.dir_var.get() or os.getcwd(),
        )
        if chosen:
            self.dir_var.set(chosen)

    def on_install(self) -> None:
        game_dir = self.dir_var.get().strip()
        if not has_game_files(game_dir):
            messagebox.showerror(
                "Клиент не найден",
                "В выбранной папке не найдены:\n"
                f"• {TARGET_ZIP_REL}\n"
                f"• {TARGET_XML_REL}\n\n"
                "Укажите корневую папку Tabula Rasa 1.16.5.0.",
            )
            return

        payload = resource_path(PAYLOAD_NAME)
        if not os.path.isfile(payload):
            messagebox.showerror("Ошибка", f"Не найден встроенный архив {PAYLOAD_NAME}.")
            return

        self.set_busy(True)
        self.set_progress(0)
        self.set_status("Подготовка файлов...")
        threading.Thread(target=self._run_install, args=(game_dir, payload), daemon=True).start()

    def _run_install(self, game_dir: str, payload: str) -> None:
        try:
            game_zip = os.path.join(game_dir, TARGET_ZIP_REL)
            ui_xml = os.path.join(game_dir, TARGET_XML_REL)
            check_writable(game_zip)
            check_writable(ui_xml)

            self.set_status("Создание резервных копий...")
            for path in (game_zip, ui_xml):
                bak = path + BAK_SUFFIX
                if not os.path.exists(bak):
                    self.log(f"[INFO] Резервная копия: {os.path.basename(bak)}")
                    shutil.copy2(path, bak)
                else:
                    self.log(f"[INFO] Резервная копия уже существует: {os.path.basename(bak)}")

            count = patch_game_zip(game_zip, payload, self.log, self.set_progress, self.set_status)
            self.set_status("Настройка шрифта Tahoma...")
            patch_ui_xml(ui_xml, self.log)
            self.set_progress(100)
            self.set_status("Установка завершена")
            self.log(f"[OK] Готово! Можно запускать Tabula Rasa. (сборка: {AUTHOR})")
            self.root.after(
                0,
                lambda: messagebox.showinfo(
                    "Готово",
                    f"Русификатор успешно установлен!\n\n"
                    f"Обновлено словарей: {count}\n"
                    f"Резервные копии сохранены с расширением {BAK_SUFFIX}.\n"
                    "В настройках игры должен быть выбран английский язык (English).\n\n"
                    f"Сборка: {AUTHOR}",
                ),
            )
        except Exception as exc:
            self.set_status("Ошибка установки")
            self.log(f"[ERR] {exc}")
            self.root.after(0, lambda: messagebox.showerror("Ошибка установки", str(exc)))
        finally:
            self.set_busy(False)

    def on_restore(self) -> None:
        game_dir = self.dir_var.get().strip()
        pairs = [
            (os.path.join(game_dir, TARGET_ZIP_REL + BAK_SUFFIX), os.path.join(game_dir, TARGET_ZIP_REL)),
            (os.path.join(game_dir, TARGET_XML_REL + BAK_SUFFIX), os.path.join(game_dir, TARGET_XML_REL)),
        ]
        existing = [(b, t) for b, t in pairs if os.path.isfile(b)]
        if not existing:
            return
        if not messagebox.askyesno("Откат", "Восстановить оригинальные файлы из резервных копий?"):
            return

        self.set_busy(True)
        self.set_status("Восстановление оригинальных файлов...")
        threading.Thread(target=self._run_restore, args=(existing,), daemon=True).start()

    def _run_restore(self, existing) -> None:
        try:
            for bak, target in existing:
                if os.path.exists(target):
                    check_writable(target)
                tmp = target + ".ru_tmp"
                shutil.copy2(bak, tmp)
                os.replace(tmp, target)
                os.remove(bak)
                self.log(f"[OK] Восстановлен: {os.path.basename(target)}")
            self.set_progress(0)
            self.set_status("Откат завершён")
            self.log("[OK] Оригинальные файлы восстановлены.")
            self.root.after(0, lambda: messagebox.showinfo("Готово", "Оригинальные файлы восстановлены."))
        except Exception as exc:
            self.set_status("Ошибка отката")
            self.log(f"[ERR] {exc}")
            self.root.after(0, lambda: messagebox.showerror("Ошибка отката", str(exc)))
        finally:
            self.set_busy(False)


if __name__ == "__main__":
    enable_dpi_awareness()
    root = tk.Tk()
    InstallerApp(root)
    root.mainloop()