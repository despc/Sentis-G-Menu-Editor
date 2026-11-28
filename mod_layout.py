import copy
from hashlib import sha256
from heapq import heappop, heappush
import json
import os
import tempfile
from pathlib import Path
import xml.etree.ElementTree as ET

from research_menu import replace_bytes
from save_menu import (ADJUSTMENTS, ALL, CATEGORY_LAYOUTS_PATH, COLUMNS, GROUP_CARRIER_LARGE,
                       GROUP_CARRIER_SMALL, GROUP_LAYOUT_FILE, GROUP_LAYOUT_PATCH, GROUP_SPACER,
                       HIDDEN_BLOCK_POSITION, LEGACY_ADJUSTMENTS, MAX_BLOCK_POSITION,
                       NATIVE_CATEGORY_FILE, NATIVE_CATEGORY_ID, ORDERED_CATEGORY_FILE,
                       SIDEBAR_ORDER_MARKER, SIDEBAR_ORDER_PATH,
                       SIDEBAR_SCRIPT_PATH, SIDEBAR_SORT_PREFIX, has_mod_adjuster, parse_category_layouts,
                       parse_sidebar_order,
                       read_definitions)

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


def ordered_category_spacers(menu, document, category, order):
    if order is None:
        return [], ()
    if (category not in menu.grids and not category.startswith(CUSTOM)) or len(order) > MAX_BLOCK_POSITION:
        raise ValueError("Недопустимая игровая раскладка категории.")
    blocks = section(document, "CubeBlocks")
    slug = sha256(category.encode("utf-8")).hexdigest()[:16]
    pairs, spacers = [], []
    for index, tile in enumerate(without_trailing_blanks(order)):
        if tile is not None:
            pair = pair_for(menu, tile)
            if pair is None or tile.startswith("item:"):
                raise ValueError("Игровой порядок поддерживает только плитки блоков.")
        else:
            pair = f"{NATIVE_CATEGORY_ID.partition('/')[2]}Ordered{slug}_{index}"
            spacer = f"CubeBlock/{pair}"
            spacers.append(spacer)
            group_block(blocks, spacer, pair, "Large", public=True)
        pairs.append(pair)
    if len(set(pairs)) != len(pairs):
        raise ValueError("В игровом порядке есть повторяющиеся пары блоков.")
    return spacers, tuple(pairs)


def merge_pair_orders(menu, orders):
    # Every saved category contributes its own sequence. The game's shared
    # order must satisfy all these sequences, including category-specific blanks.
    edges = {}
    for pairs in orders.values():
        for pair in pairs:
            edges.setdefault(pair, {})
        for before, after in zip(pairs, pairs[1:]):
            edges[before][after] = None
    # Preserve the order of participating roots in the already exported
    # group layouts. Their stages continue to expand independently.
    for key in menu.group_layouts:
        roots = [pair for run in menu.category_runs.get(key, ())
                 if (pair := pair_for(menu, run[0])) in edges]
        for before, after in zip(roots, roots[1:]):
            if before != after:
                edges[before][after] = None
    incoming = dict.fromkeys(edges, 0)
    for followers in edges.values():
        for pair in followers:
            incoming[pair] += 1
    original_rank = {pair: index for index, pair in enumerate(menu.block_pair_origins)}
    priority = original_rank.copy()
    for pairs in orders.values():
        anchor = len(original_rank)
        for pair in reversed(pairs):
            if pair in original_rank:
                anchor = original_rank[pair]
            else:
                priority.setdefault(pair, anchor)
    ready = []
    for pair in edges:
        if incoming[pair] == 0:
            heappush(ready, (priority[pair], pair))
    merged = []
    while ready:
        _, pair = heappop(ready)
        merged.append(pair)
        for follower in edges[pair]:
            incoming[follower] -= 1
            if incoming[follower] == 0:
                heappush(ready, (priority[follower], follower))
    if len(merged) != len(edges):
        names = ", ".join(menu.categories.get(key, key).strip() for key, pairs in orders.items()
                          if any(incoming[pair] for pair in pairs))
        raise ValueError(f"Общие блоки требуют несовместимого порядка: {names}. Раскладки остались в редакторе.")
    return tuple(merged)


