using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using System.Security.Cryptography;
using System.Text;
using System.Xml;
using System.Xml.Linq;
using HarmonyLib;
using Sandbox.Definitions;
using Sandbox.Game.Gui;
using Sandbox.Game.Screens;
using Sandbox.Game.World;
using Sandbox.Graphics.GUI;
using VRage.FileSystem;
using VRage.Game;
using VRage.Game.Definitions;
using VRageMath;

namespace SentisGMenuPulsar
{
    internal static class GMenuEditorBridge
    {
        private const string All = "$all";
        private const string Custom = "sentis-editor-";
        private const int MaxSlots = 20_000;

        private delegate void AddBlock(MyGuiScreenToolbarConfigBase screen, MyGuiControlGrid grid,
            MyCubeBlockDefinition block, Vector2I position, bool enabled, string subIcon, string[] icons);
        private static AddBlock _addBlock;
        private static Action<MyGuiScreenToolbarConfigBase, MyGuiControlGrid, MyCubeBlockDefinitionGroup, Vector2I> _addGroup;
        private static Action<MyGuiScreenToolbarConfigBase, IMySearchCondition> _addCharacterItems, _addSeeds;
        private static Func<MyGuiScreenToolbarConfigBase, MyCubeBlockDefinition, bool> _isResearched;

        private static string Storage => Path.Combine(MyFileSystem.UserDataPath, "Storage", "SentisGMenu");
        private static bool IsSentisWorld => MySession.Static?.Mods?.Any(mod =>
            mod.Name == "Sentis_v5.1_ModPack_2" || mod.PublishedFileId == 3843958494) == true;

        internal static void Patch(Harmony harmony)
        {
            var type = typeof(MyGuiScreenToolbarConfigBase);
            _addBlock = AccessTools.MethodDelegate<AddBlock>(AccessTools.Method(type, "AddDefinitionAtPosition"));
            _addGroup = AccessTools.MethodDelegate<Action<MyGuiScreenToolbarConfigBase, MyGuiControlGrid, MyCubeBlockDefinitionGroup, Vector2I>>(
                AccessTools.Method(type, "AddCubeDefinition"));
            _isResearched = AccessTools.MethodDelegate<Func<MyGuiScreenToolbarConfigBase, MyCubeBlockDefinition, bool>>(
                AccessTools.Method(type, "IsBlockResearched"));
            _addCharacterItems = AccessTools.MethodDelegate<Action<MyGuiScreenToolbarConfigBase, IMySearchCondition>>(
                AccessTools.Method(type, "AddToolsAndAnimations"));
            _addSeeds = AccessTools.MethodDelegate<Action<MyGuiScreenToolbarConfigBase, IMySearchCondition>>(
                AccessTools.Method(type, "AddSeeds"));

            foreach (var method in new[] { "SortCategoriesToDisplayList", "OnCategoriesItemClicked", "OnSearchItemTexboxTextChanged" })
            {
                var original = AccessTools.Method(type, method);
                var postfix = new HarmonyMethod(typeof(GMenuEditorBridge), method) { priority = Priority.Last };
                harmony.Patch(original, postfix: postfix);
            }
            harmony.Patch(AccessTools.Method(type, "SelectCategories"),
                prefix: new HarmonyMethod(typeof(GMenuEditorBridge), nameof(SelectCategories)));
        }

        private static void SelectCategories(MyGuiControlListbox ___m_categoriesListbox, bool ___m_shipMode,
            List<MyGuiBlockCategoryDefinition> ___m_allSelectedCategories)
        {
            if (___m_shipMode || !IsSentisWorld || ___m_allSelectedCategories.Count == 0)
                return;

            var selected = new HashSet<string>(___m_allSelectedCategories.Select(category => category.Name));
            ___m_allSelectedCategories.Clear();
            foreach (var item in ___m_categoriesListbox.Items)
                if (item.UserData is MyGuiBlockCategoryDefinition category && selected.Contains(category.Name))
                    ___m_allSelectedCategories.Add(category);
        }

