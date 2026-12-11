using Mono.Cecil;
using Mono.Cecil.Cil;
using System;
using System.IO;
using System.Linq;

/// <summary>
/// The TimeZoneInfo.TryFindSystemTimeZoneById call in NavSession.GetPersonalization (Nav.Ncl.dll)
/// becomes BcLinuxTimeZoneLookup.TryFindSystemTimeZoneById (BcLinuxTimeZones.cs): a zone with DST
/// rules comes back as a fixed-offset custom zone with the same id. GetPersonalization loads the
/// user's stored time zone id on every sign-in, for every client, and stores the zone through an
/// inlined UserSettings setter that Patch #24 cannot hook; a DST zone then fails to deserialize
/// (InvalidTimeZoneException in NSService.OpenConnection). It is the only call of that method in
/// Nav.Ncl.dll and Nav.Types.dll on BC 28 and 29.
///
/// This is a Linux serialization fix, not Windows text emulation, so the entrypoint runs it
/// whatever BC_WINDOWS_TEXT says. Same signature, so the call is swapped in place.
///
/// Idempotent. Exits with an error when the call is not found, because a BC update has then moved
/// the code and the second sign-in would fail again without a sign in the boot log.
/// </summary>
static class PatchTimeZoneLookup
{
    public static int Run(string inputPath, string outputPath)
    {
        if (!File.Exists(inputPath))
        {
            Console.WriteLine($"ERROR: {inputPath} not found");
            return 1;
        }
        try
        {
            var resolver = new DefaultAssemblyResolver();
            resolver.AddSearchDirectory(Path.GetDirectoryName(Path.GetFullPath(inputPath)) ?? ".");
            using var assembly = AssemblyDefinition.ReadAssembly(inputPath,
                new ReaderParameters { AssemblyResolver = resolver, ReadWrite = inputPath == outputPath });
            var module = assembly.MainModule;

            var method = module.GetType("Microsoft.Dynamics.Nav.Runtime.NavSession")?.Methods
                .FirstOrDefault(m => m.Name == "GetPersonalization" && m.HasBody);
            if (method == null)
            {
                Console.WriteLine("ERROR: NavSession.GetPersonalization not found; the time zone lookup fix cannot be applied");
                return 1;
            }

            int rewritten = 0, already = 0;
            MethodDefinition? helper = null;
            foreach (var ins in method.Body.Instructions)
            {
                if (ins.OpCode.Code != Code.Call || ins.Operand is not MethodReference mr || mr.Name != "TryFindSystemTimeZoneById") continue;
                if (mr.DeclaringType?.FullName == HelperCloner.HolderType) { already++; continue; }
                if (mr.DeclaringType?.FullName != "System.TimeZoneInfo") continue;
                helper ??= HelperCloner.Clone(module, "BcLinuxTimeZoneLookup", "TryFindSystemTimeZoneById");
                ins.Operand = helper;
                rewritten++;
            }

            Console.WriteLine($"Routed {rewritten} TryFindSystemTimeZoneById call(s) in NavSession.GetPersonalization through the time zone lookup fix in {Path.GetFileName(inputPath)} (already patched: {already})");
            if (rewritten + already == 0)
            {
                Console.WriteLine("ERROR: TryFindSystemTimeZoneById not found in NavSession.GetPersonalization; BC moved the code and the time zone lookup fix is not applied");
                return 1;
            }
            if (rewritten == 0) return 0;
            if (inputPath == outputPath) assembly.Write(); else assembly.Write(outputPath);
            return 0;
        }
        catch (Exception ex)
        {
            Console.WriteLine($"ERROR: {ex.GetType().Name}: {ex.Message}");
            return 1;
        }
    }
}