def group_block(section, ident, pair, size, public=False):
    definition = ET.SubElement(section, "Definition")
    type_id, _, subtype = ident.partition("/")
    ET.SubElement(definition, "Id", Type=type_id, Subtype=subtype)
    for tag, value in (
        ("DisplayName", subtype), ("CubeSize", size), ("BlockTopology", "TriangleMesh"),
        ("Model", fr"Models\Cubes\{size}\CargoContainerSmall.mwm"), ("BlockPairName", pair),
        ("Public", str(public).lower()), ("GuiVisible", str(public).lower()), ("IsInventoryItem", "true"),
        ("AvailableInSurvival", "false"), ("PCU", "1"),
    ):
        set_value(definition, tag, value)
    ET.SubElement(definition, "Size", x="1", y="1", z="1")
    ET.SubElement(ET.SubElement(definition, "Components"), "Component", Subtype="SteelPlate", Count="1")
    ET.SubElement(definition, "CriticalComponent", Subtype="SteelPlate", Index="0")


def write_group_layouts(menu, definitions, adjustment, layouts, *, strict_after=()):
    definitions.attrib.clear()
    for root, tag in ((definitions, "CubeBlocks"), (adjustment, "CubeBlocks"),
                      (adjustment, "CategoryClasses")):
        part = root.find(tag)
        if part is not None:
            root.remove(part)
    if not layouts:
        return

    guards = {guard for guard, _, _ in layouts.values()}
    if len(guards) != 1:
        raise ValueError("Игровые раскладки должны использовать одну пару для пустых ячеек.")
    guard = next(iter(guards))
    members = [key for key, pair in menu.block_pairs.items() if pair == guard]
    if not members or any(menu.research.blocks[key][3] != "Large" for key in members):
        raise ValueError("Для разрывов строк нужна пара со свободным местом на малой сетке.")
    carriers = [key for key, (_, mode, _) in layouts.items() if mode == "carrier"]
    if len(carriers) > 1:
        raise ValueError("Отдельная последовательность одиночных блоков поддерживается в одной категории.")

    definitions.set("GMenuEditorCategories", "|".join(layouts))
    definitions.set("GMenuEditorSpacerPair", guard)
    definitions.set("GMenuEditorDirectCategories", "|".join(key for key, (_, mode, _) in layouts.items()
                                                            if mode == "direct"))
    blocks = ET.SubElement(definitions, "CubeBlocks")
    group_block(blocks, GROUP_SPACER, guard, "Small")
    if carriers:
        definitions.set("GMenuEditorCarrierCategory", carriers[0])
        pair = GROUP_CARRIER_LARGE.partition("/")[2]
        group_block(blocks, GROUP_CARRIER_LARGE, pair, "Large")
        group_block(blocks, GROUP_CARRIER_SMALL, pair, "Small", public=True)

    stages = {}
    roots = set()
    classes = ET.SubElement(adjustment, "CategoryClasses")

    def ident(tile):
        return tile.partition("MyObjectBuilder_")[2] if tile is not None else GROUP_SPACER

    def add_stages(head, entries):
        previous = stages.get(head, ())
        longer, shorter = sorted((previous, entries), key=len, reverse=True)
        if previous and (longer[:len(shorter)] != shorter or any(
                member != GROUP_SPACER for member in longer[len(shorter):])):
            raise ValueError("Для общей группы заданы разные последовательности. Согласуйте раскладки обеих категорий.")
        stages[head] = longer

    for category, (_, mode, order) in layouts.items():
        starts = [i for i, tile in enumerate(order) if tile and tile.startswith("group:")]
        real = [tile for tile in order if tile is not None]
        pairs = [pair_for(menu, tile) for tile in real]
        if (not starts or starts[0] != 0 or len(order) > MAX_BLOCK_POSITION or None in pairs
                or guard in pairs or len(pairs) != len(set(pairs))):
            raise ValueError(f"Игровая раскладка «{menu.categories.get(category, category)}» требует групп и уникальных пар блоков.")

        last = len(order)
        while last > 0 and order[last - 1] is None:
            last -= 1
        category_entries = [ident(order[i]) for i in starts]
        roots.update(order[i] for i in starts)
        if mode in ("direct", "carrier"):
            family = {pair_for(menu, tile) for tile in menu.variant_members.get(order[starts[-1]], ())}
            tail = next((i for i in range(starts[-1] + 1, last)
                         if order[i] is not None and pair_for(menu, order[i]) not in family), last)
            if tail < last and mode == "carrier":
                if order[tail - 1] is not None:
                    raise ValueError("Оставьте пустую ячейку перед отдельной строкой одиночных блоков.")
                category_entries.append(GROUP_CARRIER_SMALL)
                add_stages(GROUP_CARRIER_LARGE, tuple(map(ident, order[tail:last])))
                last = tail - 1
            elif tail < last:
                if any(tile is None for tile in order[tail:last]):
                    raise ValueError("Одиночные блоки в конце категории идут подряд.")
                category_entries.extend(map(ident, order[tail:last]))
                last = tail

        for start, end in zip(starts, starts[1:] + [last]):
            add_stages(ident(order[start]), tuple(map(ident, order[start + 1:end])))

        node = category_node(classes, category, False)
        set_value(node, "StrictSearch", "false")
        items = ET.SubElement(node, "ItemIds")
        for key in category_entries:
            ET.SubElement(items, "string").text = key

    # Other non-strict categories skip a stage whose pair is directly
    # selected there. The shared hidden spacer uses this to stay local.
    for key, runs in menu.category_runs.items():
        if key not in layouts and key not in strict_after and roots.intersection(run[0] for run in runs):
            if not any(pair_for(menu, run[0]) == guard for run in runs):
                raise ValueError(f"Разрывы строк затронут другую категорию «{menu.categories[key]}».")

    cubes = ET.SubElement(adjustment, "CubeBlocks")
    for root, members in stages.items():
        definition = ET.SubElement(cubes, "Definition")
        type_id, _, subtype = root.partition("/")
        # "(null)" is the UI spelling. ModAdjuster hashes it as a literal subtype.
        ET.SubElement(definition, "Id", Type=type_id, Subtype="" if subtype == "(null)" else subtype)
        variants = ET.SubElement(definition, "BlockVariants")
        for member in members:
            type_id, _, subtype = member.partition("/")
            ET.SubElement(variants, "BlockVariant", Type=type_id, Subtype="" if subtype == "(null)" else subtype)


