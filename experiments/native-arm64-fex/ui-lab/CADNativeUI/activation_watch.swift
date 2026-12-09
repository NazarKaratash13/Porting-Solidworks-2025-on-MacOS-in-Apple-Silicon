// Print one line per WineMac activation request: "<unix time> <pid>".
// WineMac posts WineAppWillActivateNotification before it asks macOS to
// activate the process, so this counts requests whether or not macOS grants them.
import Foundation

setvbuf(stdout, nil, _IOLBF, 0)
let center = DistributedNotificationCenter.default()
center.addObserver(forName: Notification.Name("WineAppWillActivateNotification"), object: nil, queue: nil) { note in
    let pid = (note.userInfo?["ActivatingAppPID"] as? NSNumber)?.intValue ?? -1
    print(String(format: "%.3f %d", Date().timeIntervalSince1970, pid))
}
print("ready")
RunLoop.main.run()