        private static void SortCategoriesToDisplayList(MyGuiControlListbox ___m_categoriesListbox, bool ___m_shipMode)
        {
            if (___m_shipMode || !IsSentisWorld)
                return;
            try
            {
                var list = ___m_categoriesListbox;
                var original = list.Items.ToArray();
                var entries = original.Select(item => new XElement("Category",
                    new XAttribute("id", CategoryId(item)), new XAttribute("name", item.Text.ToString())));
                WriteSnapshot("categories.xml", new XElement("Categories", entries));

                var edits = ReadEdits()?.Elements("Category").ToDictionary(node => (string)node.Attribute("id"));
                if (edits == null || edits.Count == 0)
                    return;
                foreach (var item in original)
                {
                    var id = CategoryId(item);
                    if (id == All || !edits.TryGetValue(id, out var edit))
                        continue;
                    if ((string)edit.Attribute("hidden") == "true")
                        list.Items.Remove(item);
                    else if (edit.Attribute("name") is XAttribute name && !string.IsNullOrWhiteSpace(name.Value))
                    {
                        item.Text.Clear().Append(name.Value);
                        item.ToolTip = new MyToolTips(name.Value);
                    }
                }
                foreach (var edit in edits.Values)
                {
                    var id = (string)edit.Attribute("id");
                    var name = (string)edit.Attribute("name");
                    if (id.StartsWith(Custom, StringComparison.Ordinal) && !string.IsNullOrWhiteSpace(name) &&
                        (string)edit.Attribute("hidden") != "true")
                    {
                        var category = new MyGuiBlockCategoryDefinition
                        {
                            Name = id,
                            SearchBlocks = false,
                            ItemIds = new HashSet<string>()
                        };
                        list.Add(new MyGuiControlListbox.Item(new StringBuilder(name), name, null, category));
                    }
                }
                if (edits.TryGetValue("$order", out var order))
                {
                    var items = list.Items.Where(item => CategoryId(item) != All).ToDictionary(CategoryId);
                    int index = 1;
                    foreach (var entry in order.Elements("Item"))
                    {
                        var id = (string)entry.Attribute("id");
                        if (id == null || !items.TryGetValue(id, out var item))
                            continue;
                        items.Remove(id);
                        if (list.Items.IndexOf(item) > index)
                            list.ShiftItems(item, index);
                        index++;
                    }
                }
            }
            catch (Exception exception) { Plugin.Log("G menu categories: " + exception); }
        }

        private static void OnCategoriesItemClicked(MyGuiScreenToolbarConfigBase __instance,
            MyGuiControlListbox sender, MyGuiControlGrid ___m_gridBlocks, bool ___m_shipMode)
        {
            if (!___m_shipMode && IsSentisWorld && sender.SelectedItems.Count == 1)
                CaptureAndApply(__instance, ___m_gridBlocks, CategoryId(sender.SelectedItems[0]));
        }

        private static void OnSearchItemTexboxTextChanged(MyGuiScreenToolbarConfigBase __instance, string text,
            MyGuiControlGrid ___m_gridBlocks, bool ___m_shipMode, int ___m_framesBeforeSearchEnabled)
        {
            if (!___m_shipMode && ___m_framesBeforeSearchEnabled <= 0 && IsSentisWorld && string.IsNullOrWhiteSpace(text))
                CaptureAndApply(__instance, ___m_gridBlocks, All);
        }

        private static string CategoryId(MyGuiControlListbox.Item item) =>
            (item.UserData as MyGuiBlockCategoryDefinition)?.Name ?? All;