def category_slots(menu, key):
    return [slot.get("id") for slot in menu.grids.get(key, ())]


def without_trailing_blanks(slots):
    end = len(slots)
    while end and slots[end - 1] is None:
        end -= 1
    return slots[:end]


def plan_group_layouts(menu, target, active, changed, edited):
    def compile_layouts(layouts):
        definitions, adjustment = ET.Element("Definitions"), ET.Element("Definitions")
        write_group_layouts(menu, definitions, adjustment, layouts, strict_after=active.keys() - layouts.keys())
        return definitions, adjustment

    def matches_game(layouts, documents):
        if menu.content is None:
            return True
        definitions, adjustment = documents
        reader = read_definitions(menu.content, menu.mods, menu.survival, menu.russian, group_target=target,
                                  group_layout=xml_bytes(definitions), group_patch=xml_bytes(adjustment))
        preview = reader.build(menu.path, menu.mods)
        if any(without_trailing_blanks(category_slots(preview, key)) != without_trailing_blanks(order)
               for key, (_, _, order) in layouts.items() if key in menu.grids or key in preview.grids):
            return False
        return all(category_slots(menu, key) == category_slots(preview, key)
                   for key in (menu.grids.keys() | preview.grids.keys()) - layouts.keys() - changed - edited)

    def attempt(layouts):
        try:
            result = compile_layouts(layouts)
        except ValueError:
            return None
        return result if matches_game(layouts, result) else None

    candidate = attempt(active)
    if candidate is not None:
        return (*candidate, ())

    retained = {key: layout for key, layout in active.items() if key not in changed}
    candidate = compile_layouts(retained)
    if not matches_game(retained, candidate):
        raise ValueError("Не удалось сохранить игровые ряды остальных категорий.")

    fallback = []
    for key, layout in active.items():
        if key not in changed:
            continue
        trial = retained | {key: layout}
        result = attempt(trial)
        if result is None:
            fallback.append(key)
        else:
            retained, candidate = trial, result
    return (*candidate, tuple(fallback))


