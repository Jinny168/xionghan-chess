using Android.App;
using Android.Content;
using Android.OS;
using Android.Views;
using Android.Webkit;
using Android.Widget;
using Java.Interop;
using System.Net.Http;
using System.Text;

namespace XionghanChessAndroid;

[Activity(Label = "@string/app_name", MainLauncher = true, ScreenOrientation = Android.Content.PM.ScreenOrientation.Unspecified, Exported = true)]
public sealed class MainActivity : Activity
{
    const string PreferencesName = "xionghan-chess";
    const string ServerUrlKey = "server_url";
    const string DefaultServerUrl = "http://10.0.2.2:8000/";
    const string OfflineWelcomeUrl = "file:///android_asset/offline/welcome.html";
    const string OfflineGameUrl = "file:///android_asset/offline/index.html?page=game";
    const int OpenGameRequest = 1201;
    const int SaveGameRequest = 1202;
    WebView? webView;
    IValueCallback? filePathCallback;
    string? pendingGameContent;
    GameBridge? gameBridge;
    readonly HttpClient healthClient = new() { Timeout = TimeSpan.FromSeconds(3) };
    System.Threading.Timer? connectionTimer;
    string serverUrl = DefaultServerUrl;
    bool showingServerPage;
    bool checkingServer;
    bool bridgeAttached;
    bool currentPageTrusted;
    int consecutiveFailures;
    string L(string zh, string en) =>
        System.Globalization.CultureInfo.CurrentUICulture.TwoLetterISOLanguageName == "en" ? en : zh;

    protected override void OnCreate(Bundle? savedInstanceState)
    {
        base.OnCreate(savedInstanceState);
        try
        {
            EnterImmersiveMode();
            ActionBar?.Hide();
            webView = new WebView(this);
            webView.Settings.JavaScriptEnabled = true;
            webView.Settings.DomStorageEnabled = true;
            webView.Settings.MediaPlaybackRequiresUserGesture = false;
            // 审计 Q-09：离线页走 file:///android_asset（不受 AllowFileAccess 影响），
            // 关闭任意文件/内容访问与混合内容；JS Bridge 改为按可信 URL 动态注入。
            webView.Settings.AllowFileAccess = false;
            webView.Settings.AllowContentAccess = false;
            webView.Settings.AllowFileAccessFromFileURLs = false;
            webView.Settings.AllowUniversalAccessFromFileURLs = false;
            webView.Settings.MixedContentMode = MixedContentHandling.NeverAllow;
            webView.Settings.SetSupportZoom(false);
            webView.Settings.BuiltInZoomControls = false;
            webView.Settings.DisplayZoomControls = false;
            webView.SetWebViewClient(new GameWebViewClient(this));
            webView.SetWebChromeClient(new GameWebChromeClient(this));
            gameBridge = new GameBridge(this);
            webView.SetBackgroundColor(Android.Graphics.Color.Rgb(241, 223, 183));
            SetContentView(webView);

            serverUrl = NormalizeServerUrl(
                GetSharedPreferences(PreferencesName, FileCreationMode.Private)?.GetString(ServerUrlKey, DefaultServerUrl)
                ?? DefaultServerUrl);
            LoadOfflineWelcome(L("离线同机模式可直接使用，正在检测服务器", "Offline pass-and-play is ready. Checking server."));
            connectionTimer = new System.Threading.Timer(_ => _ = CheckServerAsync(), null,
                TimeSpan.FromSeconds(1), TimeSpan.FromSeconds(6));
        }
        catch (Exception exception)
        {
            var fallback = new TextView(this) { Text = $"{L("应用启动失败，请更新 Android System WebView 后重试。", "Startup failed. Update Android System WebView and try again.")}\n\n{exception.Message}", TextSize = 18 };
            fallback.SetPadding(48, 72, 48, 48);
            SetContentView(fallback);
        }
    }

