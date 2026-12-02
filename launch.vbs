' Silent launcher for the desktop shortcut. Keep this file ASCII only.
' python\ is bundled -> start airsweep.py without a console window (it opens its own Edge app window).
' python\ broken or missing -> run Airsweep.bat in a minimized window (not hidden): it removes the internet mark from
' start.ps1 (otherwise RemoteSigned refuses it), restores Python and starts the program.
Option Explicit
Dim fso, sh, dir, py
Set fso = CreateObject("Scripting.FileSystemObject")
Set sh = CreateObject("WScript.Shell")
dir = fso.GetParentFolderName(WScript.ScriptFullName)
py = dir & "\python\pythonw.exe"
sh.CurrentDirectory = dir
If fso.FileExists(py) And fso.FileExists(dir & "\python\python311.dll") And fso.FileExists(dir & "\python\python311._pth") Then
    sh.Run """" & py & """ airsweep.py", 0, False
Else
    sh.Run "cmd.exe /c """"" & dir & "\Airsweep.bat"" --hidden""", 7, False
End If
