using Microsoft.Web.WebView2.Core;
using Microsoft.Web.WebView2.WinForms;
using System.Diagnostics;
using System.Reflection;
using System.Text.Json;

internal static class Program
{
    [STAThread]
    static void Main(string[] args)
    {
        ApplicationConfiguration.Initialize();
        bool verify=args.Length==2&&args[0]=="--verify";
        var root = args.Length==2 && (args[0]=="--root"||verify) ? Path.GetFullPath(args[1]) : AppContext.BaseDirectory;
        if(verify&&Directory.Exists(Path.Combine(root,"work","jobs"))) {Environment.ExitCode=3;return;}
        if(!File.Exists(Path.Combine(root,"mapforge","server.py"))) {
            if(verify){Environment.ExitCode=4;return;}
            using var select = new FolderBrowserDialog {
                UseDescriptionForTitle=true, Description="Select the trusted NicJK-MapForge project folder"
            };
            if(select.ShowDialog()!=DialogResult.OK) return;
            root=select.SelectedPath;
        }
        try {
            using var mutex = new Mutex(true,@"Local\NicJK.MapForge.Desktop."+ForgeWindow.Port(root),out var first);
            if(!first) {
                if(verify){Environment.ExitCode=9;return;}
                MessageBox.Show("The MapForge desktop window for this port is already open.","MapForge");
                return;
            }
            Application.Run(new ForgeWindow(root,verify));
        } catch(Exception ex) {
            if(verify){Environment.ExitCode=5;return;}
            MessageBox.Show(ex.Message,"MapForge",MessageBoxButtons.OK,MessageBoxIcon.Error);
        }
    }
}

internal sealed class ForgeWindow : Form
{
    readonly string root;
    readonly bool verifying;
    protected override bool ShowWithoutActivation=>verifying;
    readonly string address;
    readonly WebView2 view = new() { Dock=DockStyle.Fill, DefaultBackgroundColor=Color.FromArgb(18,25,35) };
    readonly HttpClient client = new(new HttpClientHandler { UseProxy=false, AllowAutoRedirect=false }) {
        Timeout=TimeSpan.FromSeconds(4)
    };
    Process? backend;
    bool closing, canClose;
    static JsonElement Read(string path) {
        if(!File.Exists(path))return default;
        using var data = JsonDocument.Parse(File.ReadAllText(path));
        return data.RootElement.Clone();
    }
    static string Setting(string root,string key) {
        foreach(string file in new[]{"config.local.json","config.json"}){
            var obj=Read(Path.Combine(root,file));
            if(obj.ValueKind==JsonValueKind.Object&&obj.TryGetProperty(key,out var v))return v.ToString();
        }
        return "";
    }
    public static int Port(string root) {
        string setting=Setting(root,"port");
        return string.IsNullOrEmpty(setting)?8765:int.Parse(setting);
    }
    public ForgeWindow(string folder,bool verify) {
        verifying=verify;
        if(verify){ShowInTaskbar=false;Opacity=0;Environment.ExitCode=6;}
        root=folder;
        address="http://127.0.0.1:"+Port(root)+"/";
        Text="MapForge · Starting";
        Icon=Icon.ExtractAssociatedIcon(Application.ExecutablePath);
        MinimumSize=new Size(850,600);
        Size=new Size(1500,960);
        StartPosition=FormStartPosition.CenterScreen;
        if(!verify)WindowState=FormWindowState.Maximized;
        Controls.Add(view);
        Shown+=Open;
        FormClosing+=CheckClose;
        FormClosed+=(_,_)=>{
            if(backend!=null) {
                try {backend.StandardInput.Close();} catch(IOException) {}
                backend.Dispose();
            }
            client.Dispose();
        };
    }

    async Task<JsonElement> State() {
        using var response=await client.GetAsync(address+"api/state");
        response.EnsureSuccessStatusCode();
        using var doc=JsonDocument.Parse(await response.Content.ReadAsStringAsync());
        var s=doc.RootElement;
        if(!s.TryGetProperty("jobs",out _)||!s.TryGetProperty("queueRunning",out _)||
            !s.TryGetProperty("activeStep",out _))throw new InvalidDataException("This port is not a MapForge service.");
        return s.Clone();
    }

    bool NeedsRecovery() {
        var queue=Read(Path.Combine(root,"work","queue.json"));
        if(queue.ValueKind!=JsonValueKind.Object||!queue.TryGetProperty("order",out var order))return false;
        foreach(var id in order.EnumerateArray()){
            var job=Read(Path.Combine(root,"work","jobs",id.GetString()!,"job.json"));
            if(job.ValueKind==JsonValueKind.Object&&job.TryGetProperty("state",out var state)
                &&state.GetString() is "running" or "paused")return true;
        }
        return false;
    }

    static async Task<string> Drain(StreamReader stream) {
        string tail="";
        while(await stream.ReadLineAsync() is string line) {
            tail+=line+"\n";
            if(tail.Length>1500)tail=tail[^1500..];
        }
        return tail;
    }

