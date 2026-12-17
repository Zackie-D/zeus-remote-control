import AppKit

let app = NSApplication.shared
let delegate = Zeus()
app.setActivationPolicy(.accessory)
app.delegate = delegate
app.run()
