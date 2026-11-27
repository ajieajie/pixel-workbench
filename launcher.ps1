# 像素素材工作台 · 统一启动器
# start      = ComfyUI（后台） + 工作台服务 + 打开页面
# workbench  = 只启动工作台服务
# register   = 注册 pwbench:// 协议 + 登录自启
# unregister = 取消上面的注册
# status / stop
param(
    [ValidateSet('start', 'workbench', 'register', 'unregister', 'status', 'stop')]
    [string]$Mode = 'start',
    [switch]$Silent,
    [int]$ComfyTimeout = 240
)

$ErrorActionPreference = 'Stop'
$Root = $PSScriptRoot

# ComfyUI 位置与输出目录：优先读 config.json，其次环境变量，最后取用户目录默认值
$Cfg = $null
$CfgPath = Join-Path $Root 'config.json'
if (Test-Path $CfgPath) {
    try { $Cfg = Get-Content -LiteralPath $CfgPath -Raw -Encoding UTF8 | ConvertFrom-Json } catch { $Cfg = $null }
}
if ($Cfg -and $Cfg.comfyui_dir) { $ComfyDir = $Cfg.comfyui_dir }
elseif ($env:COMFYUI_DIR) { $ComfyDir = $env:COMFYUI_DIR }
else { $ComfyDir = Join-Path $env:USERPROFILE 'ComfyUI' }

if ($Cfg -and $Cfg.comfy_output_dir) { $ComfyOut = $Cfg.comfy_output_dir }
else { $ComfyOut = Join-Path $ComfyDir 'output' }
if ($Cfg -and $Cfg.comfy_temp_dir) { $ComfyTmp = $Cfg.comfy_temp_dir }
else { $ComfyTmp = Join-Path $ComfyDir 'temp' }

$ComfyPy = Join-Path $ComfyDir 'venv\Scripts\python.exe'
$LogDir = Join-Path $Root 'logs'
$null = New-Item -ItemType Directory -Force -Path $LogDir
$LogFile = Join-Path $LogDir 'launcher.log'

function Write-Log([string]$Text) {
    $line = (Get-Date).ToString('yyyy-MM-dd HH:mm:ss') + '  ' + $Text
    Add-Content -LiteralPath $LogFile -Value $line -Encoding UTF8
    if (-not $Silent) { Write-Host $Text }
}

function Test-Port([int]$Port) {
    $client = New-Object Net.Sockets.TcpClient
    try {
        $iar = $client.BeginConnect('127.0.0.1', $Port, $null, $null)
        if ($iar.AsyncWaitHandle.WaitOne(1200, $false) -and $client.Connected) { return $true }
        return $false
    } catch { return $false } finally { $client.Close() }
}

function Wait-Port([int]$Port, [int]$TimeoutSec, [string]$Label) {
    $start = Get-Date
    $deadline = $start.AddSeconds($TimeoutSec)
    while ((Get-Date) -lt $deadline) {
        if (Test-Port $Port) { return $true }
        Start-Sleep -Milliseconds 1500
    }
    return (Test-Port $Port)
}

