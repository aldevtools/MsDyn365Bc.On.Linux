// Regression guard: the "License Information" table has one row per line of the license text.
//
// BC builds the rows from the lines at the top of the license file. LicenseReader
// (BusinessCentral.Bcl.dll) joins those lines with Environment.NewLine, and
// LicenseInformationDataProvider (Nav.Ncl.dll) splits the result at Environment.NewLine.
// On Linux the patched Nav.Ncl split at CRLF while the license reader still joined with LF, so
// the whole text became one row of 1516 characters. "Text" is Text[250], and every read of the
// table, Count() included, failed with "The length of the string is 1516, ...".
//
// The messages name counts and line numbers only: the text of a license must not reach a log.
codeunit 70086 "BC Linux License Information"
{
    Subtype = Test;
    TestPermissions = Disabled;

    [Test]
    procedure OneRowPerLineOfTheLicenseText()
    var
        LicenseInformation: Record "License Information";
        LineFeed: Char;
        CarriageReturn: Char;
        ExpectedLineNo: Integer;
    begin
        LineFeed := 10;
        CarriageReturn := 13;
        if LicenseInformation.Count() < 2 then
            Error('expected one row per line, got %1 row(s)', LicenseInformation.Count());
        LicenseInformation.FindSet();
        repeat
            ExpectedLineNo += 1;
            if LicenseInformation."Line No." <> ExpectedLineNo then
                Error('row %1 has Line No. %2', ExpectedLineNo, LicenseInformation."Line No.");
            if (StrPos(LicenseInformation.Text, Format(LineFeed)) > 0) or (StrPos(LicenseInformation.Text, Format(CarriageReturn)) > 0) then
                Error('row %1 holds a line break', ExpectedLineNo);
        until LicenseInformation.Next() = 0;
    end;

    [Test]
    procedure FilterOnTextIsReadable()
    var
        LicenseInformation: Record "License Information";
    begin
        LicenseInformation.SetFilter(Text, 'NOSUCHLICENSELINE*');
        if not LicenseInformation.IsEmpty() then
            Error('the filter matched %1 row(s)', LicenseInformation.Count());
    end;
}
