@echo off
rem BleLIZA batch cleanup: merge by distance, reset vectors and clear custom
rem normals in every .blend file of a folder. Edit the three paths below,
rem then double-click this file. Start with DRY_RUN=1 to only get a report.

set BLENDER="C:\Program Files\Blender Foundation\Blender 3.6\blender.exe"
set INPUT=D:\scenes
set OUTPUT=D:\scenes_clean

rem 1 = analyse only, save nothing. 0 = write cleaned copies to OUTPUT.
set DRY_RUN=1
rem Add --recursive to EXTRA to include sub folders.
set EXTRA=--recursive

set SCRIPT="%~dp0batch_clean_normals.py"
if "%DRY_RUN%"=="1" (
    %BLENDER% -b --factory-startup --python %SCRIPT% -- --input "%INPUT%" --dry-run --report "%OUTPUT%\dry_run_report.csv" %EXTRA%
) else (
    %BLENDER% -b --factory-startup --python %SCRIPT% -- --input "%INPUT%" --output "%OUTPUT%" %EXTRA%
)
echo.
echo Finished with exit code %ERRORLEVEL%. See the CSV report in %OUTPUT%.
pause
