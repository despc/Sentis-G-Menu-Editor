import copy
import os
import tempfile
import tkinter as tk
import xml.etree.ElementTree as ET
from collections import defaultdict
from datetime import datetime
from pathlib import Path
from tkinter import messagebox, simpledialog, ttk

from save_menu import definition_id, flag

XSI = "{http://www.w3.org/2001/XMLSchema-instance}type"
GROUPS = "ResearchGroups"
RULES = "ResearchBlocks"


def make_id(tag, key):
    kind, _, subtype = key.partition("/")
    return ET.Element(tag, Type=f"MyObjectBuilder_{kind}", Subtype="" if subtype == "(null)" else subtype)


def file_bytes(existing_bytes, section_name, original, edited, moved, *, disabled_groups=()):
    is_group = section_name == GROUPS
    tree = ET.fromstring(existing_bytes, parser=ET.XMLParser(target=ET.TreeBuilder(insert_comments=True, insert_pis=True)))
    section = tree.find(section_name)
    if section is None:
        raise ValueError(f"В файле отсутствует раздел {section_name}.")

    def key_of(node):
        key = definition_id(node)
        return key.partition("/")[2] if is_group else key

    nodes = defaultdict(list)
    for node in section:
        if node.tag == ("ResearchGroup" if is_group else "ResearchBlock"):
            nodes[key_of(node)].append(node)

    for key in dict.fromkeys((*original, *edited)):
        before, after = original.get(key), edited.get(key)
        if before == after:
            continue
        disable = after is None and is_group and key in disabled_groups
        if after is None and not disable:
            for node in nodes[key]:
                section.remove(node)
            continue
        block_type = "ResearchGroup" if is_group else "ResearchBlock"
        if nodes[key]:
            node = nodes[key][-1]
        else:
            node = ET.SubElement(section, block_type, {XSI: block_type})
            node.append(make_id("Id", f"ResearchGroupDefinition/{key}" if is_group else key))
            node.tail = "\n    "
        if disable:
            for duplicate in nodes[key][:-1]:
                section.remove(duplicate)
            node.set("Enabled", "false")
            enabled = node.find("Enabled")
            if enabled is not None:
                enabled.text = "false"
            after = before
        elif not flag(node, "Enabled"):
            if "Enabled" in node.attrib:
                node.set("Enabled", "true")
            else:
                node.find("Enabled").text = "true"
        field_name = "Members" if is_group else "UnlockedByGroups"
        field = node.find(field_name)
        if field is None:
            field = ET.SubElement(node, field_name)
        else:
            field[:] = []
            field.text = None
        if is_group:
            field.extend(make_id("BlockId", item) for item in after)
        else:
            for group in after:
                ET.SubElement(field, "GroupSubtype").text = group

    if moved:
        affected = defaultdict(list)
        for node in section:
            key = key_of(node)
            if key in moved and key in edited:
                affected[key].append(node)
        replacements = iter(key for key in edited if key in affected)
        seen = set()
        result = []
        for node in section:
            key = key_of(node)
            if key not in affected:
                result.append(node)
            elif key not in seen:
                seen.add(key)
                result.extend(affected[next(replacements)])
        section[:] = result

    ET.register_namespace("xsi", "http://www.w3.org/2001/XMLSchema-instance")
    data = ET.tostring(tree, encoding="utf-8", xml_declaration=True)
    if b"\r\n" in existing_bytes:
        data = data.replace(b"\n", b"\r\n")
    return data


def replace_bytes(path, data):
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as stream:
        temporary = Path(stream.name)
        try:
            stream.write(data)
        except OSError:
            stream.close()
            temporary.unlink(missing_ok=True)
            raise
    try:
        os.replace(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)


