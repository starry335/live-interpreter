import AppKit
import SwiftUI

final class AppLifecycleDelegate: NSObject, NSApplicationDelegate {
    weak var controller: BackendController?

    func applicationWillTerminate(_ notification: Notification) {
        MainActor.assumeIsolated {
            controller?.saveSettingsNow()
            controller?.stopPreview()
            controller?.stopBackend()
        }
    }

    func applicationShouldTerminateAfterLastWindowClosed(_ sender: NSApplication) -> Bool {
        true
    }
}

@main
struct LiveInterpreterMacApp: App {
    @NSApplicationDelegateAdaptor(AppLifecycleDelegate.self) private var appDelegate
    @StateObject private var controller = BackendController()

    var body: some Scene {
        WindowGroup("Live Interpreter") {
            ContentView()
                .environmentObject(controller)
                .onAppear {
                    appDelegate.controller = controller
                }
        }
        .defaultSize(width: 1040, height: 740)
        .commands {
            CommandGroup(after: .appSettings) {
                Button(controller.isRunning ? "停止同传" : "启动同传") {
                    if controller.isRunning {
                        controller.stopBackend()
                    } else {
                        controller.startBackend()
                    }
                }
                .keyboardShortcut("r", modifiers: [.command])

                Button(controller.isPreviewRunning ? "关闭字幕预览窗" : "预览透明字幕窗") {
                    controller.togglePreviewOverlay()
                }
                .keyboardShortcut("p", modifiers: [.command, .shift])
            }
        }
    }
}
