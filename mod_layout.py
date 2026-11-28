import tempfile
from pathlib import Path
import xml.etree.ElementTree as ET

from research_menu import replace_bytes
from save_menu import ALL, has_mod_adjuster

CUSTOM = "sentis-editor-"
DEFINITIONS = "ZZZ_GMenuEditor.sbc"
ADJUSTMENTS = "ZZZ_GMenuEditor.xml"
XSI = "{http://www.w3.org/2001/XMLSchema-instance}type"


def local_targets(menu, user_data):
    root = (user_data / "Mods").resolve()
    return [mod for mod in menu.mods if not mod.id and mod.location and mod.location.is_dir()
            and mod.location.resolve().parent == root]


def category_node(section, key, native):
    for node in section.findall("Category"):
        if node.findtext("Name") == key:
            return node
    attributes = {XSI: "MyObjectBuilder_GuiBlockCategoryDefinition"} if native else {}
    node = ET.SubElement(section, "Category", attributes)
    if native:
        ident = ET.SubElement(node, "Id")
        ET.SubElement(ident, "TypeId").text = "GuiBlockCategoryDefinition"
        ET.SubElement(ident, "SubtypeId").text = key
    ET.SubElement(node, "Name").text = key
    return node


def set_value(node, tag, value):
    field = node.find(tag)
    if field is None:
        field = ET.SubElement(node, tag)
    field.text = value
    return field


def section(root, tag):
    element = root.find(tag)
    return ET.SubElement(root, tag) if element is None else element


def xml_bytes(root):
    ET.register_namespace("xsi", "http://www.w3.org/2001/XMLSchema-instance")
    ET.indent(root)
    return ET.tostring(root, encoding="utf-8", xml_declaration=True)


def pair_for(menu, tile):
    return menu.block_pairs.get(tile.partition(":")[2].removeprefix("MyObjectBuilder_"))


