<#
.SYNOPSIS
  最上位の窓が「出た」「消えた」を、時刻（ミリ秒）・プロセス・題・クラス名つきで CSV に記録する（B-398）。

.DESCRIPTION
  「一瞬だけ窓が出て消える」の正体を突き止めるための見張り。Python も管理者の権限も要らない
  （Windows PowerShell 5.1 でも PowerShell 7 でも走る）。

  仕組み＝SetWinEventHook（EVENT_OBJECT_SHOW・HIDE・DESTROY・WINEVENT_OUTOFCONTEXT）で、
  ほかのプロセスの最上位の窓（GetAncestor(GA_ROOT) が自分）が出た・消えたを受け取る。
  出たときに、そのプロセスの名前・コマンドライン・親のプロセスをすぐ控える（一瞬で終わる
  プロセスは後からは調べられない）。消えたときは、出ていた時間（ミリ秒）を書く。

  止めるのは Ctrl+C（または -Minutes で時間を決める）。止めると、出ていた時間が -ShortMs より
  短かった窓の一覧を画面に出す＝これが「一瞬の窓」の候補。

.EXAMPLE
  powershell -ExecutionPolicy Bypass -File watch_windows.ps1
  # デスクトップに window_watch_年月日_時分秒.csv を書く。Ctrl+C で止める。

.EXAMPLE
  powershell -ExecutionPolicy Bypass -File watch_windows.ps1 -Minutes 60 -ShortMs 1000
#>
param(
    [string]$Out = "",
    [double]$Minutes = 0,
    [int]$ShortMs = 1500
)

$ErrorActionPreference = "Stop"

if (-not $Out) {
    $desk = [Environment]::GetFolderPath("Desktop")
    $Out = Join-Path $desk ("window_watch_{0:yyyyMMdd_HHmmss}.csv" -f (Get-Date))
}

