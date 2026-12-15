' llama-tray.vbs - double click: tray + stack in background, no cmd windows.
' pythonw is resolved dynamically: LLAMA_PYTHONW -> python.path next to this
' script (written by install.ps1) -> where pythonw.exe (Store alias in
' WindowsApps is skipped). C:\Python315 is NOT used: it does not exist on other PCs.
' The tray script is taken from this file's own folder, so InstallDir may differ.
Option Explicit
Dim sh, fso, ex, pyw, line, here
Set sh = CreateObject("WScript.Shell")
Set fso = CreateObject("Scripting.FileSystemObject")
here = fso.GetParentFolderName(WScript.ScriptFullName)

pyw = sh.ExpandEnvironmentStrings("%LLAMA_PYTHONW%")
If pyw = "%LLAMA_PYTHONW%" Then pyw = ""

If pyw = "" Then
  If fso.FileExists(here & "\python.path") Then
    pyw = fso.OpenTextFile(here & "\python.path", 1).ReadAll
    pyw = Trim(Replace(Replace(pyw, vbCr, ""), vbLf, ""))
  End If
End If

If pyw = "" Or Not fso.FileExists(pyw) Then
  pyw = here & "\runtime\python\pythonw.exe"
End If

If pyw = "" Or Not fso.FileExists(pyw) Then
  pyw = ""
  On Error Resume Next
  Set ex = sh.Exec("where pythonw.exe")
  If Err.Number = 0 Then
    Do While Not ex.StdOut.AtEndOfStream
      line = Trim(ex.StdOut.ReadLine())
      If line <> "" And InStr(LCase(line), "windowsapps") = 0 Then
        pyw = line
        Exit Do
      End If
    Loop
  End If
  On Error GoTo 0
End If

If pyw = "" Or Not fso.FileExists(pyw) Then
  MsgBox "pythonw.exe not found. Install Python 3.12+ from python.org" & vbCrLf & _
         "or set LLAMA_PYTHONW=<full path to pythonw.exe>.", 16, "Llama tray"
  WScript.Quit 1
End If

sh.Run """" & pyw & """ """ & here & "\llama-tray.py""", 0, False
