# Instalador sem admin: copia o app + Python embutido, cria atalhos (Menu Iniciar, Area de Trabalho, Inicializar) e abre.
param([string]$Target = '', [switch]$NoLaunch, [switch]$NoShortcuts, [switch]$NoStartup, [switch]$Quiet)
$ErrorActionPreference = 'Stop'
$here = Split-Path -Parent $MyInvocation.MyCommand.Path
$meta = Get-Content (Join-Path $here 'payload\installer.json') -Raw | ConvertFrom-Json
if (-not $Target) { $Target = [Environment]::ExpandEnvironmentVariables($meta.default_target) }
$name = $meta.name
function Say($m) { if (-not $Quiet) { Write-Host $m } }
Say "Instalando $name em $Target ..."
# app aberto a partir do destino? pede para fechar
$running = @(Get-CimInstance Win32_Process | Where-Object { $_.CommandLine -and $_.CommandLine -like ('*' + $Target + '*') -and $_.Name -match 'python' })
if ($running.Count -gt 0) { Write-Host "Feche o $name primeiro (icone da bandeja > Sair) e rode de novo."; exit 3 }
if (Test-Path $Target) {
  $old = $Target + '-antes-' + (Get-Date -Format 'yyyyMMdd-HHmmss')
  Say "Ja existe uma instalacao: guardando a anterior em $old"
  Rename-Item -LiteralPath $Target -NewName (Split-Path $old -Leaf)
}
New-Item -ItemType Directory -Force -Path $Target | Out-Null
Copy-Item -Path (Join-Path $here 'payload\*') -Destination $Target -Recurse -Force
$pyw = Join-Path $Target 'runtime\pythonw.exe'
$main = Join-Path $Target $meta.main
$ico = Join-Path $Target $meta.icon
$links = @()
if (-not $NoShortcuts) {
  $ws = New-Object -ComObject WScript.Shell
  $places = @([Environment]::GetFolderPath('Programs'), [Environment]::GetFolderPath('Desktop'))
  if (-not $NoStartup) { $places += [Environment]::GetFolderPath('Startup') }
  foreach ($p in $places) {
    $l = Join-Path $p ($name + '.lnk')
    $s = $ws.CreateShortcut($l); $s.TargetPath = $pyw; $s.Arguments = '"' + $main + '"'; $s.WorkingDirectory = $Target
    if (Test-Path $ico) { $s.IconLocation = $ico }
    $s.Save(); $links += $l
  }
}
# desinstalador
$un = @"
`$ErrorActionPreference='Continue'
Get-CimInstance Win32_Process | Where-Object { `$_.CommandLine -and `$_.CommandLine -like '*$Target*' -and `$_.Name -match 'python' } | ForEach-Object { Stop-Process -Id `$_.ProcessId -Force }
foreach (`$l in @('$($links -join "','")')) { if (`$l) { Remove-Item -LiteralPath `$l -Force -ErrorAction SilentlyContinue } }
Set-Location `$env:TEMP
Start-Sleep -Seconds 1
Remove-Item -LiteralPath '$Target' -Recurse -Force
Write-Host '$name removido.'
"@
Set-Content -Path (Join-Path $Target 'desinstalar.ps1') -Value $un -Encoding UTF8
Say "Pronto. Atalhos: $($links.Count)."
if (-not $NoLaunch) { Start-Process -FilePath $pyw -ArgumentList ('"' + $main + '"') -WorkingDirectory $Target }
exit 0