if (-not ("RadioSimWindowWatch" -as [type])) {
Add-Type -TypeDefinition @'
using System;
using System.Collections.Generic;
using System.IO;
using System.Runtime.InteropServices;
using System.Text;

public static class RadioSimWindowWatch
{
    const uint EVENT_OBJECT_DESTROY = 0x8001;
    const uint EVENT_OBJECT_SHOW = 0x8002;
    const uint EVENT_OBJECT_HIDE = 0x8003;
    const uint WINEVENT_OUTOFCONTEXT = 0x0000;
    const uint WINEVENT_SKIPOWNPROCESS = 0x0002;
    const uint GA_ROOT = 2;
    const uint PROCESS_QUERY_LIMITED_INFORMATION = 0x1000;
    const uint TH32CS_SNAPPROCESS = 0x2;
    const uint PM_REMOVE = 0x1;

    delegate void WinEventProc(IntPtr hook, uint ev, IntPtr hwnd, int idObject, int idChild, uint thread, uint msTime);

    [StructLayout(LayoutKind.Sequential)]
    struct RECT { public int Left, Top, Right, Bottom; }

    [StructLayout(LayoutKind.Sequential)]
    struct MSG { public IntPtr hwnd; public uint message; public IntPtr wParam; public IntPtr lParam; public uint time; public int ptX; public int ptY; }

    [StructLayout(LayoutKind.Sequential, CharSet = CharSet.Unicode)]
    struct PROCESSENTRY32W
    {
        public uint dwSize; public uint cntUsage; public uint th32ProcessID; public IntPtr th32DefaultHeapID;
        public uint th32ModuleID; public uint cntThreads; public uint th32ParentProcessID; public int pcPriClassBase;
        public uint dwFlags;
        [MarshalAs(UnmanagedType.ByValTStr, SizeConst = 260)] public string szExeFile;
    }

    [DllImport("user32.dll")] static extern IntPtr SetWinEventHook(uint min, uint max, IntPtr hmod, WinEventProc proc, uint pid, uint tid, uint flags);
    [DllImport("user32.dll")] static extern bool UnhookWinEvent(IntPtr hook);
    [DllImport("user32.dll")] static extern IntPtr GetAncestor(IntPtr hwnd, uint flags);
    [DllImport("user32.dll")] static extern uint GetWindowThreadProcessId(IntPtr hwnd, out uint pid);
    [DllImport("user32.dll", CharSet = CharSet.Unicode)] static extern int GetWindowText(IntPtr hwnd, StringBuilder sb, int max);
    [DllImport("user32.dll", CharSet = CharSet.Unicode)] static extern int GetClassName(IntPtr hwnd, StringBuilder sb, int max);
    [DllImport("user32.dll")] static extern bool GetWindowRect(IntPtr hwnd, out RECT r);
    [DllImport("user32.dll")] static extern bool PeekMessage(out MSG msg, IntPtr hwnd, uint min, uint max, uint remove);
    [DllImport("user32.dll")] static extern bool TranslateMessage(ref MSG msg);
    [DllImport("user32.dll")] static extern IntPtr DispatchMessage(ref MSG msg);
    [DllImport("kernel32.dll")] static extern IntPtr OpenProcess(uint access, bool inherit, uint pid);
    [DllImport("kernel32.dll")] static extern bool CloseHandle(IntPtr h);
    [DllImport("kernel32.dll", CharSet = CharSet.Unicode)] static extern bool QueryFullProcessImageName(IntPtr h, uint flags, StringBuilder sb, ref uint size);
    [DllImport("kernel32.dll")] static extern IntPtr CreateToolhelp32Snapshot(uint flags, uint pid);
    [DllImport("kernel32.dll", CharSet = CharSet.Unicode)] static extern bool Process32FirstW(IntPtr snap, ref PROCESSENTRY32W e);
    [DllImport("kernel32.dll", CharSet = CharSet.Unicode)] static extern bool Process32NextW(IntPtr snap, ref PROCESSENTRY32W e);
    [DllImport("ntdll.dll")] static extern int NtQueryInformationProcess(IntPtr h, int cls, IntPtr buf, int len, out int ret);

    class Shown { public DateTime At; public string Row; }

    static WinEventProc proc;          // 生かしておく（GC に回収されるとフックが落ちる）
    static IntPtr hook;
    static StreamWriter w;
    static Dictionary<IntPtr, Shown> shown = new Dictionary<IntPtr, Shown>();
    public static List<string> Short = new List<string>();
    public static int ShortMs = 1500;
    public static int Count = 0;

    public static void Start(string path, int shortMs)
    {
        ShortMs = shortMs;
        w = new StreamWriter(path, false, new UTF8Encoding(true));
        w.WriteLine("time,event,visible_ms,pid,process,parent_pid,parent_process,title,class,width,height,command_line");
        w.Flush();
        proc = new WinEventProc(OnEvent);
        hook = SetWinEventHook(EVENT_OBJECT_DESTROY, EVENT_OBJECT_HIDE, IntPtr.Zero, proc, 0, 0,
                               WINEVENT_OUTOFCONTEXT | WINEVENT_SKIPOWNPROCESS);
        if (hook == IntPtr.Zero) throw new InvalidOperationException("SetWinEventHook failed");
    }

    public static void Pump()
    {
        MSG m;
        while (PeekMessage(out m, IntPtr.Zero, 0, 0, PM_REMOVE)) { TranslateMessage(ref m); DispatchMessage(ref m); }
    }

    public static void Stop()
    {
        if (hook != IntPtr.Zero) { UnhookWinEvent(hook); hook = IntPtr.Zero; }
        if (w != null) { w.Flush(); w.Dispose(); w = null; }
    }

    static string Csv(string s)
    {
        if (s == null) return "";
        if (s.IndexOfAny(new char[] { ',', '"', '\r', '\n' }) < 0) return s;
        return "\"" + s.Replace("\"", "\"\"") + "\"";
    }

    static string ImagePath(uint pid)
    {
        IntPtr h = OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, false, pid);
        if (h == IntPtr.Zero) return "";
        try
        {
            StringBuilder sb = new StringBuilder(1024); uint n = 1024;
            return QueryFullProcessImageName(h, 0, sb, ref n) ? sb.ToString() : "";
        }
        finally { CloseHandle(h); }
    }

    static string CommandLine(uint pid)
    {
        IntPtr h = OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, false, pid);
        if (h == IntPtr.Zero) return "";
        IntPtr buf = Marshal.AllocHGlobal(8192);
        try
        {
            int ret;
            if (NtQueryInformationProcess(h, 60, buf, 8192, out ret) != 0) return "";   // ProcessCommandLineInformation
            int len = Marshal.ReadInt16(buf) & 0xFFFF;
            IntPtr text = Marshal.ReadIntPtr(buf, IntPtr.Size);                         // UNICODE_STRING.Buffer
            return len > 0 && text != IntPtr.Zero ? Marshal.PtrToStringUni(text, len / 2) : "";
        }
        catch { return ""; }
        finally { Marshal.FreeHGlobal(buf); CloseHandle(h); }
    }

    static void Parent(uint pid, out uint ppid, out string pname, out string name)
    {
        ppid = 0; pname = ""; name = "";
        IntPtr snap = CreateToolhelp32Snapshot(TH32CS_SNAPPROCESS, 0);
        if (snap == IntPtr.Zero || snap == new IntPtr(-1)) return;
        Dictionary<uint, PROCESSENTRY32W> all = new Dictionary<uint, PROCESSENTRY32W>();
        try
        {
            PROCESSENTRY32W e = new PROCESSENTRY32W();
            e.dwSize = (uint)Marshal.SizeOf(typeof(PROCESSENTRY32W));
            if (Process32FirstW(snap, ref e))
                do { all[e.th32ProcessID] = e; } while (Process32NextW(snap, ref e));
        }
        finally { CloseHandle(snap); }
        PROCESSENTRY32W me;
        if (!all.TryGetValue(pid, out me)) return;
        name = me.szExeFile; ppid = me.th32ParentProcessID;
        PROCESSENTRY32W p;
        if (all.TryGetValue(ppid, out p)) pname = p.szExeFile;
    }

    static void OnEvent(IntPtr hk, uint ev, IntPtr hwnd, int idObject, int idChild, uint thread, uint msTime)
    {
        try
        {
            if (hwnd == IntPtr.Zero || idObject != 0 || idChild != 0) return;
            DateTime at = DateTime.Now.AddMilliseconds(-(double)unchecked((uint)Environment.TickCount - msTime));
            string ts = at.ToString("yyyy-MM-dd HH:mm:ss.fff");
            if (ev == EVENT_OBJECT_SHOW)
            {
                if (GetAncestor(hwnd, GA_ROOT) != hwnd) return;
                uint pid; GetWindowThreadProcessId(hwnd, out pid);
                StringBuilder t = new StringBuilder(512); GetWindowText(hwnd, t, 512);
                StringBuilder c = new StringBuilder(256); GetClassName(hwnd, c, 256);
                RECT r; GetWindowRect(hwnd, out r);
                uint ppid; string pname, name; Parent(pid, out ppid, out pname, out name);
                string path = ImagePath(pid);
                string proc = path != "" ? Path.GetFileName(path) : name;
                string row = Csv(proc) + "," + Csv(t.ToString()) + "," + Csv(c.ToString()) + ","
                           + (r.Right - r.Left) + "," + (r.Bottom - r.Top);
                w.WriteLine(ts + ",show,," + pid + "," + Csv(proc) + "," + ppid + "," + Csv(pname) + ","
                            + Csv(t.ToString()) + "," + Csv(c.ToString()) + "," + (r.Right - r.Left) + ","
                            + (r.Bottom - r.Top) + "," + Csv(CommandLine(pid)));
                w.Flush();
                Count++;
                Shown s = new Shown(); s.At = at;
                s.Row = pid + " " + proc + "（親 " + ppid + " " + pname + "）題「" + t + "」クラス " + c
                        + " " + (r.Right - r.Left) + "x" + (r.Bottom - r.Top);
                shown[hwnd] = s;
            }
            else
            {
                Shown s;
                if (!shown.TryGetValue(hwnd, out s)) return;
                shown.Remove(hwnd);
                int ms = (int)(at - s.At).TotalMilliseconds;
                w.WriteLine(ts + "," + (ev == EVENT_OBJECT_HIDE ? "hide" : "destroy") + "," + ms + ",,,,,,,,,");
                w.Flush();
                if (ms < ShortMs) Short.Add(s.At.ToString("HH:mm:ss.fff") + "  " + ms + " ms  " + s.Row);
            }
        }
        catch { }
    }
}
'@
}

