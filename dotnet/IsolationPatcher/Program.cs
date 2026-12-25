using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using System.Runtime.Loader;
using System.Security.Cryptography;
using System.Text;
using System.Text.Json;
using Mono.Cecil;
using Mono.Cecil.Cil;

static class Program
{
    const string StampNamespace = "LbolIsolationGuard";
    const string StampVersion = "lbol-bench-isolation/v1";
    const string GuardDllName = "LbolIsolationGuard.dll";

    static int Main(string[] args)
    {
        if (args.Length >= 3 && args[0] == "--make-sys-sav")
        {
            string outPath = Path.GetFullPath(args[1]);
            string runtimeRoot = Path.GetFullPath(args[2]);
            string locale = "ZhHans";
            string steamDir = "";
            for (int i = 3; i < args.Length; i++)
            {
                if (args[i] == "--locale" && i + 1 < args.Length) locale = args[++i];
                else if (args[i] == "--steam-dir" && i + 1 < args.Length) steamDir = args[++i];
            }
            EnsureNotInsideSteamDir(outPath, steamDir);
            MakeSysSav(outPath, runtimeRoot, locale);
            return 0;
        }
        if (args.Length < 1)
        {
            Console.Error.WriteLine("Usage: IsolationPatcher <RuntimeRoot> [--steam-dir <SteamDir>] [--locale <ZhHans|En|Ja|ZhHant>]");
            Console.Error.WriteLine("       IsolationPatcher --make-sys-sav <outPath> <RuntimeRoot> [--locale ZhHans] [--steam-dir <SteamDir>]");
            return 2;
        }

        string root = Path.GetFullPath(args[0]).TrimEnd('\\', '/');
        string steamGuard = "";
        string defaultLocale = "ZhHans";
        for (int i = 1; i < args.Length; i++)
        {
            if (args[i] == "--steam-dir" && i + 1 < args.Length) steamGuard = args[++i];
            else if (args[i] == "--locale" && i + 1 < args.Length) defaultLocale = args[++i];
        }

        ValidateRuntimeRoot(root, steamGuard);

        string managed = Path.Combine(root, "LBoL_Data", "Managed");
        string guardSrc = Path.Combine(AppContext.BaseDirectory, GuardDllName);
        if (!File.Exists(guardSrc))
            throw new FileNotFoundException($"Missing {GuardDllName} next to IsolationPatcher", guardSrc);
        string guardDst = Path.Combine(managed, GuardDllName);
        if (!File.Exists(guardDst) || !SHA256.HashData(File.ReadAllBytes(guardSrc)).SequenceEqual(SHA256.HashData(File.ReadAllBytes(guardDst))))
        {
            File.Copy(guardSrc, guardDst, overwrite: true);
        }

        string corePath = Path.Combine(managed, "LBoL.Core.dll");
        string presPath = Path.Combine(managed, "LBoL.Presentation.dll");

        PatchAssembly(corePath, managed, guardDst, isCore: true, defaultLocale);
        PatchAssembly(presPath, managed, guardDst, isCore: false, defaultLocale);

        var manifest = new Dictionary<string, object>
        {
            ["schema"] = StampVersion,
            ["runtimeRoot"] = root,
            ["patchedUtc"] = DateTime.UtcNow.ToString("o"),
            ["combatMethodsChanged"] = false,
            ["files"] = new Dictionary<string, object>
            {
                [$"LBoL_Data/Managed/{GuardDllName}"] = FileInfoMap(guardDst),
                ["LBoL_Data/Managed/LBoL.Core.dll"] = FileInfoMap(corePath),
                ["LBoL_Data/Managed/LBoL.Presentation.dll"] = FileInfoMap(presPath),
            }
        };
        string manifestPath = Path.Combine(root, "native-io-patch-manifest.json");
        File.WriteAllText(manifestPath, JsonSerializer.Serialize(manifest, new JsonSerializerOptions { WriteIndented = true }), new UTF8Encoding(false));
        Console.WriteLine("PATCH_OK: " + manifestPath);
        return 0;
    }

