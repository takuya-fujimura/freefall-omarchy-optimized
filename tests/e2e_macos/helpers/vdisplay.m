// A second display for the multi-display cases (tag multi-display): a virtual one.
//
// The test Macs show one display. This adds a second one with CoreGraphics' CGVirtualDisplay (a
// private class macOS has shipped since 11; declared below, nothing downloaded) and keeps it while the
// process runs. SIGTERM or SIGINT ends the process, and the display goes with it.
//
//   clang -fobjc-arc -framework Foundation -framework CoreGraphics vdisplay.m -o "$E2E_WEB_HOME/vdisplay"
//   "$E2E_WEB_HOME/vdisplay" 1440 900 &     # prints "display <id> <w>x<h>" once it is up, then waits
//   kill <pid>                            # the display is gone
//
// Runs only on the Freefall e2e test machine (/etc/freefall-e2e-vm). Test-only: it ships with the test
// helpers, and nothing in the app or the brain uses it.

#import <CoreGraphics/CoreGraphics.h>
#import <Foundation/Foundation.h>
#include <signal.h>

@interface CGVirtualDisplayDescriptor : NSObject
@property(retain, nonatomic) dispatch_queue_t queue;
@property(retain, nonatomic) NSString *name;
@property(nonatomic) unsigned int maxPixelsWide;
@property(nonatomic) unsigned int maxPixelsHigh;
@property(nonatomic) CGSize sizeInMillimeters;
@property(nonatomic) unsigned int productID;
@property(nonatomic) unsigned int vendorID;
@property(nonatomic) unsigned int serialNum;
@property(copy, nonatomic) void (^terminationHandler)(id, id);
@end

@interface CGVirtualDisplayMode : NSObject
- (instancetype)initWithWidth:(unsigned int)width height:(unsigned int)height refreshRate:(double)refreshRate;
@end

@interface CGVirtualDisplaySettings : NSObject
@property(nonatomic) unsigned int hiDPI;
@property(retain, nonatomic) NSArray *modes;
@end

@interface CGVirtualDisplay : NSObject
- (instancetype)initWithDescriptor:(CGVirtualDisplayDescriptor *)descriptor;
- (BOOL)applySettings:(CGVirtualDisplaySettings *)settings;
@property(readonly, nonatomic) unsigned int displayID;
@end

static volatile sig_atomic_t stop = 0;
static void on_signal(int sig) { (void)sig; stop = 1; }

static BOOL on_test_machine(void) {
  NSString *m = [NSString stringWithContentsOfFile:@"/etc/freefall-e2e-vm" encoding:NSUTF8StringEncoding error:nil];
  return [[m stringByTrimmingCharactersInSet:[NSCharacterSet whitespaceAndNewlineCharacterSet]]
      isEqualToString:@"freefall-e2e-vm"];
}

int main(int argc, const char *argv[]) {
  @autoreleasepool {
    if (!on_test_machine()) {
      fprintf(stderr, "vdisplay: not the Freefall e2e test machine: no display added\n");
      return 3;
    }
    if (!NSClassFromString(@"CGVirtualDisplay")) {
      fprintf(stderr, "vdisplay: this macOS has no CGVirtualDisplay\n");
      return 4;
    }
    unsigned int w = argc > 1 ? (unsigned int)atoi(argv[1]) : 1440;
    unsigned int h = argc > 2 ? (unsigned int)atoi(argv[2]) : 900;
    uint32_t before = 0;
    CGGetOnlineDisplayList(0, NULL, &before);

    CGVirtualDisplayDescriptor *d = [[CGVirtualDisplayDescriptor alloc] init];
    d.queue = dispatch_get_main_queue();
    d.name = @"Freefall e2e second display";
    d.maxPixelsWide = w;
    d.maxPixelsHigh = h;
    d.sizeInMillimeters = CGSizeMake(w * 25.4 / 110.0, h * 25.4 / 110.0);
    d.vendorID = 0xF2EE;
    d.productID = 0x0002;
    d.serialNum = 0x0001;
    d.terminationHandler = ^(id a, id b) { stop = 1; };
    CGVirtualDisplay *display = [[CGVirtualDisplay alloc] initWithDescriptor:d];
    if (!display) {
      fprintf(stderr, "vdisplay: CGVirtualDisplay refused the descriptor\n");
      return 5;
    }
    CGVirtualDisplaySettings *s = [[CGVirtualDisplaySettings alloc] init];
    s.hiDPI = 0;
    s.modes = @[ [[CGVirtualDisplayMode alloc] initWithWidth:w height:h refreshRate:60] ];
    if (![display applySettings:s]) {
      fprintf(stderr, "vdisplay: the display refused its mode %ux%u\n", w, h);
      return 6;
    }
    signal(SIGTERM, on_signal);
    signal(SIGINT, on_signal);
    // The display shows up in the online list a moment later.
    uint32_t now = 0;
    for (int i = 0; i < 50 && now <= before; i++) {
      [[NSRunLoop mainRunLoop] runUntilDate:[NSDate dateWithTimeIntervalSinceNow:0.1]];
      CGGetOnlineDisplayList(0, NULL, &now);
    }
    if (now <= before) {
      fprintf(stderr, "vdisplay: no new display came online (%u before, %u now)\n", before, now);
      return 7;
    }
    printf("display %u %ux%u\n", display.displayID, w, h);
    fflush(stdout);
    while (!stop) {
      [[NSRunLoop mainRunLoop] runUntilDate:[NSDate dateWithTimeIntervalSinceNow:0.5]];
    }
  }
  return 0;
}
