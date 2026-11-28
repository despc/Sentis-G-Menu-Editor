import unittest
import xml.etree.ElementTree as ET
from pathlib import Path
from tempfile import TemporaryDirectory

from g_menu_editor import move_slots
from mod_layout import DEFINITIONS, LEGACY_DEFINITIONS, write_changes
from save_menu import (ALL, CATEGORY_LAYOUTS_PATH, COLUMNS, NATIVE_CATEGORY_FILE, SIDEBAR_ORDER_PATH,
                       DefinitionMenu, Menu, Mod, apply_category_layout, category_order, pack_all_blocks,
                       read_category_layouts, read_definitions, read_sidebar_order, sidebar_categories)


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

    def test_game_group_spacing_preserves_other_categories(self):
        source = ET.fromstring("""
            <Definitions>
              <CubeBlocks>
                <Definition><Id Type="CubeBlock" Subtype="Tool"/><CubeSize>Large</CubeSize></Definition>
                <Definition><Id Type="CubeBlock" Subtype="ToolT2"/><CubeSize>Large</CubeSize></Definition>
                <Definition><Id Type="CubeBlock" Subtype="Standalone"/><CubeSize>Large</CubeSize></Definition>
                <Definition><Id Type="CubeBlock" Subtype="Guard"/><CubeSize>Large</CubeSize></Definition>
              </CubeBlocks>
              <BlockVariantGroups><BlockVariantGroup>
                <Id Type="BlockVariantGroup" Subtype="Tools"/>
                <Blocks><Block Type="CubeBlock" Subtype="Tool"/><Block Type="CubeBlock" Subtype="ToolT2"/></Blocks>
              </BlockVariantGroup></BlockVariantGroups>
              <CategoryClasses>
                <Category><Name>Tools</Name><ItemIds>
                  <string>CubeBlock/Tool</string><string>CubeBlock/Standalone</string>
                </ItemIds></Category>
                <Category><Name>Other</Name><ItemIds>
                  <string>CubeBlock/Tool</string><string>CubeBlock/Guard</string>
                </ItemIds></Category>
                <Category><Name>Shared</Name><ItemIds>
                  <string>CubeBlock/Tool</string><string>CubeBlock/Guard</string>
                </ItemIds></Category>
              </CategoryClasses>
            </Definitions>
        """)
        with TemporaryDirectory() as directory:
            root = Path(directory)
            local = root / "Layout"
            local.mkdir()
            mods = [Mod("ModAdjusterV2", "Adjuster", "3017795356", None), Mod("Layout", "Layout", "", local)]

            def load():
                builder = DefinitionMenu(root / "Content", survival=True)
                builder.ingest(source, builder.content)
                builder.read_source(local, russian=False)
                builder.read_adjustments(local)
                return builder.build(root / "World", mods)

            def slots(menu, key):
                return [slot.get("id") for slot in menu.grids[key]]

            original = load()
            tool, variant, standalone = slots(original, "Tools")
            layout = [tool, variant, None, None, standalone]
            write_changes(original, local, {}, root / "Storage",
                          category_orders={"Tools": layout}, group_categories={"Tools": ("Guard", "direct")})
            saved = load()
            self.assertEqual(slots(saved, "Tools"), layout)
            self.assertEqual(slots(saved, "Other"), slots(original, "Other"))
            self.assertEqual(slots(saved, ALL), slots(original, ALL))
            self.assertEqual(saved.variant_members, original.variant_members)
            self.assertEqual(saved.native_categories, {"Tools": local})

            layout.pop(2)
            write_changes(saved, local, {}, root / "Storage", category_orders={"Tools": layout})
            self.assertEqual(slots(load(), "Tools"), layout)

            write_changes(load(), local, {}, root / "Storage", category_orders={"Tools": None})
            reset = load()
            self.assertEqual(slots(reset, "Tools"), slots(original, "Tools"))
            self.assertFalse(reset.native_categories)

            with_tail = [tool, variant, None, None, standalone]
            shared = [tool, variant]
            write_changes(reset, local, {}, root / "Storage", category_orders={"Tools": with_tail, "Shared": shared},
                          group_categories={"Tools": ("Guard", "carrier"), "Shared": ("Guard", "stages")})
            combined = load()
            self.assertEqual(slots(combined, "Tools"), with_tail)
            self.assertEqual(slots(combined, "Shared"), shared)
            self.assertEqual(slots(combined, "Other"), slots(original, "Other"))
            self.assertEqual(slots(combined, ALL), slots(original, ALL))
            self.assertEqual(combined.variant_members, original.variant_members)

    def test_saves_group_membership_and_sidebar_order_together(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            content = root / "Content"
            layout_mod = root / "GroupLayout"
            sidebar_mod = root / "SidebarLayout"
            layout_mod.mkdir()
            sidebar_mod.mkdir()
            (content / "Data").mkdir(parents=True)
            (content / "Data" / "Blocks.sbc").write_text("""
                <Definitions>
                  <CubeBlocks>
                    <Definition><Id Type="OxygenGenerator" Subtype=""/><CubeSize>Large</CubeSize></Definition>
                    <Definition><Id Type="CubeBlock" Subtype="T2"/><CubeSize>Large</CubeSize></Definition>
                    <Definition><Id Type="CubeBlock" Subtype="T3"/><CubeSize>Large</CubeSize></Definition>
                    <Definition><Id Type="CubeBlock" Subtype="Standalone"/><CubeSize>Large</CubeSize></Definition>
                    <Definition><Id Type="CubeBlock" Subtype="Guard"/><CubeSize>Large</CubeSize></Definition>
                  </CubeBlocks>
                  <BlockVariantGroups><BlockVariantGroup>
                    <Id Type="BlockVariantGroup" Subtype="Tools"/><Blocks>
                      <Block Type="OxygenGenerator" Subtype=""/>
                      <Block Type="CubeBlock" Subtype="T2"/><Block Type="CubeBlock" Subtype="T3"/>
                    </Blocks>
                  </BlockVariantGroup></BlockVariantGroups>
                  <CategoryClasses>
                    <Category><Name>Tools</Name><ItemIds>
                      <string>OxygenGenerator/(null)</string><string>CubeBlock/Standalone</string>
                    </ItemIds></Category>
                    <Category><Name>Other</Name><ItemIds><string>CubeBlock/Guard</string></ItemIds></Category>
                  </CategoryClasses>
                </Definitions>
            """, encoding="utf-8")
            mods = [Mod("ModAdjusterV2", "", "3017795356", None),
                    Mod("Group", "Group", "", layout_mod), Mod("Sidebar", "Sidebar", "", sidebar_mod)]

            def load():
                definitions = read_definitions(content, mods, True, False)
                menu = definitions.build(root / "World", mods)
                menu.content, menu.russian = content, False
                read_category_layouts(menu)
                read_sidebar_order(menu)
                return menu

            def slots(menu, key):
                return [slot.get("id") for slot in menu.grids[key]]

            def membership_edit(order):
                edit = ET.Element("Category", name="Updated tools")
                grid = ET.SubElement(edit, "Grid")
                for tile in order:
                    ET.SubElement(grid, "Slot", {"id": tile} if tile else {})
                return {"Tools": edit}

            original = load()
            tool, t2, t3, standalone = slots(original, "Tools")
            initial = [tool, t2, t3, None, standalone]
            write_changes(original, layout_mod, {}, root / "Storage", category_orders={"Tools": initial},
                          group_categories={"Tools": ("Guard", "stages")})
            identifiers = ET.parse(layout_mod / "Data/ModAdjuster/WorldGMenuGroupRows.xml").findall("CubeBlocks/Definition/Id")
            self.assertEqual([ident.get("Subtype") for ident in identifiers if ident.get("Type") == "OxygenGenerator"], [""])
            write_changes(load(), sidebar_mod, {}, root / "Storage", sidebar_order=("Tools", "Other"))

            revised = [tool, t3, None, None, standalone]
            result = write_changes(load(), layout_mod, membership_edit(revised), root / "Storage",
                                   category_orders={"Tools": revised}, sidebar_order=("Other", "Tools"))
            self.assertFalse(result)
            reopened = load()
            self.assertEqual(slots(reopened, "Tools"), revised)
            self.assertEqual(reopened.categories["Tools"], "Updated tools")
            self.assertEqual(reopened.sidebar_order, ("Other", "Tools"))
            self.assertEqual(reopened.sidebar_source, sidebar_mod)
            self.assertFalse((layout_mod / SIDEBAR_ORDER_PATH).exists())

            no_group_head = [t3, None, standalone]
            result = write_changes(reopened, layout_mod, membership_edit(no_group_head), root / "Storage",
                                   category_orders={"Tools": no_group_head}, sidebar_order=("Tools", "Other"))
            self.assertFalse(result)
            reopened = load()
            self.assertEqual(slots(reopened, "Tools"), no_group_head)
            self.assertEqual(reopened.category_layouts["Tools"][1], no_group_head)
            self.assertEqual(reopened.sidebar_order, ("Tools", "Other"))
            self.assertEqual(slots(reopened, "Other"), slots(original, "Other"))

    def test_sidebar_order_round_trips_in_the_local_mod(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            local = root / "Mods" / "Layout"
            local.mkdir(parents=True)
            mods = [Mod("Layout", "Layout", "", local)]
            categories = {ALL: "All Blocks", "Weapons": "Weapon Blocks", "Tools": "Tools",
                          "Production": "Production"}
            menu = Menu(root / "World", mods, categories, {}, [])
            order = ("Production", "Tools", "Weapons")
            write_changes(menu, local, {}, root / "Storage", sidebar_order=order)

            reopened = Menu(menu.path, mods, categories, {}, [])
            read_sidebar_order(reopened)
            self.assertEqual(reopened.sidebar_order, order)
            self.assertEqual(reopened.sidebar_source, local)
            self.assertEqual(sidebar_categories(categories, reopened.sidebar_order), [ALL, *order])
            self.assertTrue((local / SIDEBAR_ORDER_PATH).is_file())
            self.assertFalse((local / "Data" / DEFINITIONS).exists())

    def test_sidebar_migrates_to_existing_mod_script_assembly(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            local = root / "Mod"
            local.mkdir()
            mods = [Mod("Layout", "Layout", "", local)]
            menu = Menu(root / "World", mods, {"Tools": "Tools", "Other": "Other"}, {}, [])
            storage = root / "Storage"
            standalone = local / "Data/Scripts/GMenuEditorCategoryOrder/CategoryOrder.cs"
            write_changes(menu, local, {}, storage, sidebar_order=("Tools", "Other"))
            self.assertIn(b"class CategoryOrder", standalone.read_bytes())
            host = local / "Data" / "Scripts" / "Language.cs"
            original = b"\xef\xbb\xbfnamespace Localization { class Existing {} }\r\n"
            host.write_bytes(original)
            read_sidebar_order(menu)
            write_changes(menu, local, {}, storage)
            self.assertFalse(standalone.exists())
            self.assertTrue(host.read_bytes().startswith(original))
            self.assertIn(b"class CategoryOrder", host.read_bytes())
            write_changes(menu, local, {}, storage, sidebar_order=("Other", "Tools"))
            after = host.read_bytes()
            self.assertTrue(after.startswith(original))
            self.assertEqual(after.count(b"class CategoryOrder"), 1)
            self.assertLess(after.index(b'"Other"'), after.index(b'"Tools"'))
            read_sidebar_order(menu)
            self.assertEqual(menu.sidebar_order, ("Other", "Tools"))
            write_changes(menu, local, {}, storage)
            self.assertEqual(host.read_bytes(), after)

    def test_saves_separate_rows_for_a_category_with_a_shared_group(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            content = root / "Content"
            local = root / "Layout"
            (content / "Data").mkdir(parents=True)
            local.mkdir()
            (content / "Data" / "Blocks.sbc").write_text("""
                <Definitions>
                  <CubeBlocks>
                    <Definition><Id Type="CubeBlock" Subtype="Head"/><CubeSize>Large</CubeSize></Definition>
                    <Definition><Id Type="CubeBlock" Subtype="Variant"/><CubeSize>Large</CubeSize></Definition>
                    <Definition><Id Type="CubeBlock" Subtype="First"/><CubeSize>Large</CubeSize></Definition>
                    <Definition><Id Type="CubeBlock" Subtype="Second"/><CubeSize>Large</CubeSize></Definition>
                    <Definition><Id Type="CubeBlock" Subtype="Guard"/><CubeSize>Large</CubeSize></Definition>
                    <Definition><Id Type="CubeBlock" Subtype="Producer"/><CubeSize>Large</CubeSize></Definition>
                  </CubeBlocks>
                  <BlockVariantGroups><BlockVariantGroup>
                    <Id Type="BlockVariantGroup" Subtype="Shared"/><Blocks>
                      <Block Type="CubeBlock" Subtype="Head"/><Block Type="CubeBlock" Subtype="Variant"/>
                    </Blocks>
                  </BlockVariantGroup></BlockVariantGroups>
                  <CategoryClasses>
                    <Category><Name>Automation</Name><StrictSearch>true</StrictSearch><ItemIds>
                      <string>CubeBlock/Head</string><string>CubeBlock/Variant</string>
                      <string>CubeBlock/First</string><string>CubeBlock/Second</string>
                    </ItemIds></Category>
                    <Category><Name>Production</Name><ItemIds>
                      <string>CubeBlock/Head</string><string>CubeBlock/Producer</string>
                    </ItemIds></Category>
                    <Category><Name>SecondCategory</Name><StrictSearch>true</StrictSearch><ItemIds>
                      <string>CubeBlock/Head</string><string>CubeBlock/First</string>
                    </ItemIds></Category>
                  </CategoryClasses>
                </Definitions>
            """, encoding="utf-8")
            mods = [Mod("ModAdjusterV2", "", "3017795356", None), Mod("Layout", "", "", local)]

            def load():
                menu = read_definitions(content, mods, True, False).build(root / "World", mods)
                menu.content, menu.russian = content, False
                read_category_layouts(menu)
                read_sidebar_order(menu)
                return menu

            def tiles(menu, key):
                return [slot.get("id") for slot in menu.grids[key]]

            menu = load()
            head, variant, first, second = tiles(menu, "Automation")
            producer = next(tile for tile in tiles(menu, "Production") if tile.endswith("/Producer"))
            production = [head, variant, None, producer]
            result = write_changes(menu, local, {}, root / "Storage", category_orders={"Production": production},
                                   group_categories={"Production": ("Guard", "stages")})
            self.assertFalse(result)
            menu = load()
            automation = [head, variant, second, None, first]
            second_category = [head, None, None, first]
            write_changes(menu, local, {}, root / "Storage",
                          category_orders={"Automation": automation, "SecondCategory": second_category})
            reopened = load()
            self.assertEqual(tiles(reopened, "Automation"), automation)
            self.assertEqual(tiles(reopened, "Production"), production)
            self.assertEqual(tiles(reopened, "SecondCategory"), second_category)
            with self.assertRaises(ValueError):
                write_changes(reopened, local, {}, root / "Storage",
                              category_orders={"SecondCategory": [first, head]})
            self.assertEqual(tiles(load(), "SecondCategory"), second_category)
            self.assertEqual(tiles(reopened, ALL), tiles(menu, ALL))
            self.assertEqual(reopened.native_categories["Automation"], local)
            adjusted = [head, second, None, first, variant]
            write_changes(reopened, local, {}, root / "Storage", category_orders={"Automation": adjusted})
            self.assertEqual(tiles(load(), "Automation"), adjusted)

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
