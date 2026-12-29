// SmartDeckSetup.exe: unpacks SmartDeck into this user's own programs folder (no admin rights), starts the agent and opens the
// setup page. The same file, copied next to the program, removes it again (/uninstall).
//   /dir=<folder> /unpack   only unpack there, silently (used to test the package)
using System;
using System.Diagnostics;
using System.Drawing;
using System.IO;
using System.IO.Compression;
using System.Reflection;
using System.Threading;
using System.Windows.Forms;
using Microsoft.Win32;

static class Setup
{
    const string Task = "SmartDeck PC Agent";
    const string Key = @"Software\Microsoft\Windows\CurrentVersion\Uninstall\SmartDeck";
    static string dir = Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData), @"Programs\SmartDeck");
    // everything the installer brings; the rest in the folder is the user's (buttons, settings, the panel's key)
    static readonly string[] Ours = { "python", "firmware", "fonts", "device" };

    [STAThread]
    static int Main(string[] args)
    {
        bool unpack = false, remove = false;
        foreach (string a in args)
        {
            if (a.StartsWith("/dir=", StringComparison.OrdinalIgnoreCase)) dir = Path.GetFullPath(a.Substring(5));
            else if (a.Equals("/unpack", StringComparison.OrdinalIgnoreCase)) unpack = true;
            else if (a.Equals("/uninstall", StringComparison.OrdinalIgnoreCase)) remove = true;
        }
        if (unpack)
        {
            try { Unpack(null); return 0; }
            catch (Exception e) { File.WriteAllText(Path.Combine(Path.GetTempPath(), "smartdeck_setup_error.txt"), e.ToString()); return 1; }
        }
        Application.EnableVisualStyles();
        if (remove) return Uninstall();
        Application.Run(new Window());
        return 0;
    }

    public static string Run(string exe, string arguments, int seconds)
    {
        var i = new ProcessStartInfo(exe, arguments);
        i.UseShellExecute = false; i.CreateNoWindow = true; i.RedirectStandardOutput = true; i.RedirectStandardError = true;
        i.WorkingDirectory = Directory.Exists(dir) ? dir : Path.GetTempPath();
        using (Process p = Process.Start(i))
        {
            string err = "";
            p.ErrorDataReceived += delegate(object s, DataReceivedEventArgs e) { err += e.Data + "\n"; };
            p.BeginErrorReadLine();
            string text = p.StandardOutput.ReadToEnd();
            if (!p.WaitForExit(seconds * 1000)) return null;
            return p.ExitCode == 0 ? text : null;
        }
    }

    // another SmartDeck (somebody's own build) already starts with Windows: never replace it
    public static bool Foreign()
    {
        string xml = Run("schtasks.exe", "/Query /TN \"" + Task + "\" /XML", 20);
        return xml != null && xml.IndexOf(System.Security.SecurityElement.Escape(dir) + "\\", StringComparison.OrdinalIgnoreCase) < 0;
    }

    // only programs that run from our own folder
    static void StopAgent()
    {
        for (int round = 0; round < 3; round++)
        {
            bool any = false;
            foreach (Process p in Process.GetProcesses())
            {
                try
                {
                    if (p.ProcessName.StartsWith("python", StringComparison.OrdinalIgnoreCase) &&
                        p.MainModule.FileName.StartsWith(dir + "\\", StringComparison.OrdinalIgnoreCase)) { any = true; p.Kill(); p.WaitForExit(5000); }
                }
                catch (Exception) { }
            }
            if (!any) return;
            Thread.Sleep(500);
        }
    }

    public static void Unpack(Action<int> progress)
    {
        string root = Path.GetFullPath(dir) + "\\";
        if (Directory.Exists(dir) && Directory.GetFileSystemEntries(dir).Length > 0 && !File.Exists(root + "pc_layout.default.json"))
            throw new Exception("The folder " + dir + " holds something else.");
        foreach (string o in Ours) if (Directory.Exists(root + o)) Directory.Delete(root + o, true);
        using (Stream s = Assembly.GetExecutingAssembly().GetManifestResourceStream("app.zip"))
        using (var zip = new ZipArchive(s, ZipArchiveMode.Read))
        {
            int n = 0;
            foreach (ZipArchiveEntry e in zip.Entries)
            {
                string to = Path.GetFullPath(root + e.FullName);
                if (!to.StartsWith(root, StringComparison.OrdinalIgnoreCase)) throw new Exception("Bad file name in the package.");
                Directory.CreateDirectory(Path.GetDirectoryName(to));
                using (Stream a = e.Open()) using (FileStream b = File.Create(to)) a.CopyTo(b);
                if (progress != null && ++n % 20 == 0) progress(n * 100 / zip.Entries.Count);
            }
        }
    }

    public static void Install(Action<int, string> say)
    {
        if (Foreign()) throw new Exception("This PC already runs another copy of SmartDeck, so I left everything as it is.");
        say(0, "Copying files");
        StopAgent();
        Unpack(delegate(int p) { say(p * 85 / 100, "Copying files"); });
        string me = Assembly.GetExecutingAssembly().Location, copy = Path.Combine(dir, "SmartDeckSetup.exe");
        if (!me.Equals(copy, StringComparison.OrdinalIgnoreCase)) File.Copy(me, copy, true);
        using (RegistryKey k = Registry.CurrentUser.CreateSubKey(Key))
        {
            k.SetValue("DisplayName", "SmartDeck"); k.SetValue("DisplayVersion", "1.0.0"); k.SetValue("Publisher", "SmartDeck");
            k.SetValue("InstallLocation", dir); k.SetValue("DisplayIcon", copy);
            k.SetValue("UninstallString", "\"" + copy + "\" /uninstall");
            k.SetValue("NoModify", 1, RegistryValueKind.DWord); k.SetValue("NoRepair", 1, RegistryValueKind.DWord);
        }
        say(90, "Starting SmartDeck. If Windows asks, allow Python on private networks.");
        string log = Run(Path.Combine(dir, @"python\python.exe"), "\"" + Path.Combine(dir, "pc_agent.py") + "\" --install", 120);
        if (log == null || log.IndexOf("NOT RUNNING", StringComparison.Ordinal) >= 0)
            throw new Exception("SmartDeck was copied but didn't start. Is another program using port 8765? Details are in agent_crash.log in " + dir);
        OpenSetup();
        say(100, "Done. The next step is in the window that just opened.");
    }

    public static void OpenSetup()
    {
        var i = new ProcessStartInfo(Path.Combine(dir, @"python\pythonw.exe"), "\"" + Path.Combine(dir, "pc_agent.py") + "\" --setup");
        i.UseShellExecute = false; i.WorkingDirectory = dir;
        Process.Start(i);
    }

    static int Uninstall()
    {
        dir = Path.GetDirectoryName(Assembly.GetExecutingAssembly().Location);
        if (!File.Exists(Path.Combine(dir, "pc_layout.default.json")) || !File.Exists(Path.Combine(dir, "pc_agent.py"))) return 1;
        if (MessageBox.Show("Remove SmartDeck from this PC?\n\nYour buttons, settings and the panel's key are deleted too. This can't be undone.\nThe panel keeps its software.",
            "SmartDeck", MessageBoxButtons.OKCancel, MessageBoxIcon.Question) != DialogResult.OK) return 0;
        if (!Foreign()) { Run("schtasks.exe", "/End /TN \"" + Task + "\"", 20); Run("schtasks.exe", "/Delete /F /TN \"" + Task + "\"", 20); }
        StopAgent();
        string menu = Environment.GetFolderPath(Environment.SpecialFolder.Programs);
        foreach (string f in new[] { Path.Combine(menu, "SmartDeck Editor.lnk"), Path.Combine(menu, @"Startup\SmartDeck PC Agent.cmd") })
            try { File.Delete(f); } catch (Exception) { }
        Registry.CurrentUser.DeleteSubKeyTree(Key, false);
        // this file is still running: a hidden command line removes the folder a moment later
        var i = new ProcessStartInfo("cmd.exe", "/c ping -n 3 127.0.0.1 >nul & rmdir /s /q \"" + dir + "\"");
        i.UseShellExecute = false; i.CreateNoWindow = true; i.WorkingDirectory = Path.GetTempPath();
        Process.Start(i);
        MessageBox.Show("SmartDeck is removed.", "SmartDeck");
        return 0;
    }

    class Window : Form
    {
        readonly Label text = new Label(); readonly ProgressBar bar = new ProgressBar(); readonly Button go = new Button();
        bool busy;

        public Window()
        {
            Text = "SmartDeck Setup"; Font = new Font("Segoe UI", 10); AutoScaleMode = AutoScaleMode.Dpi;
            ClientSize = new Size(460, 210); FormBorderStyle = FormBorderStyle.FixedDialog; MaximizeBox = false; StartPosition = FormStartPosition.CenterScreen;
            text.SetBounds(24, 20, 412, 96); bar.SetBounds(24, 122, 412, 12); bar.Visible = false; go.SetBounds(316, 154, 120, 36);
            text.Text = "This installs SmartDeck for your Windows account. It starts with Windows and takes about 200 MB.\n\nAfter that you connect the panel with a USB cable.";
            go.Text = "Install"; go.Click += Start; AcceptButton = go;
            Controls.Add(text); Controls.Add(bar); Controls.Add(go);
            FormClosing += delegate(object s, FormClosingEventArgs e) { if (busy) e.Cancel = true; };
        }

        void Start(object sender, EventArgs e)
        {
            if (go.Text == "Close") { Close(); return; }
            busy = true; go.Enabled = false; bar.Visible = true;
            var t = new Thread(delegate()
            {
                string end = null;
                try { Install(delegate(int p, string s) { BeginInvoke((Action)delegate { bar.Value = p; text.Text = s; }); }); }
                catch (Exception x) { end = x.Message; }
                BeginInvoke((Action)delegate { busy = false; go.Enabled = true; go.Text = end == null ? "Close" : "Try again"; if (end != null) { text.Text = end; bar.Visible = false; } });
            });
            t.IsBackground = true; t.Start();
        }
    }
}