def ensure_edit_grid(edits, key, slots):
    edit = edits.get(key)
    if edit is not None and edit.find("Grid") is not None:
        return
    edit = ET.Element("Category") if edit is None else copy.deepcopy(edit)
    edits[key] = edit
    grid = ET.SubElement(edit, "Grid")
    for tile in slots:
        if tile is not None:
            ET.SubElement(grid, "Slot", id=tile)


SIDEBAR_BEGIN = b"// <GMenuEditor.CategoryOrder>"
SIDEBAR_END = b"// </GMenuEditor.CategoryOrder>"


def sidebar_script(order, pairs=()):
    items = ",\n".join("            " + json.dumps(key, ensure_ascii=True) for key in order)
    pair_items = ",\n".join("            " + json.dumps(pair, ensure_ascii=True) for pair in pairs)
    metadata = SIDEBAR_ORDER_MARKER + json.dumps(list(order), ensure_ascii=True)
    source = f"""{metadata}
namespace GMenuEditorCategoryOrder
{{
    using System;
    using System.Collections.Generic;
    using System.Globalization;
    using Sandbox.Definitions;
    using Sandbox.ModAPI;
    using VRage.Game.Components;

    [MySessionComponentDescriptor(MyUpdateOrder.NoUpdate)]
    public sealed class CategoryOrder : MySessionComponentBase
    {{
        private static readonly string[] Order =
        {{
{items}
        }};

        private static readonly string[] BlockPairs =
        {{
{pair_items}
        }};

        private readonly List<KeyValuePair<string, MyCubeBlockDefinitionGroup>> originalPairs =
            new List<KeyValuePair<string, MyCubeBlockDefinitionGroup>>();

        private readonly Dictionary<MyGuiBlockCategoryDefinition, string> originalNames =
            new Dictionary<MyGuiBlockCategoryDefinition, string>();

        public override void BeforeStart()
        {{
            if (MyAPIGateway.Utilities.IsDedicated)
                return;

            var categories = MyDefinitionManager.Static.GetCategories();
            for (int index = 0; index < Order.Length; index++)
            {{
                MyGuiBlockCategoryDefinition category;
                if (!categories.TryGetValue(Order[index], out category) || !category.IsBlockCategory)
                    continue;

                // The toolbar sorts by Name. Keep the definition dictionary's keys intact.
                originalNames[category] = category.Name;
                category.Name = "{SIDEBAR_SORT_PREFIX}" + index.ToString("D6", CultureInfo.InvariantCulture);
            }}

            if (BlockPairs.Length == 0)
                return;
            const string spacerPrefix = "GMenuEditorNativeSlot_Ordered";
            var pairs = MyDefinitionManager.Static.GetDefinitionPairs();
            var ordered = new Queue<List<KeyValuePair<string, MyCubeBlockDefinitionGroup>>>();
            var pending = new List<KeyValuePair<string, MyCubeBlockDefinitionGroup>>();
            var selected = new HashSet<string>();
            foreach (var key in BlockPairs)
            {{
                MyCubeBlockDefinitionGroup group;
                if (!pairs.TryGetValue(key, out group))
                    continue;
                pending.Add(new KeyValuePair<string, MyCubeBlockDefinitionGroup>(key, group));
                if (!key.StartsWith(spacerPrefix, StringComparison.Ordinal))
                {{
                    ordered.Enqueue(pending);
                    pending = new List<KeyValuePair<string, MyCubeBlockDefinitionGroup>>();
                    selected.Add(key);
                }}
            }}

            originalPairs.AddRange(pairs);
            pairs.Clear();
            foreach (var pair in originalPairs)
            {{
                if (selected.Contains(pair.Key))
                {{
                    foreach (var item in ordered.Dequeue())
                        pairs.Add(item.Key, item.Value);
                }}
                else if (!pair.Key.StartsWith(spacerPrefix, StringComparison.Ordinal))
                    pairs.Add(pair.Key, pair.Value);
            }}
        }}

        protected override void UnloadData()
        {{
            foreach (var entry in originalNames)
                entry.Key.Name = entry.Value;

            originalNames.Clear();
            if (originalPairs.Count != 0)
            {{
                var pairs = MyDefinitionManager.Static.GetDefinitionPairs();
                pairs.Clear();
                foreach (var pair in originalPairs)
                    pairs.Add(pair.Key, pair.Value);
                originalPairs.Clear();
            }}
            base.UnloadData();
        }}
    }}
}}
"""
    return source.encode("utf-8")


