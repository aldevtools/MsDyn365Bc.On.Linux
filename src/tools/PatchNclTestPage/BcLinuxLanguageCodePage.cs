using System;
using System.Globalization;

/// <summary>
/// The Windows Language table's Primary CodePage column (issue #223): TextInfo.OEMCodePage.
/// For the 44 cultures with no OEM code page of their own (Armenian, Georgian, Hindi, ...)
/// Windows BC 27.5 and 28.5 containers give 65001 and a BC 29 SaaS sandbox gives 1 (corpus
/// codeunit 92700, and the Windows BC 28.5 corpus run of 2026-12-01). ICU gives 1, so BC 27 and 28
/// need a different value. The BC version is the major version of the assembly this helper is
/// copied into (Nav.Ncl: 28.0.0.0 on BC 28). It used to be the .NET version, but BC 27 and 28
/// builds since 2026-11 run on .NET 10 as well (issue #254).
/// </summary>
internal static class BcLinuxLanguageCodePage
{
    public static int WindowsOemCodePage(TextInfo textInfo)
    {
        int codePage = textInfo.OEMCodePage;
        if (codePage == 1 && BcMajorVersion() < 29)
            return 65001;
        return codePage;
    }

    private static int BcMajorVersion()
    {
        Version v = System.Reflection.Assembly.GetExecutingAssembly().GetName().Version;
        return v == null ? 0 : v.Major;
    }
}
