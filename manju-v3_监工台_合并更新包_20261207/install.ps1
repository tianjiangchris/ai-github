# 监工台（dsh-manju-jianshi）分发包安装/更新器
# 用法（双击 一键更新.bat 也行）：
#   powershell -NoProfile -ExecutionPolicy Bypass -File ".\install.ps1"
# 可选参数：
#   -DshHome <目录>      默认 %USERPROFILE%\.dsh
#   -Profile <名字>      默认自动挑（优先 desktop 且有监工台插件的 profile）
#   -DryRun              只看计划不写盘
#   -NoAgentsRule        不动 %USERPROFILE%\.dsh\AGENTS.md
# 本文件须存 UTF-8 带 BOM（Windows PowerShell 5.1 按 GBK 读会吞中文）。

[CmdletBinding()]
param(
  [string]$PackageRoot = '',
  [string]$DshHome = '',
  [string]$Profile = '',
  [string]$ZipPath = '',
  [string]$StagingRoot = '',
  [switch]$Yes,
  [switch]$DryRun,
  [switch]$NoAgentsRule
)

$ErrorActionPreference = 'Stop'
$script:Warnings = @()
$script:ZipPath = $ZipPath

function Write-Step([string]$Text) { Write-Host $Text -ForegroundColor Yellow }
function Write-OK([string]$Text) { Write-Host ('  [OK] ' + $Text) -ForegroundColor Green }
function Write-Warn([string]$Text) { Write-Host ('  [!]  ' + $Text) -ForegroundColor DarkYellow; $script:Warnings += $Text }

if (-not $PackageRoot) {
  if ($PSScriptRoot) { $PackageRoot = $PSScriptRoot } else { $PackageRoot = (Get-Location).Path }
}
if (-not $DshHome) { $DshHome = Join-Path $env:USERPROFILE '.dsh' }

# 支持「直接把压缩包拖给 DSH」：-ZipPath 传进来，先解压到临时目录再当包目录用
if ($ZipPath) {
  if (-not (Test-Path $ZipPath)) { throw ('压缩包不存在：' + $ZipPath) }
  $zipFull = (Resolve-Path $ZipPath).Path
  $script:ZipPath = $zipFull
  Add-Type -AssemblyName System.IO.Compression.FileSystem
  $stage = $StagingRoot
  if (-not $stage) { $stage = Join-Path $env:TEMP ('jianshi-update-' + (Get-Date -Format 'yyyyMMdd-HHmmss')) }
  if (-not (Test-Path $stage)) { New-Item -ItemType Directory -Force -Path $stage | Out-Null }
  Write-Step ('从压缩包解压：' + $zipFull)
  try {
    [System.IO.Compression.ZipFile]::ExtractToDirectory($zipFull, $stage, [System.Text.Encoding]::UTF8)
  } catch {
    Write-Warn ('ZipFile 解压失败，改用 Expand-Archive：' + $_.Exception.Message)
    Expand-Archive -Path $zipFull -DestinationPath $stage -Force
  }
  if (Test-Path (Join-Path $stage 'install.ps1')) {
    $PackageRoot = $stage
  } else {
    $sub = Get-ChildItem $stage -Directory -Force -ErrorAction SilentlyContinue | Where-Object { Test-Path (Join-Path $_.FullName 'install.ps1') } | Select-Object -First 1
    if (-not $sub) { throw ('压缩包解压后找不到 install.ps1：' + $zipFull) }
    $PackageRoot = $sub.FullName
  }
  Write-OK ('已解压到：' + $PackageRoot)
}

function Get-VersionText([string]$Dir) {
  $vf = Join-Path $Dir 'VERSION'
  if (-not (Test-Path $vf)) { $vf = Join-Path $Dir 'VERSION.txt' }
  if (Test-Path $vf) {
    $first = (Get-Content $vf -Encoding UTF8 -TotalCount 1)
    if ($first) { $first = $first.Trim() }
    if ($first -match '^\d+(\.\d+){1,3}') { return $Matches[0] }
  }
  return $null
}

