import base64
import copy
import io
import math
import os
import struct
import sys
import tkinter as tk
import uuid
import xml.etree.ElementTree as ET
from dataclasses import dataclass
from pathlib import Path
from tkinter import filedialog, messagebox, simpledialog, ttk
from zipfile import BadZipFile, ZipFile

from mod_layout import CUSTOM, local_targets, write_changes
from research_menu import ResearchEditor
from save_menu import ALL, MAX_BLOCK_POSITION, apply_category_layout, load_menu, saved_worlds, sidebar_categories

STORAGE = Path(os.environ["APPDATA"]) / "SpaceEngineers" / "Storage" / "SentisGMenu"
CELL_W, CELL_H = 94, 101
LEFT = 32
BG, PANEL, TILE, TEXT = "#151a22", "#202733", "#273241", "#eff4fa"
MUTED, ACCENT = "#aebed1", "#81d5c1"
MAX_SLOTS = MAX_BLOCK_POSITION
SHIFT_MASK, CONTROL_MASK = 0x0001, 0x0004
VARIANT_ROW = 48
VARIANT_HEADER = 30
VARIANT_FOOTER = 22


@dataclass
class VariantDropdown:
    index: int
    members: tuple[str, ...]
    first: int = 0
    rows: int = 0
    bounds: tuple[float, float, float, float] | None = None


def move_slot(slots, source, target):
    slots.extend([None] * max(0, target + 1 - len(slots)))
    if slots[target] is None:
        slots[source], slots[target] = slots[target], slots[source]
    else:
        slots.insert(target, slots.pop(source))


def move_slots(slots, selected, target):
    sources = sorted(selected)
    if len(sources) == 1:
        move_slot(slots, sources[0], target)
        return {target}

    tiles = [slots[index] for index in sources]
    for index in reversed(sources):
        slots.pop(index)
    target = min(target, MAX_SLOTS - len(tiles))
    slots.extend([None] * max(0, target - len(slots)))
    slots[target:target] = tiles
    return set(range(target, target + len(tiles)))