    void EnterImmersiveMode()
    {
        try
        {
            if (Build.VERSION.SdkInt >= BuildVersionCodes.R)
            {
                Window.SetDecorFitsSystemWindows(false);
                var controller = Window.InsetsController;
                controller?.Hide(WindowInsets.Type.StatusBars() | WindowInsets.Type.NavigationBars());
                if (controller is not null)
                    controller.SystemBarsBehavior = (int)WindowInsetsControllerBehavior.ShowTransientBarsBySwipe;
            }
            else
            {
#pragma warning disable CS0618
                Window.DecorView.SystemUiVisibility = (StatusBarVisibility)(
                    SystemUiFlags.Fullscreen | SystemUiFlags.HideNavigation |
                    SystemUiFlags.ImmersiveSticky | SystemUiFlags.LayoutFullscreen |
                    SystemUiFlags.LayoutHideNavigation | SystemUiFlags.LayoutStable);
#pragma warning restore CS0618
            }
        }
        catch (Exception exception)
        {
            Android.Util.Log.Warn(nameof(MainActivity), $"Unable to enter immersive mode: {exception}");
        }
    }

    public override void OnWindowFocusChanged(bool hasFocus)
    {
        base.OnWindowFocusChanged(hasFocus);
        if (hasFocus)
        {
            EnterImmersiveMode();
            RequestGameRedraw();
        }
    }

    protected override void OnResume()
    {
        base.OnResume();
        EnterImmersiveMode();
        RequestGameRedraw();
    }

    void RequestGameRedraw() => webView?.EvaluateJavascript(
        "requestAnimationFrame(function(){document.body.classList.add('android-client');window.dispatchEvent(new Event('resize'));if(window.redrawBoard)window.redrawBoard();});",
        null);

    void ShowServerDialog(string initial)
    {
        var input = new EditText(this) { Text = initial, Hint = L("例如 http://192.168.1.10:8000/", "For example http://192.168.1.10:8000/") };
        input.SetSingleLine(true);
        var container = new LinearLayout(this) { Orientation = Orientation.Vertical };
        container.SetPadding(48, 8, 48, 0);
        container.AddView(input);
        new AlertDialog.Builder(this)
            .SetTitle(L("连接匈汉象棋服务", "Connect to Xionghan Chess server"))
            .SetMessage(L("请输入 FastAPI 服务地址。离线同机对战不需要服务器；连接成功后会自动恢复人机和联网功能。", "Enter the FastAPI server URL. Offline pass-and-play does not need a server; AI and online modes resume after connection."))
            .SetView(container)
            .SetPositiveButton(L("进入", "Enter"), (_, _) =>
            {
                var url = input.Text?.Trim();
                if (string.IsNullOrWhiteSpace(url)) url = initial;
                serverUrl = NormalizeServerUrl(url);
                if (!IsAllowedServerUrl(serverUrl))
                {
                    serverUrl = NormalizeServerUrl(GetSharedPreferences(PreferencesName, FileCreationMode.Private)?.GetString(ServerUrlKey, DefaultServerUrl) ?? DefaultServerUrl);
                    Toast.MakeText(this, L("服务器地址必须使用 HTTPS（仅 10.0.2.2 / localhost 可用 HTTP）", "Server URL must use HTTPS (HTTP is allowed only for 10.0.2.2 / localhost)"), ToastLength.Long)?.Show();
                    return;
                }
                GetSharedPreferences(PreferencesName, FileCreationMode.Private)?.Edit()
                    ?.PutString(ServerUrlKey, serverUrl).Apply();
                _ = CheckServerAsync(true);
            })
            .SetNegativeButton(L("继续离线", "Stay offline"), (_, _) => LoadOfflineWelcome(L("已保持离线同机模式", "Staying in offline pass-and-play")))
            .SetCancelable(true)
            .Show();
    }

    static string NormalizeServerUrl(string? value)
    {
        var url = string.IsNullOrWhiteSpace(value) ? DefaultServerUrl : value.Trim();
        return url.EndsWith('/') ? url : url + "/";
    }

    internal bool IsAllowedServerUrl(string? value)
    {
        if (!Uri.TryCreate(value, UriKind.Absolute, out var uri) || string.IsNullOrEmpty(uri.Host))
            return false;
        if (string.Equals(uri.Scheme, Uri.UriSchemeHttps, StringComparison.OrdinalIgnoreCase))
            return true;
        if (!string.Equals(uri.Scheme, Uri.UriSchemeHttp, StringComparison.OrdinalIgnoreCase))
            return false;
        // 明文 HTTP 只允许本机模拟器/回环开发地址；局域网/公网服务必须走 HTTPS。
        return uri.Host.Equals("10.0.2.2", StringComparison.OrdinalIgnoreCase)
            || uri.Host.Equals("127.0.0.1", StringComparison.OrdinalIgnoreCase)
            || uri.Host.Equals("localhost", StringComparison.OrdinalIgnoreCase);
    }