[RadioSimWindowWatch]::Start($Out, $ShortMs)
Write-Host "見張りを始めました。記録先: $Out"
if ($Minutes -gt 0) { Write-Host ("{0} 分で止まります（Ctrl+C でも止まります）。" -f $Minutes) }
else { Write-Host "止めるときは Ctrl+C を押してください。" }

$deadline = if ($Minutes -gt 0) { (Get-Date).AddMinutes($Minutes) } else { [DateTime]::MaxValue }
try {
    while ((Get-Date) -lt $deadline) {
        [RadioSimWindowWatch]::Pump()
        Start-Sleep -Milliseconds 15
    }
}
finally {
    [RadioSimWindowWatch]::Pump()
    [RadioSimWindowWatch]::Stop()
    Write-Host ""
    Write-Host ("止めました。出た窓 {0} 個を記録しました: {1}" -f [RadioSimWindowWatch]::Count, $Out)
    $short = [RadioSimWindowWatch]::Short
    if ($short.Count -eq 0) {
        Write-Host ("{0} ミリ秒より早く消えた窓はありませんでした。" -f $ShortMs)
    } else {
        Write-Host ("{0} ミリ秒より早く消えた窓（一瞬の窓の候補）:" -f $ShortMs)
        foreach ($line in $short) { Write-Host "  $line" }
    }
}
