' Launch the text-to-speech tool without a console window.
' Double-click this file to start. To restart: right-click the
' on-screen icon and choose the restart item (just above Exit).
' NOTE: keep this file ASCII-only (wscript reads VBS as ANSI).
Set fso = CreateObject("Scripting.FileSystemObject")
Set WshShell = CreateObject("WScript.Shell")

q = Chr(34) ' double quote
scriptDir = fso.GetParentFolderName(WScript.ScriptFullName)
mainPy = scriptDir & "\main.py"
home = WshShell.ExpandEnvironmentStrings("%USERPROFILE%")

' Find a real pythonw.exe. Bare "pythonw" is only used as a last
' resort because pyenv-win shims are .bat files that
' WshShell.Run cannot resolve from a bare command name.
pythonw = ""
candidates = Array( _
    home & "\.pyenv\pyenv-win\versions\3.10.11\pythonw.exe", _
    home & "\AppData\Local\Programs\Python\Python312\pythonw.exe", _
    home & "\AppData\Local\Programs\Python\Python311\pythonw.exe", _
    home & "\AppData\Local\Programs\Python\Python310\pythonw.exe")

For Each c In candidates
    If pythonw = "" And fso.FileExists(c) Then pythonw = c
Next

shim = home & "\.pyenv\pyenv-win\shims\pythonw.bat"

If pythonw <> "" Then
    WshShell.Run q & pythonw & q & " " & q & mainPy & q, 0, False
ElseIf fso.FileExists(shim) Then
    ' Fallback after a pyenv Python upgrade: run the shim through cmd.
    WshShell.Run "cmd /c " & q & q & shim & q & " " & q & mainPy & q & q, 0, False
Else
    ' Last resort: whatever pythonw resolves to on PATH.
    WshShell.Run "pythonw " & q & mainPy & q, 0, False
End If

Set WshShell = Nothing
Set fso = Nothing