    internal bool IsTrustedServerUrl(string? url)
    {
        if (string.IsNullOrWhiteSpace(url))
            return false;
        if (!Uri.TryCreate(url, UriKind.Absolute, out var target)
            || !Uri.TryCreate(serverUrl, UriKind.Absolute, out var server))
            return false;
        return string.Equals(target.Scheme, server.Scheme, StringComparison.OrdinalIgnoreCase)
            && string.Equals(target.Host, server.Host, StringComparison.OrdinalIgnoreCase)
            && target.Port == server.Port;
    }

    internal bool IsTrustedUrl(string? url)
    {
        if (string.IsNullOrWhiteSpace(url))
            return false;
        if (url.StartsWith(OfflineWelcomeUrl, StringComparison.OrdinalIgnoreCase)
            || url.StartsWith("file:///android_asset/offline/", StringComparison.OrdinalIgnoreCase))
            return true;
        return IsTrustedServerUrl(url);
    }

    internal bool IsCurrentPageTrusted() => currentPageTrusted;

    void SyncJavascriptBridge(string? url)
    {
        var trusted = IsTrustedUrl(url);
        currentPageTrusted = trusted;
        if (webView is null || gameBridge is null)
            return;
        if (trusted && !bridgeAttached)
        {
            webView.AddJavascriptInterface(gameBridge, "XionghanAndroid");
            bridgeAttached = true;
        }
        else if (!trusted && bridgeAttached)
        {
            webView.RemoveJavascriptInterface("XionghanAndroid");
            bridgeAttached = false;
        }
    }

    void OpenExternalUrl(string? url)
    {
        if (string.IsNullOrWhiteSpace(url))
            return;
        if (!Uri.TryCreate(url, UriKind.Absolute, out var uri))
            return;
        if (!string.Equals(uri.Scheme, Uri.UriSchemeHttp, StringComparison.OrdinalIgnoreCase)
            && !string.Equals(uri.Scheme, Uri.UriSchemeHttps, StringComparison.OrdinalIgnoreCase))
            return;
        try
        {
            StartActivity(new Intent(Intent.ActionView, Android.Net.Uri.Parse(uri.AbsoluteUri)));
        }
        catch (ActivityNotFoundException)
        {
            Toast.MakeText(this, L("没有可用的浏览器", "No browser available"), ToastLength.Short)?.Show();
        }
    }

    internal bool HandleNavigation(string? url)
    {
        if (IsTrustedUrl(url))
            return false;
        OpenExternalUrl(url);
        return true;
    }

    internal void LoadOfflineGame(string message)
    {
        RunOnUiThread(() =>
        {
            showingServerPage = false;
            webView?.LoadUrl($"{OfflineGameUrl}&message={Android.Net.Uri.Encode(message)}");
        });
    }

    internal void LoadOfflineWelcome(string message)
    {
        RunOnUiThread(() =>
        {
            showingServerPage = false;
            webView?.LoadUrl($"{OfflineWelcomeUrl}?message={Android.Net.Uri.Encode(message)}");
        });
    }

    async Task CheckServerAsync(bool announceFailure = false)
    {
        if (checkingServer) return;
        checkingServer = true;
        try
        {
            if (!IsAllowedServerUrl(serverUrl))
                throw new InvalidOperationException("server url must be HTTPS or local development address");
            using var response = await healthClient.GetAsync(new Uri(new Uri(serverUrl), "api/health"));
            if (!response.IsSuccessStatusCode) throw new HttpRequestException($"HTTP {(int)response.StatusCode}");
            consecutiveFailures = 0;
            if (!showingServerPage)
            {
                RunOnUiThread(() =>
                {
                    showingServerPage = true;
                    webView?.LoadUrl(serverUrl);
                    Toast.MakeText(this, L("服务器连接成功，在线功能已恢复", "Server connected. Online features restored."), ToastLength.Short)?.Show();
                });
            }
        }
        catch
        {
            consecutiveFailures++;
            if (showingServerPage && consecutiveFailures >= 2)
            LoadOfflineWelcome(L("服务器连接中断，已切换到离线同机模式", "Server connection lost. Switched to offline pass-and-play."));
            else if (announceFailure)
                RunOnUiThread(() => Toast.MakeText(this, L("服务器不可用，继续使用离线同机模式", "Server unavailable. Continuing offline pass-and-play."), ToastLength.Long)?.Show());
        }
        finally
        {
            checkingServer = false;
        }
    }