    async Task StartService() {
        if(!File.Exists(Path.Combine(root,"mapforge","server.py"))||!File.Exists(Path.Combine(root,"ui","index.html")))
            throw new DirectoryNotFoundException("MapForge needs its mapforge and ui folders.");
        try {await State();return;}
        catch(HttpRequestException e) when (e.HttpRequestError==HttpRequestError.ConnectionError) {}
        if(IsDisposed)return;
        if(NeedsRecovery()&&MessageBox.Show(this,
           "MapForge has a paused or running job on disk and no reachable service. Starting its queue will mark that job interrupted for Retry. Start the queue?",
           "MapForge · Queue recovery",MessageBoxButtons.YesNo,MessageBoxIcon.Warning,MessageBoxDefaultButton.Button2)!=DialogResult.Yes){
            canClose=true;Close();return;
        }
        var python=Setting(root,"python");
        if(string.IsNullOrWhiteSpace(python)) {
            string bundled=Path.Combine(AppContext.BaseDirectory,"runtime","python.exe");
            python=File.Exists(bundled)?bundled:"python.exe";
        }
        var start=new ProcessStartInfo(python) {
            WorkingDirectory=root,UseShellExecute=false,CreateNoWindow=true,
            RedirectStandardInput=true,RedirectStandardOutput=true,RedirectStandardError=true
        };
        using var script=new StreamReader(Assembly.GetExecutingAssembly().GetManifestResourceStream("DesktopBackend.py")!);
        start.ArgumentList.Add("-B");start.ArgumentList.Add("-u");start.ArgumentList.Add("-c");
        start.ArgumentList.Add("import sys, os\nsys.path.insert(0, os.getcwd())\n" + script.ReadToEnd());
        backend=Process.Start(start)??throw new InvalidOperationException("Could not start the configured Python runtime.");
        var error=Drain(backend.StandardError);
        var status=await backend.StandardOutput.ReadLineAsync().WaitAsync(TimeSpan.FromSeconds(30));
        if(IsDisposed)return;
        if(status!="READY"&&status!="REUSE"){
            string detail=error.IsCompletedSuccessfully?error.Result:"Check config.local.json and the project Python environment.";
            throw new InvalidOperationException("MapForge service failed to start. "+detail);
        }
        _=Drain(backend.StandardOutput);
        await State();
    }

    async void Open(object? sender,EventArgs e) {
        try {
            await StartService();
            if(IsDisposed)return;
            var profile=verifying?Path.Combine(root,"test-profile"):Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData),"NicJK","MapForge","Profile");
            var env=await CoreWebView2Environment.CreateAsync(null,profile);
            if(IsDisposed)return;
            await view.EnsureCoreWebView2Async(env);
            var browser=view.CoreWebView2;
            browser.Settings.IsStatusBarEnabled=false;
            browser.Settings.AreDevToolsEnabled=false;
            browser.NewWindowRequested+=(_,args)=>args.Handled=true;
            browser.PermissionRequested+=(_,args)=>args.State=CoreWebView2PermissionState.Deny;
            browser.NavigationStarting+=(_,args)=>args.Cancel=!args.Uri.StartsWith(address,StringComparison.Ordinal);
            browser.NavigationCompleted+=(_,args)=>Text=args.IsSuccess?"NicJK MapForge":"MapForge · Could not load the workspace";
            if(verifying)browser.NavigationCompleted+=(_,args)=>{
                Environment.ExitCode=args.IsSuccess?0:7;
                canClose=true;BeginInvoke((Action)Close);
            };
            browser.Navigate(address);
        } catch(Exception ex) {
            if(IsDisposed)return;
            if(verifying){
                File.WriteAllText(Path.Combine(root,"test-error.txt"),ex.ToString());
                Environment.ExitCode=8;canClose=true;Close();return;
            }
            MessageBox.Show(this,ex.Message,"MapForge",MessageBoxButtons.OK,MessageBoxIcon.Error);
            canClose=true;Close();
        }
    }

    async void CheckClose(object? sender,FormClosingEventArgs e) {
        if(canClose||backend==null||backend.HasExited||e.CloseReason!=CloseReason.UserClosing)return;
        e.Cancel=true;
        if(closing)return;
        closing=true;
        try {
            var s=await State();
            if(s.GetProperty("active").ValueKind!=JsonValueKind.Null||
               s.GetProperty("sleepAt").ValueKind!=JsonValueKind.Null||
               (s.GetProperty("queueRunning").GetBoolean()&&s.GetProperty("jobs").EnumerateArray()
                  .Any(j=>j.GetProperty("state").GetString()=="queued"))){
                MessageBox.Show(this,"An active job or timer is still running. MapForge will minimize to keep it working.","MapForge");
                WindowState=FormWindowState.Minimized;
                return;
            }
        } catch(Exception) {
            // The owned service also checks its queue before shutdown.
        } finally {closing=false;}
        canClose=true;BeginInvoke((Action)Close);
    }
}
