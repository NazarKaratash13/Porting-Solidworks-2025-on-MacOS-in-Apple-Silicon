/* What SOLIDWORKS does thousands of times while it opens a document: decode PNG icons with GDI+
 * and compare or change the case of names for a named locale. Times both, and checks what
 * windowscodecs-component-cache.patch and kernelbase-last-locale.patch must not change.
 *
 *   x86_64-w64-mingw32-gcc -O2 -municode -o open_speed_fixture.exe open_speed_fixture.c -lgdiplus -lole32 -luuid
 *   wine open_speed_fixture.exe icon.png [images, default 1000]
 *
 * Run it on a throwaway prefix: it registers one image decoder and removes it again.
 * "pixels" must be the same with and without the patches. Exit code 0 means every check passed.
 */
#define COBJMACROS
#include <windows.h>
#include <objbase.h>
#include <wincodec.h>
#include <stdio.h>
#include <stdlib.h>

typedef struct { UINT32 version; void *callback; BOOL no_thread, no_codecs; } STARTUP_INPUT;
int WINAPI GdiplusStartup( ULONG_PTR *token, const STARTUP_INPUT *input, void *output );
int WINAPI GdipCreateBitmapFromStream( IStream *stream, void **bitmap );
int WINAPI GdipBitmapGetPixel( void *bitmap, int x, int y, DWORD *color );
int WINAPI GdipDisposeImage( void *image );

/* CATID_WICBitmapDecoders and a decoder of our own */
#define DECODERS L"CLSID\\{7ED96837-96F0-4812-B211-F13C24117ED3}\\Instance"
#define DECODER  L"{5B1D8E0C-6E0B-4B57-9E0D-2C1F6A7D3E41}"

static int failures;

static void check( BOOL ok, const char *what )
{
    printf( "%s %s\n", ok ? "PASS" : "FAIL", what );
    if (!ok) failures++;
}

static double seconds(void)
{
    LARGE_INTEGER count, frequency;
    QueryPerformanceCounter( &count );
    QueryPerformanceFrequency( &frequency );
    return (double)count.QuadPart / frequency.QuadPart;
}

static int count_decoders(void)
{
    IWICImagingFactory *factory;
    IEnumUnknown *components;
    IUnknown *component;
    ULONG fetched;
    int count = -1;

    if (FAILED( CoCreateInstance( &CLSID_WICImagingFactory, NULL, CLSCTX_INPROC_SERVER,
                                  &IID_IWICImagingFactory, (void **)&factory ))) return -1;
    if (SUCCEEDED( IWICImagingFactory_CreateComponentEnumerator( factory, WICDecoder, 0, &components )))
    {
        for (count = 0; IEnumUnknown_Next( components, 1, &component, &fetched ) == S_OK; count++)
            IUnknown_Release( component );
        IEnumUnknown_Release( components );
    }
    IWICImagingFactory_Release( factory );
    return count;
}

static void time_images( const WCHAR *path, int images )
{
    HANDLE file = CreateFileW( path, GENERIC_READ, FILE_SHARE_READ, NULL, OPEN_EXISTING, 0, NULL );
    const LARGE_INTEGER start = {{0}};
    DWORD size, color = 0, pixels = 0;
    double elapsed = 0;
    IStream *stream;
    HGLOBAL memory;
    void *bitmap;
    int i;

    if (file == INVALID_HANDLE_VALUE)
    {
        check( FALSE, "open the PNG file" );
        return;
    }
    size = GetFileSize( file, NULL );
    memory = GlobalAlloc( GMEM_MOVEABLE, size );
    ReadFile( file, GlobalLock( memory ), size, &size, NULL );
    GlobalUnlock( memory );
    CloseHandle( file );
    CreateStreamOnHGlobal( memory, TRUE, &stream );

    for (i = -1; i < images; i++)  /* the first image loads the decoder and is not timed */
    {
        if (!i) elapsed = seconds();
        IStream_Seek( stream, start, STREAM_SEEK_SET, NULL );
        if (GdipCreateBitmapFromStream( stream, &bitmap )) break;
        GdipBitmapGetPixel( bitmap, (i + 1) % 16, (i + 1) / 16 % 16, &color );
        pixels = pixels * 31 + color;
        GdipDisposeImage( bitmap );
    }
    elapsed = seconds() - elapsed;
    IStream_Release( stream );
    check( i == images, "decode every PNG image" );
    printf( "png: %d images, %.1f us each, pixels %08lx\n", images, elapsed * 1e6 / images, pixels );
}