function Start-Background([string]$File, [string]$ArgLine, [string]$WorkDir, [string]$LogName) {
    $out = Join-Path $LogDir ($LogName + '.out.log')
    $err = Join-Path $LogDir ($LogName + '.err.log')
    $p = Start-Process -FilePath $File -ArgumentList $ArgLine -WorkingDirectory $WorkDir `
        -WindowStyle Hidden -RedirectStandardOutput $out -RedirectStandardError $err -PassThru
    return $p
}

function Start-ComfyUIAsync {
    if (Test-Port 8188) { return 'already' }
    if (-not (Test-Path $ComfyPy)) { return 'missing' }
    $argLine = 'main.py --force-fp16 --listen 127.0.0.1 --port 8188 ' +
            ('--output-directory "{0}" --temp-directory "{1}" ' -f $ComfyOut, $ComfyTmp) +
            '--preview-method auto'
    $proc = Start-Background $ComfyPy $argLine $ComfyDir 'comfyui'
    Write-Log ('已拉起 ComfyUI（PID ' + $proc.Id + '）')
    return 'starting'
}

function Ensure-Workbench {
    if (Test-Port 8765) { return $true }
    $py = Get-Command python -ErrorAction SilentlyContinue
    if (-not $py) {
        Write-Log '[错误] 未找到 python，请安装 Python 3.10+ 并加入 PATH。'
        return $false
    }
    $proc = Start-Background $py.Source 'server.py' $Root 'workbench'
    Write-Log ('已拉起工作台服务（PID ' + $proc.Id + '）')
    if (-not (Wait-Port 8765 25 '工作台服务')) {
        Write-Log '[错误] 工作台服务启动失败，见 logs\workbench.err.log'
        return $false
    }
    return $true
}

function Register-Protocol {
    $key = 'HKCU:\Software\Classes\pwbench'
    $null = New-Item -Path $key -Force
    Set-ItemProperty -Path $key -Name '(default)' -Value 'URL:PixelWorkbench'
    Set-ItemProperty -Path $key -Name 'URL Protocol' -Value ''
    $cmdKey = Join-Path $key 'shell\open\command'
    $null = New-Item -Path $cmdKey -Force
    $vbs = Join-Path $Root '一键启动.vbs'
    $value = '"' + (Join-Path $env:SystemRoot 'System32\wscript.exe') + '" "' + $vbs + '" "%1"'
    Set-ItemProperty -Path $cmdKey -Name '(default)' -Value $value
}

function Register-Autostart {
    $runKey = 'HKCU:\Software\Microsoft\Windows\CurrentVersion\Run'
    if (-not (Test-Path $runKey)) { $null = New-Item -Path $runKey -Force }
    $wscript = Join-Path $env:SystemRoot 'System32\wscript.exe'
    $vbs = Join-Path $Root '一键启动.vbs'
    Set-ItemProperty -Path $runKey -Name 'PixelWorkbench' -Value ('"' + $wscript + '" "' + $vbs + '"')
}

function Unregister-All {
    Remove-ItemProperty -Path 'HKCU:\Software\Microsoft\Windows\CurrentVersion\Run' -Name 'PixelWorkbench' -ErrorAction SilentlyContinue
    Remove-Item 'HKCU:\Software\Classes\pwbench' -Recurse -Force -ErrorAction SilentlyContinue
}

function Test-Protocol { return (Test-Path 'HKCU:\Software\Classes\pwbench\shell\open\command') }
function Test-Autostart {
    $v = (Get-ItemProperty -Path 'HKCU:\Software\Microsoft\Windows\CurrentVersion\Run' -Name 'PixelWorkbench' -ErrorAction SilentlyContinue).PixelWorkbench
    return [bool]$v
}

function Invoke-Start([switch]$OpenPage) {
    # 防并发：同一时间只允许一个启动器实例，避免重复拉起 ComfyUI。
    $lockPath = Join-Path $LogDir '.launcher.lock'
    $lock = $null
    try { $lock = [IO.File]::Open($lockPath, 'OpenOrCreate', 'ReadWrite', 'None') }
    catch {
        Write-Log '另一个启动实例正在运行，等待其完成…'
        if (Wait-Port 8765 30 '工作台服务') {
            if ($OpenPage) { Start-Process 'http://127.0.0.1:8765' }
            return 0
        }
        return 1
    }
    try {
        $comfyState = Start-ComfyUIAsync
        switch ($comfyState) {
            'already' { Write-Log '[1/2] ComfyUI 已在运行。' }
            'missing' { Write-Log '[1/2] 未找到 ComfyUI，本地生成暂不可用。' }
            default   { Write-Log '[1/2] ComfyUI 正在后台加载（约 60-120 秒），页面会自动检测。' }
        }
        if (-not (Ensure-Workbench)) { return 1 }
        Write-Log '[2/2] 工作台已就绪：http://127.0.0.1:8765'
        if ($OpenPage) { Start-Process 'http://127.0.0.1:8765' }
        return 0
    } catch {
        Write-Log ('[错误] ' + $_.Exception.Message)
        Write-Log ($_.ScriptStackTrace)
        return 1
    } finally {
        if ($lock) { $lock.Close() }
    }
}

switch ($Mode) {
    'register' {
        Register-Protocol
        Register-Autostart
        Write-Log '[OK] 已注册 pwbench:// 协议与登录自启。双击 HTML 即可直接用。'
        exit 0
    }
    'unregister' {
        Unregister-All
        Write-Log '[OK] 已移除协议与登录自启。'
        exit 0
    }
    'status' {
        $msg = 'ComfyUI(8188)=' + (Test-Port 8188) + '  Workbench(8765)=' + (Test-Port 8765) +
               '  协议=' + (Test-Protocol) + '  自启=' + (Test-Autostart)
        Write-Log $msg
        exit 0
    }
    'stop' {
        foreach ($port in 8188, 8765) {
            $conn = Get-NetTCPConnection -LocalPort $port -State Listen -ErrorAction SilentlyContinue
            if ($conn) {
                Stop-Process -Id $conn.OwningProcess -Force -ErrorAction SilentlyContinue
                Write-Log ('已停止端口 ' + $port)
            }
        }
        exit 0
    }
    'workbench' {
        if (-not (Test-Protocol)) { Register-Protocol }
        if ($Silent) { $code = Invoke-Start } else { $code = Invoke-Start -OpenPage }
        exit $code
    }
    default {
        if (-not (Test-Protocol)) { Register-Protocol }
        if (-not (Test-Autostart)) { Register-Autostart }
        $code = Invoke-Start -OpenPage
        exit $code
    }
}