def sidebar_files(target, order, pairs, read):
    metadata = target / SIDEBAR_ORDER_PATH
    standalone = target / SIDEBAR_SCRIPT_PATH
    for path in (metadata, standalone):
        previous = read(path)
        if previous is not None:
            parse_sidebar_order(previous)
    source = sidebar_script(order, pairs)
    parse_sidebar_order(source)
    files = {metadata: source.splitlines(keepends=True)[0]}

    # Space Engineers registers session components only from the first compiled
    # script group of each mod. Use the first existing script in that group.
    scripts = target / "Data" / "Scripts"
    hosts = [Path(directory) / name for directory, _, names in os.walk(scripts)
             for name in names if name.endswith(".cs") and Path(directory) / name != standalone]
    if not hosts:
        return files | {standalone: source}

    files[standalone] = None
    for index, host in enumerate(hosts):
        current = read(host)
        if current is None:
            raise OSError(f"Файл скрипта удалён во время сохранения.\n{host}")
        before, begin, after = current.partition(SIDEBAR_BEGIN)
        if begin:
            _, end, remainder = after.partition(SIDEBAR_END)
            if not end or SIDEBAR_BEGIN in after or SIDEBAR_END in remainder:
                raise ValueError(f"Повреждена секция порядка категорий в {host}.")
            # The managed block owns the newline before and after its markers.
            newline = b"\r\n" if before.endswith(b"\r\n") else b"\n"
            current = before.removesuffix(newline) + remainder.removeprefix(newline)
        if index == 0:
            newline = b"\r\n" if b"\r\n" in current else b"\n"
            body = source.split(b"\n", 1)[1].replace(b"\n", newline)
            current = current + newline + SIDEBAR_BEGIN + newline + body + SIDEBAR_END + newline
        if begin or index == 0:
            files[host] = current
    return files


