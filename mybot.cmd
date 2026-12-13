@echo off
if /I "%~1"=="doctor" (
    shift
    python "%~dp0doctor.py" %*
) else (
    python "%~dp0tui.py" %*
)
