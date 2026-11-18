@echo off
rem Runs the Python fake claude (claude.py) for a Windows caller that resolves PATH through
rem PATHEXT (Python's shutil.which, cmd.exe). No %%* below: cmd.exe cuts it at the first
rem newline, so claude.py reads its arguments from this cmd.exe's command line instead.
rem PK_PYTHON picks the interpreter. See tests/README.md.
setlocal
set "PK_FAKE_VIA_CMD=1"
if not defined PK_PYTHON set "PK_PYTHON=python"
"%PK_PYTHON%" "%~dp0claude.py"
exit /b %ERRORLEVEL%
