# 监工台分发包自更新器（manju-v2-jianshi / dsh-manju-jianshi）
# 由技能 manju-v2-jianshi 调用：用户说「帮我更新这个技能 / 更新监工台」时运行。
# 职责：找 dsh-manju-jianshi-* 分发包 -> 比版本 -> 调分发包里的 install.ps1 原地替换 -> 输出 JSON 给 Agent。
# 兼容 Windows PowerShell 5.1（本文件须存 UTF-8 带 BOM）。

[CmdletBinding()]
param(
  [string]$DshHome = '',
  [string]$PackagePath = '',
  [switch]$CheckOnly,
  [switch]$Force,
  [int]$MaxDepth = 2
)

$ErrorActionPreference = 'Stop'
$script:Warnings = @()

if (-not $DshHome) { $DshHome = Join-Path $env:USERPROFILE '.dsh' }

function Write-Line([string]$Text, [string]$Color = 'Gray') {
  Write-Host $Text -ForegroundColor $Color
}

function Get-FileVersion([string]$Dir) {
  # 优先 VERSION/VERSION.txt 第一行，其次 package.json 的 version
  $vf = Join-Path $Dir 'VERSION'
  if (-not (Test-Path $vf)) { $vf = Join-Path $Dir 'VERSION.txt' }
  if (Test-Path $vf) {
    $first = (Get-Content $vf -Encoding UTF8 -TotalCount 1)
    if ($first) { $first = $first.Trim() }
    if ($first -match '^\d+(\.\d+){1,3}') { return $Matches[0] }
  }
  $pj = Join-Path $Dir 'package.json'
  if (Test-Path $pj) {
    try {
      $v = (Get-Content $pj -Raw -Encoding UTF8 | ConvertFrom-Json).version
      if ($v -match '^\d+(\.\d+){1,3}') { return $Matches[0] }
    } catch { }
  }
  return $null
}

function Test-PackageDir([string]$Dir) {
  if (-not $Dir) { return $false }
  if (-not (Test-Path $Dir -PathType Container)) { return $false }
  $need = @(
    'VERSION.txt',
    'install.ps1',
    'skills\manju-v2-jianshi\SKILL.md',
    'plugins\dsh-manju-jianshi\index.js'
  )
  foreach ($rel in $need) {
    if (-not (Test-Path (Join-Path $Dir $rel))) { return $false }
  }
  return $true
}

function Find-Packages([string]$Root, [int]$Depth) {
  $found = @()
  if (-not (Test-Path $Root -PathType Container)) { return $found }
  if (Test-PackageDir $Root) { return @((Resolve-Path $Root).Path) }
  if ($Depth -le 0) { return $found }
  try {
    $children = Get-ChildItem $Root -Directory -Force -ErrorAction SilentlyContinue |
      Where-Object { $_.Name -like 'dsh-manju-jianshi*' -or $_.Name -like '*监工台*' }
  } catch { $children = @() }
  foreach ($c in $children) {
    if (Test-PackageDir $c.FullName) {
      $found += (Resolve-Path $c.FullName).Path
    } elseif ($Depth -gt 1) {
      foreach ($n in (Find-Packages $c.FullName ($Depth - 1))) { $found += $n }
    }
  }
  return $found
}

function Get-InstalledVersion([string]$DshRoot) {
  $skillDir = Join-Path $DshRoot 'skills\manju-v2-jianshi'
  $v = Get-FileVersion $skillDir
  if ($v) { return $v }
  # 老版本没有 VERSION：读已装插件 package.json
  $profiles = Join-Path $DshRoot 'profiles'
  if (Test-Path $profiles) {
    foreach ($p in (Get-ChildItem $profiles -Directory -ErrorAction SilentlyContinue)) {
      $pluginPkg = Join-Path $p.FullName 'node_modules\@local\dsh-manju-jianshi\package.json'
      if (Test-Path $pluginPkg) {
        try {
          $v2 = (Get-Content $pluginPkg -Raw -Encoding UTF8 | ConvertFrom-Json).version
          if ($v2) { return $v2 }
        } catch { }
      }
    }
  }
  return '0.0.0'
}

function Compare-Version([string]$A, [string]$B) {
  # 返回 1 表示 A>B，0 相等，-1 A<B；解析失败按字符串比
  try { return ([version]$A).CompareTo([version]$B) } catch {
    return [string]::CompareOrdinal($A, $B)
  }
}