static void time_strings( const char *name, const WCHAR *first, const WCHAR *second, int count )
{
    WCHAR buffer[16];
    double start = seconds();
    int i;

    for (i = 0; i < count; i++)
        LCMapStringEx( i & 1 ? second : first, LCMAP_LOWERCASE, L"D1@Sketch1", 11, buffer, 16, NULL, NULL, 0 );
    printf( "lower case, %s: %.1f ns\n", name, (seconds() - start) * 1e9 / count );
}

static void check_locales(void)
{
    const DWORD turkish = LCMAP_LOWERCASE | LCMAP_LINGUISTIC_CASING;
    WCHAR buffer[4];
    int i;

    /* twice each and in turn, so that the remembered locale is once the right one and once not */
    for (i = 0; i < 2; i++)
    {
        check( LCMapStringEx( L"tr-TR", turkish, L"I", 2, buffer, 4, NULL, NULL, 0 ) == 2 && buffer[0] == 0x131,
               "Turkish dotless i" );
        check( LCMapStringEx( L"en-US", turkish, L"I", 2, buffer, 4, NULL, NULL, 0 ) == 2 && buffer[0] == 'i',
               "English i after Turkish" );
        SetLastError( 0 );
        check( !LCMapStringEx( L"zz-bad", LCMAP_LOWERCASE, L"I", 2, buffer, 4, NULL, NULL, 0 ) && GetLastError(),
               "unknown locale fails" );
    }
}

static void check_registration(void)
{
    int before = count_decoders();
    HKEY list, key;

    check( before > 0, "image decoders are listed" );
    check( count_decoders() == before, "the same decoders the second time" );
    if (RegOpenKeyExW( HKEY_CLASSES_ROOT, DECODERS, 0, KEY_ALL_ACCESS, &list ))
    {
        check( FALSE, "open the decoder list" );
        return;
    }
    RegCreateKeyExW( HKEY_CLASSES_ROOT, L"CLSID\\" DECODER, 0, NULL, 0, KEY_ALL_ACCESS, NULL, &key, NULL );
    RegCloseKey( key );
    RegCreateKeyExW( list, DECODER, 0, NULL, 0, KEY_ALL_ACCESS, NULL, &key, NULL );
    RegCloseKey( key );
    check( count_decoders() == before + 1, "a decoder registered now is seen" );
    RegDeleteKeyW( list, DECODER );
    RegDeleteKeyW( HKEY_CLASSES_ROOT, L"CLSID\\" DECODER );
    RegCloseKey( list );
    check( count_decoders() == before, "a decoder removed now is gone" );
}

int wmain( int argc, WCHAR **argv )
{
    const STARTUP_INPUT input = { 1 };
    int images = argc > 2 ? _wtoi( argv[2] ) : 1000;
    ULONG_PTR token;

    if (argc < 2 || images < 1)
    {
        fprintf( stderr, "usage: open_speed_fixture.exe icon.png [images]\n" );
        return 2;
    }
    CoInitialize( NULL );
    GdiplusStartup( &token, &input, NULL );
    time_images( argv[1], images );
    time_strings( "one locale", L"en-US", L"en-US", images * 2000 );
    time_strings( "two locales in turn", L"en-US", L"ru-RU", images * 2000 );
    check_locales();
    check_registration();
    printf( failures ? "%d checks failed\n" : "all checks passed\n", failures );
    return failures != 0;
}
