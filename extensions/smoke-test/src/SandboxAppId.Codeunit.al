// Regression guard for issue #249: a sandbox tier runs sessions with application id FIN.
//
// On a Windows sandbox container the test client goes through the web client, which Microsoft's
// generic image sets to DefaultApplicationId=FIN. Environment Information.IsOnPrem() is
// "ApplicationIdentifier() = 'NAV'", so with the tier's default NAV a sandbox answered
// IsOnPrem() = true next to IsSaaS() = true, which no real environment does.
codeunit 70090 "BC Linux Sandbox App Id"
{
    Subtype = Test;
    TestPermissions = Disabled;

    var
        LibraryAssert: Codeunit "Library Assert";

    [Test]
    procedure SandboxSessionIsFinancials()
    begin
        LibraryAssert.AreEqual('FIN', ApplicationIdentifier(), 'ApplicationIdentifier() on a sandbox tier');
    end;
}
