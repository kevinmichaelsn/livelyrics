' Double-click this to start everything with no windows.
Set sh = CreateObject("WScript.Shell")
sh.CurrentDirectory = CreateObject("Scripting.FileSystemObject").GetParentFolderName(WScript.ScriptFullName)
sh.Environment("Process")("SILENT") = "1"
If sh.Run("cmd /c .\run.bat", 0, True) <> 0 Then
    MsgBox "Could not start. Double-click run.bat to see why.", 48, "Lyrics Overlay"
End If