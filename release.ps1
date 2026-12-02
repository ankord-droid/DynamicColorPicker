[CmdletBinding()]
param([switch]$Publish)

$ErrorActionPreference = 'Stop'
Set-Location $PSScriptRoot

function Invoke-Checked {
    param([string]$File, [string[]]$Arguments)
    & $File @Arguments
    if ($LASTEXITCODE -ne 0) { throw "$File failed (exit $LASTEXITCODE)." }
}
function Require-Command([string]$Name, [string]$Hint) {
    $cmd = Get-Command $Name -ErrorAction SilentlyContinue
    if (-not $cmd) { throw "$Name not found. $Hint" }
    return $cmd.Source
}

if ($env:OS -ne 'Windows_NT') { throw 'Build on Windows, not Linux/WSL.' }
$git = Require-Command git 'Install Git for Windows.'
$head = (& $git rev-parse HEAD).Trim()
if ($LASTEXITCODE -ne 0) { throw 'Cannot determine Git revision.' }
$repo = 'ankord-droid/DynamicColorPicker'
if ($Publish) {
    $gh = Require-Command gh 'Install GitHub CLI: winget install --id GitHub.cli -e. Then run gh auth login.'
    Invoke-Checked $gh @('auth','status','--hostname','github.com')
    if (& $git status --porcelain --untracked-files=no) { throw 'Commit tracked changes before publishing.' }
    Invoke-Checked $git @('fetch','origin','feature/luma-lighting-orb')
    $remoteHead = (& $git rev-parse 'FETCH_HEAD').Trim()
    if ($head -ne $remoteHead) { throw 'Checkout the current origin/feature/luma-lighting-orb before publishing.' }
}
$venv = Join-Path $PSScriptRoot '.venv-release'
$py = Join-Path $venv 'Scripts\python.exe'
if (-not (Test-Path $py)) {
    if (Get-Command py -ErrorAction SilentlyContinue) {
        Invoke-Checked 'py' @('-3.12','-m','venv',$venv)
    } else {
        $python = Require-Command python 'Install Python 3.12 for Windows.'
        Invoke-Checked $python @('-m','venv',$venv)
    }
}
Invoke-Checked $py @('-m','pip','install','--upgrade','pip')
Invoke-Checked $py @('-m','pip','install','PySide6','numpy','opencv-python-headless','pynput','pywin32','pyinstaller')
$env:QT_QPA_PLATFORM = 'offscreen'
$env:PYTHONPATH = "$PSScriptRoot;$PSScriptRoot\tests"
$version = (& $py -c 'from dcp_core import APP_VERSION; print(APP_VERSION)').Trim()
if ($LASTEXITCODE -ne 0 -or $version -notmatch '^\d+\.\d+\.\d+$') { throw 'Invalid application version.' }
$tag = "v$version"
if ($Publish) {
    & $gh release view $tag --repo $repo *> $null
    if ($LASTEXITCODE -eq 0) { throw "Release $tag already exists. Do not overwrite it automatically." }
    $tagRef = & $git ls-remote --tags origin "refs/tags/$tag"
    if ($LASTEXITCODE -ne 0) { throw 'Could not verify tag availability.' }
    if ($tagRef) { throw "Tag $tag already exists. Use a new version." }
}

$sourceFiles = @(Get-ChildItem -File '*.py' | ForEach-Object { $_.FullName })
Invoke-Checked $py (@('-m','py_compile') + $sourceFiles + @('tests/test_palettes.py'))
Invoke-Checked $py @('-X','faulthandler','-m','unittest','discover','-s','tests','-v','-k','MathTests')
foreach ($case in @('test_focus_mask_uses_straight_alpha','test_luma_projection_marker_lock_and_full','test_orb_presets_and_persistence','test_preview_keeps_options','test_many_tabs','test_window_drag_and_show_home')) {
    Invoke-Checked $py @('-X','faulthandler','-m','unittest','-v',"test_palettes.WidgetTests.$case")
}
Invoke-Checked $py @('-X','faulthandler','-m','unittest','discover','-s','tests','-v','-k','SyncTests')
Remove-Item Env:QT_QPA_PLATFORM -ErrorAction SilentlyContinue

