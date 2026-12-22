@echo off
setlocal
cd /d "%~dp0"
where uv >nul 2>&1
if not errorlevel 1 (
  uv run --no-project --python ">=3.10" python start_pwa.py %*
  goto done
)
where py >nul 2>&1
if errorlevel 1 (
  python start_pwa.py %*
) else (
  py -3 start_pwa.py %*
)
:done
if errorlevel 1 pause
