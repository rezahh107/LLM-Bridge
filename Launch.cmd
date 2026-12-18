@echo off
setlocal
cd /d "%~dp0" || exit /b 1
where uv >nul 2>nul
if errorlevel 1 if exist "%USERPROFILE%\.local\bin\uv.exe" set "PATH=%USERPROFILE%\.local\bin;%PATH%"
where uv >nul 2>nul
if errorlevel 1 (
  echo Install uv using the link in README.md, then open Launch.cmd again.
  if /i not "%~1"=="--smoke" pause
  exit /b 1
)
uv run --locked python app.py %*
if errorlevel 1 (
  echo Bridge could not start. See the error above.
  if /i not "%~1"=="--smoke" pause
  exit /b 1
)