class IconCache:
    def __init__(self, storage):
        self.cache = {}
        self.paths = {}
        self.mod_paths = None
        self.mods = storage.parent.parent / "Mods"
        vendor = storage / "vendor"
        if vendor.is_dir():
            sys.path.append(str(vendor))
        try:
            from PIL import Image
            self.image = Image
        except ImportError:
            self.image = None

    def resolve(self, content, raw):
        key = (content, raw)
        if key not in self.paths:
            relative = Path(raw)
            candidate = relative if relative.is_absolute() else Path(content) / relative
            if not candidate.is_file() and not relative.is_absolute():
                if self.mod_paths is None:
                    self.mod_paths = sorted(self.mods.glob("Sentis_v5.1_*"))
                candidate = next(
                    (mod / relative for mod in self.mod_paths if (mod / relative).is_file()), candidate
                )
            self.paths[key] = candidate
        return self.paths[key]

    def open(self, content, raw):
        if "|" in raw:
            archive, name = raw.split("|", 1)
            with ZipFile(archive) as source:
                data = source.read(name)
            path = Path(name)
        else:
            path = self.resolve(content, raw)
            data = path.read_bytes()
        if path.suffix.lower() != ".dds":
            return self.image.open(io.BytesIO(data)).convert("RGBA")
        if len(data) < 128 or data[:4] != b"DDS ":
            raise ValueError("DDS")
        height, width = struct.unpack_from("<II", data, 12)
        if not (0 < width <= 2048 and 0 < height <= 2048):
            raise ValueError("DDS dimensions")
        kind = data[84:88]
        if kind == b"DX10":
            dxgi = struct.unpack_from("<I", data, 128)[0]
            codec = {71: 1, 72: 1, 74: 2, 75: 2, 77: 3, 78: 3, 98: 7, 99: 7}.get(dxgi)
            offset = 148
            raw_mode = {28: "RGBA", 29: "RGBA", 87: "BGRA", 91: "BGRA"}.get(dxgi)
            if raw_mode:
                return self.image.frombytes("RGBA", (width, height), data[offset:], "raw", raw_mode)
        else:
            codec = {b"DXT1": 1, b"DXT3": 2, b"DXT5": 3}.get(kind)
            offset = 128
            bits, red, green, blue, alpha = struct.unpack_from("<IIIII", data, 88)
            if bits == 32 and (red, green, blue, alpha) == (0xFF0000, 0xFF00, 0xFF, 0xFF000000):
                stride = max(width * 4, struct.unpack_from("<I", data, 20)[0])
                return self.image.frombytes("RGBA", (width, height), data[offset:], "raw", "BGRA", stride, 1)
        if codec is None:
            return self.image.open(io.BytesIO(data)).convert("RGBA")
        return self.image.frombytes("RGBA", (width, height), data[offset:], "bcn", (codec, f"BC{codec}"))

    def get(self, content, paths, size=60):
        key = (content, paths, size)
        if self.image is None or not paths:
            return None
        if key not in self.cache:
            combined = self.image.new("RGBA", (size, size))
            loaded = False
            for raw in paths:
                try:
                    image = self.open(content, raw)
                    image.thumbnail(combined.size, self.image.Resampling.LANCZOS)
                    combined.alpha_composite(image, ((size - image.width) // 2, (size - image.height) // 2))
                    loaded = True
                except (OSError, ValueError, KeyError, BadZipFile, SyntaxError, struct.error, ImportError):
                    continue
            if loaded:
                output = io.BytesIO()
                combined.save(output, format="PNG")
                self.cache[key] = tk.PhotoImage(data=base64.b64encode(output.getvalue()), format="png")
            else:
                self.cache[key] = None
        return self.cache[key]


class Editor:
    def __init__(self, window, storage=STORAGE):
        self.window, self.storage = window, storage
        self.user_data = storage.parent.parent
        self.worlds = saved_worlds(self.user_data)
        self.default_world = self.worlds[0] if len(self.worlds) == 1 else None
        self.world = None
        self.can_edit = False
        self.layout_target = None
        self.edit_buttons = []
        self.icons = IconCache(storage)
        window.title("Редактор G-меню Space Engineers")
        window.geometry("1320x820")
        window.minsize(760, 520)
        window.configure(bg=BG)
        style = ttk.Style(window)
        style.theme_use("clam")
        style.configure(".", background=PANEL, foreground=TEXT, fieldbackground=BG, bordercolor=PANEL)
        style.configure("TEntry", insertcolor=TEXT)
        style.map("TButton", background=[("active", "#3e5269")], foreground=[("disabled", MUTED)])
        style.configure("Title.TLabel", font=("Segoe UI", 15, "bold"))
        style.configure("TNotebook", background=BG)
        style.configure("TNotebook.Tab", background=PANEL, foreground=MUTED, padding=(14, 5))
        style.map("TNotebook.Tab", background=[("selected", TILE), ("active", "#3e5269")],
                  foreground=[("selected", TEXT)])
        style.configure("Research.Treeview", background=BG, fieldbackground=BG, foreground=TEXT, rowheight=26)
        style.configure("ResearchBlocks.Treeview", background=BG, fieldbackground=BG, foreground=TEXT, rowheight=64)
        for tree_style in ("Research.Treeview", "ResearchBlocks.Treeview"):
            style.map(tree_style, background=[("selected", "#3e5269"), ("!selected", BG)],
                      foreground=[("selected", TEXT), ("!selected", TEXT)])
        self.base, self.grids, self.catalog, self.edits = {}, {}, {}, {}
        self.category_catalogs = {}
        self.category_drafts = {}
        self.sidebar_order_draft = None
        self.category_drag = None
        self.category, self.anchor, self.drag = None, None, None
        self.selection = set()
        self.variant_members, self.variant_sizes = {}, {}
        self.variant_popup, self.variant_drag = None, None
        self.variant_moving = False
        self.columns, self.slots, self.undo, self.dirty = 10, [], [], False

        top = ttk.Frame(window, padding=(14, 10))
        top.pack(fill="x")
        ttk.Label(top, text="Редактор G-меню", style="Title.TLabel").pack(side="left")
        self.edit_button(top, "Сохранить раскладку", self.save).pack(side="right", padx=3)
        ttk.Button(top, text="Сохранение…", command=self.choose_world).pack(side="right", padx=3)
        ttk.Button(top, text="Моды", command=self.show_mods).pack(side="right", padx=3)
        ttk.Button(top, text="Перечитать файлы модов", command=self.reload_world).pack(side="right", padx=3)
        ttk.Button(top, text="Отменить", command=self.undo_active).pack(side="right", padx=3)

        self.tabs = ttk.Notebook(window)
        self.tabs.pack(fill="both", expand=True, padx=12, pady=8)
        blocks_tab = ttk.Frame(self.tabs)
        self.progress = ResearchEditor(self.tabs, self.icons, self.storage, self.pick)
        self.tabs.add(blocks_tab, text="Блоки")
        self.tabs.add(self.progress, text="Прогресс")

        split = ttk.Panedwindow(blocks_tab, orient="horizontal")
        split.pack(fill="both", expand=True, padx=4, pady=4)
        sidebar, main = ttk.Frame(split, padding=8), ttk.Frame(split, padding=8)
        split.add(sidebar, weight=0)
        split.add(main, weight=1)
        ttk.Label(sidebar, text="Категории").pack(anchor="w", pady=(0, 7))
        categories_frame = ttk.Frame(sidebar)
        categories_frame.pack(fill="both", expand=True)
        self.categories = tk.Listbox(categories_frame, width=30, bg=BG, fg=TEXT, selectbackground=ACCENT,
                                    selectforeground=BG, highlightthickness=0, exportselection=False,
                                    activestyle="none", font=("Segoe UI", 11))
        scroll = ttk.Scrollbar(categories_frame, command=self.categories.yview)
        self.categories.configure(yscrollcommand=scroll.set)
        scroll.pack(side="right", fill="y")
        self.categories.pack(side="left", fill="both", expand=True)
        self.categories.bind("<<ListboxSelect>>", self.select_category)
        self.categories.bind("<ButtonPress-1>", self.start_category_drag)
        self.categories.bind("<B1-Motion>", self.move_category_drag)
        self.categories.bind("<ButtonRelease-1>", self.finish_category_drag)
        move_buttons = ttk.Frame(sidebar)
        move_buttons.pack(fill="x", pady=(5, 0))
        self.edit_button(move_buttons, "Выше", lambda: self.move_selected_category(-1)).pack(
            side="left", fill="x", expand=True, padx=(0, 2))
        self.edit_button(move_buttons, "Ниже", lambda: self.move_selected_category(1)).pack(
            side="left", fill="x", expand=True, padx=(2, 0))
        for title, command in (
            ("Создать категорию", self.create_category), ("Переименовать", self.rename_category),
            ("Удалить категорию", self.delete_category), ("Восстановить категорию", self.restore_category),
        ):
            self.edit_button(sidebar, title, command).pack(fill="x", pady=(5, 0))

        toolbar = ttk.Frame(main)
        toolbar.pack(fill="x", pady=(0, 8))
        self.title = ttk.Label(toolbar, style="Title.TLabel")
        self.title.pack(side="left", padx=(0, 8))
        self.search = tk.StringVar()
        search = ttk.Entry(toolbar, width=21, textvariable=self.search)
        search.pack(side="right")
        ttk.Label(toolbar, text="Поиск").pack(side="right", padx=6)
        self.search.trace_add("write", lambda *_: self.redraw())
        search.bind("<Return>", self.jump_to_match)

        view = ttk.Frame(main)
        view.pack(fill="both", expand=True)
        self.canvas = tk.Canvas(view, bg=BG, highlightthickness=0, takefocus=True)
        horizontal = ttk.Scrollbar(view, orient="horizontal", command=self.canvas.xview)
        vertical = ttk.Scrollbar(view, command=self.canvas.yview)
        self.canvas.configure(xscrollcommand=horizontal.set, yscrollcommand=vertical.set)
        view.columnconfigure(0, weight=1)
        view.rowconfigure(0, weight=1)
        self.canvas.grid(row=0, column=0, sticky="nsew")
        vertical.grid(row=0, column=1, sticky="ns")
        horizontal.grid(row=1, column=0, sticky="ew")
        self.canvas.bind("<MouseWheel>", self.scroll_grid)
        self.canvas.bind("<ButtonPress-1>", self.press)
        self.canvas.bind("<B1-Motion>", self.motion)
        self.canvas.bind("<ButtonRelease-1>", self.release)
        self.canvas.bind("<Delete>", self.remove_slots)
        self.canvas.bind("<space>", self.shift_from_selection)
        self.canvas.bind("<Escape>", self.cancel_variant_drag)

        actions = ttk.Frame(main)
        actions.pack(fill="x", pady=(8, 0))
        for title, command in (
            ("Добавить из каталога", self.open_catalog), ("Вставить пустую ячейку", self.insert_blank),
            ("Удалить выбранное", self.remove_slots), ("Исходная раскладка", self.reset_grid),
        ):
            self.edit_button(actions, title, command).pack(side="left", padx=(0, 5))
        self.source = tk.StringVar()
        self.status = tk.StringVar()
        self.block_footer = ttk.Frame(window)
        self.block_footer.pack(fill="x")
        ttk.Label(self.block_footer, textvariable=self.source, padding=(14, 4), foreground=ACCENT).pack(fill="x")
        ttk.Label(self.block_footer, textvariable=self.status, padding=(14, 6)).pack(fill="x")
        self.tabs.bind("<<NotebookTabChanged>>", self.show_tab_footer)
        window.bind("<Control-s>", lambda _: self.save_active())
        window.bind("<Control-z>", lambda _: self.undo_active())
        window.protocol("WM_DELETE_WINDOW", self.close)
        if self.default_world:
            try:
                self.world = load_menu(self.default_world, self.user_data)
            except (OSError, ET.ParseError) as error:
                self.world_error = str(error)
        self.progress.set_source(self.world.research if self.world is not None else None)
        self.reload()

    def edit_button(self, parent, title, command):
        button = ttk.Button(parent, text=title, command=command)
        self.edit_buttons.append(button)
        return button

    def choose_world(self):
        worlds = saved_worlds(self.user_data)
        paths = {str(path): path for path in worlds}
        entries = [(str(path), path.name) for path in worlds]
        entries.append(("", "Выбрать папку сохранения…"))

        def choose(key):
            if key in paths:
                self.open_world(paths[key])
                return
            directory = filedialog.askdirectory(parent=self.window, initialdir=self.user_data / "Saves",
                                                title="Папка с Sandbox.sbc или Sandbox_config.sbc")
            if directory:
                self.open_world(Path(directory))

        self.pick("Сохранение Space Engineers", entries, choose)

    def reload_world(self):
        if self.world is not None:
            self.open_world(self.world.path)
        else:
            self.choose_world()

    def open_world(self, path):
        if self.dirty:
            decision = messagebox.askyesnocancel("Сменить сохранение", "Сохранить правки раскладки?", parent=self.window)
            if decision is None:
                return
            if decision:
                self.save()
                if self.dirty:
                    return
        if not self.progress.prepare_leave():
            return
        try:
            source = load_menu(path, self.user_data)
        except (OSError, ET.ParseError) as error:
            messagebox.showerror("Чтение сохранения", str(error), parent=self.window)
            return
        self.world, self.layout_target = source, None
        self.category_drafts.clear()
        self.sidebar_order_draft = None
        self.edits, self.undo, self.dirty = {}, [], False
        self.progress.set_source(source.research)
        self.reload()

    def show_mods(self):
        if self.world is None:
            self.choose_world()
            return
        dialog = tk.Toplevel(self.window)
        dialog.title(f"Моды · {self.world.path.name}")
        dialog.geometry("860x580")
        dialog.transient(self.window)
        area = ttk.Frame(dialog, padding=10)
        area.pack(fill="both", expand=True)
        content = tk.Text(area, bg=BG, fg=TEXT, wrap="word", padx=10, pady=8)
        scroll = ttk.Scrollbar(area, command=content.yview)
        content.configure(yscrollcommand=scroll.set)
        scroll.pack(side="right", fill="y")
        content.pack(side="left", fill="both", expand=True)
        content.insert("end", f"Сохранение\n{self.world.path}\n\nПодключено модов · {len(self.world.mods)}\n\n")
        for index, mod in enumerate(self.world.mods, 1):
            published = f" · Workshop {mod.id}" if mod.id else " · локальный"
            location = str(mod.location) if mod.location else "Файлы мода на диске не найдены"
            content.insert("end", f"{index}. {mod.name}{published}\n{location}\n\n")
        if self.world.issues:
            content.insert("end", "Файлы с ошибкой чтения\n" + "\n".join(self.world.issues))
        content.configure(state="disabled")

    def reload(self):
        base = self.world.categories.copy() if self.world is not None else {}
        grids = self.world.grids.copy() if self.world is not None else {}
        self.can_edit = bool(self.world and local_targets(self.world, self.user_data))
        for button in self.edit_buttons:
            button.state(["!disabled"] if self.can_edit else ["disabled"])
        try:
            catalog, category_catalogs = {}, {}
            snapshots = list(grids.items())
            if self.world is not None and self.world.hidden_blocks is not None:
                snapshots.append((ALL, self.world.hidden_blocks))
            for category, snapshot in snapshots:
                content = snapshot.get("content", "")
                category_catalog = category_catalogs.setdefault(category, {})
                for slot in snapshot.findall("Slot"):
                    key = slot.get("id")
                    if key:
                        icons = tuple(icon.text for icon in slot.findall("Icon") if icon.text)
                        tile = (slot.get("name", key), content, icons)
                        category_catalog.setdefault(key, tile)
                        catalog.setdefault(key, tile)
            variants = self.world.variant_members if self.world is not None else {}
            definitions = self.world.research.blocks if self.world and self.world.research is not None else {}
            sizes = {}
            for members in variants.values():
                for key in members:
                    if key in sizes:
                        continue
                    definition = definitions.get(key.removeprefix("cube:MyObjectBuilder_"))
                    if definition is not None:
                        name, content, icons, size = definition
                        catalog.setdefault(key, (name, content, icons))
                        sizes[key] = {"Large": "БС", "Small": "МС"}.get(size, "")
        except (OSError, ET.ParseError) as error:
            messagebox.showerror("Чтение G-меню", str(error), parent=self.window)
            return
        self.base, self.grids, self.catalog = base, grids, catalog
        self.category_catalogs = category_catalogs
        self.all_block_tiles = set(category_catalogs.get(ALL, ()))
        self.variant_members, self.variant_sizes = variants, sizes
        self.refresh_categories(self.category or ALL)

    def name(self, category):
        edit = self.edits.get(category)
        return (edit.get("name") if edit is not None else None) or self.base.get(category, category)

    def refresh_categories(self, preferred):
        visible = [key for key in dict.fromkeys([ALL, *self.base, *self.edits])
                   if (key in self.base or key.startswith(CUSTOM))
                   and (key not in self.edits or self.edits[key].get("hidden") != "true")]
        order = self.sidebar_order_draft
        if order is None and self.world is not None:
            order = self.world.sidebar_order
        self.category_ids = sidebar_categories(visible, order) if order else visible
        self.categories.delete(0, "end")
        for key in self.category_ids:
            suffix = "" if key in self.grids or key.startswith(CUSTOM) else "  ·"
            self.categories.insert("end", self.name(key) + suffix)
        self.category = preferred if preferred in self.category_ids else next(iter(self.category_ids), None)
        if self.category is not None:
            index = self.category_ids.index(self.category)
            self.categories.selection_set(index)
            self.categories.see(index)
        self.update_grid()

    def select_category(self, _event=None):
        index = self.categories.curselection()
        if index:
            category = self.category_ids[index[0]]
            if category != self.category:
                self.category = category
                self.update_grid()

    def category_at(self, y):
        if not self.category_ids:
            return None
        return self.categories.nearest(y)

    def start_category_drag(self, event):
        self.category_drag = None
        index = self.category_at(event.y)
        if not self.can_edit or index is None:
            return
        key = self.category_ids[index]
        bounds = self.categories.bbox(index)
        if key != ALL and bounds and bounds[1] <= event.y < bounds[1] + bounds[3]:
            self.category_drag = key, event.y

    def move_category_drag(self, event):
        if self.category_drag is None:
            return
        _, start_y = self.category_drag
        if abs(event.y - start_y) >= 5:
            height = self.categories.winfo_height()
            if event.y < 8:
                self.categories.yview_scroll(-1, "units")
            elif event.y > height - 8:
                self.categories.yview_scroll(1, "units")
            index = self.category_at(event.y)
            if index is not None:
                self.categories.selection_clear(0, "end")
                first = 1 if self.category_ids[0] == ALL else 0
                self.categories.selection_set(max(first, index))
        return "break"

    def finish_category_drag(self, event):
        drag, self.category_drag = self.category_drag, None
        if drag is None:
            return
        key, start_y = drag
        if abs(event.y - start_y) >= 5:
            index = self.category_at(event.y)
            if not (index is not None and 0 <= event.x < self.categories.winfo_width()
                    and self.move_category(key, index)):
                self.refresh_categories(key)
            return "break"

    def move_selected_category(self, step):
        if self.category in self.category_ids:
            self.move_category(self.category, self.category_ids.index(self.category) + step)

    def move_category(self, key, index):
        if not self.can_edit or key == ALL or key not in self.category_ids:
            return False
        first = 1 if self.category_ids[0] == ALL else 0
        index = max(first, min(index, len(self.category_ids) - 1))
        source = self.category_ids.index(key)
        if source == index:
            return False

        self.remember()
        order = self.category_ids.copy()
        order.insert(index, order.pop(source))
        self.sidebar_order_draft = tuple(category for category in order if category != ALL)
        self.refresh_categories(key)
        self.status.set("Сохраните раскладку, чтобы применить порядок категорий в игре.")
        return True

    def update_grid(self):
        self.cancel_variant_drag()
        snapshot = self.grids.get(self.category)
        edit = self.edits.get(self.category)
        edited = edit.find("Grid") if edit is not None else None
        self.columns = int(snapshot.get("columns")) if snapshot is not None else 10
        if snapshot is None and edited is not None:
            self.columns = int(edited.get("columns", "10"))
        self.slots = [slot.get("id") for slot in snapshot.findall("Slot")] if snapshot is not None else []
        if edited is not None and int(edited.get("columns", "10")) == self.columns:
            self.slots = [slot.get("id") for slot in edited.findall("Slot")]
        self.select_slot(None)
        self.drag = None
        order = self.current_category_layout()
        if order is not None:
            self.slots = apply_category_layout(self.slots, order)
        self.update_grid_title()
        self.canvas.yview_moveto(0)
        self.redraw()
        if self.world is not None:
            missing = sum(mod.location is None for mod in self.world.mods)
            count = f"{len(self.world.mods)} модов" + (f" · {missing} отсутствуют на диске" if missing else "")
            source = "файлы игры и модов"
            if self.category and self.category.startswith(CUSTOM):
                source = "пользовательская категория"
            mode = "" if self.can_edit else " · просмотр"
            self.source.set(f"{self.world.path.name} · {count} · {source}{mode}")
        else:
            self.source.set(getattr(self, "world_error", ""))
        if not self.base:
            self.status.set("Выберите мир через «Сохранение…», чтобы загрузить категории.")
        elif not self.grid_available():
            self.status.set("Для этой категории пока нет данных раскладки.")
        elif self.can_edit and self.category == ALL:
            self.status.set("Ctrl+клик добавляет плитку к выделению, Shift+клик выделяет диапазон. Перетащите выделенное или нажмите Delete.")
        elif self.can_edit:
            self.status.set("Перетащите плитки или сдвиньте их пробелом. Сохраните раскладку, чтобы запомнить порядок.")
        else:
            self.status.set("Выберите сохранение с подключённым локальным модом, чтобы сохранить правки.")

    def current_category_layout(self):
        if self.category in self.category_drafts:
            return self.category_drafts[self.category]
        if self.world is not None and self.category not in self.world.native_categories:
            saved = self.world.category_layouts.get(self.category)
            if saved is not None:
                return saved[1]
        return None

    def update_grid_title(self):
        name = self.name(self.category) if self.category else ""
        if self.world is not None and self.category in self.world.native_categories:
            name += " · порядок в игре"
        elif self.current_category_layout() is not None:
            name += " · раскладка редактора"
        self.title.configure(text=name)

    def grid_available(self):
        return bool(self.category and (
            self.category in self.grids or self.category.startswith(CUSTOM)
            or (self.category in self.edits and self.edits[self.category].find("Grid") is not None)
        ))

    def edit_for(self, category):
        if category not in self.edits:
            self.edits[category] = ET.Element("Category", id=category)
        return self.edits[category]

    def remember(self):
        self.undo.append((copy.deepcopy(self.edits), self.category_drafts.copy(),
                          self.sidebar_order_draft, self.category, self.dirty))
        self.undo = self.undo[-30:]
        self.dirty = True

    def undo_action(self):
        if self.can_edit and self.undo:
            self.edits, self.category_drafts, self.sidebar_order_draft, category, self.dirty = self.undo.pop()
            self.refresh_categories(category)

    def save(self):
        if not self.can_edit or not self.dirty:
            return
        targets = local_targets(self.world, self.user_data)
        owners = {self.world.native_categories[key] for key in self.category_drafts
                  if key in self.world.native_categories}
        if (not owners and not (self.edits or self.category_drafts)
                and self.sidebar_order_draft is not None and self.world.sidebar_source is not None):
            owners.add(self.world.sidebar_source)
        if len(owners) > 1:
            messagebox.showerror("Сохранение G-меню",
                                 "Изменённые раскладки хранятся в разных модах. Сохраните их по очереди.",
                                 parent=self.window)
            return
        if owners:
            owner = next(iter(owners))
            if not any(mod.location == owner for mod in targets):
                messagebox.showerror("Сохранение G-меню", "Подключите локальную копию мода с игровым порядком.",
                                     parent=self.window)
                return
            self.save_to_mod(owner)
        elif self.layout_target is not None:
            self.save_to_mod(self.layout_target)
        elif len(targets) == 1:
            self.save_to_mod(targets[0].location)
        else:
            self.pick("Локальный мод для раскладки", [(str(mod.location), mod.name) for mod in targets],
                      lambda location: self.save_to_mod(Path(location)))

    def save_to_mod(self, target):
        changes_game = (self.sidebar_order_draft is not None or bool(
            self.edits or self.category_drafts))
        try:
            editor_only_rows = write_changes(self.world, target, self.edits, self.storage,
                                             category_orders=self.category_drafts,
                                             sidebar_order=self.sidebar_order_draft)
        except (OSError, ValueError, ET.ParseError) as error:
            self.layout_target = None
            messagebox.showerror("Сохранение G-меню", str(error), parent=self.window)
            return
        self.layout_target = target
        self.category_drafts.clear()
        self.sidebar_order_draft = None
        self.edits, self.undo, self.dirty = {}, [], False
        try:
            self.world = load_menu(self.world.path, self.user_data)
        except (OSError, ET.ParseError) as error:
            messagebox.showerror("Раскладка записана", f"Не удалось перечитать моды.\n{error}", parent=self.window)
            return
        self.reload()
        if editor_only_rows:
            names = ", ".join(self.name(key) for key in editor_only_rows)
            self.status.set(f"Правки сохранены. Состав применится в игре, ряды сохранены для редактора — {names}.")
        else:
            self.status.set("Изменения записаны в локальный мод. Повторно загрузите мир." if changes_game else
                            "Порядок категорий сохранён для редактора.")

    def show_tab_footer(self, _event):
        if self.tabs.select() == str(self.progress):
            self.block_footer.pack_forget()
        else:
            self.block_footer.pack(fill="x")

    def save_active(self):
        if self.tabs.select() == str(self.progress):
            self.progress.save()
        else:
            self.save()

    def undo_active(self):
        if self.tabs.select() == str(self.progress):
            self.progress.undo_change()
        else:
            self.undo_action()

    def close(self):
        if self.dirty:
            action = messagebox.askyesnocancel("Редактор G-меню", "Сохранить изменения?", parent=self.window)
            if action is None:
                return
            if action:
                self.save()
                if self.dirty:
                    return
        if self.progress.prepare_leave():
            self.window.destroy()

    def ask_name(self, initial=""):
        return (simpledialog.askstring("Категория", "Название категории", initialvalue=initial,
                                       parent=self.window) or "").strip()[:80]

    def create_category(self):
        if not self.base:
            return
        name = self.ask_name()
        if name:
            self.remember()
            category = CUSTOM + uuid.uuid4().hex
            self.edit_for(category).set("name", name)
            self.refresh_categories(category)

    def rename_category(self):
        if self.category not in (None, ALL):
            name = self.ask_name(self.name(self.category))
            if name and name != self.name(self.category):
                self.remember()
                self.edit_for(self.category).set("name", name)
                self.refresh_categories(self.category)

    def delete_category(self):
        if self.category in (None, ALL) or not messagebox.askyesno(
            "Удалить категорию", f"Убрать «{self.name(self.category)}» из G-меню?", parent=self.window
        ):
            return
        self.remember()
        if self.category.startswith(CUSTOM) and self.category not in self.base:
            del self.edits[self.category]
        else:
            self.edit_for(self.category).set("hidden", "true")
        self.refresh_categories(None)

    def restore_category(self):
        hidden = dict(self.world.hidden_layout) if self.world else {}
        for key, edit in self.edits.items():
            if edit.get("hidden") == "true":
                hidden[key] = self.name(key)
            elif edit.get("hidden") == "false":
                hidden.pop(key, None)
        if hidden:
            self.pick("Восстановить категорию", list(hidden.items()), self.unhide)

    def unhide(self, key):
        self.remember()
        if key in self.base:
            self.edits[key].attrib.pop("hidden")
            self.refresh_categories(key)
        else:
            self.edit_for(key).set("hidden", "false")
            self.status.set("Категория вернётся в список после сохранения раскладки.")

    def reset_grid(self):
        edit = self.edits.get(self.category)
        grid = edit.find("Grid") if edit is not None else None
        game_layout = self.world is not None and self.category in self.world.native_categories
        if grid is not None or self.current_category_layout() is not None or game_layout:
            self.remember()
            if grid is not None:
                edit.remove(grid)
            self.category_drafts.pop(self.category, None)
            if game_layout or (self.world is not None
                               and self.world.category_layouts.get(self.category, (None, None))[1] is not None):
                self.category_drafts[self.category] = None
            self.update_grid()
            if game_layout:
                self.status.set("Сохраните изменения, чтобы вернуть порядок игры по умолчанию.")

    def record_slots(self):
        self.close_variant_popup()
        if ((self.category != ALL and any(self.slots)
             and all(tile is None or tile.startswith(("cube:", "group:")) for tile in self.slots))
                or self.current_category_layout() is not None
                or (self.world is not None and self.category in self.world.native_categories
                    and self.category not in self.category_drafts)):
            self.category_drafts[self.category] = self.slots.copy()
        edit = self.edit_for(self.category)
        previous = edit.find("Grid")
        grid = ET.Element("Grid", columns=str(self.columns))
        for key in self.slots:
            ET.SubElement(grid, "Slot", {"id": key} if key else {})
        if previous is not None:
            edit.remove(previous)
        edit.append(grid)
        self.redraw()

    def record_slot_order(self):
        if self.category == ALL:
            self.record_slots()
        else:
            self.close_variant_popup()
            self.category_drafts[self.category] = self.slots.copy()
            self.update_grid_title()
            self.redraw()
            self.status.set("Сохраните раскладку, чтобы записать порядок в подключённый мод.")

    def select_slot(self, index):
        self.anchor = index
        self.selection = {index} if index is not None else set()

    def shift_from_selection(self, _event):
        index = min(self.selection, default=len(self.slots))
        if self.drag is None and index < len(self.slots) and self.slots[index] is not None:
            self.insert_blank(keep_block_selected=True)
        return "break"

    def insert_blank(self, *, keep_block_selected=False):
        if self.can_edit and self.grid_available() and len(self.slots) < MAX_SLOTS:
            self.remember()
            index = min(min(self.selection, default=len(self.slots)), len(self.slots))
            self.slots.insert(index, None)
            if keep_block_selected:
                self.selection = {item + 1 for item in self.selection}
                self.anchor += 1
            else:
                self.select_slot(index)
            self.record_slot_order()

    def remove_slots(self, _event=None):
        selected = sorted((index for index in self.selection if index < len(self.slots)), reverse=True)
        if self.can_edit and self.grid_available() and selected:
            tile_count = sum(self.slots[index] is not None for index in selected)
            self.remember()
            for index in selected:
                self.slots.pop(index)
            self.select_slot(None)
            if tile_count:
                self.record_slots()
                self.status.set(f"Из категории убрано плиток — {tile_count}. Чтобы применить правки, сохраните раскладку.")
            else:
                self.record_slot_order()
        return "break"

    def open_catalog(self):
        if not self.grid_available():
            return
        choices = self.all_block_tiles if self.category == ALL else self.catalog
        available = set(choices).difference(self.slots)
        if self.category == ALL and not available:
            self.status.set("В разделе «Все блоки» нет скрытых плиток для восстановления.")
            return
        entries = [(key, self.variant_label(key) + ("  +" if key.startswith("group:") else ""))
                   for key in available]
        title = "Скрытые плитки" if self.category == ALL else "Каталог плиток"
        self.pick(title, sorted(entries, key=lambda row: row[1].casefold()),
                  self.add_tile, groups_filter=True)

    def add_tile(self, key, *, drop_at=None):
        if not self.can_edit or not self.grid_available():
            return
        if self.category == ALL and key not in self.all_block_tiles:
            self.status.set("Отдельные варианты можно добавлять в обычные категории.")
            return
        if key in self.slots:
            if drop_at is not None and self.category == ALL and (source := self.slots.index(key)) != drop_at:
                self.remember()
                move_slot(self.slots, source, drop_at)
                self.select_slot(drop_at)
                self.record_slots()
            return

        if len(self.slots) >= MAX_SLOTS:
            return
        self.remember()
        index = min(drop_at, len(self.slots)) if self.category == ALL and drop_at is not None else len(self.slots)
        self.slots.insert(index, key)
        self.select_slot(index)
        self.record_slots()

    def pick(self, title, entries, callback, *, groups_filter=False):
        dialog = tk.Toplevel(self.window)
        dialog.title(title)
        dialog.geometry("510x540")
        dialog.transient(self.window)
        dialog.grab_set()
        query = tk.StringVar()
        only_groups = tk.BooleanVar(master=dialog)
        entry = ttk.Entry(dialog, textvariable=query)
        entry.pack(fill="x", padx=10, pady=10)
        if groups_filter:
            ttk.Checkbutton(dialog, text="Только блоки-группы", variable=only_groups).pack(anchor="w", padx=10, pady=(0, 6))
        box = tk.Listbox(dialog, bg=BG, fg=TEXT, selectbackground=ACCENT, selectforeground=BG)
        box.pack(fill="both", expand=True, padx=10)
        empty = ttk.Label(dialog, foreground=MUTED) if groups_filter else None
        visible = []

        def filter_items(*_):
            term = query.get().casefold()
            group_only = only_groups.get()
            visible[:] = [row for row in entries if (not group_only or row[0].startswith("group:"))
                          and term in (row[1] + " " + row[0]).casefold()]
            box.delete(0, "end")
            for _, name in visible:
                box.insert("end", name)
            if visible:
                box.selection_set(0)
            if empty is not None:
                if visible:
                    empty.pack_forget()
                else:
                    note = "Нет блоков-групп для добавления." if group_only and not term else "Ничего не найдено."
                    empty.configure(text=note)
                    empty.pack(anchor="w", padx=10, pady=(6, 0))

        def choose(_event=None):
            selected = box.curselection()
            if selected:
                value = visible[selected[0]][0]
                dialog.destroy()
                callback(value)

        query.trace_add("write", filter_items)
        only_groups.trace_add("write", filter_items)
        box.bind("<Double-Button-1>", choose)
        dialog.bind("<Return>", choose)
        dialog.bind("<Escape>", lambda _: dialog.destroy())
        ttk.Button(dialog, text="Выбрать", command=choose).pack(pady=10)
        filter_items()
        entry.focus_set()

    def tile_details(self, key):
        return self.category_catalogs.get(self.category, {}).get(key) or self.catalog.get(key, (key or "", "", ()))

    def variant_label(self, key):
        name = self.tile_details(key)[0]
        size = self.variant_sizes.get(key)
        return f"{name} · {size}" if size else name

    def max_rows(self):
        return max(7, math.ceil(len(self.slots) / self.columns) + 1)

    def redraw(self):
        canvas = self.canvas
        canvas.delete("all")
        rows = self.max_rows()
        canvas.configure(scrollregion=(0, 0, LEFT + self.columns * CELL_W, rows * CELL_H), yscrollincrement=CELL_H // 3)
        if not self.grid_available():
            canvas.create_text(26, 32, text="Здесь появится раскладка из игры", anchor="nw", fill=MUTED, font=("Segoe UI", 13))
            return
        query = self.search.get().strip().casefold()
        for row in range(rows):
            canvas.create_text(LEFT / 2, row * CELL_H + CELL_H / 2, text=str(row + 1), fill=MUTED)
        for index in range(rows * self.columns):
            x, y = self.position(index)
            key = self.slots[index] if index < len(self.slots) else None
            name, content, paths = self.tile_details(key)
            match = key and query and query in (name + " " + key).casefold()
            selected = index in self.selection
            color = ACCENT if selected else "#d7b471" if match else "#374452"
            canvas.create_rectangle(x + 2, y + 2, x + CELL_W - 3, y + CELL_H - 3, outline=color,
                                    fill=TILE if key else "#1b2430", width=2 if match or selected else 1)
            if key:
                icon = self.icons.get(content, paths)
                if icon:
                    canvas.create_image(x + CELL_W / 2, y + 34, image=icon)
                else:
                    canvas.create_text(x + CELL_W / 2, y + 30, text="·", fill=MUTED, font=("Segoe UI", 20))
                if key.startswith("group:"):
                    canvas.create_rectangle(x + CELL_W - 25, y + 3, x + CELL_W - 4, y + 25,
                                            outline="", fill="#314b54")
                    canvas.create_text(x + CELL_W - 14, y + 14, text="+", fill=ACCENT,
                                       font=("Segoe UI", 14, "bold"))
                label = name if len(name) <= 34 else name[:31] + "…"
                canvas.create_text(x + CELL_W / 2, y + 79, text=label, width=CELL_W - 10,
                                   fill=TEXT, justify="center", font=("Segoe UI", 8))
        self.draw_variant_popup()

    def close_variant_popup(self):
        self.variant_popup = None
        self.canvas.delete("variants")

    def cancel_variant_drag(self, _event=None):
        self.close_variant_popup()
        self.variant_drag, self.variant_moving = None, False
        self.canvas.delete("drop")

    def draw_variant_popup(self):
        canvas, popup = self.canvas, self.variant_popup
        canvas.delete("variants")
        if popup is None:
            return
        x, y = self.position(popup.index)
        left, top = canvas.canvasx(0), canvas.canvasy(0)
        width = min(335, max(170, canvas.winfo_width() - 8))
        bottom = top + canvas.winfo_height() - 4
        room = bottom - top - VARIANT_HEADER - VARIANT_FOOTER - 6
        popup.rows = min(len(popup.members), 6, max(1, int(room // VARIANT_ROW)))
        popup.first = min(popup.first, len(popup.members) - popup.rows)
        height = VARIANT_HEADER + popup.rows * VARIANT_ROW + VARIANT_FOOTER
        left = max(left + 4, min(x + CELL_W - 25, left + canvas.winfo_width() - width - 4))
        above = y - height
        preferred = above if y + 27 + height > bottom and above >= top else y + 27
        top = max(top + 4, min(preferred, bottom - height))
        popup.bounds = (left, top, left + width, top + height)
        tags = "variants"
        canvas.create_rectangle(*popup.bounds, outline=ACCENT, fill=BG, width=2, tags=tags)
        canvas.create_text(left + 10, top + VARIANT_HEADER / 2, anchor="w", text="Варианты группы",
                           fill=TEXT, font=("Segoe UI", 10, "bold"), tags=tags)
        canvas.create_text(left + width - 14, top + VARIANT_HEADER / 2, text="×", fill=MUTED,
                           font=("Segoe UI", 12), tags=tags)
        for index, key in enumerate(popup.members[popup.first:popup.first + popup.rows]):
            row_y = top + VARIANT_HEADER + index * VARIANT_ROW
            name = self.variant_label(key)
            _, content, paths = self.tile_details(key)
            canvas.create_rectangle(left + 4, row_y, left + width - 4, row_y + VARIANT_ROW - 2,
                                    fill=TILE, outline="", tags=tags)
            icon = self.icons.get(content, paths, size=38)
            if icon:
                canvas.create_image(left + 28, row_y + VARIANT_ROW / 2, image=icon, tags=tags)
            canvas.create_text(left + 53, row_y + VARIANT_ROW / 2, anchor="w", width=width - 62,
                               text=name, fill=TEXT, font=("Segoe UI", 9), tags=tags)
        shown = f"{popup.first + 1}–{popup.first + popup.rows} из {len(popup.members)}"
        hint = "Прокрутите список" if popup.rows < len(popup.members) else "Перетащите вариант в сетку"
        canvas.create_text(left + 10, top + height - VARIANT_FOOTER / 2, anchor="w",
                           text=f"{shown}  ·  {hint}", fill=MUTED, font=("Segoe UI", 8), tags=tags)

    def popup_position(self, event):
        if self.variant_popup is None or self.variant_popup.bounds is None:
            return None
        left, top, right, bottom = self.variant_popup.bounds
        x, y = self.canvas.canvasx(event.x), self.canvas.canvasy(event.y)
        return (x - left, y - top) if left <= x <= right and top <= y <= bottom else None

    def scroll_grid(self, event):
        step = -int(event.delta / 120)
        popup = self.variant_popup
        if popup is not None and self.popup_position(event) is not None:
            popup.first = max(0, min(popup.first + step, len(popup.members) - popup.rows))
            self.draw_variant_popup()
        else:
            self.close_variant_popup()
            self.canvas.yview_scroll(step * 3, "units")

    def jump_to_match(self, _):
        query = self.search.get().strip().casefold()
        if query:
            for index, key in enumerate(self.slots):
                if key and query in (self.tile_details(key)[0] + " " + key).casefold():
                    self.select_slot(index)
                    self.canvas.yview_moveto((index // self.columns) / self.max_rows())
                    self.redraw()
                    break

    def position(self, index):
        row, col = divmod(index, self.columns)
        return LEFT + col * CELL_W, row * CELL_H

    def index_at(self, event):
        col = int((self.canvas.canvasx(event.x) - LEFT) // CELL_W)
        row = int(self.canvas.canvasy(event.y) // CELL_H)
        index = row * self.columns + col
        return index if 0 <= col < self.columns and 0 <= row < self.max_rows() and index < MAX_SLOTS else None

    def press(self, event):
        if not self.grid_available():
            return
        self.canvas.focus_set()
        popup = self.variant_popup
        hit = self.popup_position(event)
        if hit is not None:
            x, y = hit
            if y < VARIANT_HEADER and x >= popup.bounds[2] - popup.bounds[0] - 30:
                self.close_variant_popup()
            elif VARIANT_HEADER <= y < VARIANT_HEADER + popup.rows * VARIANT_ROW and self.can_edit:
                key = popup.members[popup.first + int((y - VARIANT_HEADER) // VARIANT_ROW)]
                self.variant_drag = key, event.x, event.y
                self.variant_moving = False
                self.status.set(self.variant_label(key))
            return

        index = self.index_at(event)
        key = self.slots[index] if index is not None and index < len(self.slots) else None
        extend = bool(event.state & SHIFT_MASK)
        toggle = bool(event.state & CONTROL_MASK)
        if key and key.startswith("group:") and not (extend or toggle):
            x, y = self.position(index)
            dx, dy = self.canvas.canvasx(event.x) - x, self.canvas.canvasy(event.y) - y
            if dx >= CELL_W - 25 and 3 <= dy <= 25:
                self.close_variant_popup()
                self.select_slot(index)
                self.drag = None
                if popup is None or popup.index != index:
                    members = self.variant_members.get(key)
                    if members:
                        self.variant_popup = VariantDropdown(index, members)
                    else:
                        self.status.set("Откройте сохранение с файлами этой группы.")
                self.redraw()
                return
        self.close_variant_popup()
        self.drag = None
        if extend and self.anchor is not None and index is not None:
            first, last = sorted((self.anchor, index))
            self.selection = {item for item in range(first, min(last + 1, len(self.slots))) if self.slots[item]}
        elif toggle:
            if key:
                self.selection.symmetric_difference_update((index,))
                self.anchor = index if index in self.selection else min(self.selection, default=None)
        elif index not in self.selection:
            self.select_slot(index)
        if not (extend or toggle) and index in self.selection and self.can_edit:
            self.drag = index
        self.redraw()
        if len(self.selection) > 1:
            self.status.set(f"Выбрано плиток — {len(self.selection)}")
        elif key:
            self.status.set(self.variant_label(key))

    def motion(self, event):
        if self.variant_drag is not None:
            _, x, y = self.variant_drag
            if not self.variant_moving and abs(event.x - x) + abs(event.y - y) < 5:
                return
            self.variant_moving = True
            self.close_variant_popup()
        elif self.drag is None or self.drag >= len(self.slots):
            return
        self.canvas.delete("drop")
        height = self.canvas.winfo_height()
        if event.y < 15 or event.y > height - 15:
            self.canvas.yview_scroll(-1 if event.y < 15 else 1, "units")
        target = self.index_at(event)
        if target is not None and (self.variant_drag is not None or target not in self.selection):
            x, y = self.position(target)
            self.canvas.create_rectangle(x + 3, y + 3, x + CELL_W - 4, y + CELL_H - 4,
                                         outline=ACCENT, width=3, tags="drop")

    def release(self, event):
        target, source = self.index_at(event), self.drag
        self.drag = None
        self.canvas.delete("drop")
        if self.variant_drag is not None:
            key, _, _ = self.variant_drag
            if (self.variant_moving and target is not None and 0 <= event.x < self.canvas.winfo_width()
                    and 0 <= event.y < self.canvas.winfo_height()):
                self.add_tile(key, drop_at=target)
            self.variant_drag, self.variant_moving = None, False
            return
        if (source is not None and source < len(self.slots) and target is not None
                and target not in self.selection and 0 <= event.x < self.canvas.winfo_width()
                and 0 <= event.y < self.canvas.winfo_height()):
            self.move_selection(target)

    def move_selection(self, target):
        writes_layout = self.category == ALL
        if not writes_layout:
            target = min(target, len(self.slots) - len(self.selection))
        slots = self.slots.copy()
        selected = move_slots(slots, self.selection, target)
        if slots == self.slots:
            return

        self.remember()
        self.slots, self.selection, self.anchor = slots, selected, min(selected)
        self.record_slot_order()


if __name__ == "__main__":
    root = tk.Tk()
    Editor(root, Path(sys.argv[1]) if len(sys.argv) > 1 else STORAGE)
    root.mainloop()