    internal void OpenGameFile(IValueCallback? callback, WebChromeClient.FileChooserParams? chooserParams)
    {
        filePathCallback?.OnReceiveValue(null);
        filePathCallback = callback;
        Intent intent;
        try
        {
            intent = chooserParams?.CreateIntent() ?? new Intent(Intent.ActionOpenDocument);
        }
        catch
        {
            intent = new Intent(Intent.ActionOpenDocument);
        }
        intent.SetType("application/json");
        intent.AddCategory(Intent.CategoryOpenable);
        intent.PutExtra(Intent.ExtraMimeTypes, new[] { "application/json", "application/octet-stream", "text/plain" });
        try
        {
            StartActivityForResult(intent, OpenGameRequest);
        }
        catch (ActivityNotFoundException)
        {
            filePathCallback?.OnReceiveValue(null);
            filePathCallback = null;
            Toast.MakeText(this, L("没有可用的文件选择器", "No file picker is available"), ToastLength.Long)?.Show();
        }
    }

    internal void SaveGameFile(string filename, string content)
    {
        if (string.IsNullOrWhiteSpace(filename) || filename.Length > 128 || content.Length > 8 * 1024 * 1024)
            return;
        pendingGameContent = content;
        var intent = new Intent(Intent.ActionCreateDocument);
        intent.AddCategory(Intent.CategoryOpenable);
        intent.SetType("application/json");
        intent.PutExtra(Intent.ExtraTitle, filename);
        try
        {
            StartActivityForResult(intent, SaveGameRequest);
        }
        catch (ActivityNotFoundException)
        {
            pendingGameContent = null;
            Toast.MakeText(this, L("没有可用的文件保存器", "No file saver is available"), ToastLength.Long)?.Show();
        }
    }

    protected override void OnActivityResult(int requestCode, Result resultCode, Intent? data)
    {
        if (requestCode == OpenGameRequest)
        {
            filePathCallback?.OnReceiveValue(WebChromeClient.FileChooserParams.ParseResult((int)resultCode, data));
            filePathCallback = null;
            return;
        }
        if (requestCode == SaveGameRequest)
        {
            if (resultCode == Result.Ok && data?.Data is { } uri && pendingGameContent is { } content)
            {
                try
                {
                    using var stream = ContentResolver?.OpenOutputStream(uri);
                    using var writer = new StreamWriter(stream!, new UTF8Encoding(false));
                    writer.Write(content);
                    Toast.MakeText(this, L("棋局文件已保存", "Game file saved"), ToastLength.Short)?.Show();
                }
                catch (Exception exception)
                {
                    Toast.MakeText(this, $"{L("保存失败：", "Save failed: ")}{exception.Message}", ToastLength.Long)?.Show();
                }
            }
            pendingGameContent = null;
            return;
        }
        base.OnActivityResult(requestCode, resultCode, data);
    }

    public override bool OnCreateOptionsMenu(IMenu? menu)
    {
        menu?.Add(L("刷新", "Refresh"));
        menu?.Add(L("离线同机", "Offline"));
        menu?.Add(L("重新连接", "Reconnect"));
        menu?.Add(L("服务器设置", "Server settings"));
        return base.OnCreateOptionsMenu(menu);
    }

