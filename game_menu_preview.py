"""Read an existing local game layout without loading game code."""

import copy
import hashlib
from pathlib import Path
import xml.etree.ElementTree as ET

from save_menu import ALL


def matches_last_world(user_data, world):
    logs = user_data.glob("SpaceEngineers_*.log")
    latest = max(logs, key=lambda path: path.stat().st_mtime_ns, default=None)
    if latest is None:
        return False
    recorded_layout = False
    session = None
    with latest.open(encoding="utf-8-sig", errors="replace") as stream:
        for line in stream:
            if "GMenuEditorBridge on" in line:
                recorded_layout = True
            if "->  Loading session:" in line:
                session = line.partition("->  Loading session:")[2].strip()
    return recorded_layout and bool(session) and Path(session).resolve() == world.resolve()


def load_game_preview(menu, storage):
    categories = storage / "categories.xml"
    if not categories.is_file():
        return None
    try:
        if not matches_last_world(storage.parent.parent, menu.path):
            return None
        names = {
            node.get("id"): node.get("name") for node in ET.parse(categories).findall("Category")
            if node.get("id") and node.get("name")
        }
        recorded = {}
        known_tiles = {}
        for grid in menu.grids.values():
            for slot in grid.findall("Slot"):
                if slot.get("id"):
                    known_tiles.setdefault(slot.get("id"), (slot, grid.get("content", "")))
        for key in names:
            filename = hashlib.sha256(key.encode("utf-8")).hexdigest() + ".xml"
            file = storage / filename
            if file.is_file():
                grid = ET.parse(file).getroot()
                if grid.tag != "Grid" or grid.get("id") != key:
                    continue
                recorded[key] = grid
                for slot in grid.findall("Slot"):
                    if slot.get("id"):
                        known_tiles[slot.get("id")] = slot, grid.get("content", "")
        if ALL not in recorded:
            return None

        file = storage / "layout.xml"
        edits = ET.parse(file).getroot().findall("Category") if file.is_file() else []
        preferred = []
        for edit in edits:
            key = edit.get("id")
            if key == "$order":
                preferred = [item.get("id") for item in edit.findall("Item")]
                continue
            if not key:
                continue
            if edit.get("hidden") == "true" and key != ALL:
                names.pop(key, None)
                recorded.pop(key, None)
                continue
            if edit.get("name"):
                names[key] = edit.get("name")
            order = edit.find("Grid")
            original = recorded.get(key)
            if order is None or (original is not None and order.get("columns") != original.get("columns")):
                continue
            keys = [slot.get("id") for slot in order.findall("Slot")]
            if key == ALL:
                known = set(keys) | {item.get("id") for item in order.findall("Known")}
                keys.extend(dict.fromkeys(slot.get("id") for slot in original.findall("Slot")
                                         if slot.get("id") and slot.get("id") not in known))
            grid = ET.Element("Grid", id=key, columns=order.get("columns", "10"),
                              content=recorded[ALL].get("content", ""))
            own_tiles = {slot.get("id"): (slot, original.get("content", ""))
                         for slot in original.findall("Slot") if slot.get("id")} if original is not None else {}
            for tile in keys:
                metadata = own_tiles.get(tile) or known_tiles.get(tile)
                if metadata is None:
                    ET.SubElement(grid, "Slot")
                    continue
                slot, content = metadata
                copied = copy.deepcopy(slot)
                copied.set("content", content)
                grid.append(copied)
            recorded[key] = grid

        ordered = {key: names[key] for key in dict.fromkeys([ALL, *preferred, *names]) if key in names}
        return ordered, recorded
    except (OSError, ET.ParseError, ValueError):
        return None