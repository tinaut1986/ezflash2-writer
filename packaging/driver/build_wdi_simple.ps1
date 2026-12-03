# Builds wdi-simple.exe (libwdi's command-line driver installer, LGPL-3.0) for the Windows installer.
# Used by .github/workflows/build-release.yml; runs the same way on a PC with Visual Studio's C++ tools:
#   powershell -ExecutionPolicy Bypass -File packaging\driver\build_wdi_simple.ps1 [-Toolset v142]
#
# libwdi is built from a pinned commit, WinUSB only: its build configuration (msvc/config.h) is changed so that
# it embeds the WinUSB co-installers from Microsoft's WDK 8.0 redistributable (checked by SHA-256) and neither
# libusb-win32 nor libusbK, and its ARM64 helper is left out. No libwdi source code is changed.
# Output: packaging\driver\wdi-simple.exe (64-bit).
param(
    [string]$Out = (Join-Path $PSScriptRoot 'wdi-simple.exe'),
    [string]$Work = (Join-Path $PSScriptRoot '..\..\build\wdi'),
    [string]$Toolset = '',          # e.g. v142 where only Visual Studio 2019's C++ tools are installed
    [string]$Sdk = ''               # Windows SDK version, e.g. 10.0.26100.0 (default: the project's)
)
$ErrorActionPreference = 'Stop'

$LibwdiRepo = 'https://github.com/pbatard/libwdi.git'
$LibwdiCommit = '30df0c0e051b0132c4b9ebed8c054bc8eb3aaaec'      # master after v1.5.1 (2025-07-17), tested
$WdkUrl = 'https://go.microsoft.com/fwlink/p/?LinkID=253170'     # WDK 8.0 redistributable components
$WdkSha256 = '29314207814CE9D5D73695F7E9239539CF37C79E750B9D5EA5A5EF5487A583D6'

New-Item -ItemType Directory -Force -Path $Work | Out-Null
$Work = (Resolve-Path $Work).Path
$src = Join-Path $Work 'libwdi'

function Invoke-Git { & git @args; if ($LASTEXITCODE) { throw "git $args failed ($LASTEXITCODE)" } }

# --- libwdi at the pinned commit, without earlier patches ---
if (-not (Test-Path (Join-Path $src '.git'))) { Invoke-Git clone --quiet $LibwdiRepo $src }
Invoke-Git -C $src fetch --quiet origin
Invoke-Git -C $src -c advice.detachedHead=false checkout --quiet --force $LibwdiCommit
Invoke-Git -C $src clean --quiet -fdx

# --- WinUSB co-installers (Microsoft's WDK 8.0 redistributable) ---
$msi = Join-Path $Work 'wdk-redist.msi'
if (-not (Test-Path $msi) -or (Get-FileHash $msi -Algorithm SHA256).Hash -ne $WdkSha256) {
    Invoke-WebRequest -UseBasicParsing -Uri $WdkUrl -OutFile $msi
}
$hash = (Get-FileHash $msi -Algorithm SHA256).Hash
if ($hash -ne $WdkSha256) { throw "wdk-redist.msi SHA-256 is $hash, expected $WdkSha256" }
$wdk = Join-Path $Work 'wdk'
$kit = Join-Path $wdk 'Windows Kits\8.0'
if (-not (Test-Path (Join-Path $kit 'redist\wdf\x64\winusbcoinstaller2.dll'))) {
    $p = Start-Process msiexec.exe -ArgumentList "/a `"$msi`" /qn TARGETDIR=`"$wdk`"" -Wait -PassThru
    if ($p.ExitCode) { throw "msiexec /a failed ($($p.ExitCode))" }
}
foreach ($f in 'x86\WdfCoInstaller01011.dll', 'x86\winusbcoinstaller2.dll', 'x64\WdfCoInstaller01011.dll', 'x64\winusbcoinstaller2.dll') {
    if (-not (Test-Path (Join-Path $kit "redist\wdf\$f"))) { throw "missing $f in the WDK redistributable" }
}

# --- build configuration: WinUSB only, no ARM64 helper ---
function Edit-File([string]$path, [scriptblock]$change) {
    $text = [IO.File]::ReadAllText($path)
    $new = & $change $text
    if ($new -eq $text) { throw "nothing changed in $path" }
    [IO.File]::WriteAllText($path, $new)
}
Edit-File (Join-Path $src 'msvc\config.h') {
    param($t)
    $t = $t -replace '#define WDK_DIR "[^"]*"', ('#define WDK_DIR "' + ($kit -replace '\\', '/') + '"')
    $t = $t -replace '#ifndef LIBUSB0_DIR\r?\n#define LIBUSB0_DIR "[^"]*"\r?\n#endif', '/* ezflash2-writer: no libusb-win32 */'
    $t = $t -replace '#ifndef LIBUSBK_DIR\r?\n#define LIBUSBK_DIR "[^"]*"\r?\n#endif', '/* ezflash2-writer: no libusbK */'
    $t -replace '#define OPT_ARM\r?\n', "/* ezflash2-writer: no ARM64 helper */`n"
}
$cfg = [IO.File]::ReadAllText((Join-Path $src 'msvc\config.h'))
if ($cfg -match 'LIBUSB0_DIR "|LIBUSBK_DIR "|#define OPT_ARM') { throw 'msvc/config.h: a libusb-win32, libusbK or ARM64 setting is left' }
Edit-File (Join-Path $src 'libwdi\.msvc\libwdi_static.vcxproj') {
    param($t) $t -replace '\s*<ProjectReference Include="installer_arm64.vcxproj">\s*<Project>[^<]+</Project>\s*</ProjectReference>', ''
}
Edit-File (Join-Path $src 'libwdi.sln') {
    # the solution builds the ARM64 helper in every configuration and makes libwdi depend on it
    param($t) ($t -split "`r?`n" | Where-Object { $_ -notmatch '\{6AC16F78-F266-4AE0-BD63-550A55F54C15\}(\.\w+\|\w+\.Build\.0 | = \{6AC16F78)' }) -join "`r`n"
}

# --- build: Win32 first (libwdi embeds its 32-bit helper), then x64 ---
$vswhere = Join-Path ${env:ProgramFiles(x86)} 'Microsoft Visual Studio\Installer\vswhere.exe'
$msbuild = & $vswhere -latest -products * -requires Microsoft.VisualStudio.Component.VC.Tools.x86.x64 `
                      -find 'MSBuild\**\Bin\MSBuild.exe' | Select-Object -First 1
if (-not $msbuild) { throw 'MSBuild with the C++ tools not found' }
# libwdi's build runs its "embedder" tool from the current folder
Remove-Item Env:NoDefaultCurrentDirectoryInExePath -ErrorAction SilentlyContinue
$props = @('/p:Configuration=Release')
if ($Toolset) { $props += "/p:PlatformToolset=$Toolset" }
if ($Sdk) { $props += "/p:WindowsTargetPlatformVersion=$Sdk" }
foreach ($platform in 'Win32', 'x64') {
    & $msbuild (Join-Path $src 'libwdi.sln') /m /nologo /v:minimal "/p:Platform=$platform" @props
    if ($LASTEXITCODE) { throw "MSBuild $platform failed ($LASTEXITCODE)" }
}

$exe = Join-Path $src 'x64\Release\examples\wdi-simple.exe'
Copy-Item $exe $Out -Force
Write-Host "$Out  SHA-256 $((Get-FileHash $Out -Algorithm SHA256).Hash)"