    static void EnsureNotInsideSteamDir(string path, string steamDir)
    {
        string norm = Path.GetFullPath(path);
        if (!string.IsNullOrWhiteSpace(steamDir))
        {
            string sNorm = Path.GetFullPath(steamDir).TrimEnd('\\', '/') + Path.DirectorySeparatorChar;
            if (norm.StartsWith(sNorm, StringComparison.OrdinalIgnoreCase) || string.Equals(norm.TrimEnd('\\', '/'), sNorm.TrimEnd('\\', '/'), StringComparison.OrdinalIgnoreCase))
                throw new InvalidOperationException("REFUSED: path is inside Steam game directory: " + norm);
        }
        if (norm.IndexOf(@"\steamapps\common\LBoL", StringComparison.OrdinalIgnoreCase) >= 0
            || norm.IndexOf("/steamapps/common/LBoL", StringComparison.OrdinalIgnoreCase) >= 0)
        {
            throw new InvalidOperationException("REFUSED: path appears to be inside Steam LBoL install: " + norm);
        }
    }

    static void ValidateRuntimeRoot(string root, string steamDir)
    {
        EnsureNotInsideSteamDir(root, steamDir);
        CheckNoReparse(root);
        string managed = Path.Combine(root, "LBoL_Data", "Managed");
        CheckNoReparse(managed);
        if (!Directory.Exists(managed))
            throw new DirectoryNotFoundException("Missing Managed directory: " + managed);

        string markerPath = Path.Combine(root, "analysis-runtime.json");
        if (!File.Exists(markerPath))
            throw new InvalidOperationException("REFUSED: missing analysis-runtime.json in " + root);
        using var doc = JsonDocument.Parse(File.ReadAllText(markerPath, Encoding.UTF8));
        if (!doc.RootElement.TryGetProperty("complete", out var complete) || !complete.GetBoolean())
            throw new InvalidOperationException("REFUSED: analysis-runtime.json complete != true");
        if (doc.RootElement.TryGetProperty("linksUsed", out var links) && links.GetBoolean())
            throw new InvalidOperationException("REFUSED: analysis-runtime.json linksUsed == true");
    }

    static void CheckNoReparse(string path)
    {
        for (string p = path; !string.IsNullOrEmpty(p); p = Path.GetDirectoryName(p))
        {
            if ((Directory.Exists(p) || File.Exists(p))
                && (File.GetAttributes(p) & FileAttributes.ReparsePoint) != 0)
                throw new InvalidOperationException("REFUSED: reparse point detected: " + p);
        }
    }

    static Dictionary<string, object> FileInfoMap(string path)
    {
        var bytes = File.ReadAllBytes(path);
        var sha = Convert.ToHexString(SHA256.HashData(bytes)).ToLowerInvariant();
        return new Dictionary<string, object>
        {
            ["size"] = bytes.Length,
            ["sha256"] = sha
        };
    }

    static void PatchAssembly(string dllPath, string managedDir, string guardPath, bool isCore, string defaultLocale)
    {
        var resolver = new DefaultAssemblyResolver();
        resolver.AddSearchDirectory(managedDir);
        var readerParams = new ReaderParameters { AssemblyResolver = resolver, ReadWrite = false, InMemory = true };

        using (var guardAsm = AssemblyDefinition.ReadAssembly(guardPath, new ReaderParameters { AssemblyResolver = resolver, InMemory = true }))
        using (var asm = AssemblyDefinition.ReadAssembly(dllPath, readerParams))
        {
            var guardType = guardAsm.MainModule.Types.Single(t => t.FullName == "LbolIsolationGuard.IsolationGuard");
            var resolveSaveMethod = guardType.Methods.Single(m => m.Name == "ResolveSaveRoot" && m.Parameters.Count == 0);
            var checkNameMethod = guardType.Methods.Single(m => m.Name == "CheckSaveFileName" && m.Parameters.Count == 1);
            var module = asm.MainModule;

            if (isCore)
            {
                PatchCore(module, resolveSaveMethod, defaultLocale);
                Stamp(module, "IsolationStamp");
            }
            else
            {
                PatchPresentation(module, checkNameMethod);
                Stamp(module, "PresentationIsolationStamp");
            }

            asm.Write(dllPath + ".patched.tmp");
        }
        File.Move(dllPath + ".patched.tmp", dllPath, overwrite: true);
        Console.WriteLine($"PATCHED: {dllPath} (isCore={isCore})");
    }

