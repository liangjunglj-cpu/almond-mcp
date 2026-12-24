// Loads the Almond panel's page in a real WKWebView, the web view Rhino 8 for Mac gives the panel (Eto's
// WKWebViewHandler), and prints one JSON line of what worked. Run by tests/test_macos_webview.py:
//   swift wkwebview_check.swift <archive url> <32 hex session> <timeline file>
// It mirrors what Eto does: navigation is decided in decidePolicyFor, scripts run inside a function.
import AppKit
import WebKit

let args = CommandLine.arguments
let origin = args[1], session = args[2]
let timeline = try! Data(contentsOf: URL(fileURLWithPath: args[3])).base64EncodedString()
var result: [String: Any] = [:]

func finish() -> Never {
    let data = try! JSONSerialization.data(withJSONObject: result, options: [.sortedKeys])
    print(String(data: data, encoding: .utf8)!)
    exit(0)
}

final class Check: NSObject, WKNavigationDelegate, WKScriptMessageHandler {
    var view: WKWebView!
    var loaded = false

    func userContentController(_ controller: WKUserContentController, didReceive message: WKScriptMessage) {
        result["errors"] = (result["errors"] as? [String] ?? []) + ["\(message.body)"]
    }

    func webView(_ webView: WKWebView, decidePolicyFor action: WKNavigationAction,
                 decisionHandler: @escaping @MainActor @Sendable (WKNavigationActionPolicy) -> Void) {
        let url = action.request.url!
        if url.path.hasPrefix("/almond-action/") {
            // the panel's only way to ask Rhino for something: intercepted here, never sent to the server
            result["action_path"] = url.path
            result["action_query"] = url.query ?? ""
            result["action_main_frame"] = action.targetFrame?.isMainFrame ?? false
            decisionHandler(.cancel)
            DispatchQueue.main.asyncAfter(deadline: .now() + 1) { self.afterAction() }
            return
        }
        decisionHandler(.allow)
    }

    func webView(_ webView: WKWebView, didFinish navigation: WKNavigation!) {
        if loaded { return }
        loaded = true
        DispatchQueue.main.asyncAfter(deadline: .now() + 2) { self.inspect() }
    }

    func webView(_ webView: WKWebView, didFail navigation: WKNavigation!, withError error: Error) {
        result["load_error"] = "\(error)"
        finish()
    }

    func webView(_ webView: WKWebView, didFailProvisionalNavigation navigation: WKNavigation!, withError error: Error) {
        result["load_error"] = "\(error)"
        finish()
    }

    func run(_ script: String, _ key: String, then next: @escaping () -> Void) {
        view.evaluateJavaScript("var _fn = function() { \(script) }; _fn();") { value, error in
            if let error = error { result[key] = "error: \(error)" } else { result[key] = value ?? NSNull() }
            next()
        }
    }

    func inspect() {
        self.run("return document.querySelectorAll('img').length", "images") {
        self.run("return !!document.createElement('canvas').getContext('webgl2')", "webgl2") {
        self.run("return [typeof window.almondManufactureReceive, typeof window.almondPrintViewerLoad, " +
            "typeof window.almondEnvironmentReceive, typeof window.almondAnalysisReceive].join()", "receivers") {
        self.run("window.almondPrintViewerLoad(Uint8Array.from(atob('\(timeline)'), c => c.charCodeAt(0))); " +
            "const g = document.querySelector('#mk-print-viewer canvas').getContext('webgl2'); " +
            "return g ? g.getError() : 'no webgl2'", "viewer_gl_error") {
        self.run("const n = document.querySelector('#mk-print-viewer .pv-message'); return n.hidden ? '' : n.textContent",
            "viewer_message") {
            let data = "%7B%22kind%22%3A%22laser%22%7D"
            self.run("location.href='/almond-action/\(session)/manufacture/clear?data=\(data)'; return 'sent'", "action") {}
        }}}}}
    }

    // the page must still be there after the cancelled navigation, and still take replies
    func afterAction() {
        self.run("window.almondManufactureReceive({kind: 'notice', message: 'still here'}); " +
            "return document.getElementById('mk-message').textContent", "after_action") { finish() }
    }
}

let app = NSApplication.shared
app.setActivationPolicy(.accessory)
let check = Check()
let configuration = WKWebViewConfiguration()
configuration.userContentController.add(check, name: "errors")
configuration.userContentController.addUserScript(WKUserScript(source: """
    window.addEventListener('error', e => window.webkit.messageHandlers.errors.postMessage(String(e.message || e.target?.src || e.type)), true);
    window.addEventListener('unhandledrejection', e => window.webkit.messageHandlers.errors.postMessage(String(e.reason)));
    """, injectionTime: .atDocumentStart, forMainFrameOnly: true))
let window = NSWindow(contentRect: NSRect(x: 0, y: 0, width: 420, height: 900), styleMask: [.titled],
                      backing: .buffered, defer: false)
let view = WKWebView(frame: window.contentView!.bounds, configuration: configuration)
check.view = view
view.navigationDelegate = check
window.contentView!.addSubview(view)
window.orderFrontRegardless()
view.load(URLRequest(url: URL(string: origin + "?panel=1&bridge=" + session + "#manufacture")!))
DispatchQueue.main.asyncAfter(deadline: .now() + 60) { result["timeout"] = true; finish() }
app.run()