function Expand-PackageZip([string]$ZipPath, [string]$DshRoot) {
  Add-Type -AssemblyName System.IO.Compression.FileSystem
  $base = [System.IO.Path]::GetFileNameWithoutExtension($ZipPath)
  $stage = Join-Path $DshRoot ('update-packages\_staging\' + $base)
  if (Test-Path $stage) { Remove-Item $stage -Recurse -Force }
  New-Item -ItemType Directory -Force -Path $stage | Out-Null
  try {
    [System.IO.Compression.ZipFile]::ExtractToDirectory($ZipPath, $stage, [System.Text.Encoding]::UTF8)
  } catch {
    Expand-Archive -Path $ZipPath -DestinationPath $stage -Force
  }
  if (Test-Path (Join-Path $stage 'install.ps1')) { return $stage }
  $sub = Get-ChildItem $stage -Directory -Force -ErrorAction SilentlyContinue | Where-Object { Test-Path (Join-Path $_.FullName 'install.ps1') } | Select-Object -First 1
  if ($sub) { return $sub.FullName }
  return $null
}

function Find-ZipFiles([string]$Root, [int]$Depth) {
  $found = @()
  if (-not $Root) { return $found }
  if (-not (Test-Path $Root)) { return $found }
  $item = Get-Item $Root -Force -ErrorAction SilentlyContinue
  if (-not $item) { return $found }
  if (-not $item.PSIsContainer) {
    if ($item.Extension -ieq '.zip') { return @($item.FullName) }
    return $found
  }
  foreach ($f in @(Get-ChildItem $Root -File -Force -ErrorAction SilentlyContinue)) {
    if ($f.Extension -ieq '.zip' -and ($f.Name -match '(?i)^dsh-manju-jianshi' -or $f.Name -match '监工台')) { $found += $f.FullName }
  }
  if ($Depth -gt 1) {
    foreach ($d in @(Get-ChildItem $Root -Directory -Force -ErrorAction SilentlyContinue)) {
      if ($d.Name -match '(?i)^dsh-manju-jianshi' -or $d.Name -match '监工台') {
        foreach ($f in (Find-ZipFiles $d.FullName ($Depth - 1))) { $found += $f }
      }
    }
  }
  return $found
}

$packageCandidates = @()
$zipCandidates = @()

if ($PackagePath) {
  if (-not (Test-Path $PackagePath)) { throw "指定的分发包路径不存在：$PackagePath" }
  $item = Get-Item $PackagePath -Force
  if ($item.PSIsContainer) {
    $packageCandidates = @($item.FullName)
  } elseif ($item.Extension -ieq '.zip') {
    $zipCandidates = @($item.FullName)
  } else {
    throw "指定的路径既不是文件夹也不是 zip：$PackagePath"
  }
} else {
  # 1) 自己就在分发包里（skills\manju-v2-jianshi 往上三层）
  $selfRoot = Resolve-Path (Join-Path $PSScriptRoot '..\..\..') -ErrorAction SilentlyContinue
  if ($selfRoot -and (Test-PackageDir $selfRoot.Path)) { $packageCandidates += $selfRoot.Path }

  # 2) 显式环境变量（文件夹或 zip）
  if ($env:JIANSHI_UPDATE_PACKAGE -and (Test-Path $env:JIANSHI_UPDATE_PACKAGE)) {
    $ev = Get-Item $env:JIANSHI_UPDATE_PACKAGE -Force
    if ($ev.PSIsContainer) { $packageCandidates += $ev.FullName }
    elseif ($ev.Extension -ieq '.zip') { $zipCandidates += $ev.FullName }
  }

  # 3) 固定投放目录 + 桌面 + 下载 + 文档 + D 盘根（文件夹与 zip 都扫）
  $roots = @(
    (Join-Path $DshHome 'update-packages'),
    [Environment]::GetFolderPath('Desktop'),
    (Join-Path $env:USERPROFILE 'Desktop'),
    (Join-Path $env:USERPROFILE 'Downloads'),
    [Environment]::GetFolderPath('MyDocuments'),
    'D:\'
  )
  foreach ($r in $roots) {
    if ($r -and (Test-Path $r)) {
      foreach ($p in (Find-Packages $r $MaxDepth)) { $packageCandidates += $p }
      foreach ($z in (Find-ZipFiles $r $MaxDepth)) { $zipCandidates += $z }
    }
  }
}

$packageCandidates = $packageCandidates | Where-Object { $_ } | Select-Object -Unique
$zipCandidates = $zipCandidates | Where-Object { $_ } | Select-Object -Unique

$valid = @()
foreach ($c in $packageCandidates) {
  if (Test-PackageDir $c) {
    $v = Get-FileVersion $c
    if ($v) { $valid += [pscustomobject]@{ Path = $c; Version = $v; ZipPath = '' } }
  }
}
foreach ($z in $zipCandidates) {
  $dir = Expand-PackageZip $z $DshHome
  if ($dir -and (Test-PackageDir $dir)) {
    $v = Get-FileVersion $dir
    if ($v) { $valid += [pscustomobject]@{ Path = $dir; Version = $v; ZipPath = $z } }
  }
}

$installed = Get-InstalledVersion $DshHome

if ($valid.Count -eq 0) {
  $out = [ordered]@{
    ok          = $false
    action      = 'no-package'
    installed   = $installed
    dshHome     = $DshHome
    message     = '没有找到可用的监工台分发包（文件夹或 zip 里要有 VERSION.txt / install.ps1 / skills\manju-v2-jianshi\SKILL.md）。'
    hint        = '让用户把新版分发包（dsh-manju-jianshi-x.y.z 文件夹或 zip）放到桌面或 %USERPROFILE%\.dsh\update-packages\，或把路径通过 -PackagePath 传进来；zip 会自动解压。'
    searchRoots = @((Join-Path $DshHome 'update-packages'), '桌面', '下载', '文档', 'D:\')
  }
  Write-Line ('未找到分发包。当前已装：' + $installed) 'Yellow'
  Write-Output ('---JIANSHI-UPDATE-JSON---' + ($out | ConvertTo-Json -Compress -Depth 6) + '---END---')
  exit 2
}

$best = $valid | Sort-Object { [version]($_.Version) } -Descending | Select-Object -First 1
$cmp = Compare-Version $best.Version $installed

Write-Line ('分发包：' + $best.Path) 'Gray'
if ($best.ZipPath) { Write-Line ('来源压缩包：' + $best.ZipPath + '（已解压）') 'Gray' }
Write-Line ('版本：已装 ' + $installed + ' -> 包内 ' + $best.Version) 'Gray'

if (($cmp -le 0) -and (-not $Force)) {
  $out = [ordered]@{
    ok           = $true
    action       = 'already-latest'
    installed    = $installed
    packagePath  = $best.Path
    zipPath      = $best.ZipPath
    packageVersion = $best.Version
    dshHome      = $DshHome
    message      = '已是当前版本或更新，不用替换。'
    hint         = '如果确定要强制重装，加 -Force。'
  }
  Write-Line ('已是最新（' + $installed + '），跳过。') 'Green'
  Write-Output ('---JIANSHI-UPDATE-JSON---' + ($out | ConvertTo-Json -Compress -Depth 6) + '---END---')
  exit 0
}

$planAction = 'update'
if ($CheckOnly) { $planAction = 'check' }
$plan = [ordered]@{
  ok             = $true
  action         = $planAction
  installed      = $installed
  packagePath    = $best.Path
  zipPath        = $best.ZipPath
  packageVersion = $best.Version
  dshHome        = $DshHome
}

if ($CheckOnly) {
  Write-Line ('可更新：' + $installed + ' -> ' + $best.Version) 'Green'
  Write-Output ('---JIANSHI-UPDATE-JSON---' + ($plan | ConvertTo-Json -Compress -Depth 6) + '---END---')
  exit 0
}

# ---- 调分发包自带的 install.ps1 做实际替换 ----
$installer = Join-Path $best.Path 'install.ps1'
$psExe = Join-Path $env:SystemRoot 'System32\WindowsPowerShell\v1.0\powershell.exe'
if (-not (Test-Path $psExe)) { $psExe = 'powershell.exe' }

Write-Line '正在替换（备份 + 覆盖技能 + 覆盖插件）...' 'Yellow'
$log = ''
try {
  $log = & $psExe -NoProfile -ExecutionPolicy Bypass -File $installer -PackageRoot $best.Path -DshHome $DshHome -Yes 2>&1 | Out-String
} catch {
  $log = [string]$_
}
$installerExit = $LASTEXITCODE

$after = Get-InstalledVersion $DshHome
$ok = ($after -eq $best.Version) -and ($installerExit -eq 0 -or $installerExit -eq 2)

# 输出安装器 JSON（若含）供 Agent 直接读
$installerJson = $null
if ($log -match '---JIANSHI-INSTALL-JSON---(.*?)---END---') {
  try { $installerJson = $Matches[1] | ConvertFrom-Json } catch { }
}

$tail = ($log -split "`r?`n" | Where-Object { $_.Trim() -ne '' } | Select-Object -Last 45) -join [Environment]::NewLine

$out = [ordered]@{
  ok             = [bool]$ok
  action         = 'updated'
  installed      = $installed
  after          = $after
  packagePath    = $best.Path
  zipPath        = $best.ZipPath
  packageVersion = $best.Version
  dshHome        = $DshHome
  installerExit  = $installerExit
  needsReload    = $true
  hint           = '用 plugin_manager 找到 @local/dsh-manju-jianshi 与 @local/dsh-manju-monitor，enabled=false 再 true 触发重载；不行就让用户重启 DSH。技能内容新开一个会话才生效。'
  installer      = $installerJson
  logTail        = $tail
}
if (-not $ok) {
  $out.ok = $false
  $out.message = '替换后版本没对上或安装器报错，看 logTail。'
}

$resultColor = 'Red'
if ($ok) { $resultColor = 'Green' }
Write-Line ('替换结果：' + $installed + ' -> ' + $after) $resultColor
Write-Line $tail 'DarkGray'
Write-Output ('---JIANSHI-UPDATE-JSON---' + ($out | ConvertTo-Json -Compress -Depth 8) + '---END---')
if ($ok) { exit 0 } else { exit 1 }
