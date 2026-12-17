import SwiftUI
import UIKit

private let bg = Color(red: 14 / 255, green: 22 / 255, blue: 48 / 255)       // #0E1630
private let fg = Color(red: 230 / 255, green: 236 / 255, blue: 248 / 255)
private let muted = Color(red: 147 / 255, green: 163 / 255, blue: 192 / 255)
private let accent = Color(red: 1, green: 160 / 255, blue: 0)                // #FFA000
private let blue = Color(red: 59 / 255, green: 130 / 255, blue: 246 / 255)   // #3B82F6

struct ContentView: View {
    @ObservedObject private var engine = CameraEngine.shared
    @AppStorage("lang") private var lang = L10n.defaultLang
    @State private var dimmed = false

    var body: some View {
        ZStack {
            bg.ignoresSafeArea()
            VStack(spacing: 18) {
                Spacer()
                Image("Logo")
                    .resizable()
                    .interpolation(.high)
                    .frame(width: 112, height: 112)
                Text("Orb")
                    .font(.system(size: 36, weight: .bold, design: .rounded))
                    .foregroundColor(fg)
                Text(L10n.t("hint", lang))
                    .font(.system(size: 15))
                    .foregroundColor(muted)
                    .multilineTextAlignment(.center)
                    .fixedSize(horizontal: false, vertical: true)
                HStack(spacing: 10) {
                    Circle()
                        .fill(engine.pcConnected ? accent : muted.opacity(0.5))
                        .frame(width: 10, height: 10)
                    Text(L10n.t(engine.status.key, lang, engine.status.args))
                        .font(.system(size: 17, weight: .semibold))
                        .foregroundColor(fg)
                        .multilineTextAlignment(.center)
                }
                .padding(.vertical, 10)
                .padding(.horizontal, 16)
                .background(Color.white.opacity(0.06))
                .clipShape(Capsule())
                Spacer()
                Button {
                    dimmed = true
                } label: {
                    Text(L10n.t("dim", lang))
                        .font(.system(size: 16, weight: .semibold))
                        .foregroundColor(.white)
                        .frame(maxWidth: .infinity)
                        .padding(.vertical, 14)
                        .background(blue)
                        .clipShape(RoundedRectangle(cornerRadius: 14, style: .continuous))
                }
                Picker("", selection: $lang) {
                    Text("English").tag("en")
                    Text("Русский").tag("ru")
                    Text("O'zbek").tag("uz")
                }
                .pickerStyle(.segmented)
            }
            .padding(24)

            if dimmed {
                Color.black
                    .ignoresSafeArea()
                    .overlay(
                        Text(L10n.t("tap_to_wake", lang))
                            .font(.system(size: 13))
                            .foregroundColor(Color.white.opacity(0.25))
                            .padding(.bottom, 40),
                        alignment: .bottom
                    )
                    .onTapGesture { dimmed = false }
            }
        }
        .preferredColorScheme(.dark)
        .statusBarHidden(dimmed)
        .persistentSystemOverlays(dimmed ? .hidden : .automatic)
        .onAppear {
            UIApplication.shared.isIdleTimerDisabled = true
            UIDevice.current.isBatteryMonitoringEnabled = true
            engine.start()
        }
    }
}
