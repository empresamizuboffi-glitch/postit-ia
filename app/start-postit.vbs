Set fso = CreateObject("Scripting.FileSystemObject")
d = fso.GetParentFolderName(WScript.ScriptFullName)
CreateObject("Wscript.Shell").Run """" & d & "\runtime\pythonw.exe"" """ & d & "\postit_ia.py""", 0, False
