' Double-click to stop the server and overlay started from this folder.
Set fso = CreateObject("Scripting.FileSystemObject")
here = fso.GetParentFolderName(WScript.ScriptFullName)
Set wmi = GetObject("winmgmts:\\.\root\cimv2")
count = 0
On Error Resume Next  ' a process may exit while we are looping
For Each p In wmi.ExecQuery("SELECT * FROM Win32_Process WHERE Name LIKE 'py%'")
    cmd = ""
    cmd = "" & p.CommandLine  ' a Null here would make the If below misfire
    For Each f In Array("server.py", "overlay.py")
        If InStr(1, cmd, fso.BuildPath(here, f), vbTextCompare) > 0 Then
            If p.Terminate() = 0 Then count = count + 1
            Exit For
        End If
    Next
Next
If count = 0 Then msg = "Nothing to stop." Else msg = "Stopped."
CreateObject("WScript.Shell").Popup msg, 3, "Lyrics Overlay", 64
