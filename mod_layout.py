import copy
import json
import tempfile
from pathlib import Path
import xml.etree.ElementTree as ET

from research_menu import replace_bytes
from save_menu import (ADJUSTMENTS, ALL, CATEGORY_LAYOUTS_PATH, COLUMNS, HIDDEN_BLOCK_POSITION,
                       LEGACY_ADJUSTMENTS, MAX_BLOCK_POSITION, NATIVE_CATEGORY_FILE, NATIVE_CATEGORY_ID,
                       has_mod_adjuster, parse_category_layouts)

CUSTOM = "sentis-editor-"
DEFINITIONS = "WorldGMenuLayout.sbc"
LEGACY_DEFINITIONS = "ZZZ_GMenuEditor.sbc"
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
    hidden = {slot.get("id") for slot in menu.hidden_blocks} if menu.hidden_blocks is not None else set()
    slots = [slot.get("id") for slot in grid.findall("Slot")]
    columns = int(grid.get("columns", str(COLUMNS)))
    if columns != COLUMNS or len(slots) > MAX_BLOCK_POSITION:
        raise ValueError("Недопустимый размер раскладки «Все блоки».")
    tiles = {}
    for index, tile in enumerate(slots):
        if tile is None:
            continue
        if tile not in baseline and tile not in hidden:
            raise ValueError("В «Все блоки» можно вернуть только плитки, скрытые из этого раздела.")
        if tile in tiles:
            raise ValueError("В раскладке «Все блоки» есть повторяющаяся плитка.")
        tiles[tile] = (index % columns, index // columns)

    # A negative column in row zero is rejected by the game's All Blocks grid.
    # The definition and its category memberships remain available.
    tiles.update((tile, HIDDEN_BLOCK_POSITION) for tile in sorted(baseline.difference(tiles)))
    positions = section(root, "BlockPositions")
    assigned = {node.findtext("Name"): node for node in positions.findall("BlockPosition")}
    for tile, (column, row) in tiles.items():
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
        set_value(pos, "X", str(column))
        set_value(pos, "Y", str(row))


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


def native_category_spacers(menu, target, document, category, order):
    document.attrib.pop("GMenuEditorCategory", None)
    blocks = document.find("CubeBlocks")
    if blocks is not None:
        document.remove(blocks)
    if order is None:
        return []

    if category not in menu.strict_categories or category not in menu.grids:
        raise ValueError("Игровой порядок доступен для категории блоков со строгим поиском.")
    if len(order) > MAX_BLOCK_POSITION:
        raise ValueError("Слишком много ячеек в категории.")
    pairs = [pair_for(menu, tile) if tile is not None else None for tile in order]
    if any(tile is not None and pair is None for tile, pair in zip(order, pairs)):
        raise ValueError("Игровой порядок можно задать только для плиток блоков.")
    actual = [pair for pair in pairs if pair is not None]
    if len(set(actual)) != len(actual):
        raise ValueError("В игровом порядке есть повторяющиеся пары блоков.")

    earlier = [mod.location for mod in menu.mods if mod.location]
    earlier = earlier[:earlier.index(target)]
    fixed = []
    for pair, source in menu.block_pair_origins.items():
        if pair not in actual:
            continue
        if source is None or any(source == mod or source.is_relative_to(mod) for mod in earlier):
            fixed.append(pair)
        elif source.is_relative_to(target):
            generated = target / "Data" / NATIVE_CATEGORY_FILE
            if str(source).casefold() < str(generated).casefold():
                fixed.append(pair)
        elif not any(source == mod.location or source.is_relative_to(mod.location)
                     for mod in menu.mods if mod.location):
            fixed.append(pair)
    if pairs[:len(fixed)] != fixed:
        raise ValueError("Начальные блоки категории загружаются раньше мода. Оставьте их в игровом порядке.")

    document.set("GMenuEditorCategory", category)
    blocks = ET.SubElement(document, "CubeBlocks")
    spacers = []
    # The game creates its list of pairs in large-grid definition order. An
    # earlier non-public member reserves the pair's order, and an actual
    # large-grid member loaded later replaces it. Small-grid blocks stay small.
    # The toolbar counts public inventory blocks in the category grid, then
    # skips drawing them on PC. No definitions are added to the All Blocks menu.
    for index, pair in enumerate(pairs[len(fixed):], start=len(fixed)):
        ident = NATIVE_CATEGORY_ID.partition("/")[2] + str(index)
        blank = pair is None
        if blank:
            spacers.append("CubeBlock/" + ident)
        block = ET.SubElement(blocks, "Definition")
        object_id = ET.SubElement(block, "Id")
        set_value(object_id, "TypeId", "CubeBlock")
        set_value(object_id, "SubtypeId", ident)
        for tag, value in (
            ("DisplayName", ident), ("CubeSize", "Large"), ("BlockTopology", "TriangleMesh"),
            ("Model", r"Models\Cubes\Large\CargoContainerSmall.mwm"), ("BlockPairName", ident if blank else pair),
            ("Public", str(blank).lower()), ("GuiVisible", "false"), ("IsInventoryItem", "true"),
            ("AvailableInSurvival", "false"), ("PCU", "1"),
        ):
            set_value(block, tag, value)
        ET.SubElement(block, "Size", x="1", y="1", z="1")
        ET.SubElement(ET.SubElement(block, "Components"), "Component", Subtype="SteelPlate", Count="1")
        ET.SubElement(block, "CriticalComponent", Subtype="SteelPlate", Index="0")
    return spacers


def write_changes(menu, target, edits, storage, *, category_orders=None, game_category=None):
    data = target / "Data"
    legacy_path = data / LEGACY_DEFINITIONS
    native_path = legacy_path if legacy_path.is_file() else data / DEFINITIONS
    adjust_dir = data / "ModAdjuster"
    legacy_adjust = adjust_dir / LEGACY_ADJUSTMENTS
    adjust_path = legacy_adjust if legacy_adjust.is_file() else adjust_dir / ADJUSTMENTS
    manifest_path = adjust_dir / "ModAdjusterFiles.txt"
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
    category_orders = category_orders or {}
    game_categories = set(menu.native_categories).intersection(category_orders)
    if game_category is not None:
        game_categories.add(game_category)
    if game_categories and len(set(menu.native_categories) | game_categories) != 1:
        raise ValueError("В одном мире поддерживается один игровой порядок категории блоков.")
    native_spacers = {}
    edits = dict(edits)
    for key in game_categories:
        if not any(mod.location == target and not mod.id for mod in menu.mods):
            raise ValueError("Игровой порядок можно записать только в локальный мод.")
        owner = menu.native_categories.get(key, target)
        if owner != target:
            raise ValueError(f"Игровой порядок категории {key} сохранён в моде {owner.name}. Выберите этот мод.")
        if not adjustable:
            raise ValueError("Для игрового порядка категории подключите ModAdjusterV2.")
        if key not in category_orders:
            raise ValueError("Сначала задайте порядок плиток категории.")
        order = category_orders[key]
        path = data / NATIVE_CATEGORY_FILE
        native_spacers[key] = native_category_spacers(menu, target, document(path), key, order)
        edit = edits.get(key)
        if edit is None or edit.find("Grid") is None:
            edit = ET.Element("Category") if edit is None else copy.deepcopy(edit)
            edits[key] = edit
            grid = ET.SubElement(edit, "Grid")
            current = [slot.get("id") for slot in menu.grids[key].findall("Slot")]
            for tile in current:
                if tile is not None:
                    ET.SubElement(grid, "Slot", id=tile)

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
            if key in native_spacers:
                items = section(node, "ItemIds")
                for ident in native_spacers[key]:
                    ET.SubElement(items, "string").text = ident

    output = {}
    for path, tree in trees.items():
        content = xml_bytes(tree)
        if content != clean[path]:
            output[path] = content
    if adjust_path in output:
        existing = read(manifest_path) or b""
        newline = b"\r\n" if b"\r\n" in existing else b"\n"
        if adjust_path.name not in existing.decode("utf-8-sig").splitlines():
            output[manifest_path] = (existing.rstrip(b"\r\n") + (newline if existing.strip() else b"")
                                     + adjust_path.name.encode() + newline)
    if category_orders:
        for key in category_orders:
            current = menu.category_layouts.get(key)
            if current is not None and current[0] in later_mods:
                raise ValueError(f"Порядок категории {key} задаёт мод, который загружается позже. Выберите другой локальный мод.")
        path = target / CATEGORY_LAYOUTS_PATH
        existing = read(path)
        orders = parse_category_layouts(existing) if existing is not None else {}
        merged = orders | category_orders
        if merged != orders:
            content = (json.dumps(merged, ensure_ascii=False, indent=2) + "\n").encode("utf-8")
            parse_category_layouts(content)
            output[path] = content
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