# Build a portable Windows bundle for ViPDFTranslate (no Docker, no Python install).
# Output: dist\ViPDFTranslate-portable-win64\  and  dist\ViPDFTranslate-portable-win64.zip
#
# All runtime paths are relative to the bundle folder (%~dp0). Nothing is hardcoded
# to this machine (no C:\Users\..., no system Python on PATH).
#
# Usage:
#   powershell -ExecutionPolicy Bypass -File scripts\build_portable.ps1
#   powershell -ExecutionPolicy Bypass -File scripts\build_portable.ps1 -Force   # wipe python runtime and rebuild

param(
    [switch]$Force,
    [switch]$SkipZip
)

$ErrorActionPreference = "Stop"
$root = Split-Path $PSScriptRoot -Parent
$dist = Join-Path $root "dist\ViPDFTranslate-portable-win64"
$pyDir = Join-Path $dist "python"
$cache = Join-Path $env:TEMP "vipdf_portable_cache"
New-Item -ItemType Directory -Force -Path $cache | Out-Null

if ($Force -and (Test-Path $dist)) {
    $resolvedDist = [IO.Path]::GetFullPath($dist).TrimEnd('\')
    $expectedDist = [IO.Path]::GetFullPath((Join-Path $root "dist\ViPDFTranslate-portable-win64")).TrimEnd('\')
    if (-not $resolvedDist.Equals($expectedDist, [StringComparison]::OrdinalIgnoreCase)) {
        throw "Refusing to clean unexpected output path: $resolvedDist"
    }
    Write-Host "[0/7] -Force: removing previous portable bundle..." -ForegroundColor Yellow
    Remove-Item -LiteralPath $resolvedDist -Recurse -Force
}
New-Item -ItemType Directory -Force -Path $dist | Out-Null

$needRuntime = -not (Test-Path (Join-Path $pyDir "python.exe"))

if ($needRuntime) {
    $ver = "3.11.9"
    $zip = Join-Path $cache "python-$ver-embed-amd64.zip"
    $url = "https://www.python.org/ftp/python/$ver/python-$ver-embed-amd64.zip"

    Write-Host "[1/7] Downloading embedded Python $ver..." -ForegroundColor Cyan
    if (-not (Test-Path $zip)) {
        Invoke-WebRequest -Uri $url -OutFile $zip -UseBasicParsing
    }

    Write-Host "[2/7] Extracting runtime..." -ForegroundColor Cyan
    if (Test-Path $pyDir) { Remove-Item $pyDir -Recurse -Force }
    Expand-Archive -Path $zip -DestinationPath $pyDir -Force

    Write-Host "[3/7] Enabling site-packages..." -ForegroundColor Cyan
    $pth = Get-ChildItem $pyDir -Filter "python*._pth" | Select-Object -First 1
    if (-not $pth) { throw "No ._pth file found in embedded python" }
    $lines = @()
    foreach ($ln in (Get-Content $pth.FullName)) {
        if ($ln -match '^#\s*import site') { $lines += "import site" } else { $lines += $ln }
    }
    $lines += "Lib\site-packages"
    Set-Content -LiteralPath $pth.FullName -Value $lines -Encoding ASCII

    Write-Host "[4/7] Bootstrapping pip..." -ForegroundColor Cyan
    $getpip = Join-Path $cache "get-pip.py"
    if (-not (Test-Path $getpip)) {
        Invoke-WebRequest -Uri "https://bootstrap.pypa.io/get-pip.py" -OutFile $getpip -UseBasicParsing
    }
    & (Join-Path $pyDir "python.exe") $getpip --no-warn-script-location 2>&1 | Out-Null
    if ($LASTEXITCODE -ne 0) { throw "pip bootstrap failed" }
} else {
    Write-Host "[1-4/7] Embedded Python already present - reusing runtime" -ForegroundColor Green
}

$bundlePy = Join-Path $pyDir "python.exe"

Write-Host "[5/7] Installing current ViPDFTranslate into the bundle..." -ForegroundColor Cyan
Push-Location $root
try {
    $prevEAP = $ErrorActionPreference
    $ErrorActionPreference = "Continue"
    $out = & $bundlePy -m pip install --no-warn-script-location --disable-pip-version-check hatchling 2>&1
    $rc = $LASTEXITCODE
    $ErrorActionPreference = $prevEAP
    if ($rc -ne 0) { Write-Host ($out | Select-Object -Last 8); throw "pip install hatchling failed ($rc)" }

    $ErrorActionPreference = "Continue"
    $out = & $bundlePy -m pip install --no-warn-script-location --disable-pip-version-check --no-build-isolation --upgrade --force-reinstall --no-cache-dir . 2>&1
    $rc = $LASTEXITCODE
    $ErrorActionPreference = $prevEAP
    if ($rc -ne 0) { Write-Host ($out | Select-Object -Last 20); throw "pip install vipdftranslate failed: $rc" }
    $ok = $out | Where-Object { $_ -match "Successfully installed" }
    if ($ok) { Write-Host "  $($ok | Select-Object -Last 1)" -ForegroundColor Green }

    # Keep the portable bundle on the same PDF engine pair as pyproject.toml.
    $out = & $bundlePy -m pip install --no-warn-script-location --disable-pip-version-check --upgrade --no-cache-dir "babeldoc==0.6.4" "pymupdf>=1.26.7,<1.27.0" 2>&1
    $rc = $LASTEXITCODE
    if ($rc -ne 0) { Write-Host ($out | Select-Object -Last 20); throw "pip install PDF engine failed: $rc" }

    # pip records the absolute local checkout in PEP 610 metadata when a
    # project is installed from '.'.  It is not needed at runtime and would
    # leak the build machine path into an otherwise relocatable bundle.
    $sitePackages = Join-Path $pyDir "Lib\site-packages"
    $projectMetadata = Get-ChildItem -LiteralPath $sitePackages -Directory -Filter "vipdftranslate-*.dist-info"
    foreach ($metadataDir in $projectMetadata) {
        $directUrl = Join-Path $metadataDir.FullName "direct_url.json"
        if (Test-Path -LiteralPath $directUrl) {
            Remove-Item -LiteralPath $directUrl -Force
        }
    }

    $ErrorActionPreference = "Continue"
    $check = & $bundlePy -c @"
import importlib.metadata, pathlib, vipdftranslate, babeldoc, docx, pymupdf
from vipdftranslate.textnorm import clean_vi_text
from vipdftranslate.render.docx_exporter import write_flow_docx
p = pathlib.Path(vipdftranslate.__file__).parent
assert importlib.metadata.version('babeldoc') == '0.6.4', 'BabelDOC 0.6.4 is required'
assert tuple(map(int, pymupdf.VersionBind.split('.')[:3])) >= (1, 26, 7), 'PyMuPDF >=1.26.7 is required'
html = (p / 'web' / 'index.html').read_text(encoding='utf-8')
assert 'docx-chip' in html and 'export_docx' in html, 'old WebUI in bundle'
assert 'save-panel' in html and 'preview-frame' in html, 'save UI missing from bundle WebUI'
assert 'settings-sheet' in html and 'history-list' in html, 'workspace UI missing from bundle WebUI'
assert 'preserve_table_lines' in html and 'preserve_graphics' in html, 'PDF layout controls missing from bundle WebUI'
assert (p / 'textnorm.py').is_file()
assert (p / 'render' / 'docx_exporter.py').is_file()
assert (p / 'translator' / 'translator_impl' / 'gemini.py').is_file()
assert 'NativePickerError' in (p / 'http_api.py').read_text(encoding='utf-8')
assert '_merge_inline_text_fragments' in (p / 'render' / 'flow_renderer.py').read_text(encoding='utf-8')
assert not any(p.parent.glob('vipdftranslate-*.dist-info/direct_url.json')), 'build path metadata leaked into bundle'
assert clean_vi_text('A\x03B') == 'A B'
print('bundle imports OK', vipdftranslate.__version__, 'docx+flow')
"@ 2>&1
    $rc = $LASTEXITCODE
    $ErrorActionPreference = $prevEAP
    Write-Host "  $check"
    if ($rc -ne 0) { throw "bundle self-check failed" }
} finally {
    Pop-Location
}

Write-Host "[6/7] Warming BabelDOC assets into bundle .\data\ ..." -ForegroundColor Cyan
$dataConfig = Join-Path $dist "data\config"
$dataCache = Join-Path $dist "data\cache"
# babeldoc hardcodes its cache under Path.home() (~/.cache/babeldoc).
# Redirect USERPROFILE into the bundle so models/fonts ship INSIDE the
# folder and the app works offline on another PC.
$dataHome = Join-Path $dist "data\home"
New-Item -ItemType Directory -Force -Path $dataConfig | Out-Null
New-Item -ItemType Directory -Force -Path $dataCache | Out-Null
New-Item -ItemType Directory -Force -Path (Join-Path $dataHome ".cache") | Out-Null
$prevCfg = $env:VIPDF_CONFIG_DIR
$prevCache = $env:VIPDF_CACHE_DIR
$prevProfile = $env:USERPROFILE
$env:VIPDF_CONFIG_DIR = $dataConfig
$env:VIPDF_CACHE_DIR = $dataCache
$env:USERPROFILE = $dataHome
$env:PYTHONNOUSERSITE = "1"
try {
    $prevEAP = $ErrorActionPreference
    $ErrorActionPreference = "Continue"
    & $bundlePy -m vipdftranslate.main --warmup
    $rc = $LASTEXITCODE
    $ErrorActionPreference = $prevEAP
    if ($rc -ne 0) {
        Write-Host "  warmup exited rc=$rc - retrying once..." -ForegroundColor Yellow
        & $bundlePy -m vipdftranslate.main --warmup
    }
} finally {
    if ($null -eq $prevCfg) { Remove-Item Env:VIPDF_CONFIG_DIR -ErrorAction SilentlyContinue } else { $env:VIPDF_CONFIG_DIR = $prevCfg }
    if ($null -eq $prevCache) { Remove-Item Env:VIPDF_CACHE_DIR -ErrorAction SilentlyContinue } else { $env:VIPDF_CACHE_DIR = $prevCache }
    if ($null -eq $prevProfile) { Remove-Item Env:USERPROFILE -ErrorAction SilentlyContinue } else { $env:USERPROFILE = $prevProfile }
}

# Fail loudly if the offline assets did not land inside the bundle -
# otherwise the app would need internet on the target PC.
# vipdftranslate.__init__ redirects babeldoc.CACHE_FOLDER to VIPDF_CACHE_DIR/babeldoc.
$requiredAssets = @(
    (Join-Path $dataCache "babeldoc\models\doclayout_yolo_docstructbench_imgsz1024.onnx"),
    (Join-Path $dataCache "babeldoc\fonts\NotoSans-Regular.ttf")
)
foreach ($asset in $requiredAssets) {
    if (-not (Test-Path $asset)) {
        throw "Missing offline asset in bundle: $asset`nRun warmup with VIPDF_CACHE_DIR=$dataCache and rebuild."
    }
}
Write-Host "  offline assets verified inside bundle" -ForegroundColor Green

Write-Host "[7/7] Writing launchers (paths relative to this folder only)..." -ForegroundColor Cyan

# Shared env block: %~dp0 = this bundle, never a machine-specific path.
# PATH is only prepended with THIS bundle's python so child processes find DLLs;
# system PATH is still inherited (git, etc.) and never replaced.
$launcherPreamble = @'
@echo off
setlocal EnableExtensions
set "VIPDF_HOME=%~dp0"
if "%VIPDF_HOME:~-1%"=="\" set "VIPDF_HOME=%VIPDF_HOME:~0,-1%"
set "VIPDF_CONFIG_DIR=%VIPDF_HOME%\data\config"
set "VIPDF_CACHE_DIR=%VIPDF_HOME%\data\cache"
set "VIPDF_JOBS_DIR=%VIPDF_HOME%\data\jobs"
if not exist "%VIPDF_JOBS_DIR%" mkdir "%VIPDF_JOBS_DIR%"
rem Redirect user-profile caches (babeldoc models/fonts, tiktoken) into the
rem bundle so nothing is written to C:\Users\... and no download is needed.
set "VIPDF_OLD_PROFILE=%USERPROFILE%"
if not exist "%VIPDF_HOME%\data\home\.cache" mkdir "%VIPDF_HOME%\data\home\.cache"
set "USERPROFILE=%VIPDF_HOME%\data\home"
set "PYTHONNOUSERSITE=1"
set "PYTHONUTF8=1"
set "PYTHONHOME="
set "PYTHONPATH="
set "PATH=%VIPDF_HOME%\python;%VIPDF_HOME%\python\Scripts;%PATH%"
if not exist "%VIPDF_HOME%\python\python.exe" (
  echo [ViPDFTranslate] Khong tim thay python\python.exe trong thu muc nay.
  echo Hay giai nen nguyen folder ViPDFTranslate-portable-win64 roi chay lai.
  pause
  exit /b 1
)
'@

$nl = "`r`n"
$webuiCmd = $launcherPreamble.TrimEnd() + $nl + @'
echo Dong cua so nay de tat WebUI va giai phong cong.
echo.
start "" /b powershell -NoProfile -ExecutionPolicy Bypass -Command "$u='https://127.0.0.1:7870/'; [Net.ServicePointManager]::ServerCertificateValidationCallback={$true}; $ok=$false; for($i=0;$i -lt 90;$i++){ try { $w=New-Object Net.WebClient; $null=$w.DownloadString($u); $ok=$true; break } catch { Start-Sleep -Milliseconds 500 } }; if(-not $ok){ exit 0 } else { Start-Process $u }"
"%VIPDF_HOME%\python\python.exe" -m vipdftranslate.main --gui --server-port 7870
endlocal
'@
Set-Content -LiteralPath (Join-Path $dist "run-webui.cmd") -Value $webuiCmd -Encoding ASCII

$webuiHttpCmd = $launcherPreamble.TrimEnd() + $nl + @'
echo Dong cua so nay de tat WebUI va giai phong cong.
echo.
start "" /b powershell -NoProfile -ExecutionPolicy Bypass -Command "$u='http://127.0.0.1:7870/'; $ok=$false; for($i=0;$i -lt 90;$i++){ try { $w=New-Object Net.WebClient; $null=$w.DownloadString($u); $ok=$true; break } catch { Start-Sleep -Milliseconds 500 } }; if(-not $ok){ exit 0 } else { Start-Process $u }"
"%VIPDF_HOME%\python\python.exe" -m vipdftranslate.main --gui --server-port 7870 --disable-https
endlocal
'@
Set-Content -LiteralPath (Join-Path $dist "run-webui-http.cmd") -Value $webuiHttpCmd -Encoding ASCII

$cliCmd = $launcherPreamble.TrimEnd() + $nl + @'
if "%~1"=="" (
  echo Usage: run-cli.cmd input.pdf [--service google]
  echo        run-cli.cmd --help
  endlocal
  exit /b 1
)
"%VIPDF_HOME%\python\python.exe" -m vipdftranslate.main %*
set "RC=%ERRORLEVEL%"
if not "%RC%"=="0" pause
endlocal & exit /b %RC%
'@
Set-Content -LiteralPath (Join-Path $dist "run-cli.cmd") -Value $cliCmd -Encoding ASCII

$vtCmd = $launcherPreamble.TrimEnd() + $nl + @'
"%VIPDF_HOME%\python\python.exe" -m vipdftranslate.main %*
endlocal & exit /b %ERRORLEVEL%
'@
Set-Content -LiteralPath (Join-Path $dist "vipdftranslate.cmd") -Value $vtCmd -Encoding ASCII

# Native-looking entry point for users who expect an .exe.  The tiny launcher
# discovers its own directory at runtime and delegates to the relative CMD
# launchers above; it never embeds a build-machine path.  Windows 10/11 ships
# the .NET Framework compiler/runtime used here, so target PCs install nothing.
$launcherSource = @'
using System;
using System.Diagnostics;
using System.IO;
using System.Text;

internal static class ViPDFTranslateLauncher
{
    private static string Quote(string value)
    {
        if (value.Length > 0 && value.IndexOfAny(new[] { ' ', '\t', '\n', '\v', '"' }) < 0)
            return value;
        var result = new StringBuilder("\"");
        var slashes = 0;
        foreach (var ch in value)
        {
            if (ch == '\\')
            {
                slashes++;
                continue;
            }
            if (ch == '"')
            {
                result.Append('\\', slashes * 2 + 1).Append(ch);
                slashes = 0;
                continue;
            }
            result.Append('\\', slashes).Append(ch);
            slashes = 0;
        }
        result.Append('\\', slashes * 2).Append('"');
        return result.ToString();
    }

    public static int Main(string[] args)
    {
        var root = AppDomain.CurrentDomain.BaseDirectory.TrimEnd(Path.DirectorySeparatorChar);
        var script = Path.Combine(root, args.Length == 0 ? "run-webui.cmd" : "vipdftranslate.cmd");
        if (!File.Exists(script))
        {
            Console.Error.WriteLine("ViPDFTranslate launcher is incomplete: " + script);
            return 2;
        }

        var forwarded = Array.ConvertAll(args, Quote);
        var command = "\"" + script + "\"";
        if (forwarded.Length > 0)
            command += " " + String.Join(" ", forwarded);
        var start = new ProcessStartInfo
        {
            FileName = Environment.GetEnvironmentVariable("ComSpec") ?? Path.Combine(Environment.SystemDirectory, "cmd.exe"),
            Arguments = "/d /s /c \"" + command + "\"",
            WorkingDirectory = root,
            UseShellExecute = false
        };
        try
        {
            using (var process = Process.Start(start))
            {
                process.WaitForExit();
                return process.ExitCode;
            }
        }
        catch (Exception error)
        {
            Console.Error.WriteLine("Cannot start ViPDFTranslate: " + error.Message);
            return 3;
        }
    }
}
'@
$launcherCs = Join-Path $cache "ViPDFTranslateLauncher.cs"
Set-Content -LiteralPath $launcherCs -Value $launcherSource -Encoding UTF8
$cscCandidates = @(
    (Get-Command csc.exe -ErrorAction SilentlyContinue | Select-Object -ExpandProperty Source -First 1),
    (Join-Path $env:WINDIR "Microsoft.NET\Framework64\v4.0.30319\csc.exe"),
    (Join-Path $env:WINDIR "Microsoft.NET\Framework\v4.0.30319\csc.exe")
) | Where-Object { $_ -and (Test-Path -LiteralPath $_) }
$csc = $cscCandidates | Select-Object -First 1
if (-not $csc) { throw "Cannot find the Windows C# compiler needed for ViPDFTranslate.exe" }
$launcherExe = Join-Path $dist "ViPDFTranslate.exe"
& $csc /nologo /target:exe /platform:x64 /optimize+ "/out:$launcherExe" $launcherCs
if ($LASTEXITCODE -ne 0 -or -not (Test-Path -LiteralPath $launcherExe)) {
    throw "ViPDFTranslate.exe launcher build failed"
}
$exeVersion = & $launcherExe --version
if ($LASTEXITCODE -ne 0) { throw "ViPDFTranslate.exe --version failed" }
Write-Host "  native launcher OK: $exeVersion" -ForegroundColor Green

@'
ViPDFTranslate - ban portable Windows x64
=========================================

Khong can cai Python, Docker hay bat ky thu vien nao.
Chep CA THU MUC nay sang USB / may khac roi chay:

  ViPDFTranslate.exe       Mo WebUI (hoac truyen flag CLI, VD: --version)
  run-webui.cmd          WebUI HTTPS, tu mo trinh duyet
  run-webui-http.cmd     WebUI HTTP (neu HTTPS-First gay roi)
                         Dong cua so CMD de tat server (giai phong cong)
  run-cli.cmd file.pdf   Dich bang dong lenh
  vipdftranslate.cmd     Giong CLI, truyen moi flag
                         (VD: vipdftranslate.cmd file.pdf --layout-mode flow --export-docx)

Lan dau mo HTTPS: trinh duyet co the canh bao cert tu ky - chon Advanced / Continue.

Cau hinh, cache model va font nam trong .\data\ (di theo bundle).
Khong ghi vao C:\Users\... hay PATH he thong.
Model DocLayout-YOLO va font da nen trong bundle - dich duoc ca khi khong co
Internet (chi can mang khi dung dich vu online: Google/Bing/DeepL/OpenAI).

May dich: Windows 10/11 64-bit.
'@ | Set-Content -LiteralPath (Join-Path $dist "README.txt") -Encoding ASCII

Write-Host "Verifying from a non-repo working directory (launcher-equivalent env)..." -ForegroundColor Cyan
$verifyCwd = Join-Path $env:TEMP "vipdf-portable-verify"
New-Item -ItemType Directory -Force -Path $verifyCwd | Out-Null
Push-Location $verifyCwd
try {
    # Mirror exactly what the launchers set (see $launcherPreamble).
    $env:VIPDF_HOME = $dist
    $env:VIPDF_CONFIG_DIR = $dataConfig
    $env:VIPDF_CACHE_DIR = $dataCache
    $env:USERPROFILE = $dataHome
    $env:PYTHONNOUSERSITE = "1"
    $env:PYTHONUTF8 = "1"
    $env:PYTHONHOME = ""
    $env:PYTHONPATH = ""
    $env:PATH = "$pyDir;$pyDir\Scripts;$env:PATH"

    $verOut = & $bundlePy -m vipdftranslate.main --version
    if ($LASTEXITCODE -ne 0) { throw "portable --version failed from $verifyCwd" }
    Write-Host "  $verOut" -ForegroundColor Green

    $cacheCheck = & $bundlePy -c "import vipdftranslate; from babeldoc.const import CACHE_FOLDER; import pathlib; expected = pathlib.Path(r'$dataCache', 'babeldoc'); assert CACHE_FOLDER.resolve() == expected.resolve(), f'{CACHE_FOLDER} != {expected}'; print('bundle-local babeldoc cache OK:', CACHE_FOLDER)"
    if ($LASTEXITCODE -ne 0) { throw "babeldoc cache is not bundle-local" }
    Write-Host "  $cacheCheck" -ForegroundColor Green
} finally {
    Pop-Location
    Remove-Item Env:VIPDF_HOME -ErrorAction SilentlyContinue
    Remove-Item Env:PYTHONUTF8 -ErrorAction SilentlyContinue
    Remove-Item Env:USERPROFILE -ErrorAction SilentlyContinue
    Remove-Item Env:PYTHONPATH -ErrorAction SilentlyContinue
}

$zipOut = Join-Path $root "dist\ViPDFTranslate-portable-win64.zip"
if ($SkipZip) {
    Write-Host "SkipZip: not creating $zipOut" -ForegroundColor Yellow
    Write-Host "Bundle ready:" -ForegroundColor Green
    Write-Host "  folder: $dist"
    Write-Host "Copy the folder and double-click run-webui.cmd"
} else {
    if (Test-Path $zipOut) { Remove-Item $zipOut -Force }
    Write-Host "Zipping bundle..." -ForegroundColor Cyan
    # Compress-Archive -Optimal is extremely slow on ~800MB trees; tar.exe (Windows 10+)
    # produces a valid .zip much faster.
    $distParent = Split-Path $dist -Parent
    $distName = Split-Path $dist -Leaf
    Push-Location $distParent
    try {
        & tar.exe -a -c -f (Split-Path $zipOut -Leaf) $distName
        if ($LASTEXITCODE -ne 0) { throw "tar zip failed ($LASTEXITCODE)" }
    } finally {
        Pop-Location
    }
    $zipMB = [math]::Round((Get-Item $zipOut).Length / 1MB, 1)
    Write-Host "Bundle ready:" -ForegroundColor Green
    Write-Host "  folder: $dist"
    Write-Host "  zip:    $zipOut  ($zipMB MB)"
    Write-Host "Copy the folder (or unzip on the other PC) and double-click run-webui.cmd"
}