    public override bool OnOptionsItemSelected(IMenuItem item)
    {
        if (item.TitleFormatted?.ToString() == L("刷新", "Refresh"))
        {
            webView?.Reload();
            return true;
        }
        if (item.TitleFormatted?.ToString() == L("离线同机", "Offline"))
        {
            LoadOfflineWelcome(L("已进入离线同机模式", "Entered offline pass-and-play"));
            return true;
        }
        if (item.TitleFormatted?.ToString() == L("重新连接", "Reconnect"))
        {
            _ = CheckServerAsync(true);
            return true;
        }
        if (item.TitleFormatted?.ToString() == L("服务器设置", "Server settings"))
        {
            ShowServerDialog(serverUrl);
            return true;
        }
        return base.OnOptionsItemSelected(item);
    }

    public override void OnBackPressed()
    {
        var url = webView?.Url ?? string.Empty;
        if (url.Contains("index.html", StringComparison.OrdinalIgnoreCase))
        {
            LoadOfflineWelcome(L("已返回大厅", "Returned to lobby"));
            return;
        }
        if (webView?.CanGoBack() == true) { webView.GoBack(); return; }
        base.OnBackPressed();
    }

    protected override void OnDestroy()
    {
        connectionTimer?.Dispose();
        healthClient.Dispose();
        webView?.StopLoading();
        webView?.RemoveJavascriptInterface("XionghanAndroid");
        bridgeAttached = false;
        webView?.Destroy();
        webView = null;
        base.OnDestroy();
    }

    [Android.Runtime.Preserve(AllMembers = true)]
    sealed class GameWebViewClient(MainActivity activity) : WebViewClient
    {
        public override void OnPageStarted(WebView? view, string? url, Android.Graphics.Bitmap? favicon)
        {
            base.OnPageStarted(view, url, favicon);
            // 可信页面（离线资产 / 已配置的服务器同源）才注入 JS Bridge。
            activity.SyncJavascriptBridge(url);
        }

        public override bool ShouldOverrideUrlLoading(WebView? view, IWebResourceRequest? request)
            => activity.HandleNavigation(request?.Url?.ToString());

#pragma warning disable CS0672
        public override bool ShouldOverrideUrlLoading(WebView? view, string? url)
            => activity.HandleNavigation(url);
#pragma warning restore CS0672

        public override void OnPageFinished(WebView? view, string? url)
        {
            base.OnPageFinished(view, url);
            activity.RequestGameRedraw();
            if (activity.IsTrustedServerUrl(url))
            {
                activity.showingServerPage = true;
                activity.consecutiveFailures = 0;
            }
        }

        public override void OnReceivedError(WebView? view, IWebResourceRequest? request, WebResourceError? error)
        {
            base.OnReceivedError(view, request, error);
            if (request?.IsForMainFrame == true && activity.showingServerPage)
                activity.LoadOfflineWelcome(activity.L("服务器页面无法访问，已切换到离线同机模式", "Server page unavailable. Switched to offline pass-and-play."));
        }
    }

    [Android.Runtime.Preserve(AllMembers = true)]
    sealed class GameWebChromeClient(MainActivity activity) : WebChromeClient
    {
        public override bool OnShowFileChooser(WebView? webView, IValueCallback? filePathCallback,
                                               FileChooserParams? fileChooserParams)
        {
            activity.OpenGameFile(filePathCallback, fileChooserParams);
            return true;
        }
    }

    [Android.Runtime.Preserve(AllMembers = true)]
    sealed class GameBridge(MainActivity activity) : Java.Lang.Object
    {
        [JavascriptInterface]
        [Export("saveGame")]
        public void SaveGame(string filename, string content)
        {
            if (!activity.IsCurrentPageTrusted()) return;
            activity.RunOnUiThread(() => activity.SaveGameFile(filename, content));
        }

        [JavascriptInterface]
        [Export("retryServer")]
        public void RetryServer()
        {
            if (!activity.IsCurrentPageTrusted()) return;
            _ = activity.CheckServerAsync(true);
        }

        [JavascriptInterface]
        [Export("openServerSettings")]
        public void OpenServerSettings()
        {
            if (!activity.IsCurrentPageTrusted()) return;
            activity.RunOnUiThread(() => activity.ShowServerDialog(activity.serverUrl));
        }

        [JavascriptInterface]
        [Export("getServerUrl")]
        public string GetServerUrl() => activity.IsCurrentPageTrusted() ? activity.serverUrl : string.Empty;
    }
}
