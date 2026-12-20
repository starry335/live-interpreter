import Foundation
import Security

enum KeychainStore {
    static let service = "LiveInterpreter"
    static let defaultAccount = "aliyun_api_key"

    // MARK: - Development builds

    /// A locally built bundle is ad-hoc signed, and every rebuild changes that
    /// signature, which invalidates the Keychain ACL: reading the stored key then
    /// raises a login-password prompt. During development the key therefore lives
    /// in a 0600 file instead. A release build (no ``LIDevBuild`` flag) never
    /// looks at this path.
    static var isDevelopmentBuild: Bool {
        (Bundle.main.object(forInfoDictionaryKey: "LIDevBuild") as? Bool) ?? false
    }

    static var developerKeyURL: URL {
        let base = FileManager.default.urls(for: .applicationSupportDirectory,
                                            in: .userDomainMask).first
            ?? FileManager.default.homeDirectoryForCurrentUser
                .appendingPathComponent("Library/Application Support")
        return base.appendingPathComponent("LiveInterpreter", isDirectory: true)
            .appendingPathComponent("dev-api-key")
    }

    static func loadDeveloperKey() -> String {
        guard isDevelopmentBuild else { return "" }
        let url = developerKeyURL
        guard let attributes = try? FileManager.default.attributesOfItem(atPath: url.path),
              let mode = attributes[.posixPermissions] as? NSNumber,
              mode.intValue & 0o077 == 0 else {
            return ""  // missing, or readable by somebody else: refuse it
        }
        guard let text = try? String(contentsOf: url, encoding: .utf8) else { return "" }
        return text.trimmingCharacters(in: .whitespacesAndNewlines)
    }

    @discardableResult
    static func saveDeveloperKey(_ apiKey: String) -> Bool {
        guard isDevelopmentBuild else { return false }
        let url = developerKeyURL
        let trimmed = apiKey.trimmingCharacters(in: .whitespacesAndNewlines)
        try? FileManager.default.createDirectory(at: url.deletingLastPathComponent(),
                                                 withIntermediateDirectories: true)
        guard (try? trimmed.write(to: url, atomically: true, encoding: .utf8)) != nil else {
            return false
        }
        try? FileManager.default.setAttributes([.posixPermissions: 0o600],
                                               ofItemAtPath: url.path)
        return true
    }

    static func save(apiKey: String, account: String = defaultAccount) throws -> String {
        let deleteQuery: [String: Any] = [
            kSecClass as String: kSecClassGenericPassword,
            kSecAttrService as String: service,
            kSecAttrAccount as String: account,
        ]
        SecItemDelete(deleteQuery as CFDictionary)
        let trimmed = apiKey.trimmingCharacters(in: .whitespacesAndNewlines)
        if trimmed.isEmpty {
            return ""
        }
        guard let data = trimmed.data(using: .utf8) else {
            return ""
        }
        let addQuery: [String: Any] = [
            kSecClass as String: kSecClassGenericPassword,
            kSecAttrService as String: service,
            kSecAttrAccount as String: account,
            kSecValueData as String: data,
            kSecAttrAccessible as String: kSecAttrAccessibleAfterFirstUnlockThisDeviceOnly,
        ]
        let status = SecItemAdd(addQuery as CFDictionary, nil)
        guard status == errSecSuccess else {
            throw NSError(domain: NSOSStatusErrorDomain, code: Int(status), userInfo: [
                NSLocalizedDescriptionKey: "写入 macOS 钥匙串失败 (OSStatus \(status))",
            ])
        }
        return "keychain:\(account)"
    }

    static func load(token: String) -> String {
        guard token.hasPrefix("keychain:") else { return "" }
        let account = String(token.dropFirst("keychain:".count)).trimmingCharacters(in: .whitespacesAndNewlines)
        guard !account.isEmpty else { return "" }
        let query: [String: Any] = [
            kSecClass as String: kSecClassGenericPassword,
            kSecAttrService as String: service,
            kSecAttrAccount as String: account,
            kSecReturnData as String: true,
            kSecMatchLimit as String: kSecMatchLimitOne,
        ]
        var result: AnyObject?
        let status = SecItemCopyMatching(query as CFDictionary, &result)
        guard status == errSecSuccess,
              let data = result as? Data,
              let text = String(data: data, encoding: .utf8) else {
            return ""
        }
        return text
    }
}
