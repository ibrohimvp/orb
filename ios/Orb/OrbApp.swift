import SwiftUI

@main
struct OrbApp: App {
    @Environment(\.scenePhase) private var phase

    var body: some Scene {
        WindowGroup {
            ContentView()
        }
        .onChange(of: phase) { p in
            if p == .active { CameraEngine.shared.appBecameActive() }
        }
    }
}