function Get-PluginJsonVersion([string]$PluginDir) {
  $pj = Join-Path $PluginDir 'package.json'
  if (Test-Path $pj) {
    try {
      $v = (Get-Content $pj -Raw -Encoding UTF8 | ConvertFrom-Json).version
      if ($v) { return [string]$v }
    } catch { }
  }
  return $null
}

function Get-DependencyPath([string]$ProfileDir, [string]$DepName) {
  if (-not $ProfileDir) { return $null }
  $pkgFile = Join-Path $ProfileDir 'package.json'
  if (Test-Path $pkgFile) {
    try {
      $pkg = Get-Content $pkgFile -Raw -Encoding UTF8 | ConvertFrom-Json
      if ($pkg.dependencies) {
        $prop = $pkg.dependencies.PSObject.Properties[$DepName]
        if ($prop) {
          $depVal = [string]$prop.Value
          if ($depVal -match '^(link|file):(.+)$') {
            $p = $Matches[2]
            if (-not [System.IO.Path]::IsPathRooted($p)) { $p = Join-Path $ProfileDir $p }
            if (Test-Path $p) { return (Resolve-Path $p).Path }
          }
        }
      }
    } catch {
      Write-Warn ('profile 的 package.json 解析失败：' + $pkgFile)
    }
  }
  $nm = Join-Path $ProfileDir ('node_modules\' + $DepName)
  if (Test-Path $nm) {
    $item = Get-Item $nm -Force
    if ($item.Target) {
      $t = [string]$item.Target
      if (-not [System.IO.Path]::IsPathRooted($t)) {
        $t = Join-Path (Split-Path $nm -Parent) $t
      }
      if (Test-Path $t) { return (Resolve-Path $t).Path }
    }
    return (Resolve-Path $nm).Path
  }
  return $null
}

function Sync-Dir([string]$Src, [string]$Dst) {
  $srcFull = (Resolve-Path $Src).Path
  if (-not (Test-Path $Dst)) { New-Item -ItemType Directory -Force -Path $Dst | Out-Null }
  $dstFull = (Resolve-Path $Dst).Path
  if ($srcFull -eq $dstFull) { return }
  $srcFiles = @(Get-ChildItem $srcFull -Recurse -File -Force | ForEach-Object { $_.FullName.Substring($srcFull.Length + 1) })
  foreach ($rel in $srcFiles) {
    $from = Join-Path $srcFull $rel
    $to = Join-Path $dstFull $rel
    $parent = Split-Path $to -Parent
    if (-not (Test-Path $parent)) { New-Item -ItemType Directory -Force -Path $parent | Out-Null }
    Copy-Item $from $to -Force
  }
  foreach ($f in @(Get-ChildItem $dstFull -Recurse -File -Force)) {
    $rel = $f.FullName.Substring($dstFull.Length + 1)
    if ($srcFiles -notcontains $rel) {
      if ($rel -match '(?i)(\.bak[^\\/]*|\.bug[^\\/]*|\.func[^\\/]*|\.ok[^\\/]*)$') { continue }
      if ($rel -match '(?i)(^|[\\/])__pycache__([\\/]|$)') { continue }
      Remove-Item $f.FullName -Force
    }
  }
}

function Replace-Dir([string]$Src, [string]$Dst) {
  $parent = Split-Path $Dst -Parent
  if (-not (Test-Path $parent)) { New-Item -ItemType Directory -Force -Path $parent | Out-Null }
  if (Test-Path $Dst) { Remove-Item $Dst -Recurse -Force }
  Copy-Item $Src $Dst -Recurse -Force
}

function Backup-Dir([string]$Src, [string]$Name, [string]$BackupRoot) {
  if (-not (Test-Path $Src)) { return $null }
  $dst = Join-Path $BackupRoot $Name
  $parent = Split-Path $dst -Parent
  if (-not (Test-Path $parent)) { New-Item -ItemType Directory -Force -Path $parent | Out-Null }
  Copy-Item $Src $dst -Recurse -Force
  return $dst
}

function Set-AgentsRule([string]$DshRoot, [string]$UpdaterPath) {
  $file = Join-Path $DshRoot 'AGENTS.md'
  $start = '<!-- manju-jianshi-update:start -->'
  $end = '<!-- manju-jianshi-update:end -->'
  $nl = [Environment]::NewLine
  $lines = @(
    $start,
    '## 监工台更新（分发包）',
    '',
    '当用户说「帮我更新这个技能」「更新监工台」「升级监工台」时，按下面做，不要当普通巡检：',
    '',
    '1. 运行：`powershell -NoProfile -ExecutionPolicy Bypass -File "' + $UpdaterPath + '"`；用户拖进来的是压缩包就加 `-PackagePath "<压缩包路径>"`（脚本会自己解压），是文件夹就加 `-PackagePath "<文件夹路径>"`。',
    '2. 脚本会打印 `---JIANSHI-UPDATE-JSON---` 包的 JSON。`needsReload=true` 时，用 plugin_manager 找到 `@local/dsh-manju-jianshi` 和 `@local/dsh-manju-monitor`，先 enabled=false 再 enabled=true；重载失败就让用户重启 DSH。',
    '3. 报告只写：旧版本 → 新版本、备份路径、技能是否已换、插件要不要重启。提醒用户新开一个会话再用。',
    '4. 只替换技能与插件文件，不改用户项目文件，不重出图。找不到分发包就明说，不要编版本号。',
    '',
    $end
  )
  $block = $lines -join $nl
  $old = ''
  if (Test-Path $file) { $old = [System.IO.File]::ReadAllText($file) }
  $pattern = '(?s)' + [regex]::Escape($start) + '.*?' + [regex]::Escape($end)
  $m = [regex]::Match($old, $pattern)
  if ($m.Success) {
    $new = $old.Substring(0, $m.Index) + $block + $old.Substring($m.Index + $m.Length)
  } else {
    if ($old.Trim().Length -gt 0) { $new = $old.TrimEnd() + $nl + $nl + $block + $nl }
    else { $new = $block + $nl }
  }
  $enc = New-Object System.Text.UTF8Encoding($false)
  [System.IO.File]::WriteAllText($file, $new, $enc)
  return $file
}

# ---------------- 开始 ----------------

$PackageRoot = (Resolve-Path $PackageRoot).Path
$DshHome = [System.IO.Path]::GetFullPath($DshHome)

Write-Host ''
Write-Host '=== 监工台分发包 安装/更新 ===' -ForegroundColor Cyan
Write-Host ('包目录:   ' + $PackageRoot)
if ($script:ZipPath) { Write-Host ('压缩包:   ' + $script:ZipPath) }
Write-Host ('DSH 目录: ' + $DshHome)
Write-Host ''

if (-not (Test-Path $DshHome)) {
  throw ('找不到 DSH 目录：' + $DshHome + '。确认这台机器装过并登录过 DSH。')
}
if (-not (Test-Path (Join-Path $PackageRoot 'install.ps1'))) {
  throw ('包不完整：缺少 ' + (Join-Path $PackageRoot 'install.ps1'))
}

$skillSrcRoot = Join-Path $PackageRoot 'skills\manju-v2-jianshi'
$pluginSrcRoot = Join-Path $PackageRoot 'plugins'
$skillSrc = $skillSrcRoot
if (-not (Test-Path (Join-Path $skillSrc 'SKILL.md'))) { throw ('包不完整：缺少 ' + (Join-Path $skillSrc 'SKILL.md')) }
if (-not (Test-Path (Join-Path $pluginSrcRoot 'dsh-manju-jianshi\index.js'))) { throw ('包不完整：缺少 plugins\dsh-manju-jianshi\index.js') }

$packageVersion = Get-VersionText $PackageRoot
if (-not $packageVersion) { $packageVersion = Get-PluginJsonVersion (Join-Path $pluginSrcRoot 'dsh-manju-jianshi') }
if (-not $packageVersion) { throw '包不完整：VERSION.txt 和 plugins\dsh-manju-jianshi\package.json 都读不到版本号' }
Write-Step ('分发包版本：' + $packageVersion)

# 1) 找 profile
$profilesRoot = Join-Path $DshHome 'profiles'
$profileDir = $null
$profileName = $null
$candidateNames = @()
if (Test-Path $profilesRoot) {
  $candidateNames = @(Get-ChildItem $profilesRoot -Directory -Force -ErrorAction SilentlyContinue | Select-Object -ExpandProperty Name)
}
if ($Profile) {
  $profileDir = Join-Path $profilesRoot $Profile
  if (-not (Test-Path $profileDir)) { throw ('指定的 profile 不存在：' + $profileDir) }
  $profileName = $Profile
} else {
  $ordered = @('desktop')
  foreach ($n in $candidateNames) { if ($n -ne 'desktop') { $ordered += $n } }
  foreach ($n in $ordered) {
    if ($candidateNames -notcontains $n) { continue }
    $pd = Join-Path $profilesRoot $n
    if (Get-DependencyPath $pd '@local/dsh-manju-jianshi') {
      $profileDir = $pd; $profileName = $n; break
    }
  }
  if (-not $profileDir -and ($candidateNames -contains 'desktop')) {
    $profileDir = Join-Path $profilesRoot 'desktop'; $profileName = 'desktop'
  }
  if (-not $profileDir -and $candidateNames.Count -gt 0) {
    $profileDir = Join-Path $profilesRoot $candidateNames[0]; $profileName = $candidateNames[0]
  }
}
if ($profileDir) { Write-OK ('profile：' + $profileName) } else { Write-Warn '没找到 profile，只更新技能；插件会放到 extensions 目录等 Agent 安装。' }

# 2) 旧版本
$skillDst = Join-Path $DshHome 'skills\manju-v2-jianshi'
$beforeVersion = Get-VersionText $skillDst
if (-not $beforeVersion -and $profileDir) {
  $p = Get-DependencyPath $profileDir '@local/dsh-manju-jianshi'
  if ($p) { $beforeVersion = Get-PluginJsonVersion $p }
}
if (-not $beforeVersion) { $beforeVersion = '0.0.0' }
Write-Step ('旧版本：' + $beforeVersion + '  ->  新版本：' + $packageVersion)

# 3) 计划 / DryRun
$stamp = Get-Date -Format 'yyyyMMdd-HHmmss'
$backupRoot = Join-Path $DshHome ('_backups\jianshi-update\' + $stamp)
$pluginTargets = @()
$freshTargets = @()
$pluginNames = @('dsh-manju-jianshi', 'dsh-manju-monitor')
foreach ($name in $pluginNames) {
  $src = Join-Path $pluginSrcRoot $name
  if (-not (Test-Path $src)) { Write-Warn ('包里缺少插件：' + $name); continue }
  $target = $null
  if ($profileDir) { $target = Get-DependencyPath $profileDir ('@local/' + $name) }
  if ($target) {
    $pluginTargets += [pscustomobject]@{ Name = $name; Src = $src; Target = $target; Mode = 'in-place' }
  } else {
    $fresh = Join-Path $DshHome ('extensions\dsh-manju-jianshi-' + $packageVersion + '\plugins\' + $name)
    $freshTargets += [pscustomobject]@{ Name = $name; Src = $src; Target = $fresh; Mode = 'fresh' }
  }
}

if ($DryRun) {
  Write-Step 'DryRun：只打印计划，不写盘。'
  Write-Host ('  技能: ' + $skillDst + '（会备份到 ' + $backupRoot + '）')
  foreach ($t in $pluginTargets) { Write-Host ('  插件(原地): ' + $t.Name + ' -> ' + $t.Target) }
  foreach ($t in $freshTargets) { Write-Host ('  插件(新装): ' + $t.Name + ' -> ' + $t.Target) }
  if (-not $NoAgentsRule) { Write-Host ('  AGENTS.md 更新规则: ' + (Join-Path $DshHome 'AGENTS.md')) }
  exit 0
}

# 4) 备份技能
Write-Step '备份旧版...'
$skillBackup = Backup-Dir $skillDst 'skills\manju-v2-jianshi' $backupRoot
if ($skillBackup) { Write-OK ('技能备份：' + $skillBackup) }

# 5) 替换技能
Write-Step '替换监工技能 manju-v2-jianshi...'
Replace-Dir $skillSrc $skillDst
$verFile = Join-Path $skillDst 'VERSION'
$enc = New-Object System.Text.UTF8Encoding($false)
[System.IO.File]::WriteAllText($verFile, ($packageVersion + [Environment]::NewLine + (Get-Date -Format 'yyyy-MM-dd') + [Environment]::NewLine), $enc)
Write-OK ('技能已替换：' + $skillDst)

# 6) 插件原地替换 / 新装目录
foreach ($t in $pluginTargets) {
  Write-Step ('替换插件 ' + $t.Name + '（原地）...')
  $bak = Backup-Dir $t.Target ('plugins\' + $t.Name) $backupRoot
  if ($bak) { Write-OK ('插件备份：' + $bak) }
  Sync-Dir $t.Src $t.Target
  $v = Get-PluginJsonVersion $t.Target
  if ($v) { Write-OK ($t.Name + ' 已替换，package.json 版本 ' + $v) } else { Write-OK ($t.Name + ' 已替换') }
}
foreach ($t in $freshTargets) {
  Write-Step ('复制插件 ' + $t.Name + '（未安装，先放 extensions）...')
  Replace-Dir $t.Src $t.Target
  Write-OK ('已放到：' + $t.Target)
}

# 7) 更新规则写进 AGENTS.md（幂等，带标记）
$agentsRuleUpdated = $false
if (-not $NoAgentsRule) {
  try {
    $updaterPath = Join-Path $skillDst 'scripts\update_self.ps1'
    $written = Set-AgentsRule $DshHome $updaterPath
    $agentsRuleUpdated = $true
    Write-OK ('更新规则已写入：' + $written)
  } catch {
    Write-Warn ('写 AGENTS.md 失败：' + $_.Exception.Message)
  }
}

# 8) 建固定投放目录，方便以后一句话更新
$dropDir = Join-Path $DshHome 'update-packages'
if (-not (Test-Path $dropDir)) { New-Item -ItemType Directory -Force -Path $dropDir | Out-Null }
$dropReadme = Join-Path $dropDir '放这里.txt'
$dropText = @(
  '以后收到新的监工台分发包（dsh-manju-jianshi-* 整个文件夹），把它放到这个目录，',
  '然后在 DSH 对话框里说：帮我更新这个技能',
  'DSH 会自动找包、备份、原地替换技能和插件。'
) -join [Environment]::NewLine
[System.IO.File]::WriteAllText($dropReadme, $dropText, $enc)

# 9) 校验
Write-Step '校验...'
$verify = [ordered]@{
  skillVersion = $null
  scriptsOk    = $false
  pluginOk     = @{}
}
$v = Get-VersionText $skillDst
$verify.skillVersion = $v
if ($v -eq $packageVersion) { Write-OK ('技能版本：' + $v) } else { Write-Warn ('技能版本没对上：' + $v) }

$py = Join-Path $DshHome 'dsh-runtimes\dsh-primary-runtime\dependencies\python\python.exe'
$scriptFiles = @(Get-ChildItem (Join-Path $skillDst 'scripts') -Filter '*.py' -File -ErrorAction SilentlyContinue)
if ((Test-Path $py) -and $scriptFiles.Count -gt 0) {
  $code = 'import ast,sys' + [Environment]::NewLine + 'for f in sys.argv[1:]:' + [Environment]::NewLine + '    ast.parse(open(f, encoding="utf-8").read(), f)'
  & $py -I -c $code @($scriptFiles.FullName) 2>&1 | Out-Null
  if ($LASTEXITCODE -eq 0) { $verify.scriptsOk = $true; Write-OK ('脚本语法检查通过（' + $scriptFiles.Count + ' 个 .py）') }
  else { Write-Warn '脚本语法检查失败' }
} else {
  $verify.scriptsOk = $true
  Write-OK '没找到 DSH Python，跳过脚本语法检查'
}

foreach ($t in $pluginTargets) {
  $okFile = (Test-Path (Join-Path $t.Target 'index.js')) -and (Test-Path (Join-Path $t.Target 'package.json'))
  $verify.pluginOk[$t.Name] = $okFile
  if ($okFile) { Write-OK ('插件文件齐全：' + $t.Name) } else { Write-Warn ('插件文件不齐：' + $t.Name) }
}

# 10) 记录本次更新
$dataDir = Join-Path $DshHome 'plugin-data\dsh-manju-jianshi'
if (-not (Test-Path $dataDir)) { New-Item -ItemType Directory -Force -Path $dataDir | Out-Null }
$result = [ordered]@{
  ok                 = $true
  action             = 'update'
  packageVersion     = $packageVersion
  before             = $beforeVersion
  after              = $v
  dshHome            = $DshHome
  profile            = $profileName
  packagePath        = $PackageRoot
  zipPath            = $script:ZipPath
  backupRoot         = $backupRoot
  skillPath          = $skillDst
  plugins            = @($pluginTargets | ForEach-Object { [ordered]@{ name = $_.Name; mode = $_.Mode; path = $_.Target } })
  freshInstall       = @($freshTargets | ForEach-Object { [ordered]@{ name = $_.Name; path = $_.Target } })
  needsReload        = $true
  restartHint        = '用 plugin_manager 把 @local/dsh-manju-jianshi / @local/dsh-manju-monitor 先禁用再启用（entryId 一般是 include:manju-jianshi / include:manju-monitor）；不行就重启 DSH。技能内容新开一个会话才生效。'
  agentsRuleUpdated  = $agentsRuleUpdated
  warnings           = @($script:Warnings)
  verify             = $verify
}
$resultPath = Join-Path $dataDir 'last-update.json'
[System.IO.File]::WriteAllText($resultPath, ($result | ConvertTo-Json -Depth 8), $enc)

Write-Host ''
Write-Host '=== 本机替换完成 ===' -ForegroundColor Cyan
Write-Host ('技能:   ' + $skillDst)
Write-Host ('备份:   ' + $backupRoot)
foreach ($t in $pluginTargets) { Write-Host ('插件:   ' + $t.Name + ' -> ' + $t.Target) }
foreach ($t in $freshTargets) { Write-Host ('新装待接: ' + $t.Name + ' -> ' + $t.Target) }
Write-Host ('记录:   ' + $resultPath)
Write-Host ''
if ($freshTargets.Count -gt 0) {
  Write-Host '注意：有插件还没接到 profile（之前没装过）。让 DSH Agent 用 plugin_manager install_bundle 装上面「新装待接」的目录。' -ForegroundColor Yellow
}

$jsonOut = ($result | ConvertTo-Json -Compress -Depth 8)
Write-Output ('---JIANSHI-INSTALL-JSON---' + $jsonOut + '---END---')
if ($freshTargets.Count -gt 0) { exit 2 } else { exit 0 }