    static void PatchCore(ModuleDefinition module, MethodDefinition resolveSaveMethod, string defaultLocale)
    {
        var steam = module.Types.Single(t => t.FullName == "LBoL.Core.PlatformHandlers.SteamPlatformHandler");

        // 1. Redirect save folder directly to isolated per-worker path
        var getter = steam.Methods.Single(m => m.Name == "GetSaveDataFolder" && m.Parameters.Count == 0);
        getter.Body = new MethodBody(getter);
        var gIl = getter.Body.GetILProcessor();
        gIl.Append(gIl.Create(OpCodes.Call, module.ImportReference(resolveSaveMethod)));
        gIl.Append(gIl.Create(OpCodes.Ret));

        // 2. Init() validates isolation env without touching Steam client APIs
        var init = steam.Methods.Single(m => m.Name == "Init" && m.Parameters.Count == 0);
        init.Body = new MethodBody(init);
        var iIl = init.Body.GetILProcessor();
        iIl.Append(iIl.Create(OpCodes.Call, module.ImportReference(resolveSaveMethod)));
        iIl.Append(iIl.Create(OpCodes.Pop));
        iIl.Append(iIl.Create(OpCodes.Ldc_I4_1));
        iIl.Append(iIl.Create(OpCodes.Ret));

        // 3. No-op Steam callbacks / achievements / presence / lifecycle
        foreach (var name in new[] { "SetAchievement", "ClearAchievement", "SetMainMenuInfo", "SetGameRunInfo", "Update", "Shutdown" })
        {
            var m = steam.Methods.Single(x => x.Name == name);
            m.Body = new MethodBody(m);
            m.Body.GetILProcessor().Append(Instruction.Create(OpCodes.Ret));
        }

        // 4. Pin default locale (defaults to ZhHans)
        var locale = steam.Methods.Single(m => m.Name == "GetDefaultLocale" && m.Parameters.Count == 0);
        var localeType = module.Types.Single(t => t.FullName == "LBoL.Core.Locale");
        var locField = localeType.Fields.FirstOrDefault(f => f.Name == defaultLocale)
                       ?? localeType.Fields.Single(f => f.Name == "ZhHans");
        int locVal = Convert.ToInt32(locField.Constant);
        locale.Body = new MethodBody(locale);
        var lIl = locale.Body.GetILProcessor();
        lIl.Append(lIl.Create(OpCodes.Ldc_I4, locVal));
        lIl.Append(lIl.Create(OpCodes.Ret));

        // 5. Disable gamepad keyboard prompt
        var kb = steam.Methods.FirstOrDefault(m => m.Name == "TryShowGamepadTextInput");
        if (kb != null)
        {
            kb.Body = new MethodBody(kb);
            var kIl = kb.Body.GetILProcessor();
            kIl.Append(kIl.Create(OpCodes.Ldc_I4_0));
            kIl.Append(kIl.Create(OpCodes.Ret));
        }
    }

    static IEnumerable<TypeDefinition> AllTypes(IEnumerable<TypeDefinition> types)
    {
        foreach (var t in types)
        {
            yield return t;
            foreach (var n in AllTypes(t.NestedTypes))
                yield return n;
        }
    }