$iscc = $null
foreach ($root in @([Environment]::GetEnvironmentVariable('ProgramFiles(x86)'), $env:ProgramFiles, "$env:LOCALAPPDATA\Programs")) {
    if ($root) {
        $candidate = Join-Path $root 'Inno Setup 6\ISCC.exe'
        if (Test-Path $candidate) { $iscc = $candidate; break }
    }
}
if (-not $iscc) {
    $found = Get-Command ISCC.exe -ErrorAction SilentlyContinue
    if ($found) { $iscc = $found.Source }
}
if (-not $iscc) { throw 'Inno Setup 6 not found. Install: winget install --id JRSoftware.InnoSetup -e' }

foreach ($file in @('dist\DynamicColorPicker.exe','dist\DynamicColorPicker-Setup.exe')) {
    if (Test-Path $file) { Remove-Item $file -Force }
}
Invoke-Checked $py @('-m','PyInstaller','--noconfirm','--clean','--onefile','--windowed',
    '--name','DynamicColorPicker','--icon','icon.ico',
    '--add-data','icon.png;.','--add-data','RELEASE_NOTES.md;.',
    '--hidden-import','dcp_instance','--hidden-import','dcp_tour',
    '--hidden-import','dcp_brush','--hidden-import','dcp_control',
    '--hidden-import','dcp_extras','--hidden-import','dcp_extras2',
    '--hidden-import','dcp_refboard','--hidden-import','dcp_lighting',
    '--hidden-import','dcp_palette_math','--hidden-import','PySide6.QtNetwork',
    '--hidden-import','pynput.keyboard._win32','--hidden-import','pynput.mouse._win32',
    '--hidden-import','win32com.client','--exclude-module','PySide6.QtWebEngineCore',
    '--exclude-module','PySide6.Qt3DCore','--exclude-module','PySide6.QtQuick',
    '--exclude-module','PySide6.QtQml','--exclude-module','PySide6.QtMultimedia',
    '--exclude-module','tkinter','dynamic_color_picker.py')
Invoke-Checked $iscc @('/Qp',"/DMyVer=$version",'installer.iss')
$exe = Join-Path $PSScriptRoot "dist\DynamicColorPicker-$tag.exe"
$setup = Join-Path $PSScriptRoot "dist\DynamicColorPicker-Setup-$tag.exe"
Copy-Item 'dist\DynamicColorPicker.exe' $exe -Force
Copy-Item 'dist\DynamicColorPicker-Setup.exe' $setup -Force
foreach ($file in @($exe,$setup)) {
    if ((Get-Item $file).Length -lt 1000000) { throw "Invalid binary: $file" }
    $stream = [System.IO.File]::OpenRead($file)
    try { if ($stream.ReadByte() -ne 77 -or $stream.ReadByte() -ne 90) { throw "Not a Windows executable: $file" } }
    finally { $stream.Dispose() }
}
$checksums = Join-Path $PSScriptRoot "dist\SHA256SUMS-$tag.txt"
@($exe,$setup) | ForEach-Object {
    $h = Get-FileHash $_ -Algorithm SHA256
    "$($h.Hash.ToLower())  $(Split-Path $_ -Leaf)"
} | Set-Content -Path $checksums -Encoding ascii
Write-Host "Built $($tag): $exe and $setup"
if ($Publish) {
    Invoke-Checked $gh @('release','create',$tag,$exe,$setup,$checksums,'--repo',$repo,
        '--target',$head,'--draft','--title',"Dynamic Color Picker $tag",'--notes-file','RELEASE_NOTES.md')
    $json = & $gh release view $tag --repo $repo --json assets,isDraft
    if ($LASTEXITCODE -ne 0) { throw 'Draft verification failed. Release remains a draft.' }
    $release = $json | ConvertFrom-Json
    $expected = @((Split-Path $exe -Leaf),(Split-Path $setup -Leaf),(Split-Path $checksums -Leaf))
    foreach ($name in $expected) {
        $asset = @($release.assets | Where-Object { $_.name -eq $name })
        if ($asset.Count -ne 1 -or $asset[0].size -le 0) { throw "Missing asset: $name. Release remains a draft." }
    }
    Invoke-Checked $gh @('release','edit',$tag,'--repo',$repo,'--draft=false','--latest')
    Write-Host "Published: https://github.com/$repo/releases/tag/$tag"
}
