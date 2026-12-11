// Regression guard for issues #165 and #268: the HttpClient approval prompt.
//
// A Sandbox tenant asks "Allow Always,Allow Once,Block Always,Block Once" before an app's
// first HttpClient request when the app has no setting row. A Windows sandbox container asks
// too (issue #268), so the tests answer it with a StrMenuHandler. Allow Once sends the request,
// and a request to a host that never resolves fails with the socket error.
//
// Before issue #268 the image answered the prompt itself (StartupHook Patch #43, now opt-in
// with BC_AUTO_ALLOW_HTTP=1). With the patch on, the handler never runs and both tests fail
// with "handlers were not executed". Before issue #165 the hub raised "Unhandled UI: StrMenu
// ..." or, inside a try scope, answered Get with false and a default response (status 200).
codeunit 70073 "BC Linux Http Approval"
{
    Subtype = Test;
    TestPermissions = Disabled;

    var
        LibraryAssert: Codeunit "Library Assert";
        PromptCalls: Integer;
        SocketErrorTxt: Label 'There was an error while executing the HTTP request. Make sure you are connecting to a valid endpoint.', Locked = true;
        PromptOptionsTxt: Label 'Allow Always,Allow Once,Block Always,Block Once', Locked = true;

    [Test]
    [HandlerFunctions('AllowOnceHandler')]
    procedure GetToUnresolvableHostFailsWithSocketError()
    var
        Client: HttpClient;
        Response: HttpResponseMessage;
        Ok: Boolean;
    begin
        PromptCalls := 0;
        ClearLastError();
        Ok := Client.Get('https://bc-linux.invalid/get', Response);
        LibraryAssert.AreEqual(1, PromptCalls, 'prompt calls');
        LibraryAssert.IsFalse(Ok, 'Get result');
        LibraryAssert.AreEqual(0, Response.HttpStatusCode(), 'status code');
        LibraryAssert.AreEqual(SocketErrorTxt, GetLastErrorText(), 'error text');
        LibraryAssert.AreEqual('HttpRequest:Socket', GetLastErrorCode(), 'error code');
    end;

    [Test]
    [HandlerFunctions('AllowOnceHandler')]
    procedure GetAsStatementRaisesSocketError()
    var
        Client: HttpClient;
        Response: HttpResponseMessage;
    begin
        asserterror Client.Get('https://bc-linux.invalid/statement', Response);
        LibraryAssert.AreEqual(SocketErrorTxt, GetLastErrorText(), 'error text');
        LibraryAssert.AreEqual('HttpRequest:Socket', GetLastErrorCode(), 'error code');
    end;

    [StrMenuHandler]
    procedure AllowOnceHandler(Options: Text[1024]; var Choice: Integer; Instruction: Text[1024])
    begin
        PromptCalls += 1;
        LibraryAssert.AreEqual(PromptOptionsTxt, Options, 'prompt options');
        Choice := 2; // Allow Once
    end;
}
