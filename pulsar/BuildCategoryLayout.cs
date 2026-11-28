using System;
using System.Collections.Generic;
using System.Linq;
using HarmonyLib;
using Sandbox.Definitions;
using Sandbox.Game.Gui;
using Sandbox.Game.Screens;
using Sandbox.Game.World;
using Sandbox.Graphics.GUI;
using VRage.Game;
using VRageMath;

namespace SentisGMenuPulsar
{
    internal static class BuildCategoryLayout
    {
        private const string ScriptPack = "Sentis_v5.1_ScriptPack_Fix";

        private static readonly HashSet<string> GroupedCategories = new HashSet<string>(StringComparer.Ordinal)
        {
            "Section1_Position3_Power",
            "Section1_Position3_Production",
            "Section1_Position3_Propulsion",
            "Tools",
        };
        private delegate void AddBlock(
            MyGuiScreenToolbarConfigBase screen, MyGuiControlGrid grid, MyCubeBlockDefinition block,
            Vector2I position, bool enabled, string subIcon, string[] icons);

        private static AddBlock _addBlock;
        private static Func<MyGuiScreenToolbarConfigBase, MyCubeBlockDefinition, bool> _isResearched;

        internal static void Patch(Harmony harmony)
        {
            var screen = typeof(MyGuiScreenToolbarConfigBase);
            _addBlock = AccessTools.MethodDelegate<AddBlock>(AccessTools.Method(screen, "AddDefinitionAtPosition"));
            _isResearched = AccessTools.MethodDelegate<Func<MyGuiScreenToolbarConfigBase, MyCubeBlockDefinition, bool>>(
                AccessTools.Method(screen, "IsBlockResearched"));
            harmony.Patch(AccessTools.Method(screen, "UpdateGridBlocksBySearchCondition"),
                postfix: new HarmonyMethod(typeof(BuildCategoryLayout), nameof(Arrange)));
        }

        private static void Arrange(
            MyGuiScreenToolbarConfigBase __instance, IMySearchCondition searchCondition, MyGuiControlGrid ___m_gridBlocks)
        {
            if (!(searchCondition is MySearchByCategoryCondition category) || category.SelectedCategories?.Count != 1 ||
                !GroupedCategories.Contains(category.SelectedCategories[0].Name) ||
                MySession.Static?.Mods == null || !MySession.Static.Mods.Any(mod => mod.Name == ScriptPack) ||
                ___m_gridBlocks.ColumnsCount <= 0)
                return;

            try
            {
                ApplyLayout(__instance, ___m_gridBlocks);
            }
            catch (Exception exception)
            {
                Plugin.Log("Build category layout: " + exception);
            }
        }

        private static void ApplyLayout(MyGuiScreenToolbarConfigBase screen, MyGuiControlGrid grid)
        {
            var original = grid.Items.Where(item => item != null).ToList();
            var headings = original
                .Where(item => item.ItemDefinition is MyCubeBlockDefinition block &&
                    block.BlockVariantsGroup?.PrimaryGUIBlock == block &&
                    block.BlockVariantsGroup.BlockGroups?.Length > 1)
                .ToDictionary(item => ((MyCubeBlockDefinition)item.ItemDefinition).BlockVariantsGroup);
            if (headings.Count == 0)
                return;

            var layout = new List<(MyGuiGridItem Tile, MyCubeBlockDefinition Block)>();
            var covered = new HashSet<string>(StringComparer.Ordinal);
            var columns = grid.ColumnsCount;
            foreach (var entry in headings)
            {
                var headingPair = PairKey(entry.Key.PrimaryGUIBlock);
                var members = entry.Key.Blocks.Where(block => block.BlockVariantsGroup == entry.Key &&
                    block.Public && block.Enabled && (block.AvailableInSurvival || !MySession.Static.SurvivalMode) &&
                    _isResearched(screen, block))
                    .GroupBy(PairKey)
                    .Where(pair => pair.Key != headingPair)
                    .Select(pair => pair.FirstOrDefault(block => block.CubeSize == MyCubeSize.Large) ?? pair.First())
                    .ToList();
                while (layout.Count % columns != 0)
                    layout.Add((null, null));
                entry.Value.Icons = entry.Key.Icons;
                layout.Add((entry.Value, null));
                foreach (var block in members)
                    layout.Add((null, block));
                covered.Add(headingPair);
                covered.UnionWith(members.Select(PairKey));
            }

            var looseTiles = original.Where(item =>
                !(item.ItemDefinition is MyCubeBlockDefinition block) || !covered.Contains(PairKey(block))).ToList();
            if (looseTiles.Count > 0)
            {
                while (layout.Count % columns != 0)
                    layout.Add((null, null));
                layout.AddRange(looseTiles.Select(item => (item, (MyCubeBlockDefinition)null)));
            }

            grid.Clear();
            grid.AddRows((layout.Count + columns - 1) / columns);
            for (var index = 0; index < layout.Count; index++)
            {
                var entry = layout[index];
                if (entry.Tile != null)
                    grid.SetItemAt(index, entry.Tile);
                else if (entry.Block != null)
                    _addBlock(screen, grid, entry.Block, new Vector2I(index % columns, index / columns), true, null, null);
            }
            grid.SelectedIndex = 0;
        }

        private static string PairKey(MyCubeBlockDefinition block) =>
            string.IsNullOrEmpty(block.BlockPairName) ? block.Id.ToString() : block.BlockPairName;
    }
}
