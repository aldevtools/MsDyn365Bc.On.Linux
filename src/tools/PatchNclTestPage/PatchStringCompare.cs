using Mono.Cecil;
using Mono.Cecil.Cil;
using System;
using System.IO;
using System.Linq;

/// <summary>
/// Temporary table sort order (issue #222). CollationAwareStringComparer.Compare(CompareInfo,
/// CompareOptions, string, string) is the one place temporary tables and their filters compare
/// Code and Text keys. Its call to CompareInfo.Compare(ReadOnlySpan, ReadOnlySpan, CompareOptions)
/// is rewritten in place to BcLinuxStringCompare.CollationCompare, which gives the hyphen and the
/// apostrophe the weight NLS gives them on Windows, and compares Æ, æ, ß, Œ and œ as the two letters
/// NLS expands them to (issue #239). The CompareInfo.GetHashCode(ReadOnlySpan, CompareOptions) call
/// in CollationAwareStringComparer.GetHashCode(string) is rewritten to
/// BcLinuxStringCompare.CollationHashCode the same way, so values that now compare equal (Ærø and
/// AErø) also hash equal in a temporary table's unique index. Session-culture Text comparison
/// (NavStringValue.CompareTo) is not touched: it was not measured against Windows.
///
/// Idempotent. Exits with an error when the call is not found, because a BC update has then moved
/// the code and the fix would stop working without a sign.
/// </summary>
static class PatchStringCompare
{
    const string Helper = "CollationCompare";
    const string HashHelper = "BcLinuxStringCompare_CollationHashCode";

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

            var type = module.GetTypes().FirstOrDefault(t => t.FullName == "Microsoft.Dynamics.Nav.Runtime.CollationAwareStringComparer");
            var method = type?.Methods.FirstOrDefault(m => m.Name == "Compare" && m.IsStatic && m.HasBody && m.Parameters.Count == 4);
            if (method == null)
            {
                Console.WriteLine("ERROR: CollationAwareStringComparer.Compare(CompareInfo, CompareOptions, string, string) not found; the sort order fix cannot be applied");
                return 1;
            }

            int rewritten = 0, already = 0;
            foreach (var ins in method.Body.Instructions)
            {
                if (ins.Operand is not MethodReference mr) continue;
                if (mr.Name == Helper && mr.DeclaringType?.FullName == HelperCloner.HolderType) { already++; continue; }
                if (ins.OpCode.Code != Code.Callvirt && ins.OpCode.Code != Code.Call) continue;
                if (mr.Name != "Compare" || mr.DeclaringType?.FullName != "System.Globalization.CompareInfo"
                    || mr.Parameters.Count != 3
                    || !mr.Parameters[0].ParameterType.FullName.StartsWith("System.ReadOnlySpan`1", StringComparison.Ordinal)
                    || mr.Parameters[2].ParameterType.FullName != "System.Globalization.CompareOptions") continue;
                ins.OpCode = OpCodes.Call;
                ins.Operand = HelperCloner.Clone(module, "BcLinuxStringCompare", Helper);
                rewritten++;
            }

            Console.WriteLine($"Rewrote {rewritten} collation comparison(s) in CollationAwareStringComparer in {Path.GetFileName(inputPath)} (already patched: {already})");
            if (rewritten + already != 1)
            {
                Console.WriteLine($"ERROR: expected 1 CompareInfo.Compare call in CollationAwareStringComparer.Compare, found {rewritten + already}; BC moved the code and the fix is not applied");
                return 1;
            }

            // The hash must agree with the comparison (issue #239).
            var hashMethod = type!.Methods.FirstOrDefault(m => m.Name == "GetHashCode" && !m.IsStatic && m.HasBody
                && m.Parameters.Count == 1 && m.Parameters[0].ParameterType.FullName == "System.String");
            if (hashMethod == null)
            {
                Console.WriteLine("ERROR: CollationAwareStringComparer.GetHashCode(string) not found; the expansion fix cannot be applied");
                return 1;
            }
            int hashRewritten = 0, hashAlready = 0;
            foreach (var ins in hashMethod.Body.Instructions)
            {
                if (ins.Operand is not MethodReference mr) continue;
                if (mr.Name == HashHelper && mr.DeclaringType?.FullName == HelperCloner.HolderType) { hashAlready++; continue; }
                if (ins.OpCode.Code != Code.Callvirt && ins.OpCode.Code != Code.Call) continue;
                if (mr.Name != "GetHashCode" || mr.DeclaringType?.FullName != "System.Globalization.CompareInfo"
                    || mr.Parameters.Count != 2
                    || !mr.Parameters[0].ParameterType.FullName.StartsWith("System.ReadOnlySpan`1", StringComparison.Ordinal)
                    || mr.Parameters[1].ParameterType.FullName != "System.Globalization.CompareOptions") continue;
                HelperCloner.Clone(module, "BcLinuxStringCompare", Helper);
                var helper = HelperCloner.Holder(module).Methods.FirstOrDefault(m => m.Name == HashHelper);
                if (helper == null)
                {
                    Console.WriteLine($"ERROR: {HashHelper} was not copied into {Path.GetFileName(inputPath)}");
                    return 1;
                }
                ins.OpCode = OpCodes.Call;
                ins.Operand = helper;
                hashRewritten++;
            }
            Console.WriteLine($"Rewrote {hashRewritten} collation hash code(s) in CollationAwareStringComparer in {Path.GetFileName(inputPath)} (already patched: {hashAlready})");
            if (hashRewritten + hashAlready != 1)
            {
                Console.WriteLine($"ERROR: expected 1 CompareInfo.GetHashCode call in CollationAwareStringComparer.GetHashCode, found {hashRewritten + hashAlready}; BC moved the code and the fix is not applied");
                return 1;
            }
            rewritten += hashRewritten;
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