class ResearchProject:
    def __init__(self, source):
        self.source = source
        self.groups = source.groups.copy()
        self.rules = source.rules.copy()
        self.original = self.groups.copy(), self.rules.copy()
        self.moves = {GROUPS: set(), RULES: set()}
        self.expected = {file: file.read_bytes() for file in (source.editable or ())}
        self.undo = []

    @property
    def dirty(self):
        return (tuple(self.groups.items()) != tuple(self.original[0].items())
                or tuple(self.rules.items()) != tuple(self.original[1].items()))

    def remember(self):
        self.undo.append((self.groups.copy(), self.rules.copy(), copy.deepcopy(self.moves)))
        self.undo = self.undo[-30:]

    def undo_change(self):
        if self.undo:
            self.groups, self.rules, self.moves = self.undo.pop()

    def owned(self, section, key):
        if not self.source.editable:
            return False
        target = self.source.editable[section == RULES]
        return not (self.source.origins.get((section, key), set()) - {target})

    def parents(self, groups=None, rules=None):
        groups = self.groups if groups is None else groups
        rules = self.rules if rules is None else rules
        return {group: tuple(dict.fromkeys(parent for item in members for parent in rules.get(item, ()) if parent in groups))
                for group, members in groups.items()}

    def label(self, block, include_size=False):
        name, _, _, size = self.source.blocks.get(block, (block, "", (), ""))
        suffix = {"Large": " · БС", "Small": " · МС"}.get(size, "") if include_size else ""
        return name + suffix

    def group_label(self, group):
        members = self.groups.get(group, ())
        return self.label(members[0]) if members else group

    def unlocks(self, group):
        return [block for block, parents in self.rules.items() if group in parents]

    def add_group(self, group, block):
        if not group or "/" in group or group in self.groups:
            raise ValueError("Введите уникальный ID группы без косой черты.")
        self.remember()
        self.groups[group] = (block,)

    def remove_group(self, group):
        if not self.source.editable:
            raise ValueError("Для сохранения нужны локальные файлы исследований.")
        self.remember()
        del self.groups[group]
        for block in self.unlocks(group):
            retained = tuple(parent for parent in self.rules[block] if parent != group)
            if retained or block in self.original[1]:
                self.rules[block] = retained
            else:
                del self.rules[block]

    def change_member(self, group, block, add):
        members = self.groups[group]
        if add and block in members:
            return
        updated = (*members, block) if add else tuple(member for member in members if member != block)
        if not updated:
            raise ValueError("В группе должен остаться хотя бы один блок исследования.")
        self.remember()
        self.groups[group] = updated

    def change_unlock(self, group, block, add):
        parents = self.rules.get(block, ())
        if add == (group in parents):
            return
        self.remember()
        self.rules[block] = (*parents, group) if add else tuple(parent for parent in parents if parent != group)
        if not self.rules[block] and block not in self.original[1]:
            del self.rules[block]

    def move_member(self, group, index, offset):
        target = index + offset
        members = list(self.groups[group])
        if 0 <= target < len(members):
            self.remember()
            members[index], members[target] = members[target], members[index]
            self.groups[group] = tuple(members)
            return target
        return index

    def move_record(self, section, key, neighbor):
        if not self.owned(section, key) or not self.owned(section, neighbor):
            raise ValueError("Порядок этой пары задан в другом моде или игре. Связи можно править в локальном моде.")
        table = self.groups if section == GROUPS else self.rules
        keys = list(table)
        a, b = keys.index(key), keys.index(neighbor)
        self.remember()
        keys[a], keys[b] = keys[b], keys[a]
        updated = {item: table[item] for item in keys}
        if section == GROUPS:
            self.groups = updated
        else:
            self.rules = updated
        self.moves[section].update((key, neighbor))

    def validate(self):
        original = self.parents(*self.original)
        current = self.parents()
        for group, parents in current.items():
            for parent in set(parents) - set(original.get(group, ())):
                pending = [parent]
                seen = set()
                while pending:
                    prerequisite = pending.pop()
                    if prerequisite == group:
                        raise ValueError(f"Цикл в прогрессе между группами {group} и {parent}.")
                    if prerequisite not in seen:
                        seen.add(prerequisite)
                        pending.extend(current.get(prerequisite, ()))

    def save(self, storage):
        if not self.source.editable or not self.dirty:
            return None
        for path, expected in self.expected.items():
            if path.read_bytes() != expected:
                raise OSError(f"Файл изменился вне редактора. Откройте сохранение заново.\n{path}")
        self.validate()
        updates = {}
        for index, (section, path, edited) in enumerate(zip(
            (GROUPS, RULES), self.source.editable, (self.groups, self.rules)
        )):
            original = self.original[index]
            if tuple(original.items()) == tuple(edited.items()):
                continue
            disabled_groups = {
                group for group in original.keys() - edited.keys() if not self.owned(GROUPS, group)
            } if section == GROUPS else ()
            updates[path] = file_bytes(self.expected[path], section, original, edited, self.moves[section],
                                       disabled_groups=disabled_groups)
        if not updates:
            return None

        base = storage / "research-backups"
        base.mkdir(parents=True, exist_ok=True)
        backup = Path(tempfile.mkdtemp(prefix=datetime.now().strftime("%Y%m%d-%H%M%S-"), dir=base))
        for path in self.source.editable:
            (backup / path.name).write_bytes(self.expected[path])
        written = []
        try:
            for path, data in updates.items():
                if path.read_bytes() != self.expected[path]:
                    raise OSError(f"Файл изменился в момент сохранения.\n{path}")
                replace_bytes(path, data)
                written.append(path)
        except OSError:
            for path in reversed(written):
                if path.read_bytes() == updates[path]:
                    replace_bytes(path, self.expected[path])
            raise
        self.expected.update(updates)
        self.original = self.groups.copy(), self.rules.copy()
        self.moves = {GROUPS: set(), RULES: set()}
        self.undo.clear()
        return backup