def write_changes(menu, target, edits, storage, *, category_orders=None, game_category=None, group_categories=None,
                  sidebar_order=None, ordered_category=None):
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
    category_orders = dict(category_orders or {})
    edits = dict(edits)
    if adjustable:
        for key, (owner, order) in menu.category_layouts.items():
            if (owner == target and key in menu.grids and key not in menu.native_categories
                    and order is not None and all(tile is None or tile.startswith(("cube:", "group:"))
                                                  for tile in order)):
                category_orders.setdefault(key, order)
    group_layouts = {key: (guard, menu.group_modes.get(key, "direct"))
                     for key, guard in menu.group_layouts.items()}
    group_layouts.update(group_categories or {})
    for key in group_layouts.keys() & edits.keys():
        grid = edits[key].find("Grid")
        if grid is not None:
            category_orders.setdefault(key, [slot.get("id") for slot in grid.findall("Slot")])
    grouped = group_layouts.keys() & category_orders.keys()
    positional_categories = menu.native_categories.keys() - menu.group_layouts.keys() - menu.ordered_categories.keys()
    game_categories = positional_categories & category_orders.keys()
    if game_category is not None:
        game_categories.add(game_category)
    if game_categories and len(positional_categories | game_categories) != 1:
        raise ValueError("В одном мире поддерживается один позиционный порядок категории блоков.")
    ordered_pairs = menu.ordered_pairs
    ordered_edits = {
        key for key in category_orders
        if key != ALL and key not in group_layouts and key not in game_categories
        and (key in menu.ordered_categories or key == ordered_category or adjustable)
    }
    if ordered_category is not None and ordered_category not in ordered_edits:
        raise ValueError("Для отдельного игрового порядка нужен ModAdjusterV2.")
    group_patch = adjust_dir / GROUP_LAYOUT_PATCH
    editor_only_rows = ()
    if grouped:
        if not adjustable or not any(mod.location == target and not mod.id for mod in menu.mods):
            raise ValueError("Для игрового порядка нужен локальный мод и ModAdjusterV2.")
        active = {}
        for key, (guard, mode) in group_layouts.items():
            if menu.native_categories.get(key, target) != target:
                raise ValueError(f"Игровой порядок категории {key} хранится в другом локальном моде.")
            if any(path.suffix.lower() == ".xml" and any(path.is_relative_to(mod) for mod in later_mods)
                   for path in menu.category_sources.get(key, ())):
                raise ValueError(f"Категорию {key} меняет мод, который загружается позже.")
            stored = menu.category_layouts.get(key, (None, None))[1]
            order = category_orders.get(key, stored)
            if order is None:
                continue
            active[key] = (guard, mode, order)
        definitions, adjustment, editor_only_rows = plan_group_layouts(menu, target, active, grouped, edits.keys())
        for path, root in ((data / GROUP_LAYOUT_FILE, definitions), (group_patch, adjustment)):
            document(path)
            trees[path] = root
        for key in editor_only_rows:
            ensure_edit_grid(edits, key, category_orders[key])

    native_spacers = {}
    for key in tuple(game_categories):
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
        root = document(path)
        try:
            native_spacers[key] = native_category_spacers(menu, target, root, key, order)
        except ValueError:
            native_spacers[key] = native_category_spacers(menu, target, root, key, None)
            game_categories.remove(key)
            ordered_edits.add(key)
        ensure_edit_grid(edits, key, category_slots(menu, key) if order is None else order)

    ordered_edits.update(editor_only_rows)
    editor_only_rows = ()
    if ordered_edits:
        if not adjustable or not any(mod.location == target and not mod.id for mod in menu.mods):
            raise ValueError("Для игрового порядка нужен локальный мод с ModAdjusterV2.")
        active_orders = {
            key: order for key, (_, order) in menu.category_layouts.items()
            if key in menu.ordered_categories and order is not None
        }
        active_orders.update({key: category_orders[key] for key in category_orders if key in ordered_edits})
        root = document(data / ORDERED_CATEGORY_FILE)
        root.clear()
        sequences = {}
        for key, order in active_orders.items():
            if menu.native_categories.get(key, target) != target:
                raise ValueError(f"Игровой порядок категории {key} хранится в другом локальном моде.")
            spacers, pairs = ordered_category_spacers(menu, root, key, order)
            if pairs:
                sequences[key] = pairs
            native_spacers[key] = spacers
            ensure_edit_grid(edits, key, category_slots(menu, key) if order is None else order)
        ordered_pairs = merge_pair_orders(menu, sequences)
        root.set("GMenuEditorOrders", json.dumps(sequences, ensure_ascii=False))
        root.set("GMenuEditorPairs", json.dumps(ordered_pairs, ensure_ascii=False))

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
    if adjust_path in output or group_patch in output:
        existing = read(manifest_path) or b""
        entries = existing.decode("utf-8-sig").splitlines()
        names = [line.strip() for line in entries]
        for path in (adjust_path, group_patch):
            if path in output and path.name not in names:
                entries.append(path.name)
                names.append(path.name)
        if group_patch.name in names and adjust_path.name in names:
            group_index = names.index(group_patch.name)
            adjust_index = names.index(adjust_path.name)
            if adjust_index > group_index:
                entries.insert(group_index, entries.pop(adjust_index))
        if entries != existing.decode("utf-8-sig").splitlines():
            newline = "\r\n" if b"\r\n" in existing else "\n"
            encoding = "utf-8-sig" if existing.startswith(b"\xef\xbb\xbf") else "utf-8"
            output[manifest_path] = (newline.join(entries) + newline).encode(encoding)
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
    sidebar_target = menu.sidebar_source or target
    if sidebar_order is None and (ordered_edits or (menu.sidebar_source == target and menu.sidebar_order)):
        sidebar_order = menu.sidebar_order
    if sidebar_order is not None:
        if not any(mod.location == sidebar_target and not mod.id for mod in menu.mods):
            raise ValueError("Порядок категорий можно записать только в локальный мод.")
        for path, content in sidebar_files(sidebar_target, sidebar_order, ordered_pairs, read).items():
            if content != read(path):
                output[path] = content
    if not output:
        return editor_only_rows

    if ordered_edits and menu.content is not None:
        definitions = read_definitions(menu.content, menu.mods, menu.survival, menu.russian,
                                       overrides=output)
        preview = definitions.build(menu.path, menu.mods)
        generated = preview.ordered_categories.keys() | preview.group_layouts.keys() | game_categories
        mismatched = []
        for key in generated:
            if key not in preview.grids or key in editor_only_rows:
                continue
            expected = category_orders.get(key, menu.category_layouts.get(key, (None, None))[1])
            if expected is not None and without_trailing_blanks(category_slots(preview, key)) != without_trailing_blanks(expected):
                mismatched.append(menu.categories.get(key, key).strip())
        if mismatched:
            raise ValueError("Игра не сможет воспроизвести раскладку: " + ", ".join(sorted(mismatched))
                             + ". Файлы модов не изменены.")

    backups = storage / "layout-backups"
    backups.mkdir(parents=True, exist_ok=True)
    backup = Path(tempfile.mkdtemp(prefix="layout-", dir=backups))
    for path in output:
        previous = originals[path]
        if previous is not None:
            relative = (path.relative_to(target) if path.is_relative_to(target) else
                        Path(sidebar_target.name) / path.relative_to(sidebar_target))
            backup_file = backup / relative
            backup_file.parent.mkdir(parents=True, exist_ok=True)
            backup_file.write_bytes(previous)
    written = []
    try:
        for path, content in output.items():
            path.parent.mkdir(parents=True, exist_ok=True)
            current = path.read_bytes() if path.is_file() else None
            if current != originals[path]:
                raise OSError(f"Файл изменился во время сохранения.\n{path}")
            if content is None:
                path.unlink()
            else:
                replace_bytes(path, content)
            written.append(path)
    except OSError:
        for path in reversed(written):
            current = path.read_bytes() if path.is_file() else None
            if current == output[path]:
                previous = originals[path]
                if previous is None:
                    path.unlink(missing_ok=True)
                else:
                    replace_bytes(path, previous)
        raise
    return editor_only_rows