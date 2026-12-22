#import "DrawingPages.h"

#if SW_DRAWING
#include "sw_drawing.h"

NSData *SWDrawingPDF(NSURL *url, NSUInteger sheets, BOOL *incomplete)
{
    if (incomplete) *incomplete = NO;
    static NSArray<NSString *> *drawings;
    static dispatch_once_t once;
    dispatch_once(&once, ^{ drawings = @[@"slddrw", @"drwdot"]; });
    if (!url.isFileURL || ![drawings containsObject:url.pathExtension.lowercaseString]) return nil;
    uint8_t *bytes = NULL;
    size_t length = 0;
    uint32_t skipped = 0;
    if (sw_drawing_pdf(url.fileSystemRepresentation, (uint32_t)MIN(sheets, UINT32_MAX), &bytes, &length, &skipped) || !bytes)
        return nil;
    if (incomplete) *incomplete = skipped > 0;
    /* The crate's memory is freed with the data. */
    return [[NSData alloc] initWithBytesNoCopy:bytes length:length
                                   deallocator:^(void *data, NSUInteger size) { sw_drawing_free(data, size); }];
}

void SWDrawingAddFonts(NSURL *folder)
{
    if (folder.isFileURL) sw_drawing_add_fonts(folder.fileSystemRepresentation);
}
#else
NSData *SWDrawingPDF(NSURL *url, NSUInteger sheets, BOOL *incomplete)
{
    if (incomplete) *incomplete = NO;
    return nil;
}

void SWDrawingAddFonts(NSURL *folder) {}
#endif
