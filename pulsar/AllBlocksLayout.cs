using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using HarmonyLib;
using Sandbox.Definitions;
using Sandbox.Game.Gui;
using Sandbox.Game.Screens;
using Sandbox.Game.World;
using Sandbox.Graphics.GUI;
using VRage.Utils;

namespace SentisGMenuPulsar
{
    internal static class AllBlocksLayout
    {
        private const string ModPack = "Sentis_v5.1_ModPack_2";
        private const ulong ModPackWorkshopId = 3843958494;

        private static readonly HashSet<string> Hidden = new HashSet<string>(StringComparer.Ordinal)
        {
            "GCMSquareCatwalkDiagonalBaseRight",
            "Nanobot_suppressor",
            "Voxel_Protector",
            "RocketLauncher",
            "LargeMissileLauncher",
            "AdvancedMaglock_SPS",
            "Console_admin",
            "Shipyard_block",
            "AQD_HA_Corner_Split_2x1x1_Base",
            "AQD_HA_Corner_Split_2x1x1_Tip",
            "AQD_LA_Corner_Split_2x1x1_Base",
            "AQD_LA_Corner_Split_2x1x1_Tip",
            "Sentis_Synthesis_Turret",
            "MultiTool",
            "Sentis_Hurricane_Fixed",
        };

        private static readonly HashSet<string> FourthRowPairs = new HashSet<string>(StringComparer.Ordinal)
        {
            "FloorCenter",
            "RoundEdge",
            "LargeBlockStructuralPlatform",
            "ArmorCenter",
            "CylindricalColumn",
            "BeamBlock",
            "Truss",
        };

        private const string Nanobots = "SELtdNanobotBuildAndRepairSystem";

        private static readonly string[] ToolPairs =
        {
            "ShipWelder",
            "ShipGrinder",
            "Drill",
            "OreDetector",
            Nanobots,
        };

        private static readonly HashSet<string> AtEnd = new HashSet<string>(StringComparer.Ordinal)
        {
            "BedFree",
            "Kitchen",
            "KitchenSink",
            "LabEquipment",
            "WindowWall",
            "Desk",
            "IntakeCube",
            "ConduitStraight",
            "CableRun",
            "PipesStraight1",
            "LargeBlockPipesStraight1",
            "Gate",
            "Stairs",
            "FullCoverWall",
            "SafeZone",
            "SafeZoneReskin",
            "BasicAssembler",
            "CryoChamber",
            "ModularBridgeCockpit",
            "PassengerSeat",
        };

        private static readonly HashSet<string> HiddenIcons = new HashSet<string>(StringComparer.OrdinalIgnoreCase)
        {
            "SquareCatwalkDiagonalBaseRight",
            "missile_launcher",
        };

        private static readonly HashSet<string> EndIcons = new HashSet<string>(StringComparer.OrdinalIgnoreCase)
        {
            "LabEquipment",
            "WindowWall",
            "PipesStraight1",
        };

        private static readonly MyStringHash IonThruster = MyStringHash.GetOrCompute("Ion");

        private static readonly MyStringHash[] ThrusterTypes =
        {
            MyStringHash.GetOrCompute("Hydrogen"),
            IonThruster,
            MyStringHash.GetOrCompute("Atmospheric"),
        };

        internal static void Patch(Harmony harmony)
        {
            var method = AccessTools.Method(typeof(MyGuiScreenToolbarConfigBase), "AddCubeDefinitionsToBlocks");
            harmony.Patch(method, postfix: new HarmonyMethod(typeof(AllBlocksLayout), nameof(Arrange)));
        }

