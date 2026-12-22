// Regression guard: an imported GIF or BMP keeps its Mime Type (issue #240).
//
// Windows BC 27.5 and 28.5 report image/gif and image/bmp. BC 27 and 28 take the type from
// System.Drawing's Image.RawFormat, which DrawingStub reported as PNG for both. The length
// check guards the stored bytes: DrawingStub keeps the file's bytes, as BC 29 on Linux does.
// The bytes Windows stores on 27 and 28 have not been measured.
codeunit 70093 "BC Linux Gif Bmp Media"
{
    Subtype = Test;
    TestPermissions = Disabled;

    var
        Assert: Codeunit "Library Assert";
        GifBase64: Label 'R0lGODlhAQABAIAAAP8AAAAAACH5BAAAAAAALAAAAAABAAEAAAICRAEAOw==', Locked = true;
        BmpBase64: Label 'Qk1GAAAAAAAAADYAAAAoAAAAAgAAAAIAAAABABgAAAAAABAAAAATCwAAEwsAAAAAAAAAAAAAAAD/AAD/AAAAAP8AAP8AAA==', Locked = true;

    [Test]
    procedure GifKeepsMimeTypeAndLength()
    begin
        Check(GifBase64, 'gif', 'image/gif', 43, 1);
    end;

    [Test]
    procedure BmpKeepsMimeTypeAndLength()
    begin
        Check(BmpBase64, 'bmp', 'image/bmp', 70, 2);
    end;

    local procedure Check(Content: Text; Extension: Text; MimeType: Text; Length: Integer; Side: Integer)
    var
        Row: Record "BC Linux Jpeg Media Row";
        TenantMedia: Record "Tenant Media";
        Base64: Codeunit "Base64 Convert";
        Source: Codeunit "Temp Blob";
        Exported: Codeunit "Temp Blob";
        SourceOut: OutStream;
        SourceIn: InStream;
        ExportOut: OutStream;
    begin
        Source.CreateOutStream(SourceOut);
        Base64.FromBase64(Content, SourceOut);
        Source.CreateInStream(SourceIn);
        Row.DeleteAll();
        Row.Id := 1;
        Row.Picture.ImportStream(SourceIn, Extension);
        Row.Insert();
        TenantMedia.Get(Row.Picture.MediaId());
        Exported.CreateOutStream(ExportOut);
        Row.Picture.ExportStream(ExportOut);
        Assert.AreEqual(MimeType, TenantMedia."Mime Type", 'Mime Type');
        Assert.AreEqual(Length, Exported.Length(), 'length of the exported picture');
        Assert.AreEqual(Side, TenantMedia.Width, 'Width');
        Assert.AreEqual(Side, TenantMedia.Height, 'Height');
    end;
}
