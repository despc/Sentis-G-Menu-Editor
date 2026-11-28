import os
import re
import xml.etree.ElementTree as ET
from collections import defaultdict
from dataclasses import dataclass, field
from pathlib import Path
from zipfile import BadZipFile, ZipFile

ALL = "$all"
COLUMNS = 10
PRIMARY_SAVE = "sentis v5.1"
WORKSHOP_APP = "244850"
FORCED = ("ShipWeapons", "ShipTools", "Weapons", "Tools", "CharacterWeapons", "CharacterTools", "CharacterAnimations", "Groups")
TIER_ROWS = {"Section1_Position3_Power", "Section1_Position3_Production", "Section1_Position3_Propulsion", "Tools"}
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


@dataclass
class Definition:
    element: ET.Element
    icons: tuple[str, ...]


@dataclass
class Category:
    element: ET.Element
    members: dict = field(default_factory=dict)


def saved_worlds(user_data):
    return sorted(
        {p.parent for name in ("Sandbox.sbc", "Sandbox_config.sbc")
         for p in (user_data / "Saves").glob(f"*/*/{name}")},
        key=lambda path: (path.name.casefold() != PRIMARY_SAVE, path.name.casefold(), str(path)),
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
    return node.findtext("BlockPairName") or key.partition("/")[2]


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


def best_block(keys, blocks):
    return min(keys, key=lambda key: blocks[key].element.findtext("CubeSize") != "Large")


def tile_id(kind, key):
    return f"{kind}:MyObjectBuilder_{key}"


class DefinitionMenu:
    def __init__(self, content, survival):
        self.content = content
        self.survival = survival
        self.blocks, self.items, self.variants, self.categories, self.positions = {}, {}, {}, {}, {}
        self.texts = {}
        self.issues = []
        self.research_groups, self.research_rules = {}, {}
        self.research_origins = defaultdict(set)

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
                    if patch:
                        previous = table.get(key)
                        if previous is None:
                            continue
                        element = merge_fields(previous.element, element)
                        icons = icons or previous.icons
                    table[key] = Definition(element, icons)

    def read_source(self, location, russian):
        try:
            for name, read in document_files(location, ".sbc"):
                try:
                    root = xml_document(read)
                    if root is not None:
                        source = location / name if location.is_dir() else location
                        self.ingest(root, location, source=source)
                except (ET.ParseError, OSError):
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

    def read_adjustments(self, location):
        # ModAdjuster applies these named partial definitions after the normal SBC load.
        if not location.is_dir():
            return
        data = location / "Data" / "ModAdjuster"
        manifest = data / "ModAdjusterFiles.txt"
        if not manifest.is_file():
            return
        for line in manifest.read_text(encoding="utf-8-sig", errors="replace").splitlines():
            name = line.strip()
            if not name or name.startswith("#") or Path(name).name != name:
                continue
            try:
                self.ingest(ET.parse(data / name).getroot(), location, patch=True)
            except (ET.ParseError, OSError):
                self.issues.append(f"{location} / {name}")

    def display_name(self, element, fallback):
        name = element.findtext("DisplayName") or fallback
        return self.texts.get(name, name)

    def build(self, path, mods):
        visible_blocks = {key for key, block in self.blocks.items() if visible(block.element, self.survival)}
        ordered_keys = sorted(
            (key for key, block in self.blocks.items() if flag(block.element, "Enabled")),
            key=lambda key: self.blocks[key].element.findtext("CubeSize") != "Large",
        )
        pairs = defaultdict(list)
        for key in ordered_keys:
            pairs[pair_name(self.blocks[key].element, key)].append(key)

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
            primary = first_key if not paired or first_key in paired else paired[0]
            groups[primary] = list(dict.fromkeys(keys))
            for owner in stage_owners:
                size = self.blocks[owner].element.findtext("CubeSize")
                stages[owner] = [key for key in keys if key != owner
                                 and self.blocks[key].element.findtext("CubeSize") == size]
            if len(sizes) > 1:
                group_icons[primary] = variant.icons or self.blocks[primary].icons
            for key in keys:
                grouped[key] = primary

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
                group_art = category == ALL or category in TIER_ROWS
                icons = group_icons.get(key, definition.icons) if kind == "group" and group_art else definition.icons
                for icon in icons:
                    ET.SubElement(slot, "Icon").text = icon
            return doc

        def align(slots):
            slots.extend([None] * (-len(slots) % COLUMNS))

        all_pairs = defaultdict(list)
        for key, block in self.blocks.items():
            on_menu = grouped[key] == key if key in grouped else flag(block.element, "GuiVisible")
            if key in visible_blocks and on_menu:
                all_pairs[pair_name(block.element, key)].append(key)
        positioned, tail = {}, []
        for pair, keys in all_pairs.items():
            tile = block_tile(best_block(keys, self.blocks))
            x, y = self.positions.get(pair, (-1, -1))
            index = y * COLUMNS + x
            if x >= 0 and y >= 0 and 0 <= index < 10_000 and index not in positioned:
                positioned[index] = tile
            else:
                tail.append(tile)
        slots = []
        for start in range(0, max(positioned, default=-1) + 1, COLUMNS):
            row = [positioned.get(index) for index in range(start, start + COLUMNS)]
            if any(row):
                slots.extend(row)
        while slots and slots[-1] is None:
            slots.pop()
        if slots and tail:
            align(slots)
        grids = {ALL: grid(ALL, slots + tail)}
        names = {ALL: self.texts.get("DisplayName_Category_AllBlocks", "Все блоки")}

        def category_rank(key):
            return (0, FORCED.index(key)) if key in FORCED else (1, key)

        subtypes = defaultdict(list)
        for key in (*self.blocks, *self.items):
            subtypes[key.partition("/")[2]].append(key)

        weapon_ranks = read_weapon_ranks(mods)
        for name in sorted(self.categories, key=category_rank):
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
                    if key not in visible_blocks:
                        return False
                    block = self.blocks[key].element
                    gui_visible = grouped[key] == key if key in grouped else flag(block, "GuiVisible")
                    if key in matches and (gui_visible or strict or not stages.get(key)):
                        return True
                    return not strict and any(member in matches for member in stages.get(key, ()))

                matching_pairs = [
                    [key for key in keys if key in visible_blocks]
                    for keys in pairs.values() if any(matches_category(key) for key in keys)
                ]
                already_selected = {key for keys in matching_pairs for key in keys}
                for keys in matching_pairs:
                    primary = keys[0]
                    selected.append(primary)
                    if not strict:
                        selected.extend(member for member in stages.get(primary, ())
                                        if member in visible_blocks and member not in already_selected)
                selected = list(dict.fromkeys(selected))
            if name in TIER_ROWS and any(key in group_icons for key in selected):
                covered = set()
                for key in selected:
                    if key not in group_icons:
                        continue
                    align(entries)
                    entries.append(block_tile(key))
                    first_pair = pair_name(self.blocks[key].element, key)
                    members = defaultdict(list)
                    for member in groups[key]:
                        pair = pair_name(self.blocks[member].element, member)
                        if pair != first_pair and member in visible_blocks:
                            members[pair].append(member)
                    entries.extend(tile_id("cube", best_block(keys, self.blocks)) for keys in members.values())
                    covered.update(members)
                    covered.add(first_pair)
                loose = [block_tile(key) for key in selected
                         if pair_name(self.blocks[key].element, key) not in covered]
                if loose:
                    align(entries)
                    entries.extend(loose)
            elif name == "Weapons" and weapon_ranks:
                ranked = sorted(
                    ((weapon_rank(self.blocks[key].element, key, weapon_ranks), key)
                     for key in selected
                     if pair_name(self.blocks[key].element, key) not in {"ExplosiveBarrel", "WarheadType2"}),
                    key=lambda entry: entry[0],
                )
                previous = None
                for rank, key in ranked:
                    if rank[0] != previous:
                        align(entries)
                    entries.append(block_tile(key))
                    previous = rank[0]
            else:
                entries.extend(block_tile(key) for key in selected)
            if entries:
                names[name] = self.display_name(category.element, name)
                grids[name] = grid(name, list(entries) if None in entries else list(dict.fromkeys(entries)))
        local = next((mod.location for mod in mods if mod.file.casefold() == "sentis_v5.1_modpack_2"
                      and mod.location and mod.location.is_dir()), None)
        targets = None
        if local is not None:
            research = local / "Data" / "Research"
            pair = research / "SentisResearchGroups.sbc", research / "SentisResearchBlocks.sbc"
            if all(file.is_file() for file in pair):
                targets = pair
        research = ResearchSource(
            self.research_groups, self.research_rules, self.research_origins,
            {key: (self.display_name(block.element, key.partition("/")[2]), str(self.content),
                   block.icons, block.element.findtext("CubeSize", ""))
             for key, block in self.blocks.items() if flag(block.element, "Enabled")},
            targets,
        )
        variant_members = {}
        for primary in group_icons:
            members = groups[primary]
            member_tiles = tuple(tile_id("cube", member) for member in members if member in visible_blocks)
            if member_tiles:
                for member in members:
                    variant_members[tile_id("group", member)] = member_tiles
        return Menu(path, mods, names, grids, self.issues, research, variant_members)


def read_weapon_ranks(mods):
    ranks = {}
    for mod in mods:
        if mod.location and mod.location.is_dir():
            path = mod.location / "Data" / "SentisWeaponMenu.txt"
            if not path.is_file():
                continue
            for line in path.read_text(encoding="utf-8-sig", errors="replace").splitlines():
                fields = line.split("|")
                if len(fields) == 3 and not line.startswith("#"):
                    try:
                        ranks[fields[0]] = (int(fields[1]), float(fields[2]))
                    except ValueError:
                        continue
    return ranks


def weapon_rank(block, key, ranks):
    pair = pair_name(block, key)
    if pair == "Warhead":
        return (0, -2, 0)
    if pair == "Sentis_Interior_Turret":
        return (0, -1, 0)
    color, damage = ranks.get(pair, (0, 0))
    if color > 0:
        return (color + 2, 0, damage)
    components = {node.get("Subtype", "").casefold() for node in block.findall("Components/Component")}
    if "plasmacompressor" in components:
        return (2, 1, damage)
    tier = max((int(item[-1]) - 1 for item in components if item.endswith(("_t3", "_t2"))), default=0)
    return (tier, 0, damage)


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
    definitions = DefinitionMenu(content, survival)
    definitions.read_source(content, russian)
    for mod in mods:
        if mod.location is not None:
            definitions.read_source(mod.location, russian)
    if any(mod.id == "3017795356" or "modadjusterv2" in mod.name.casefold() for mod in mods):
        for mod in mods:
            if mod.location is not None:
                definitions.read_adjustments(mod.location)
    return definitions.build(path, mods)