        private static void Arrange(IMySearchCondition searchCondition, MyGuiControlGrid ___m_gridBlocks)
        {
            // The game passes null when it builds the unfiltered All Blocks grid.
            if (searchCondition != null || ___m_gridBlocks.ColumnsCount <= 0 ||
                MySession.Static?.Mods == null ||
                !MySession.Static.Mods.Any(mod => mod.Name == ModPack || mod.PublishedFileId == ModPackWorkshopId))
                return;

            var grid = ___m_gridBlocks;
            var selected = grid.SelectedItem;
            var retained = new List<MyGuiGridItem>(grid.Items.Count);
            var fourthRow = new List<MyGuiGridItem>();
            var moved = new List<MyGuiGridItem>();
            var movedPairs = new HashSet<string>(StringComparer.Ordinal);
            var thrusterRows = ThrusterTypes.Select(_ => new List<MyGuiGridItem>()).ToArray();
            MyGuiGridItem firstThruster = null;
            foreach (var item in grid.Items)
            {
                if (item == null)
                    continue;

                if (item.ItemDefinition is MyCubeBlockDefinition block)
                {
                    var subtype = block.Id.SubtypeName;
                    var pair = block.BlockPairName;
                    if (Hidden.Contains(subtype) || Hidden.Contains(pair) || FindIcon(item, HiddenIcons) != null)
                        continue;

                    if (pair == "Kham_FirstAidStation" && block.BlockVariantsGroup?.Id.SubtypeName != "MedicalGroup")
                        continue;

                    if (FourthRowPairs.Contains(pair))
                    {
                        fourthRow.Add(item);
                        continue;
                    }

                    var group = block.BlockVariantsGroup?.Id.SubtypeName;
                    var endGroup = group is "ModularBridgeGroup" or "PassengerSeatGroup" ? group : null;
                    var endIcon = FindIcon(item, EndIcons);
                    if (AtEnd.Contains(pair) || AtEnd.Contains(subtype) || endIcon != null || endGroup != null)
                    {
                        var key = endGroup ?? endIcon ?? (AtEnd.Contains(pair) ? pair : subtype);
                        if (movedPairs.Add(key))
                            moved.Add(item);
                        continue;
                    }
                    if (block is MyThrustDefinition thrust)
                    {
                        // Sentis's armoured ion groups omit ThrusterType in some definitions.
                        var type = block.BlockVariantsGroup?.Id.SubtypeName is "AT_ION_L" or "AT_ION_S"
                            ? IonThruster : thrust.ThrusterType;
                        var row = Array.IndexOf(ThrusterTypes, type);
                        if (row >= 0)
                        {
                            thrusterRows[row].Add(item);
                            if (firstThruster != null)
                                continue;
                            firstThruster = item;
                        }
                    }
                }

                retained.Add(item);
            }

            var tools = ToolPairs
                .Select(pair => retained.Find(item => item.ItemDefinition is MyCubeBlockDefinition block && block.BlockPairName == pair))
                .Where(item => item != null)
                .ToList();
            var toolsAnchor = retained.Find(IsSentisTurret)
                ?? tools.Find(item => item.ItemDefinition is MyCubeBlockDefinition block && block.BlockPairName != Nanobots);
            if (toolsAnchor != null)
            {
                retained.RemoveAll(item => item != toolsAnchor && item.ItemDefinition is MyCubeBlockDefinition block &&
                    Array.IndexOf(ToolPairs, block.BlockPairName) >= 0);
            }

            var cockpit = FindPair(retained, "Cockpit");
            // The game can promote a different pair to the first tile of this variant group.
            var pilotSeat = retained.FindIndex(item => item.ItemDefinition is MyCubeBlockDefinition block &&
                block.BlockVariantsGroup?.Id.SubtypeName == "OpenCockpitGroup");
            if (pilotSeat < 0)
                pilotSeat = FindPair(retained, "CockpitLarge");
            var cockpitRowEmptySlots = pilotSeat >= 0 ? 1 : 2;
            if (cockpit >= 0 && pilotSeat >= 0)
                MoveTile(retained, pilotSeat, cockpit + 1);

            var antenna = FindPair(retained, "Antenna");
            var decoy = FindPair(retained, "Decoy");
            if (antenna >= 0 && decoy >= 0)
                MoveTile(retained, antenna, decoy);

            var corridorIndex = FindPair(retained, "Corridor");
            MyGuiGridItem corridor = null;
            if (corridorIndex >= 0)
            {
                corridor = retained[corridorIndex];
                var assembler = FindPair(retained, "Assembler");
                if (assembler < 0)
                {
                    retained.RemoveAt(corridorIndex);
                }
                else
                {
                    retained[corridorIndex] = retained[assembler];
                    retained.RemoveAt(assembler);
                }
            }

            MoveLootCollector(retained);

            var columns = grid.ColumnsCount;
            var layout = new List<MyGuiGridItem>(grid.Items.Count);
            var cockpitRowEnd = -1;
            foreach (var item in retained)
            {
                if (item == firstThruster)
                {
                    foreach (var row in thrusterRows)
                    {
                        if (row.Count == 0)
                            continue;
                        StartNewRow(layout, columns);
                        layout.AddRange(row);
                    }

                    StartNewRow(layout, columns);
                    continue;
                }

                if (item == toolsAnchor)
                {
                    StartNewRow(layout, columns);
                    layout.AddRange(tools);
                    StartNewRow(layout, columns);
                    if (tools.Contains(item))
                        continue;
                }

                if (item.ItemDefinition is MyCubeBlockDefinition { BlockPairName: "Cockpit" })
                {
                    StartNewRow(layout, columns);
                    if (columns >= 4)
                        cockpitRowEnd = layout.Count + columns;
                }
                else if (item.ItemDefinition is MyCubeBlockDefinition rowStart &&
                    (rowStart.BlockPairName is "OxygenGenerator" or "Door" ||
                     rowStart.BlockVariantsGroup?.Id.SubtypeName == "DoorGroup"))
                {
                    StartNewRow(layout, columns);
                }

                if (layout.Count == cockpitRowEnd - cockpitRowEmptySlots)
                    StartNewRow(layout, columns);
                layout.Add(item);
            }

            if (layout.Count < cockpitRowEnd)
                StartNewRow(layout, columns);

            layout.AddRange(moved);
            if (corridor != null)
                layout.Add(corridor);
            if (fourthRow.Count != 0)
            {
                var fourthRowStart = 3 * columns;
                if (layout.Count < fourthRowStart)
                    layout.AddRange(new MyGuiGridItem[fourthRowStart - layout.Count]);

                StartNewRow(fourthRow, columns);
                layout.InsertRange(fourthRowStart, fourthRow);
            }

            grid.Clear();
            grid.AddRows((layout.Count + columns - 1) / columns);
            for (var index = 0; index < layout.Count; index++)
            {
                if (layout[index] != null)
                    grid.SetItemAt(index, layout[index]);
            }

            if (selected != null)
            {
                var index = layout.IndexOf(selected);
                if (index >= 0)
                    grid.SelectedIndex = index;
            }
        }

