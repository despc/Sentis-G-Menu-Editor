import unittest
import xml.etree.ElementTree as ET
from pathlib import Path
from tempfile import TemporaryDirectory

from g_menu_editor import move_slots
from mod_layout import DEFINITIONS, LEGACY_DEFINITIONS, write_changes
from save_menu import (ALL, CATEGORY_LAYOUTS_PATH, COLUMNS, NATIVE_CATEGORY_FILE, DefinitionMenu, Menu, Mod,
                       apply_category_layout, category_order, pack_all_blocks, read_category_layouts)


class MenuPreviewTests(unittest.TestCase):
    def test_positions_fill_gaps_and_move_displaced_tiles(self):
        entries = [
            ("unpositioned", (-1, -1)),
            ("later row", (5, 3)),
            ("first", (0, 0)),
            ("left", (2, 3)),
        ]
        self.assertEqual(
            pack_all_blocks(entries),
            ["first", "unpositioned"] + [None] * (COLUMNS - 2)
            + ["left", "later row"] + [None] * (COLUMNS - 2),
        )

    def test_spilling_row_does_not_overwrite_the_next_row(self):
        entries = [(str(index), (0, 0)) for index in range(COLUMNS + 1)]
        entries.append(("next row", (0, 1)))
        slots = pack_all_blocks(entries)
        self.assertEqual(slots[0], str(COLUMNS))
        self.assertEqual(slots[COLUMNS], str(COLUMNS - 1))
        self.assertEqual(slots[2 * COLUMNS], "next row")

    def test_seed_category_follows_consumables_and_food(self):
        consumables = "Section0_Position3_CharacterConsumables"
        food = "Section0_Position3_CharacterFood"
        seeds = "Section0_Position3A_CharacterSeeds"
        self.assertEqual(category_order([seeds, "Tools", food, consumables]),
                         ["Tools", consumables, food, seeds])

    def test_hide_and_restore_blocks_through_local_mod(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            content = root / "Content"
            local = root / "Mods" / "Layout"
            local.mkdir(parents=True)
            mods = [Mod("Layout", "Layout", "", local)]
            source = ET.fromstring("""
                <Definitions>
                  <CubeBlocks>
                    <Definition><Id Type="CubeBlock" Subtype="A"/><CubeSize>Large</CubeSize></Definition>
                    <Definition><Id Type="CubeBlock" Subtype="B"/><CubeSize>Large</CubeSize></Definition>
                    <Definition><Id Type="CubeBlock" Subtype="C"/><CubeSize>Large</CubeSize></Definition>
                  </CubeBlocks>
                  <CategoryClasses><Category>
                    <Name>Test</Name>
                    <ItemIds><string>A</string><string>B</string><string>C</string></ItemIds>
                  </Category></CategoryClasses>
                </Definitions>
            """)

            def load():
                definitions = DefinitionMenu(content, survival=True)
                definitions.ingest(source, content)
                definitions.read_source(local, russian=False)
                return definitions.build(root / "World", mods)

            def ids(grid):
                return [tile.get("id") for tile in grid.findall("Slot") if tile.get("id")]

            def save(menu, slots):
                edit = ET.Element("Category")
                grid = ET.SubElement(edit, "Grid", columns=str(COLUMNS))
                for tile in slots:
                    ET.SubElement(grid, "Slot", id=tile)
                write_changes(menu, local, {ALL: edit}, root / "Storage")

            initial = load()
            first, second, third = ids(initial.grids[ALL])
            save(initial, [second])
            hidden = load()
            self.assertEqual(ids(hidden.grids[ALL]), [second])
            self.assertCountEqual(ids(hidden.hidden_blocks), [first, third])
            self.assertEqual(ids(hidden.grids["Test"]), [first, second, third])

            save(hidden, [second, third])
            restored = load()
            self.assertEqual(ids(restored.grids[ALL]), [second, third])
            self.assertEqual(ids(restored.hidden_blocks), [first])

            positions = ET.parse(local / "Data" / DEFINITIONS).findall("BlockPositions/BlockPosition")
            self.assertEqual({node.findtext("Name"): node.findtext("Position/X") for node in positions},
                             {"A": "-1", "B": "0", "C": "1"})

    def test_updates_existing_legacy_layout_instead_of_creating_a_second_file(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            local = root / "Layout"
            data = local / "Data"
            data.mkdir(parents=True)
            legacy = data / LEGACY_DEFINITIONS
            legacy.write_text("<Definitions/>", encoding="utf-8")
            tile = "cube:MyObjectBuilder_CubeBlock/Panel"
            grid = ET.Element("Grid", columns=str(COLUMNS))
            ET.SubElement(grid, "Slot", id=tile)
            menu = Menu(root / "World", [Mod("Layout", "Layout", "", local)], {}, {ALL: grid}, [],
                        block_pairs={"CubeBlock/Panel": "Panel"})
            edit = ET.Element("Category")
            edit.append(grid)
            write_changes(menu, local, {ALL: edit}, root / "Storage")
            self.assertFalse((data / DEFINITIONS).exists())
            self.assertEqual(ET.parse(legacy).findtext("BlockPositions/BlockPosition/Name"), "Panel")

    def test_category_order_and_row_breaks_survive_reopening(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            local = root / "Mods" / "Layout"
            local.mkdir(parents=True)
            mods = [Mod("Layout", "Layout", "", local)]
            path = root / "World"
            menu = Menu(path, mods, {}, {}, [])
            order = ["B", None, "A", "removed"]
            write_changes(menu, local, {}, root / "Storage", category_orders={"Weapons": order})
            self.assertTrue((local / CATEGORY_LAYOUTS_PATH).exists())
            self.assertFalse((local / "Data" / DEFINITIONS).exists())

            reopened = Menu(path, mods, {}, {}, [])
            read_category_layouts(reopened)
            _, saved = reopened.category_layouts["Weapons"]
            self.assertEqual(apply_category_layout(["A", "B", "new"], saved),
                             ["B", None, "A", "new"])

            write_changes(reopened, local, {}, root / "Storage", category_orders={"Weapons": None})
            reset = Menu(path, mods, {}, {}, [])
            read_category_layouts(reset)
            self.assertIsNone(reset.category_layouts["Weapons"][1])

    def test_native_category_preserves_rows_without_replacing_weapon_definitions(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            content = root / "Content"
            local = root / "Mods" / "Layout"
            weapons = root / "Mods" / "Weapons"
            base = ET.fromstring("""
                <Definitions>
                  <CubeBlocks><Definition>
                    <Id Type="CubeBlock" Subtype="Warhead"/><CubeSize>Large</CubeSize>
                  </Definition></CubeBlocks>
                  <CategoryClasses><Category><Name>Weapons</Name><StrictSearch>true</StrictSearch>
                    <ItemIds><string>Warhead</string><string>Gun</string><string>SmallGun</string></ItemIds>
                  </Category></CategoryClasses>
                </Definitions>
            """)
            weapon_file = weapons / "Data" / "Weapons.sbc"
            weapon_file.parent.mkdir(parents=True)
            definitions = b"""<Definitions><CubeBlocks>
                <Definition><Id Type="CubeBlock" Subtype="Gun"/><CubeSize>Large</CubeSize></Definition>
                <Definition><Id Type="CubeBlock" Subtype="SmallGun"/><CubeSize>Small</CubeSize></Definition>
            </CubeBlocks></Definitions>"""
            weapon_file.write_bytes(definitions)
            mods = [Mod("ModAdjusterV2", "Adjuster", "3017795356", None),
                    Mod("Layout", "Layout", "", local), Mod("Weapons", "Weapons", "", weapons)]

            def load():
                builder = DefinitionMenu(content, survival=True)
                builder.ingest(base, content)
                builder.read_source(local, russian=False)
                builder.read_source(weapons, russian=False)
                builder.read_adjustments(local)
                return builder.build(root / "World", mods)

            def slots(menu, category):
                return [slot.get("id") for slot in menu.grids[category].findall("Slot")]

            original = load()
            warhead, large, small = slots(original, "Weapons")
            order = [warhead, None, small, None, large]
            write_changes(original, local, {}, root / "Storage", category_orders={"Weapons": order},
                          game_category="Weapons")
            changed = load()
            self.assertEqual(slots(changed, "Weapons"), order)
            self.assertEqual(changed.native_categories, {"Weapons": local})
            self.assertEqual(set(filter(None, slots(changed, ALL))), set(filter(None, slots(original, ALL))))
            self.assertEqual(weapon_file.read_bytes(), definitions)

            write_changes(changed, local, {}, root / "Storage", category_orders={"Weapons": None})
            reset = load()
            self.assertEqual(slots(reset, "Weapons"), slots(original, "Weapons"))
            self.assertFalse(reset.native_categories)
            self.assertFalse(ET.parse(local / "Data" / NATIVE_CATEGORY_FILE).findall("CubeBlocks/Definition"))

    def test_move_non_adjacent_tiles_together_preserves_their_order(self):
        slots = ["A", "B", "C", "D", "E"]
        self.assertEqual(move_slots(slots, {3, 1}, 2), {2, 3})
        self.assertEqual(slots, ["A", "C", "B", "D", "E"])
        self.assertEqual(move_slots(slots, {2, 3}, 5), {5, 6})
        self.assertEqual(slots, ["A", "C", "E", None, None, "B", "D"])

    def test_pair_without_explicit_name_uses_original_display_name(self):
        content = Path("Content")
        definitions = DefinitionMenu(content, survival=True)
        definitions.ingest(ET.fromstring("""
            <Definitions>
              <CubeBlocks>
                <Definition>
                  <Id Type="CubeBlock" Subtype="ExamplePanel"/>
                  <DisplayName>DisplayName_Panel</DisplayName>
                  <CubeSize>Large</CubeSize>
                  <GuiVisible>false</GuiVisible>
                </Definition>
              </CubeBlocks>
              <BlockPositions>
                <BlockPosition><Name>ExamplePanel</Name><Position><X>0</X><Y>6</Y></Position></BlockPosition>
                <BlockPosition><Name>DisplayName_Panel</Name><Position><X>0</X><Y>0</Y></Position></BlockPosition>
              </BlockPositions>
            </Definitions>
        """), content)
        definitions.ingest(ET.fromstring("""
            <Definitions><CubeBlocks><Definition>
              <Id Type="CubeBlock" Subtype="ExamplePanel"/>
              <DisplayName>Renamed panel</DisplayName>
            </Definition></CubeBlocks></Definitions>
        """), content, patch=True)

        menu = definitions.build(Path("World"), [])
        self.assertEqual(menu.block_pairs["CubeBlock/ExamplePanel"], "DisplayName_Panel")
        self.assertEqual(menu.grids[ALL].find("Slot").get("name"), "Renamed panel")
