import json
import os
import re
import xml.etree.ElementTree as ET
from collections import defaultdict
from dataclasses import dataclass, field
from functools import cmp_to_key
from pathlib import Path
from zipfile import BadZipFile, ZipFile

ALL = "$all"
COLUMNS = 10
MAX_BLOCK_POSITION = 10_000
HIDDEN_BLOCK_POSITION = (-1, 0)
CATEGORY_LAYOUTS_PATH = Path("Data") / "GMenuEditorCategoryLayouts.json"
SIDEBAR_ORDER_PATH = Path("Data", "GMenuEditorCategoryOrder.txt")
SIDEBAR_SCRIPT_PATH = Path("Data", "Scripts", "GMenuEditorCategoryOrder", "CategoryOrder.cs")
SIDEBAR_ORDER_MARKER = "// GMenuEditor category order: "
SIDEBAR_SORT_PREFIX = "0GMenuEditor_"
NATIVE_CATEGORY_FILE = "00_GMenuEditorNativeCategoryOrder.sbc"
ORDERED_CATEGORY_FILE = "GMenuEditorOrderedCategory.sbc"
NATIVE_CATEGORY_ID = "CubeBlock/GMenuEditorNativeSlot_"
GROUP_LAYOUT_FILE = "WorldGMenuGroupRows.sbc"
GROUP_LAYOUT_PATCH = "WorldGMenuGroupRows.xml"
GROUP_SPACER = "CubeBlock/GMenuEditorGroupSpacer"
GROUP_CARRIER_LARGE = "CubeBlock/GMenuEditorGroupCarrierLarge"
GROUP_CARRIER_SMALL = "CubeBlock/GMenuEditorGroupCarrierSmall"
GROUP_HELPERS = {GROUP_SPACER, GROUP_CARRIER_LARGE, GROUP_CARRIER_SMALL}
ADJUSTMENTS = "WorldGMenuCategories.xml"
LEGACY_ADJUSTMENTS = "ZZZ_GMenuEditor.xml"
WORKSHOP_APP = "244850"
FORCED = ("ShipWeapons", "ShipTools", "Weapons", "Tools", "CharacterWeapons", "CharacterTools", "CharacterAnimations", "Groups")
RESEARCH_SECTIONS = {"ResearchGroups", "ResearchBlocks"}
SECTIONS = RESEARCH_SECTIONS | {"CubeBlocks", "BlockVariantGroups", "BlockPositions", "CategoryClasses",
            "PhysicalItems", "Animations", "Emotes", "VoxelHands", "GridCreators"}
CHARACTER_TYPES = {"PhysicalGunObject", "ConsumableItem", "SeedItem", "AnimationDefinition",
                   "EmoteDefinition", "VoxelHandDefinition", "GridCreateToolDefinition"}


@dataclass(frozen=True)
class Mod:
    name: str
    file: str
    id: str
    location: Path | None


@dataclass
class ResearchSource:
    groups: dict
    rules: dict
    origins: dict
    blocks: dict
    editable: tuple[Path, Path] | None


@dataclass
class Menu:
    path: Path
    mods: list[Mod]
    categories: dict
    grids: dict
    issues: list[str]
    research: ResearchSource | None = None
    variant_members: dict[str, tuple[str, ...]] = field(default_factory=dict)
    block_pairs: dict[str, str] = field(default_factory=dict)
    hidden_layout: dict[str, str] = field(default_factory=dict)
    category_sources: dict[str, set[Path]] = field(default_factory=dict)
    position_sources: dict[str, Path] = field(default_factory=dict)
    hidden_blocks: ET.Element | None = None
    category_layouts: dict[str, tuple[Path, list[str | None] | None]] = field(default_factory=dict)
    native_categories: dict[str, Path] = field(default_factory=dict)
    block_pair_origins: dict[str, Path | None] = field(default_factory=dict)
    strict_categories: set[str] = field(default_factory=set)
    group_layouts: dict[str, str] = field(default_factory=dict)
    group_modes: dict[str, str] = field(default_factory=dict)
    category_runs: dict[str, list[list[str]]] = field(default_factory=dict)
    sidebar_order: tuple[str, ...] = ()
    sidebar_source: Path | None = None
    ordered_categories: dict[str, tuple[str, ...]] = field(default_factory=dict)
    ordered_pairs: tuple[str, ...] = ()
    content: Path | None = None
    survival: bool = True
    russian: bool = True