        private static bool IsSentisTurret(MyGuiGridItem item) =>
            item.ItemDefinition is MyCubeBlockDefinition { BlockPairName: string pair } &&
            pair.StartsWith("Sentis_", StringComparison.Ordinal) &&
            pair.EndsWith("_Turret", StringComparison.Ordinal);

        private static int FindPair(List<MyGuiGridItem> items, string pair) =>
            items.FindIndex(item => item.ItemDefinition is MyCubeBlockDefinition block && block.BlockPairName == pair);

        private static void MoveLootCollector(List<MyGuiGridItem> tiles)
        {
            var collector = tiles.FindIndex(tile =>
                tile.ItemDefinition is MyCubeBlockDefinition { BlockPairName: "Loot_Collector" });
            if (collector < 0)
                return;

            var nanobots = tiles.FindIndex(tile =>
                tile.ItemDefinition is MyCubeBlockDefinition { BlockPairName: Nanobots });
            var battery = tiles.FindIndex(tile =>
                tile.ItemDefinition is MyCubeBlockDefinition { BlockPairName: "BatteryBlock" });
            var destination = nanobots >= 0 && (battery < 0 || nanobots < battery) ? nanobots + 1 : battery;
            if (destination < 0)
                return;

            MoveTile(tiles, collector, destination);
        }

        private static void MoveTile(List<MyGuiGridItem> tiles, int source, int destination)
        {
            var tile = tiles[source];
            tiles.RemoveAt(source);
            tiles.Insert(source < destination ? destination - 1 : destination, tile);
        }

        private static void StartNewRow(List<MyGuiGridItem> layout, int columns)
        {
            var occupied = layout.Count % columns;
            if (occupied != 0)
                layout.AddRange(new MyGuiGridItem[columns - occupied]);
        }

        private static string FindIcon(MyGuiGridItem item, HashSet<string> names)
        {
            if (item.Icons == null)
                return null;

            foreach (var icon in item.Icons)
            {
                var name = Path.GetFileNameWithoutExtension(icon);
                if (names.Contains(name))
                    return name;
            }

            return null;
        }
    }
}