        private static void CaptureAndApply(MyGuiScreenToolbarConfigBase screen, MyGuiControlGrid grid, string id)
        {
            try
            {
                var columns = grid.ColumnsCount;
                if (columns <= 0)
                    return;

                var original = grid.Items.ToArray();
                var keys = original.Select(TileId).ToArray();
                var count = Array.FindLastIndex(original, tile => tile != null) + 1;
                bool custom = id.StartsWith(Custom, StringComparison.Ordinal);
                if (!custom)
                {
                    var slots = original.Take(count).Select((tile, index) =>
                    {
                        var key = keys[index];
                        if (key == null)
                            return new XElement("Slot");
                        var name = (tile.ItemDefinition as MyDefinitionBase)?.DisplayNameText;
                        if (name == null && MyDefinitionId.TryParse(key.Substring(key.IndexOf(':') + 1), out var definitionId)
                            && MyDefinitionManager.Static.TryGetDefinition<MyDefinitionBase>(definitionId, out var definition))
                            name = definition.DisplayNameText;
                        return new XElement("Slot", new XAttribute("id", key),
                            new XAttribute("name", name ?? key),
                            (tile.Icons ?? Array.Empty<string>()).Where(icon => !string.IsNullOrEmpty(icon))
                                .Select(icon => new XElement("Icon", icon)));
                    });
                    var snapshot = new XElement("Grid", new XAttribute("id", id), new XAttribute("columns", columns),
                        new XAttribute("content", MyFileSystem.ContentPath), slots);
                    WriteSnapshot(SnapshotName(id), snapshot);
                }

                var edit = ReadEdits()?.Elements("Category").FirstOrDefault(node => (string)node.Attribute("id") == id);
                var layout = edit?.Element("Grid");
                if (layout == null || (int?)layout.Attribute("columns") != columns)
                    return;
                var order = layout.Elements("Slot").Take(MaxSlots + 1).Select(slot => (string)slot.Attribute("id")).ToList();
                if (order.Count > MaxSlots)
                    return;

                var available = new Dictionary<string, MyGuiGridItem>(StringComparer.Ordinal);
                for (int i = 0; i < original.Length; i++)
                    if (keys[i] != null && !available.ContainsKey(keys[i]))
                        available.Add(keys[i], original[i]);

                // Newly installed or researched blocks still appear in All Blocks.
                if (id == All)
                {
                    var known = new HashSet<string>(layout.Elements("Known").Select(node => (string)node.Attribute("id")));
                    known.UnionWith(order);
                    order.AddRange(keys.Where(key => key != null && known.Add(key)));
                }

                var requested = new HashSet<string>(order.Where(key => key != null));
                requested.ExceptWith(available.Keys);
                if (requested.Count > 0)
                    FindAdditionalTiles(screen, grid, requested, available);
                var result = order.Select(key => key != null && available.TryGetValue(key, out var tile) ? tile : null).ToList();
                // Keep any tile types the editor cannot identify.
                result.AddRange(original.Where((tile, index) => tile != null && keys[index] == null));
                ReplaceGrid(grid, result);
            }
            catch (Exception exception) { Plugin.Log("G menu grid: " + exception); }
        }

        private static string TileId(MyGuiGridItem tile)
        {
            if (tile?.ItemDefinition is MyCubeBlockDefinition block)
            {
                var group = block.BlockVariantsGroup;
                return (group?.PrimaryGUIBlock == block && group.BlockGroups?.Length > 1 ? "group:" : "cube:") + block.Id;
            }
            if (tile?.UserData is MyGuiScreenToolbarConfigBase.GridItemUserData data &&
                data.ItemData?.Invoke() is MyObjectBuilder_ToolbarItemDefinition toolbarItem)
                return "item:" + toolbarItem.DefinitionId;
            return null;
        }