@dataclass
class Definition:
    element: ET.Element
    icons: tuple[str, ...]
    origin: Path | None = None


@dataclass
class Category:
    element: ET.Element
    members: dict = field(default_factory=dict)


def saved_worlds(user_data):
    return sorted(
        {p.parent for name in ("Sandbox.sbc", "Sandbox_config.sbc")
         for p in (user_data / "Saves").glob(f"*/*/{name}")},
        key=lambda path: (path.name.casefold(), str(path)),
    )


def steam_libraries():
    steam = Path(os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)")) / "Steam"
    try:
        import winreg

        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Software\Valve\Steam") as key:
            steam = Path(winreg.QueryValueEx(key, "SteamPath")[0])
    except (ImportError, OSError):
        pass
    manifest = steam / "steamapps" / "libraryfolders.vdf"
    libraries = [steam / "steamapps"]
    if manifest.is_file():
        paths = re.findall(r'"path"\s*"([^"]+)"', manifest.read_text(encoding="utf-8-sig", errors="replace"))
        libraries.extend(Path(value.replace(r"\\", "\\")) / "steamapps" for value in paths)
    return list(dict.fromkeys(libraries))


def read_world(path, user_data, libraries):
    document = None
    mods = None
    for name in ("Sandbox_config.sbc", "Sandbox.sbc"):
        source = path / name
        if source.is_file():
            candidate = ET.parse(source).getroot()
            if document is None:
                document = candidate
            mods = candidate.find("Mods")
            if mods is not None:
                break
    if document is None:
        raise OSError(f"Файлы сохранения не найдены\n{path}")

    result = []
    for item in mods if mods is not None else ():
        file = item.findtext("Name", "")
        published = item.findtext("PublishedFileId", "").strip()
        if not published.isdigit() or published == "0":
            published = ""
        candidates = []
        if published and item.findtext("PublishedServiceName", "Steam").casefold() == "steam":
            candidates.extend(library / "workshop" / "content" / WORKSHOP_APP / published for library in libraries)
        if file and Path(file).name == file:
            candidates.append(user_data / "Mods" / file)
        if published:
            candidates.extend(user_data / "Mods" / name for name in (published, f"{published}.sbm"))
        location = next((p for p in candidates if p.is_dir() or p.is_file()), None)
        result.append(Mod(item.get("FriendlyName") or file or published, file, published, location))
    return result, (document.findtext("Settings/GameMode", "Survival") or "Survival") == "Survival"


def definition_id(node):
    ident = node.find("Id")
    if ident is None:
        ident = node
    kind = ident.get("Type") or ident.findtext("TypeId")
    subtype = ident.get("Subtype") or ident.findtext("SubtypeId") or "(null)"
    return f"{kind.removeprefix('MyObjectBuilder_')}/{subtype}" if kind else ""


def pair_name(node, key):
    return node.findtext("BlockPairName", node.findtext("DisplayName") or key.partition("/")[2])


def flag(node, key, default=True):
    value = node.get(key, node.findtext(key))
    return default if value is None else value.strip().casefold() == "true"


def visible(node, survival):
    return flag(node, "Public") and flag(node, "Enabled") and (not survival or flag(node, "AvailableInSurvival"))


def document_files(location, suffix):
    if location.is_dir():
        files = (location / "Data").rglob(f"*{suffix}")
        for path in sorted(files, key=lambda p: str(p).casefold()):
            relative = path.relative_to(location)
            if not set(part.casefold() for part in relative.parts) & {"prefabs", "scenarios", "scripts"}:
                yield str(relative), path.read_bytes
    else:
        with ZipFile(location) as archive:
            for name in sorted(archive.namelist(), key=str.casefold):
                if name.casefold().startswith("data/") and name.casefold().endswith(suffix):
                    if not set(name.casefold().split("/")) & {"prefabs", "scenarios", "scripts"}:
                        yield name, lambda name=name: archive.read(name)


def xml_document(read):
    content = read()
    if b"\x00" not in content[:16] and not any(f"<{tag}".encode() in content for tag in SECTIONS):
        return None
    root = ET.fromstring(content)
    return root if root.tag == "Definitions" else None


def merge_fields(before, patch):
    element = ET.Element(before.tag, before.attrib | patch.attrib)
    replaced = {child.tag for child in patch}
    element.extend(child for child in before if child.tag not in replaced)
    element.extend(patch)
    return element


