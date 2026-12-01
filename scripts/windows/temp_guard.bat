@echo off
REM ============================================================
REM Package-local TEMP guard (ASCII-only, CRLF).
REM
REM Why: uv installs dependencies by unpacking / downloading wheels
REM into %TEMP%\.tmpXXXX. On sandboxed / locked-down hosts the system
REM TEMP directory can be non-writable, which makes uv fail with:
REM   Failed to install: ...  Access is denied. (os error 5)
REM     at path "...\AppData\Local\Temp\.tmpXXXX"
REM
REM This package is portable and must not depend on the user profile,
REM so route TEMP/TMP (and uv cache when unset) into <package>\bin\tmp
REM instead of %LOCALAPPDATA%. bin/ is ignored by git and safe to clean.
REM
REM Opt-out (advanced): set ZJT_USE_SYSTEM_TEMP=1 to keep the system TEMP.
REM ============================================================

if "%ZJT_USE_SYSTEM_TEMP%"=="1" exit /b 0
if "%ZJT_TEMP_GUARD%"=="1" exit /b 0
set "ZJT_TEMP_GUARD=1"

REM Resolve package root: this file lives in <root>\scripts\windows\.
set "ZJT_ROOT=%~dp0..\.."
for %%I in ("%ZJT_ROOT%") do set "ZJT_ROOT=%%~fI"

set "ZJT_TMP=%ZJT_ROOT%\bin\tmp"
if not exist "%ZJT_TMP%" mkdir "%ZJT_TMP%" >nul 2>&1

if exist "%ZJT_TMP%" (
    set "TEMP=%ZJT_TMP%"
    set "TMP=%ZJT_TMP%"
    if "%UV_CACHE_DIR%"=="" set "UV_CACHE_DIR=%ZJT_ROOT%\bin\uv-cache"
)

REM Echo outside the block above so %TEMP% reflects the new value
REM without depending on the caller having delayed expansion enabled.
if exist "%ZJT_TMP%" (
    echo [INFO] package temp dir: %TEMP%
) else (
    echo [WARN] package temp dir not writable: %ZJT_TMP% - keeping system TEMP
)

exit /b 0