def update_positions(menu, root, grid, later_mods):
    baseline = {slot.get("id") for slot in menu.grids[ALL].findall("Slot") if slot.get("id")}
    slots = [slot.get("id") for slot in grid.findall("Slot")]
    if {tile for tile in slots if tile} != baseline:
        raise ValueError("В «Все блоки» файлы мода позволяют переставлять плитки. Состав раздела игра определяет по блокам и группам.")
    columns = int(grid.get("columns", "10"))
    positions = section(root, "BlockPositions")
    assigned = {node.findtext("Name"): node for node in positions.findall("BlockPosition")}
    for index, tile in enumerate(slots):
        if tile is None:
            continue
        pair = pair_for(menu, tile)
        if pair is None:
            raise ValueError(f"Для плитки {tile} не найдена пара блока.")
        source = menu.position_sources.get(pair)
        if source and any(source == mod or source.is_relative_to(mod) for mod in later_mods):
            raise ValueError(f"Позицию блока {pair} задаёт мод, который загружается позже. Выберите другой локальный мод.")
        node = assigned.get(pair)
        if node is None:
            node = ET.SubElement(positions, "BlockPosition")
            ET.SubElement(node, "Name").text = pair
            assigned[pair] = node
        pos = section(node, "Position")
        set_value(pos, "X", str(index % columns))
        set_value(pos, "Y", str(index // columns))


def update_category(menu, node, grid):
    keys = []
    pairs = set()
    for slot in grid.findall("Slot"):
        tile = slot.get("id")
        if tile is None:
            continue
        pair = pair_for(menu, tile)
        if pair and pair in pairs:
            raise ValueError("Игра показывает одну плитку на пару блоков в категории. Уберите повторный вариант.")
        if pair:
            pairs.add(pair)
        ident = tile.partition(":")[2].removeprefix("MyObjectBuilder_")
        keys.append(ident)
        if pair:
            keys.extend(key for key, other_pair in menu.block_pairs.items() if other_pair == pair)
    items = section(node, "ItemIds")
    items.clear()
    for key in dict.fromkeys(keys):
        ET.SubElement(items, "string").text = key
    set_value(node, "StrictSearch", "true")
    set_value(node, "ShowAnimations", "false")
    set_value(node, "SearchBlocks", str(bool(pairs)).lower())
    set_value(node, "IsToolCategory", str(any(slot.get("id", "").startswith("item:") for slot in grid)).lower())


def write_changes(menu, target, edits, storage):
    data = target / "Data"
    native_path = data / DEFINITIONS
    adjust_path = data / "ModAdjuster" / ADJUSTMENTS
    manifest_path = adjust_path.with_name("ModAdjusterFiles.txt")
    originals, trees, clean = {}, {}, {}

    def read(path):
        if path not in originals:
            originals[path] = path.read_bytes() if path.is_file() else None
        return originals[path]

    def document(path):
        if path not in trees:
            raw = read(path)
            parser = ET.XMLParser(target=ET.TreeBuilder(insert_comments=True, insert_pis=True))
            trees[path] = ET.fromstring(raw, parser=parser) if raw is not None else ET.Element("Definitions")
            clean[path] = xml_bytes(trees[path])
        return trees[path]

    native = document(native_path)
    adjustable = has_mod_adjuster(menu.mods)
    load_order = [mod.location for mod in menu.mods if mod.location]
    if target not in load_order:
        raise ValueError("Выберите локальный мод, подключённый к этому миру.")
    later_mods = load_order[load_order.index(target) + 1:]

    for key, edit in edits.items():
        grid = edit.find("Grid")
        if key == ALL:
            if grid is not None:
                update_positions(menu, native, grid, later_mods)
            continue
        hidden = edit.get("hidden") == "true"
        name = edit.get("name")
        owned = next((node for node in native.findall("CategoryClasses/Category") if node.findtext("Name") == key), None)
        new = key.startswith(CUSTOM) and key not in menu.categories and key not in menu.hidden_layout
        if new and not hidden and (grid is None or not any(slot.get("id") for slot in grid)):
            raise ValueError(f"Добавьте хотя бы один блок в категорию «{name or key}».")
        if owned is not None or new:
            if hidden:
                if owned is not None:
                    native.find("CategoryClasses").remove(owned)
                continue
            node = category_node(section(native, "CategoryClasses"), key, True)
        elif adjustable:
            patches = [path for path in menu.category_sources.get(key, ()) if path.suffix.lower() == ".xml"]
            if any(path.is_relative_to(mod) for path in patches for mod in later_mods):
                raise ValueError(f"Категорию {key} меняет мод, который загружается позже. Выберите другой локальный мод.")
            node = category_node(section(document(adjust_path), "CategoryClasses"), key, False)
        else:
            paths = menu.category_sources.get(key, ())
            path = next(iter(paths), None)
            if len(paths) != 1 or path.suffix.lower() != ".sbc" or not path.resolve().is_relative_to(data.resolve()):
                raise ValueError("Категории из других модов и игры можно переопределить через подключённый ModAdjusterV2.")
            scope = section(document(path), "CategoryClasses")
            matches = [record for record in scope.findall("Category") if record.findtext("Name") == key]
            if len(matches) != 1:
                raise ValueError(f"Категория {key} объявлена несколько раз. Подключите ModAdjusterV2 для переопределения.")
            node = matches[0]
            if hidden:
                scope.remove(node)
                continue
        if name is not None:
            set_value(node, "DisplayName", name)
        if "hidden" in edit.attrib:
            set_value(node, "IsBlockCategory", "false" if hidden else "true")
        if grid is not None:
            update_category(menu, node, grid)

    output = {}
    for path, tree in trees.items():
        content = xml_bytes(tree)
        if content != clean[path]:
            output[path] = content
    if adjust_path in output:
        existing = read(manifest_path) or b""
        newline = b"\r\n" if b"\r\n" in existing else b"\n"
        if ADJUSTMENTS not in existing.decode("utf-8-sig").splitlines():
            output[manifest_path] = existing.rstrip(b"\r\n") + (newline if existing.strip() else b"") + ADJUSTMENTS.encode() + newline
    if not output:
        return

    backups = storage / "layout-backups"
    backups.mkdir(parents=True, exist_ok=True)
    backup = Path(tempfile.mkdtemp(prefix="layout-", dir=backups))
    for path in output:
        previous = originals[path]
        if previous is not None:
            copy = backup / path.relative_to(target)
            copy.parent.mkdir(parents=True, exist_ok=True)
            copy.write_bytes(previous)
    written = []
    try:
        for path, content in output.items():
            path.parent.mkdir(parents=True, exist_ok=True)
            current = path.read_bytes() if path.is_file() else None
            if current != originals[path]:
                raise OSError(f"Файл изменился во время сохранения.\n{path}")
            replace_bytes(path, content)
            written.append(path)
    except OSError:
        for path in reversed(written):
            if path.read_bytes() == output[path]:
                previous = originals[path]
                if previous is None:
                    path.unlink()
                else:
                    replace_bytes(path, previous)
        raise