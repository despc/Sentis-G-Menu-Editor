import unittest
import xml.etree.ElementTree as ET
from pathlib import Path

from save_menu import ALL, COLUMNS, DefinitionMenu, category_order, pack_all_blocks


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
