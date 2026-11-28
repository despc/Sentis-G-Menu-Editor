using System;
using System.Linq;
using HarmonyLib;
using VRage.Plugins;
using VRage.Utils;

namespace SentisGMenuPulsar
{
    public sealed class Plugin : IPlugin
    {
        private const string PluginId = "SentisGMenuPulsar";
        private Harmony _harmony;

        public void Init(object gameInstance)
        {
            if (AppDomain.CurrentDomain.GetAssemblies().Any(assembly =>
                assembly.GetType("SentisClientOptimisation.GMenuEditorBridge", false) != null))
            {
                Log("Using the G-menu integration already loaded by SentisClientOptimisation.");
                return;
            }

            _harmony = new Harmony(PluginId);
            Patch(nameof(WeaponMenuLayout), WeaponMenuLayout.Patch);
            Patch(nameof(BuildCategoryLayout), BuildCategoryLayout.Patch);
            Patch(nameof(AllBlocksLayout), AllBlocksLayout.Patch);
            Patch(nameof(GMenuEditorBridge), GMenuEditorBridge.Patch);
        }

        private void Patch(string name, Action<Harmony> apply)
        {
            try { apply(_harmony); }
            catch (Exception exception) { Log(name + ": " + exception); }
        }

        public void Update() { }

        public void Dispose() => _harmony?.UnpatchAll(PluginId);

        internal static void Log(string message) => MyLog.Default?.WriteLine(PluginId + ": " + message);
    }
}