        private static void FindAdditionalTiles(MyGuiScreenToolbarConfigBase screen, MyGuiControlGrid grid,
            HashSet<string> requested, Dictionary<string, MyGuiGridItem> available)
        {
            var original = grid.Items.ToArray();
            try
            {
                grid.Clear();
                grid.AddRows(1);
                var itemIds = new HashSet<string>();
                foreach (var key in requested)
                {
                    int separator = key.IndexOf(':');
                    if (separator < 0 || !MyDefinitionId.TryParse(key.Substring(separator + 1), out var id))
                        continue;
                    var kind = key.Substring(0, separator);
                    if (kind == "item")
                    {
                        itemIds.Add(id.ToString().Replace("MyObjectBuilder_", string.Empty));
                        continue;
                    }
                    if ((kind != "cube" && kind != "group") ||
                        !MyDefinitionManager.Static.TryGetDefinition<MyCubeBlockDefinition>(id, out var block) ||
                        !block.Public || !block.Enabled || !_isResearched(screen, block))
                        continue;

                    var position = Vector2I.Zero;
                    grid.SetItemAt(0, null);
                    if (kind == "group")
                    {
                        var group = MyDefinitionManager.Static.GetDefinitionGroup(block.BlockPairName);
                        if (group != null)
                            _addGroup(screen, grid, group, position);
                    }
                    else
                        _addBlock(screen, grid, block, position, true, null, null);
                    var tile = grid.TryGetItemAt(position.Y, position.X);
                    if (tile != null)
                        available[key] = tile;
                }
                if (itemIds.Count != 0)
                {
                    grid.Clear();
                    var condition = new MySearchByCategoryCondition
                    {
                        SelectedCategories = new List<MyGuiBlockCategoryDefinition>
                        {
                            new MyGuiBlockCategoryDefinition { ItemIds = itemIds }
                        }
                    };
                    _addCharacterItems(screen, condition);
                    _addSeeds(screen, condition);
                    foreach (var tile in grid.Items)
                    {
                        var key = TileId(tile);
                        if (key != null && requested.Contains(key))
                            available[key] = tile;
                    }
                }
            }
            finally { ReplaceGrid(grid, original); }
        }

        private static void ReplaceGrid(MyGuiControlGrid grid, IList<MyGuiGridItem> layout)
        {
            var selected = grid.SelectedItem;
            grid.Clear();
            grid.AddRows(Math.Max(1, (layout.Count + grid.ColumnsCount - 1) / grid.ColumnsCount));
            for (int i = 0; i < layout.Count; i++)
                if (layout[i] != null)
                    grid.SetItemAt(i, layout[i]);
            var newIndex = selected == null ? -1 : layout.IndexOf(selected);
            grid.SelectedIndex = newIndex < 0 ? 0 : newIndex;
        }

        private static string SnapshotName(string id)
        {
            using (var sha = SHA256.Create())
                return BitConverter.ToString(sha.ComputeHash(Encoding.UTF8.GetBytes(id))).Replace("-", "").ToLowerInvariant() + ".xml";
        }

        private static XElement ReadEdits()
        {
            var path = Path.Combine(Storage, "layout.xml");
            if (!File.Exists(path))
                return null;
            using (var stream = new FileStream(path, FileMode.Open, FileAccess.Read, FileShare.ReadWrite | FileShare.Delete))
            using (var reader = XmlReader.Create(stream, new XmlReaderSettings { DtdProcessing = DtdProcessing.Prohibit, MaxCharactersInDocument = 8_000_000 }))
            {
                var root = XElement.Load(reader);
                return root.Name == "SentisGMenu" && (string)root.Attribute("version") == "1" ? root : null;
            }
        }

        private static void WriteSnapshot(string name, XElement root)
        {
            Directory.CreateDirectory(Storage);
            var path = Path.Combine(Storage, name);
            var xml = root.ToString();
            if (File.Exists(path) && File.ReadAllText(path) == xml)
                return;
            var temporary = path + "." + Guid.NewGuid().ToString("N") + ".tmp";
            try
            {
                File.WriteAllText(temporary, xml);
                if (File.Exists(path))
                    File.Replace(temporary, path, null);
                else
                    File.Move(temporary, path);
            }
            finally
            {
                if (File.Exists(temporary))
                    File.Delete(temporary);
            }
        }
    }
}