#import <Foundation/Foundation.h>

NS_ASSUME_NONNULL_BEGIN

/* The sheets of a drawing as a vector PDF, one page for each sheet at its own size, made by the
 * sw-drawing crate from what the file stores: the same pages that are printed. `sheets` is how many to
 * make, 0 for all. nil when the file stores too little to draw it (or in a build without the crate): show
 * the stored picture then. `incomplete` tells that the file holds objects that are missing on the pages.
 * Nothing is written to disk. */
NSData *_Nullable SWDrawingPDF(NSURL *url, NSUInteger sheets, BOOL *_Nullable incomplete);

/* A folder with fonts for the text, besides those of macOS: the Windows fonts of the SOLIDWORKS prefix. */
void SWDrawingAddFonts(NSURL *folder);

NS_ASSUME_NONNULL_END
