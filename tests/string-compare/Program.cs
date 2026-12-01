using System.Globalization;

// Temporary table key comparison (issues #222 and #239).
//
// Each case is the sign NLS gives for en-US. On Windows the program checks that NLS really gives
// it (the project sets System.Globalization.UseNls), so the table is Windows data, not a guess.
// On Linux it checks that BcLinuxStringCompare, running on ICU, gives the same sign, and that two
// values it calls equal also get the same hash code.
//
// The options are the two a SQL Server collation without _KS/_WS gives BC: case-sensitive
// (IgnoreKanaType | IgnoreWidth) and case-insensitive (the same plus IgnoreCase).
const CompareOptions CS = CompareOptions.IgnoreKanaType | CompareOptions.IgnoreWidth;
const CompareOptions CI = CS | CompareOptions.IgnoreCase;

var cases = new (string Left, string Right, CompareOptions Options, int Expected)[]
{
    // Expansions (issue #239): NLS compares these letters as two letters, with no difference left.
    ("Ærø", "AErø", CI, 0),
    ("Ærø", "AErø", CS, 0),
    ("ærø", "aerø", CS, 0),
    ("Ærø", "Aerø", CI, 0),
    ("Straße", "Strasse", CI, 0),
    ("Straße", "Strasse", CS, 0),
    ("STRAßE", "STRASSE", CI, 0),
    ("Œuvre", "OEuvre", CI, 0),
    ("Œuvre", "OEuvre", CS, 0),
    ("œuvre", "oeuvre", CS, 0),
    ("Straße", "Strassf", CI, -1),
    ("Straße", "Strasd", CI, 1),
    ("Æb", "AEa", CI, 1),
    ("Æa", "AEb", CI, -1),
    ("Ærø", "Aerø", CS, 1),
    ("Æ-B", "AEB", CI, 1),
    ("Æ.B", "AEB", CI, -1),

    // Punctuation (issue #222), unchanged by #239.
    ("A-B", "AB", CI, 1),
    ("A.B", "AB", CI, -1),
    ("TTS-A", "TTSA", CI, 1),
    ("_B", "!B", CI, 1),
    ("$B", "!B", CI, 1),
    ("~B", "_B", CI, 1),
    ("+B", "~B", CI, 1),

    // Plain letters: no change.
    ("abc", "abd", CI, -1),
    ("ABC", "abc", CI, 0),
};

var compareInfo = CultureInfo.GetCultureInfo("en-US").CompareInfo;
bool windows = OperatingSystem.IsWindows();
int failed = 0;
foreach (var (left, right, options, expected) in cases)
{
    int actual = Math.Sign(windows
        ? compareInfo.Compare(left, right, options)
        : BcLinuxStringCompare.CollationCompare(compareInfo, left, right, options));
    if (actual != expected)
    {
        Console.Error.WriteLine($"{left} vs {right} ({options}): expected {expected}, got {actual}");
        failed++;
        continue;
    }
    if (!windows)
    {
        int reverse = Math.Sign(BcLinuxStringCompare.CollationCompare(compareInfo, right, left, options));
        if (reverse != -expected)
        {
            Console.Error.WriteLine($"{right} vs {left} ({options}): expected {-expected}, got {reverse}");
            failed++;
            continue;
        }
        if (expected == 0
            && BcLinuxStringCompare.CollationHashCode(compareInfo, left, options)
               != BcLinuxStringCompare.CollationHashCode(compareInfo, right, options))
        {
            Console.Error.WriteLine($"{left} and {right} ({options}) compare equal but hash differently");
            failed++;
        }
    }
}
Console.WriteLine($"{(windows ? "NLS" : "BcLinuxStringCompare on ICU")}: {cases.Length} cases, {cases.Length - failed} passed, {failed} failed");
return failed == 0 ? 0 : 1;