class ResearchEditor(ttk.Frame):
    def __init__(self, parent, icons, storage, pick):
        super().__init__(parent, padding=8)
        self.icons, self.storage, self.pick = icons, storage, pick
        self.project, self.group, self.branch_parent = None, None, {}
        self.edit_buttons = []
        split = ttk.Panedwindow(self, orient="horizontal")
        split.pack(fill="both", expand=True)
        left, right = ttk.Frame(split, padding=6), ttk.Frame(split, padding=6)
        split.add(left, weight=1)
        split.add(right, weight=2)
        ttk.Label(left, text="Ветки исследований", style="Title.TLabel").pack(anchor="w")
        self.search = tk.StringVar()
        search_bar = ttk.Frame(left)
        search_bar.pack(fill="x", pady=(5, 7))
        ttk.Label(search_bar, text="Поиск").pack(side="left", padx=(0, 6))
        ttk.Entry(search_bar, textvariable=self.search).pack(side="left", fill="x", expand=True)
        self.search.trace_add("write", lambda *_: self.render_tree())
        self.tree = self.tree_view(left, height=14, style="Research.Treeview")
        self.tree.bind("<<TreeviewSelect>>", self.select_group)
        self.actions(left, (
            ("Добавить группу", self.add_group), ("Удалить группу", self.remove_group),
            ("↑", lambda: self.move_group(-1)), ("↓", lambda: self.move_group(1)),
        ))
        self.title = ttk.Label(right, style="Title.TLabel")
        self.title.pack(anchor="w")
        self.requires = ttk.Label(right, wraplength=710)
        self.requires.pack(anchor="w", fill="x", pady=(4, 8))
        panels = ttk.Panedwindow(right, orient="horizontal")
        panels.pack(fill="both", expand=True)
        members, unlocks = ttk.Frame(panels), ttk.Frame(panels, padding=(6, 0, 0, 0))
        panels.add(members, weight=1)
        panels.add(unlocks, weight=1)
        ttk.Label(members, text="Блоки исследования").pack(anchor="w", pady=(0, 5))
        self.members = self.tree_view(members, height=7, style="ResearchBlocks.Treeview")
        ttk.Label(unlocks, text="Что открывает").pack(anchor="w", pady=(0, 5))
        self.unlocks = self.tree_view(unlocks, height=7, style="ResearchBlocks.Treeview")
        for pane, is_member in ((members, True), (unlocks, False)):
            self.actions(pane, (
                ("Добавить", lambda member=is_member: self.add_block(member)),
                ("Убрать", lambda member=is_member: self.remove_block(member)),
                ("↑", lambda member=is_member: self.move_block(member, -1)),
                ("↓", lambda member=is_member: self.move_block(member, 1)),
            ))
        self.status = tk.StringVar()
        bottom = ttk.Frame(self)
        bottom.pack(fill="x", pady=(8, 0))
        ttk.Label(bottom, textvariable=self.status).pack(side="left", fill="x", expand=True)
        self.save_button = ttk.Button(bottom, text="Сохранить прогресс", command=self.save)
        self.save_button.pack(side="right")
        self.edit_buttons.append(self.save_button)
        self.set_source(None)

    def tree_view(self, parent, **options):
        frame = ttk.Frame(parent)
        frame.pack(fill="both", expand=True)
        tree = ttk.Treeview(frame, show="tree", selectmode="browse", **options)
        tree.column("#0", width=280)
        scroll = ttk.Scrollbar(frame, command=tree.yview)
        tree.configure(yscrollcommand=scroll.set)
        scroll.pack(side="right", fill="y")
        tree.pack(side="left", fill="both", expand=True)
        return tree

    def actions(self, parent, buttons):
        bar = ttk.Frame(parent)
        bar.pack(fill="x", pady=(6, 0))
        for title, callback in buttons:
            button = ttk.Button(bar, text=title, command=callback, width=3 if title in ("↑", "↓") else 0)
            button.pack(side="left", padx=(0, 3))
            self.edit_buttons.append(button)

    def set_source(self, source):
        try:
            self.project = ResearchProject(source) if source else None
        except OSError:
            self.project = None
        self.group = None
        enabled = self.project and self.project.source.editable
        for button in self.edit_buttons:
            button.state(["!disabled"] if enabled else ["disabled"])
        self.render_tree()
        if enabled:
            self.status.set("Правки сохраняются в файлы локального мода.")
        elif self.project:
            self.status.set("Для редактирования нужны отдельные локальные файлы групп и разблокировок.")
        else:
            self.status.set("Выберите сохранение, чтобы открыть дерево прогресса.")

    def render_tree(self):
        self.tree.delete(*self.tree.get_children())
        if self.project is None:
            self.render_group()
            return
        query = self.search.get().strip().casefold()
        parents = self.project.parents()
        self.branch_parent = {}
        for group, candidates in parents.items():
            parent = next((candidate for candidate in candidates if candidate != group), None)
            trail = {group}
            while parent in self.branch_parent and parent not in trail:
                trail.add(parent)
                parent = self.branch_parent[parent]
            if parent not in trail:
                self.branch_parent[group] = next((key for key in candidates if key != group), None)

        children = defaultdict(list)
        for group in self.project.groups:
            children[self.branch_parent.get(group)].append(group)

        def add(parent, group):
            label = self.project.group_label(group)
            if query and query not in (label + " " + group).casefold():
                return
            member_count = len(self.project.groups[group])
            suffix = f" (+{member_count - 1})" if member_count > 1 else ""
            self.tree.insert(parent, "end", iid=group, text=f"{label}{suffix}  [{group}]", open=True)
            if not query:
                for child in children.get(group, ()):
                    add(group, child)

        for group in self.project.groups if query else children.get(None, ()):
            add("", group)
        if self.group is None or not self.tree.exists(self.group):
            first = self.tree.get_children()
            self.group = first[0] if first else None
        if self.group:
            self.tree.selection_set(self.group)
            self.tree.see(self.group)
        self.render_group()

    def select_group(self, _event=None):
        selection = self.tree.selection()
        if selection and selection[0] != self.group:
            self.group = selection[0]
            self.render_group()

    def render_group(self):
        self.members.delete(*self.members.get_children())
        self.unlocks.delete(*self.unlocks.get_children())
        if self.project is None or self.group is None:
            self.title.configure(text="")
            self.requires.configure(text="")
            return
        self.title.configure(text=self.project.group_label(self.group))
        parents = self.project.parents()[self.group]
        names = [f"{self.project.group_label(group)} [{group}]" for group in parents]
        self.requires.configure(text="Открывается после " + ", ".join(names) if names else "Начальная ветка")
        for view, keys in ((self.members, self.project.groups[self.group]), (self.unlocks, self.project.unlocks(self.group))):
            for index, key in enumerate(keys):
                _, content, icons, _ = self.project.source.blocks.get(key, (key, "", (), ""))
                icon = self.icons.get(content, icons)
                options = {"image": icon} if icon else {}
                view.insert("", "end", iid=str(index), text=self.project.label(key, include_size=True), **options)

    def change(self, callback, *args):
        try:
            callback(*args)
        except ValueError as error:
            messagebox.showerror("Прогресс", str(error), parent=self)
            return False
        self.render_tree()
        self.status.set("Есть несохранённые изменения." if self.project.dirty else "Прогресс сохранён.")
        return True

    def choose_block(self, title, callback, excluded=()):
        excluded = set(excluded)
        entries = sorted(
            ((key, self.project.label(key, include_size=True)) for key in self.project.source.blocks if key not in excluded),
            key=lambda row: (row[1].casefold(), row[0]),
        )
        self.pick(title, entries, callback)

    def add_group(self):
        if not self.project or not self.project.source.editable:
            return
        name = simpledialog.askstring("Новая группа", "ID группы исследования", parent=self)
        if not name or not name.strip():
            return
        group = name.strip()

        def add(block):
            self.group = group
            self.search.set("")
            if self.change(self.project.add_group, group, block):
                self.group = group
                self.render_tree()

        self.choose_block("Первый блок исследования", add)

    def remove_group(self):
        if not self.project or not self.group:
            return
        label = self.project.group_label(self.group)
        count = len(self.project.unlocks(self.group))
        if messagebox.askyesno("Удалить группу", f"Удалить «{label}» и убрать её из условий для блоков ({count})?", parent=self):
            self.change(self.project.remove_group, self.group)

    def move_group(self, offset):
        if not self.project or not self.group:
            return
        siblings = [key for key in self.project.groups if self.branch_parent.get(key) == self.branch_parent.get(self.group)]
        target = siblings.index(self.group) + offset
        if 0 <= target < len(siblings):
            self.change(self.project.move_record, GROUPS, self.group, siblings[target])

    def add_block(self, member):
        if not self.project or not self.group:
            return
        callback = self.project.change_member if member else self.project.change_unlock
        keys = self.project.groups[self.group] if member else self.project.unlocks(self.group)
        self.choose_block("Добавить блок исследования" if member else "Добавить разблокировку",
                          lambda block: self.change(callback, self.group, block, True), keys)

    def selected_block(self, member):
        view = self.members if member else self.unlocks
        keys = self.project.groups[self.group] if member else self.project.unlocks(self.group)
        selection = view.selection()
        return (view, keys, int(selection[0])) if selection else (view, keys, None)

    def remove_block(self, member):
        if not self.project or not self.group:
            return
        _, keys, index = self.selected_block(member)
        if index is not None:
            callback = self.project.change_member if member else self.project.change_unlock
            self.change(callback, self.group, keys[index], False)

    def move_block(self, member, offset):
        if not self.project or not self.group:
            return
        view, keys, index = self.selected_block(member)
        if index is None or not 0 <= index + offset < len(keys):
            return
        if member:
            changed = self.change(self.project.move_member, self.group, index, offset)
        else:
            changed = self.change(self.project.move_record, RULES, keys[index], keys[index + offset])
        if changed:
            view.selection_set(str(index + offset))
            view.see(str(index + offset))

    def undo_change(self):
        if self.project and self.project.undo:
            self.change(self.project.undo_change)

    def save(self):
        if self.project is None or not self.project.dirty:
            return True
        try:
            backup = self.project.save(self.storage)
        except (OSError, ValueError, ET.ParseError) as error:
            messagebox.showerror("Сохранение прогресса", str(error), parent=self)
            return False
        if backup is not None:
            self.status.set("Прогресс сохранён. Изменения появятся после загрузки мира.")
        return True

    def prepare_leave(self):
        if self.project is None or not self.project.dirty:
            return True
        choice = messagebox.askyesnocancel("Прогресс", "Сохранить изменения прогресса в локальный модпак?", parent=self)
        return choice is not None and (not choice or self.save())