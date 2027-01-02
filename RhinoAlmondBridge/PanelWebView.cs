using System.Threading.Tasks;
using Eto.Forms;
using Rhino;

namespace RhinoAlmondBridge
{
    /// <summary>What differs between the panels' web views: Edge WebView2 on Windows, WKWebView on macOS.</summary>
    internal static class PanelWebView
    {
        /// <summary>
        /// Run a script in the page; nothing is returned. On macOS Eto's ExecuteScript runs the application's event
        /// loop until the script is done. From a navigation event, a timer or a burst of replies (the pieces of a
        /// print's tool paths) those loops would nest, so there the script is only handed over; the order is kept.
        /// </summary>
        internal static void RunScript(this WebView view, string script)
        {
            if (!AlmondPlatform.IsMac) { view.ExecuteScript(script); return; }
            view.ExecuteScriptAsync(script).ContinueWith(
                task => { var ignored = task.Exception; }, TaskContinuationOptions.OnlyOnFaulted);
        }

        /// <summary>
        /// Before a command the panel starts. On macOS the web view keeps the keyboard, so Enter and Esc would not
        /// reach Rhino and the first click in a viewport would only change the focus. Windows needs no help.
        /// </summary>
        internal static void FocusRhino()
        {
            if (AlmondPlatform.IsMac) RhinoApp.SetFocusToMainWindow();
        }
    }
}