    static void PatchPresentation(ModuleDefinition module, MethodDefinition checkNameMethod)
    {
        var master = module.Types.Single(t => t.FullName == "LBoL.Presentation.GameMaster");
        var checkRef = module.ImportReference(checkNameMethod);

        foreach (var name in new[] { "WriteSaveData", "DeleteSaveData", "TryDeleteSaveData" })
        {
            var m = master.Methods.Single(x => x.Name == name);
            if (!m.IsStatic)
                throw new InvalidOperationException($"Expected static method {name}");
            if (m.Body.Instructions.Any(i => i.Operand is MethodReference r && r.Name == "CheckSaveFileName"))
                continue;
            var il = m.Body.GetILProcessor();
            var first = m.Body.Instructions[0];
            il.InsertBefore(first, il.Create(OpCodes.Ldarg_0));
            il.InsertBefore(first, il.Create(OpCodes.Call, checkRef));
        }

        // Neuter PlayerPrefs writes so registry settings are never mutated
        int replaced = 0;
        var blocked = new HashSet<string> { "SetInt", "SetFloat", "SetString", "DeleteKey", "DeleteAll", "Save" };
        foreach (var m in AllTypes(module.Types).SelectMany(t => t.Methods).Where(m => m.HasBody))
        {
            foreach (var ins in m.Body.Instructions.ToArray())
            {
                if (!(ins.Operand is MethodReference r)
                    || r.DeclaringType.FullName != "UnityEngine.PlayerPrefs"
                    || !blocked.Contains(r.Name))
                    continue;
                if (r.ReturnType.MetadataType != MetadataType.Void)
                    throw new InvalidOperationException("Unexpected PlayerPrefs write signature: " + r.FullName);

                var il = m.Body.GetILProcessor();
                int pops = r.Parameters.Count + (r.HasThis ? 1 : 0);
                ins.OpCode = pops > 0 ? OpCodes.Pop : OpCodes.Nop;
                ins.Operand = null;
                var cursor = ins;
                for (int i = 1; i < pops; i++)
                {
                    var pop = il.Create(OpCodes.Pop);
                    il.InsertAfter(cursor, pop);
                    cursor = pop;
                }
                replaced++;
            }
        }
        Console.WriteLine($"PlayerPrefs write calls neutered: {replaced}");
    }

    static void Stamp(ModuleDefinition module, string name)
    {
        string full = StampNamespace + "." + name;
        if (module.Types.Any(t => t.FullName == full))
            return;
        var t = new TypeDefinition(
            StampNamespace,
            name,
            TypeAttributes.Public | TypeAttributes.Abstract | TypeAttributes.Sealed,
            module.TypeSystem.Object);
        t.Fields.Add(new FieldDefinition(
            "Version",
            FieldAttributes.Public | FieldAttributes.Static | FieldAttributes.Literal | FieldAttributes.HasDefault,
            module.TypeSystem.String)
        {
            Constant = StampVersion
        });
        module.Types.Add(t);
    }

    static void MakeSysSav(string outPath, string runtimeRoot, string locale)
    {
        string managed = Path.Combine(runtimeRoot, "LBoL_Data", "Managed");
        AssemblyLoadContext.Default.Resolving += (ctx, asmName) =>
        {
            string candidate = Path.Combine(managed, asmName.Name + ".dll");
            return File.Exists(candidate) ? ctx.LoadFromAssemblyPath(candidate) : null;
        };
        try
        {
            var core = AssemblyLoadContext.Default.LoadFromAssemblyPath(Path.Combine(managed, "LBoL.Core.dll"));
            var sysType = core.GetType("LBoL.Core.SaveData.SysSaveData", throwOnError: true);
            var helperType = core.GetType("LBoL.Core.SaveData.SaveDataHelper", throwOnError: true);
            var sys = Activator.CreateInstance(sysType);
            sysType.GetField("Locale")?.SetValue(sys, locale);
            sysType.GetField("SaveIndex")?.SetValue(sys, null);
            var ser = helperType.GetMethod("SerializeSys", new[] { sysType, typeof(bool) });
            var bytes = (byte[])ser.Invoke(null, new[] { sys, true });
            Directory.CreateDirectory(Path.GetDirectoryName(outPath)!);
            File.WriteAllBytes(outPath, bytes);
            Console.WriteLine($"SYS_SAV_OK (compressed): {outPath} ({bytes.Length} bytes)");
        }
        catch (Exception ex)
        {
            Console.Error.WriteLine("SYS_SAV_FALLBACK (plain UTF-8 YAML): " + ex.GetBaseException().Message);
            Directory.CreateDirectory(Path.GetDirectoryName(outPath)!);
            File.WriteAllText(outPath, $"Locale: {locale}\n", new UTF8Encoding(false));
            Console.WriteLine($"SYS_SAV_OK (plain yaml): {outPath}");
        }
    }
}
