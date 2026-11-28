using System;
using System.Collections.Generic;
using System.Globalization;
using System.IO;
using System.Linq;
using HarmonyLib;
using Sandbox.Definitions;
using Sandbox.Game.Gui;
using Sandbox.Game.Screens;
using Sandbox.Game.World;
using Sandbox.Graphics.GUI;
using VRage.FileSystem;

namespace SentisGMenuPulsar
{
    internal static class WeaponMenuLayout
    {
        private const string WeaponPack = "Sentis_v5.1_ModPack_1_Weapons";
        private const string LayoutFile = "SentisWeaponMenu.txt";

        internal static void Patch(Harmony harmony)
        {
            var target = AccessTools.Method(typeof(MyGuiScreenToolbarConfigBase), "UpdateGridBlocksBySearchCondition");
            harmony.Patch(target, postfix: new HarmonyMethod(typeof(WeaponMenuLayout), nameof(Arrange)));
        }

        private static void Arrange(IMySearchCondition searchCondition, MyGuiControlGrid ___m_gridBlocks)
        {
            if (!(searchCondition is MySearchByCategoryCondition category) ||
                category.SelectedCategories?.Count != 1 ||
                category.SelectedCategories[0].Name != "Weapons" ||
                MySession.Static?.Mods == null ||
                !MySession.Static.Mods.Any(mod => mod.Name == WeaponPack) ||
                ___m_gridBlocks.ColumnsCount <= 0)
                return;

            try
            {
                ApplyLayout(___m_gridBlocks);
            }
            catch (Exception exception)
            {
                Plugin.Log("Weapon menu layout: " + exception.Message);
            }
        }

        private static void ApplyLayout(MyGuiControlGrid grid)
        {
            var file = Path.Combine(MyFileSystem.UserDataPath, "Mods", WeaponPack, "Data", LayoutFile);
            if (!File.Exists(file))
                return;

            var ranks = new Dictionary<string, (int Color, decimal Damage)>(StringComparer.Ordinal);
            foreach (var line in File.ReadLines(file))
            {
                if (string.IsNullOrWhiteSpace(line) || line.StartsWith("#", StringComparison.Ordinal))
                    continue;

                var fields = line.Split('|');
                if (fields.Length == 3 &&
                    int.TryParse(fields[1], NumberStyles.None, CultureInfo.InvariantCulture, out var color) &&
                    decimal.TryParse(fields[2], NumberStyles.Number, CultureInfo.InvariantCulture, out var damage))
                    ranks[fields[0]] = (color, damage);
            }

            var arranged = grid.Items.Where(item => item != null)
                .Select(item => (Item: item, Block: item.ItemDefinition as MyCubeBlockDefinition))
                .Where(entry => entry.Block?.BlockPairName is not ("ExplosiveBarrel" or "WarheadType2"))
                .Select(entry => (entry.Item, Rank: GetRank(entry.Block, ranks)))
                .OrderBy(entry => entry.Rank.Row)
                .ThenBy(entry => entry.Rank.Priority)
                .ThenBy(entry => entry.Rank.Damage)
                .ToList();
            if (arranged.Count == 0)
                return;

            var layout = new List<MyGuiGridItem>();
            var columns = grid.ColumnsCount;
            foreach (var group in arranged.GroupBy(entry => entry.Rank.Row))
            {
                while (layout.Count % columns != 0)
                    layout.Add(null);
                layout.AddRange(group.Select(entry => entry.Item));
            }

            grid.Clear();
            grid.AddRows((layout.Count + columns - 1) / columns);
            for (var index = 0; index < layout.Count; index++)
            {
                if (layout[index] != null)
                    grid.SetItemAt(index, layout[index]);
            }
            grid.SelectedIndex = 0;
        }

        private static (int Row, int Priority, decimal Damage) GetRank(
            MyCubeBlockDefinition block, Dictionary<string, (int Color, decimal Damage)> ranks)
        {
            if (block?.BlockPairName == "Warhead")
                return (0, -2, 0m);
            if (block?.BlockPairName == "Sentis_Interior_Turret")
                return (0, -1, 0m);

            var rank = (Color: 0, Damage: 0m);
            if (block?.BlockPairName != null)
                ranks.TryGetValue(block.BlockPairName, out rank);

            if (rank.Color > 0)
                return (rank.Color + 2, 0, rank.Damage);

            var tier = 0;
            foreach (var component in block?.Components ?? Array.Empty<MyCubeBlockDefinition.Component>())
            {
                var subtype = component.Definition.Id.SubtypeName;
                if (subtype == "PlasmaCompressor")
                    return (2, 1, rank.Damage);
                if (subtype.EndsWith("_t3", StringComparison.OrdinalIgnoreCase))
                    tier = 2;
                else if (subtype.EndsWith("_t2", StringComparison.OrdinalIgnoreCase))
                    tier = Math.Max(tier, 1);
            }

            return (tier, 0, rank.Damage);
        }
    }
}
