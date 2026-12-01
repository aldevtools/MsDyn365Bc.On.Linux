// Regression guard: a JPEG imported into a Media field stays a JPEG (issue #240).
//
// BC 27 and 28 take a Media's Mime Type from System.Drawing's Image.RawFormat and save the
// image in that format only when ImageCodecInfo.GetImageEncoders lists an encoder for it,
// and as PNG otherwise. DrawingStub reported every image as PNG and listed no encoders, so a
// JPEG was stored as a PNG: Mime Type image/png, other bytes, other length. Windows keeps
// image/jpeg and the file's length. BC 29 does not use System.Drawing for this.
//
// Codeunit 70091 runs on every version. Codeunit 70092 checks the JFIF header that GDI+
// writes, measured on Windows BC 27.5 and 29.0: density units 0 and density 1:1 come back as
// units 1 and density 0. It runs only on the 27 and 28 legs, because BC 29 on Linux stores
// the file unchanged.
//
// The image is an 8 x 8 baseline JPEG, 634 bytes, with a JFIF header of units 0, density 1:1.
table 70091 "BC Linux Jpeg Media Row"
{
    DataClassification = SystemMetadata;

    fields
    {
        field(1; Id; Integer) { }
        field(2; Picture; Media) { }
    }

    keys
    {
        key(PK; Id) { Clustered = true; }
    }
}

codeunit 70091 "BC Linux Jpeg Media"
{
    Subtype = Test;
    TestPermissions = Disabled;

    var
        Assert: Codeunit "Library Assert";
        JpegBase64: Label '/9j/4AAQSkZJRgABAQAAAQABAAD/2wBDAAMCAgMCAgMDAwMEAwMEBQgFBQQEBQoHBwYIDAoMDAsKCwsNDhIQDQ4RDgsLEBYQERMUFRUVDA8XGBYUGBIUFRT/2wBDAQMEBAUEBQkFBQkUDQsNFBQUFBQUFBQUFBQUFBQUFBQUFBQUFBQUFBQUFBQUFBQUFBQUFBQUFBQUFBQUFBQUFBT/wAARCAAIAAgDASIAAhEBAxEB/8QAHwAAAQUBAQEBAQEAAAAAAAAAAAECAwQFBgcICQoL/8QAtRAAAgEDAwIEAwUFBAQAAAF9AQIDAAQRBRIhMUEGE1FhByJxFDKBkaEII0KxwRVS0fAkM2JyggkKFhcYGRolJicoKSo0NTY3ODk6Q0RFRkdISUpTVFVWV1hZWmNkZWZnaGlqc3R1dnd4eXqDhIWGh4iJipKTlJWWl5iZmqKjpKWmp6ipqrKztLW2t7i5usLDxMXGx8jJytLT1NXW19jZ2uHi4+Tl5ufo6erx8vP09fb3+Pn6/8QAHwEAAwEBAQEBAQEBAQAAAAAAAAECAwQFBgcICQoL/8QAtREAAgECBAQDBAcFBAQAAQJ3AAECAxEEBSExBhJBUQdhcRMiMoEIFEKRobHBCSMzUvAVYnLRChYkNOEl8RcYGRomJygpKjU2Nzg5OkNERUZHSElKU1RVVldYWVpjZGVmZ2hpanN0dXZ3eHl6goOEhYaHiImKkpOUlZaXmJmaoqOkpaanqKmqsrO0tba3uLm6wsPExcbHyMnK0tPU1dbX2Nna4uPk5ebn6Onq8vP09fb3+Pn6/9oADAMBAAIRAxEAPwDwKiiivzI/uM//2Q==', Locked = true;

    [Test]
    procedure JpegKeepsMimeTypeAndLength()
    var
        TenantMedia: Record "Tenant Media";
        Exported: Codeunit "Temp Blob";
    begin
        ImportJpeg(TenantMedia, Exported);
        Assert.AreEqual('image/jpeg', TenantMedia."Mime Type", 'Mime Type of an imported JPEG');
        Assert.AreEqual(634, Exported.Length(), 'length of the exported JPEG');
        Assert.AreEqual(8, TenantMedia.Width, 'Width');
        Assert.AreEqual(8, TenantMedia.Height, 'Height');
    end;

    procedure ImportJpeg(var TenantMedia: Record "Tenant Media"; var Exported: Codeunit "Temp Blob")
    var
        Row: Record "BC Linux Jpeg Media Row";
        Base64: Codeunit "Base64 Convert";
        Source: Codeunit "Temp Blob";
        SourceOut: OutStream;
        SourceIn: InStream;
        ExportOut: OutStream;
    begin
        Source.CreateOutStream(SourceOut);
        Base64.FromBase64(JpegBase64, SourceOut);
        Source.CreateInStream(SourceIn);
        Row.DeleteAll();
        Row.Id := 1;
        Row.Picture.ImportStream(SourceIn, 'jpeg');
        Row.Insert();
        TenantMedia.Get(Row.Picture.MediaId());
        Exported.CreateOutStream(ExportOut);
        Row.Picture.ExportStream(ExportOut);
    end;
}

codeunit 70092 "BC Linux Jpeg Media Header"
{
    Subtype = Test;
    TestPermissions = Disabled;

    var
        Assert: Codeunit "Library Assert";

    [Test]
    procedure JfifDensityRewrittenAsWindows()
    var
        TenantMedia: Record "Tenant Media";
        Exported: Codeunit "Temp Blob";
        JpegMedia: Codeunit "BC Linux Jpeg Media";
        ExportIn: InStream;
        Value: Byte;
        Number: Integer;
        Index: Integer;
        Header: Text;
    begin
        JpegMedia.ImportJpeg(TenantMedia, Exported);
        Exported.CreateInStream(ExportIn);
        for Index := 0 to 17 do begin
            ExportIn.Read(Value);
            Number := Value;
            Header += Format(Number) + ' ';
        end;
        // Bytes 13 (units), 15 and 17 (low bytes of X and Y density) differ from the file.
        Assert.AreEqual('255 216 255 224 0 16 74 70 73 70 0 1 1 1 0 0 0 0 ', Header, 'JFIF header of the exported JPEG');
    end;
}
