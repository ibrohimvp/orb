import Foundation

/// In-app language switch (English, Russian, Uzbek). The default follows the phone's language,
/// and is English for any other language.
enum L10n {
    static let langs = ["en", "ru", "uz"]

    static var defaultLang: String {
        for l in Locale.preferredLanguages {
            let code = String(l.prefix(2))
            if langs.contains(code) { return code }
        }
        return "en"
    }

    private static var bundles: [String: Bundle] = [:]

    private static func bundle(_ lang: String) -> Bundle {
        if let b = bundles[lang] { return b }
        let b = Bundle.main.path(forResource: lang, ofType: "lproj").flatMap(Bundle.init(path:)) ?? Bundle.main
        bundles[lang] = b
        return b
    }

    static func t(_ key: String, _ lang: String, _ args: [String] = []) -> String {
        var s = bundle(lang).localizedString(forKey: key, value: nil, table: nil)
        if s == key, lang != "en" { s = bundle("en").localizedString(forKey: key, value: nil, table: nil) }
        for (i, a) in args.enumerated() { s = s.replacingOccurrences(of: "{\(i)}", with: a) }
        return s
    }
}