def tile_id(kind, key):
    return f"{kind}:MyObjectBuilder_{key}"


def category_order(names):
    remaining = [name for name in names if name not in FORCED]
    if os.name == "nt":
        from ctypes import WinDLL, c_int, c_long, c_wchar_p, c_void_p

        # The game uses a culture-sensitive SortedDictionary for category IDs.
        compare = WinDLL("kernel32").CompareStringEx
        compare.argtypes = (c_wchar_p, c_long, c_wchar_p, c_int, c_wchar_p, c_int,
                            c_void_p, c_void_p, c_void_p)

        def compare_names(left, right):
            result = compare(None, 0, left, -1, right, -1, None, None, None)
            return result - 2 if result else (left > right) - (left < right)

        remaining.sort(key=cmp_to_key(compare_names))
    else:
        remaining.sort(key=lambda name: name.casefold().replace("_", "\x01"))
    return [name for name in FORCED if name in names] + remaining


def pack_all_blocks(entries):
    row_counts = defaultdict(int)
    for _, (_, row) in entries:
        if 0 <= row < MAX_BLOCK_POSITION // COLUMNS:
            row_counts[row] += 1
    offsets = {}
    overflow = 0
    for row in range(max(row_counts, default=-1) + 1):
        offsets[row] = overflow
        overflow += max(0, (row_counts[row] - 1) // COLUMNS)

    positions = {}
    size = 0

    def first_free(start_row):
        index = min(size, start_row * COLUMNS)
        while index in positions:
            index += 1
        return index

    for tile, (column, row) in entries:
        if row < 0:
            index = first_free((-row - 1) * 6)
        elif 0 <= column and row in offsets:
            row += offsets[row]
            index = row * COLUMNS + column
            if index >= MAX_BLOCK_POSITION:
                continue
            if index in positions:
                # A later tile claims its requested slot. The displaced tile
                # looks for the first free slot starting in that same row.
                moved = first_free(index // COLUMNS)
                positions[moved] = positions[index]
                size = max(size, moved + 1)
        else:
            continue
        positions[index] = tile
        size = max(size, index + 1)

    slots = []
    for start in range(0, size, COLUMNS):
        row_items = [positions[index] for index in range(start, start + COLUMNS) if index in positions]
        if row_items:
            slots.extend(row_items)
            slots.extend([None] * (COLUMNS - len(row_items)))
    return slots


class DefinitionMenu:
    def __init__(self, content, survival):
        self.content = content
        self.survival = survival
        self.blocks, self.items, self.variants, self.categories, self.positions = {}, {}, {}, {}, {}
        self.texts = {}
        self.issues = []
        self.research_groups, self.research_rules = {}, {}
        self.research_origins = defaultdict(set)
        self.hidden_layout = set()
        self.category_sources = defaultdict(set)
        self.position_sources = {}
        self.native_categories = {}
        self.ordered_categories = {}
        self.ordered_pairs = ()
        self.group_layouts = {}
        self.group_modes = {}
        self.stage_overrides = {}

    def icon_paths(self, element, location):
        icons = []
        for icon in element.findall("Icon"):
            if not icon.text:
                continue
            path = Path(icon.text)
            if location != self.content:
                if location.is_dir() and (location / path).is_file():
                    path = location / path
                elif location.is_file():
                    icons.append(f"{location}|{path.as_posix()}")
                    continue
            icons.append(str(path))
        return tuple(icons)

    def ingest(self, root, location, patch=False, source=None):
        for section in root:
            tag = section.tag
            if tag == "CategoryClasses":
                for element in section:
                    name = element.findtext("Name")
                    if not name or not flag(element, "Public"):
                        continue
                    if source is not None:
                        self.category_sources[name].add(source)
                    category = self.categories.setdefault(name, Category(element))
                    members = dict.fromkeys(
                        value.text.strip().removeprefix("MyObjectBuilder_")
                        for value in element.findall("ItemIds/*") if value.text and value.text.strip()
                    )
                    if patch:
                        category.element = merge_fields(category.element, element)
                        if element.find("ItemIds") is not None:
                            category.members = {}
                    category.members.update(members)
            elif tag in RESEARCH_SECTIONS:
                group_section = tag == "ResearchGroups"
                table = self.research_groups if group_section else self.research_rules
                for node in section:
                    key = definition_id(node)
                    if not key:
                        continue
                    if group_section:
                        key = key.partition("/")[2]
                    self.research_origins[tag, key].add(source)
                    if not flag(node, "Enabled"):
                        table.pop(key, None)
                    elif group_section:
                        table[key] = tuple(definition_id(block) for block in node.findall("Members/BlockId"))
                    else:
                        table[key] = tuple(group.text.strip() for group in node.findall("UnlockedByGroups/GroupSubtype")
                                           if group.text and group.text.strip())
            elif tag == "BlockPositions":
                for element in section:
                    name = element.findtext("Name")
                    if name:
                        try:
                            self.positions[name] = (int(element.findtext("Position/X", "-1")),
                                                    int(element.findtext("Position/Y", "-1")))
                            if source is not None:
                                self.position_sources[name] = source
                        except ValueError:
                            continue
            elif tag in SECTIONS:
                for element in section:
                    key = definition_id(element)
                    if not key:
                        continue
                    if tag == "CubeBlocks":
                        table = self.blocks
                    elif tag == "BlockVariantGroups":
                        table = self.variants
                    elif key.partition("/")[0] in CHARACTER_TYPES:
                        table = self.items
                    else:
                        continue
                    icons = self.icon_paths(element, location)
                    previous = table.get(key)
                    if patch:
                        if previous is None:
                            continue
                        if tag == "CubeBlocks" and (stages := element.find("BlockVariants")) is not None:
                            self.stage_overrides[key] = [definition_id(node) for node in stages]
                        element = merge_fields(previous.element, element)
                        icons = icons or previous.icons
                        if tag == "CubeBlocks" and element.find("BlockPairName") is None:
                            # The game resolves the fallback before a mod can change DisplayName.
                            ET.SubElement(element, "BlockPairName").text = pair_name(previous.element, key)
                    table[key] = Definition(element, icons, previous.origin if previous is not None else source)

    def read_source(self, location, russian, *, group_layout=None, overrides=None):
        try:
            files = document_files(location, ".sbc")
            if group_layout is not None or overrides:
                by_name = dict(files)
                if group_layout is not None:
                    by_name[str(Path("Data") / GROUP_LAYOUT_FILE)] = lambda: group_layout
                for path, raw in (overrides or {}).items():
                    if path.suffix.casefold() == ".sbc" and path.is_relative_to(location):
                        by_name[str(path.relative_to(location))] = lambda raw=raw: raw
                files = sorted(by_name.items(), key=lambda item: item[0].casefold())
            for name, read in files:
                try:
                    root = xml_document(read)
                    if root is not None:
                        source = location / name if location.is_dir() else location
                        if Path(name).name == NATIVE_CATEGORY_FILE and (category := root.get("GMenuEditorCategory")):
                            self.native_categories[category] = location
                        if Path(name).name == ORDERED_CATEGORY_FILE:
                            orders = json.loads(root.get("GMenuEditorOrders", "{}"))
                            if not isinstance(orders, dict):
                                raise ValueError("Некорректный список категорий.")
                            if category := root.get("GMenuEditorCategory"):
                                orders[category] = json.loads(root.get("GMenuEditorPairs", "[]"))
                            for key, order in orders.items():
                                if (not key or not isinstance(order, list) or len(order) > MAX_BLOCK_POSITION
                                        or any(not isinstance(pair, str) or not pair for pair in order)
                                        or len(set(order)) != len(order)):
                                    raise ValueError("Некорректный список пар блоков.")
                                self.native_categories[key] = location
                                self.ordered_categories[key] = tuple(order)
                            self.ordered_pairs = tuple(json.loads(root.get("GMenuEditorPairs", "[]")))
                        if Path(name).name == GROUP_LAYOUT_FILE and (spacer_pair := root.get("GMenuEditorSpacerPair")):
                            categories = root.get("GMenuEditorCategories", root.get("GMenuEditorCategory", ""))
                            direct = root.get("GMenuEditorDirectCategories", root.get("GMenuEditorCategory", "")).split("|")
                            carrier = root.get("GMenuEditorCarrierCategory")
                            for category in filter(None, categories.split("|")):
                                self.native_categories[category] = location
                                self.group_layouts[category] = spacer_pair
                                self.group_modes[category] = ("carrier" if category == carrier
                                                              else "direct" if category in direct else "stages")
                        self.ingest(root, location, source=source)
                except (ET.ParseError, OSError, ValueError):
                    self.issues.append(f"{location} / {name}")
            fallback, localized = {}, {}
            for name, read in document_files(location, ".resx"):
                stem = Path(name).stem.casefold()
                neutral = "." not in stem
                if not neutral and not (russian and stem.endswith(".ru")):
                    continue
                target = fallback if neutral else localized
                try:
                    for data in ET.fromstring(read()).findall("data"):
                        text = data.findtext("value")
                        if data.get("name") and text:
                            target[data.get("name")] = text
                except (ET.ParseError, OSError):
                    self.issues.append(f"{location} / {name}")
            self.texts.update(fallback)
            self.texts.update(localized)
        except (OSError, BadZipFile):
            self.issues.append(str(location))

    def read_adjustments(self, location, *, group_patch=None, overrides=None):
        # ModAdjuster applies these named partial definitions after the normal SBC load.
        if not location.is_dir():
            return
        data = location / "Data" / "ModAdjuster"
        manifest = data / "ModAdjusterFiles.txt"
        overrides = overrides or {}
        raw = overrides.get(manifest)
        if raw is None and manifest.is_file():
            raw = manifest.read_bytes()
        lines = raw.decode("utf-8-sig", errors="replace").splitlines() if raw is not None else []
        if group_patch is not None and GROUP_LAYOUT_PATCH not in [line.strip() for line in lines]:
            lines.append(GROUP_LAYOUT_PATCH)
        for line in lines:
            name = line.strip()
            if not name or name.startswith("#") or Path(name).name != name:
                continue
            try:
                path = data / name
                raw = group_patch if name == GROUP_LAYOUT_PATCH and group_patch is not None else overrides.get(path)
                adjustment = ET.fromstring(raw) if raw is not None else ET.parse(path).getroot()
                self.ingest(adjustment, location, patch=True, source=data / name)
                if name in (ADJUSTMENTS, LEGACY_ADJUSTMENTS):
                    for category in adjustment.findall("CategoryClasses/Category"):
                        key = category.findtext("Name")
                        if category.findtext("IsBlockCategory") == "false":
                            self.hidden_layout.add(key)
                        elif category.findtext("IsBlockCategory") == "true":
                            self.hidden_layout.discard(key)
            except (ET.ParseError, OSError):
                self.issues.append(f"{location} / {name}")

    def display_name(self, element, fallback):
        name = element.findtext("DisplayName") or fallback
        return self.texts.get(name, name)

    def build(self, path, mods):
        visible_blocks = {key for key, block in self.blocks.items()
                          if visible(block.element, self.survival) and not flag(block.element, "IsInventoryItem", False)}
        spacers = {key for key, block in self.blocks.items()
                   if key.startswith(NATIVE_CATEGORY_ID) and flag(block.element, "Public")}
        ordered_keys = sorted(
            (key for key, block in self.blocks.items() if flag(block.element, "Enabled")),
            key=lambda key: self.blocks[key].element.findtext("CubeSize") != "Large",
        )
        by_size = defaultdict(dict)
        pair_origins = {}
        for key in ordered_keys:
            definition = self.blocks[key]
            pair = pair_name(definition.element, key)
            size = definition.element.findtext("CubeSize", "Large")
            by_size[pair][size] = key
            if size == "Large" and key not in GROUP_HELPERS and not key.startswith(NATIVE_CATEGORY_ID):
                pair_origins.setdefault(pair, definition.origin)
        pairs = {pair: list(keys.values()) for pair, keys in by_size.items()}
        # Exchange existing blocks only at their original positions. Insert
        # blanks beside the next block so they don't move other categories.
        category_pairs = []
        ordered = []
        pending = []
        for pair in self.ordered_pairs:
            if pair not in pairs:
                continue
            pending.append(pair)
            if not pair.startswith("GMenuEditorNativeSlot_Ordered"):
                ordered.append(pending)
                pending = []
        selected_pairs = {run[-1] for run in ordered}
        replacements = iter(ordered)
        for pair in pairs:
            if pair in selected_pairs:
                category_pairs.extend(next(replacements))
            elif not pair.startswith("GMenuEditorNativeSlot_Ordered"):
                category_pairs.append(pair)

        groups, grouped, group_icons, stages = {}, {}, {}, {}
        for variant in self.variants.values():
            keys = [key for node in variant.element.findall("Blocks/*")
                    if (key := definition_id(node)) in self.blocks
                    and flag(self.blocks[key].element, "Enabled")]
            if not keys:
                continue
            sizes = defaultdict(dict)
            for key in keys:
                block = self.blocks[key].element
                sizes[pair_name(block, key)].setdefault(block.findtext("CubeSize"), key)
            # The engine creates same-grid-size stages on the first complete pair,
            # or on the first public block of each grid size when there is no pair.
            paired = next((
                pairs[pair_name(self.blocks[key].element, key)] for key in keys
                if len({self.blocks[block].element.findtext("CubeSize")
                        for block in pairs[pair_name(self.blocks[key].element, key)]}) > 1
            ), None)
            stage_owners = paired if paired is not None else [
                owner for size in ("Large", "Small")
                if (owner := next((key for key in keys if flag(self.blocks[key].element, "Public")
                                   and self.blocks[key].element.findtext("CubeSize") == size), None))
            ]
            first_key = keys[0]
            primary = first_key if not paired or first_key in paired else next(
                (key for key in paired if key in keys), first_key)
            groups[primary] = list(dict.fromkeys(keys))
            for owner in stage_owners:
                size = self.blocks[owner].element.findtext("CubeSize")
                stages[owner] = [key for key in keys if key != owner
                                 and self.blocks[key].element.findtext("CubeSize") == size]
            if len(sizes) > 1:
                group_icons[primary] = variant.icons or self.blocks[primary].icons
            for key in keys:
                grouped[key] = primary

        stages.update(self.stage_overrides)

        def block_tile(key):
            return tile_id("group" if key in group_icons else "cube", key)

        def grid(category, slots):
            doc = ET.Element("Grid", id=category, columns=str(COLUMNS), content=str(self.content), source="save")
            for tile in slots:
                if tile is None:
                    ET.SubElement(doc, "Slot")
                    continue
                kind, _, key = tile.partition(":")
                key = key.removeprefix("MyObjectBuilder_")
                definition = (self.items if kind == "item" else self.blocks)[key]
                slot = ET.SubElement(doc, "Slot", id=tile,
                                     name=self.display_name(definition.element, key.partition("/")[2]))
                group_art = category == ALL
                icons = group_icons.get(key, definition.icons) if kind == "group" and group_art else definition.icons
                for icon in icons:
                    ET.SubElement(slot, "Icon").text = icon
            return doc

        entries = []
        for pair, keys in pairs.items():
            key = next((key for key in keys if flag(self.blocks[key].element, "Public")
                        and not flag(self.blocks[key].element, "IsInventoryItem", False)), None)
            if key not in visible_blocks or grouped.get(key, key) != key:
                continue
            position = self.positions.get(pair)
            if position is None:
                primary = grouped.get(keys[0], keys[0])
                primary_pair = pair_name(self.blocks[primary].element, primary)
                position = self.positions.get(primary_pair, (-1, -1))
            entries.append((block_tile(key), position))
        grids = {ALL: grid(ALL, pack_all_blocks(entries))}
        hidden_blocks = grid(ALL, [tile for tile, position in entries if position == HIDDEN_BLOCK_POSITION])
        names = {ALL: self.texts.get("DisplayName_Category_AllBlocks", "Все блоки")}

        subtypes = defaultdict(list)
        for key in (*self.blocks, *self.items):
            subtypes[key.partition("/")[2]].append(key)

        category_runs = {}
        for name in category_order(self.categories):
            category = self.categories[name]
            if not flag(category.element, "IsBlockCategory") or (not self.survival and not flag(category.element, "ShowInCreative")):
                continue
            strict = flag(category.element, "StrictSearch", default=False)
            matches = dict.fromkeys(
                key for entry in category.members
                for key in ([entry] if "/" in entry else subtypes.get(entry, ()))
            )
            if flag(category.element, "ShowAnimations", default=False):
                matches.update(dict.fromkeys(key for key in self.items if key.startswith("AnimationDefinition/")))
            entries = [tile_id("item", key) for key, item in self.items.items()
                       if key in matches and visible(item.element, self.survival)]
            selected = []
            if flag(category.element, "SearchBlocks"):
                def matches_category(key):
                    if key in spacers:
                        return strict and key in matches
                    if key == GROUP_CARRIER_SMALL:
                        return not strict and key in matches
                    if key not in visible_blocks:
                        return False
                    block = self.blocks[key].element
                    gui_visible = grouped[key] == key if key in grouped else flag(block, "GuiVisible")
                    if key in matches and (gui_visible or strict or not stages.get(key)):
                        return True
                    return not strict and any(member in matches for member in stages.get(key, ()))

                matching_pairs = [pairs[pair] for pair in category_pairs
                                  if any(matches_category(key) for key in pairs[pair])]
                already_selected = {key for keys in matching_pairs for key in keys}
                runs = []
                for keys in matching_pairs:
                    primary = next(key for key in keys if key in visible_blocks or key in spacers
                                   or key == GROUP_CARRIER_SMALL)
                    is_carrier = primary == GROUP_CARRIER_SMALL
                    run = [None if primary in spacers or is_carrier else primary]
                    if not strict:
                        stage_owner = GROUP_CARRIER_LARGE if is_carrier else primary
                        for member in stages.get(stage_owner, ()):
                            if member not in already_selected:
                                if member in visible_blocks:
                                    run.append(member)
                                elif member == GROUP_SPACER and member in self.blocks:
                                    run.append(None)
                        runs.append([block_tile(key) for key in run if key is not None])
                    selected.extend(run)
                if runs and not entries:
                    category_runs[name] = runs
                if None not in selected:
                    selected = list(dict.fromkeys(selected))
            entries.extend(block_tile(key) if key is not None else None for key in selected)
            if name in self.group_layouts:
                while entries and entries[-1] is None:
                    entries.pop()
            if entries:
                names[name] = self.display_name(category.element, name)
                grids[name] = grid(name, list(entries) if None in entries else list(dict.fromkeys(entries)))
        targets = None
        for mod in reversed(mods):
            if mod.id or not mod.location or not mod.location.is_dir():
                continue
            files = {section: {file for (kind, _), origins in self.research_origins.items() if kind == section
                               for file in origins if file and file.suffix.casefold() == ".sbc"
                               and file.is_relative_to(mod.location / "Data")}
                     for section in ("ResearchGroups", "ResearchBlocks")}
            if all(len(paths) == 1 for paths in files.values()):
                groups_file = next(iter(files["ResearchGroups"]))
                rules_file = next(iter(files["ResearchBlocks"]))
                if groups_file != rules_file:
                    targets = groups_file, rules_file
                    break
        research = ResearchSource(
            self.research_groups, self.research_rules, self.research_origins,
            {key: (self.display_name(block.element, key.partition("/")[2]), str(self.content),
                   block.icons, block.element.findtext("CubeSize", ""))
             for key, block in self.blocks.items()
             if flag(block.element, "Enabled") and key not in GROUP_HELPERS and not key.startswith(NATIVE_CATEGORY_ID)},
            targets,
        )
        variant_members = {}
        for primary in group_icons:
            members = groups[primary]
            member_tiles = tuple(tile_id("cube", member) for member in members if member in visible_blocks)
            if member_tiles:
                for member in members:
                    variant_members[tile_id("group", member)] = member_tiles
        block_pairs = {key: pair_name(self.blocks[key].element, key) for key in ordered_keys
                       if key not in GROUP_HELPERS and not key.startswith(NATIVE_CATEGORY_ID)}
        hidden = {key: self.display_name(self.categories[key].element, key) for key in self.hidden_layout
                  if key in self.categories and not flag(self.categories[key].element, "IsBlockCategory")}
        return Menu(path, mods, names, grids, self.issues, research, variant_members, block_pairs, hidden,
                    self.category_sources, self.position_sources, hidden_blocks,
                    native_categories=self.native_categories, block_pair_origins=pair_origins,
                    strict_categories={name for name, category in self.categories.items()
                                       if flag(category.element, "StrictSearch", False)},
                    group_layouts=self.group_layouts, group_modes=self.group_modes,
                    category_runs=category_runs, ordered_categories=self.ordered_categories,
                    ordered_pairs=self.ordered_pairs)


def has_mod_adjuster(mods):
    return any(mod.id == "3017795356" or "modadjusterv2" in "".join(mod.name.casefold().split()) for mod in mods)


def parse_category_layouts(data):
    layouts = json.loads(data)
    if not isinstance(layouts, dict):
        raise ValueError("Ожидался объект с раскладками категорий.")
    for key, order in layouts.items():
        if key == ALL or (order is not None and (
            not isinstance(order, list) or len(order) > MAX_BLOCK_POSITION
            or any(tile is not None and not isinstance(tile, str) for tile in order)
        )):
            raise ValueError(f"Недопустимая раскладка категории {key}.")
    return layouts


def apply_category_layout(slots, order):
    remaining = set(slots) - {None}
    ordered = []
    for tile in order:
        if tile is None:
            ordered.append(None)
        elif tile in remaining:
            ordered.append(tile)
            remaining.remove(tile)
    ordered.extend(tile for tile in slots if tile in remaining)
    return ordered


def read_category_layouts(menu):
    for mod in menu.mods:
        if mod.location is None or not mod.location.is_dir():
            continue
        path = mod.location / CATEGORY_LAYOUTS_PATH
        if path.is_file():
            try:
                orders = parse_category_layouts(path.read_bytes())
            except (OSError, ValueError):
                menu.issues.append(str(path))
                continue
            menu.category_layouts.update((key, (mod.location, order)) for key, order in orders.items())


def parse_sidebar_order(source):
    first_line = source.decode("utf-8-sig").partition("\n")[0]
    if not first_line.startswith(SIDEBAR_ORDER_MARKER):
        raise ValueError("Файл порядка категорий создан другим инструментом.")
    order = json.loads(first_line.removeprefix(SIDEBAR_ORDER_MARKER))
    if (not isinstance(order, list) or len(order) > MAX_BLOCK_POSITION
            or any(not isinstance(key, str) or not key or key == ALL for key in order)
            or len(set(order)) != len(order)):
        raise ValueError("Недопустимый порядок категорий.")
    return tuple(order)


def sidebar_categories(categories, order):
    ranks = {key: f"{SIDEBAR_SORT_PREFIX}{index:06d}" for index, key in enumerate(order)}
    names = {ranks.get(key, key): key for key in categories if key != ALL}
    return ([ALL] if ALL in categories else []) + [names[key] for key in category_order(names)]


def read_sidebar_order(menu):
    for mod in menu.mods:
        if mod.location is None:
            continue
        for relative in (SIDEBAR_ORDER_PATH, SIDEBAR_SCRIPT_PATH):
            path = mod.location / relative
            try:
                if mod.location.is_dir():
                    if not path.is_file():
                        continue
                    raw = path.read_bytes()
                else:
                    with ZipFile(mod.location) as archive:
                        try:
                            raw = archive.read(relative.as_posix())
                        except KeyError:
                            continue
                order = parse_sidebar_order(raw)
            except (OSError, ValueError, BadZipFile):
                menu.issues.append(str(path))
                continue
            menu.sidebar_order, menu.sidebar_source = order, mod.location
            break


def read_definitions(content, mods, survival, russian, *, group_target=None, group_layout=None, group_patch=None,
                     overrides=None):
    definitions = DefinitionMenu(content, survival)
    definitions.read_source(content, russian)
    for mod in mods:
        if mod.location is not None:
            definitions.read_source(mod.location, russian,
                                    group_layout=group_layout if mod.location == group_target else None,
                                    overrides=overrides)
    if has_mod_adjuster(mods):
        for mod in mods:
            if mod.location is not None:
                definitions.read_adjustments(mod.location,
                                             group_patch=group_patch if mod.location == group_target else None,
                                             overrides=overrides)
    return definitions


def load_menu(path, user_data):
    libraries = steam_libraries()
    content = next((library / "common" / "SpaceEngineers" / "Content" for library in libraries
                    if (library / "common" / "SpaceEngineers" / "Content" / "Data" / "BlockCategories.sbc").is_file()), None)
    if content is None:
        raise OSError("Не найдена папка Content установленной Space Engineers.")
    mods, survival = read_world(path, user_data, libraries)
    config = user_data / "SpaceEngineers.cfg"
    russian = True
    if config.is_file():
        language = next((node.findtext("Value/Value") for node in ET.parse(config).getroot().iter()
                         if node.findtext("Key") == "Language"), None)
        russian = language in (None, "4")
    definitions = read_definitions(content, mods, survival, russian)
    menu = definitions.build(path, mods)
    menu.content, menu.survival, menu.russian = content, survival, russian
    read_category_layouts(menu)
    read_sidebar_order(menu)
    return menu
