' Hidden launcher for scheduled tasks - WAIT variant (2026-11-15)
' Usage: wscript.exe _run_hidden_wait.vbs <command> [args...]
' Runs the command fully hidden (window style 0) AND waits for it to finish,
' returning the child process exit code so Task Scheduler semantics are preserved.
Set args = WScript.Arguments
If args.Count < 1 Then WScript.Quit 1
cmd = """" & args(0) & """"
extra = ""
For i = 1 To args.Count - 1
  a = args(i)
  If InStr(a, " ") > 0 Then a = """" & a & """"
  extra = extra & " " & a
Next
rc = CreateObject("WScript.Shell").Run(cmd & extra, 0, True)
WScript.Quit rc
