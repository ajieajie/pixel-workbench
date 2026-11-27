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

# 找一个能跑工作台的 Python：优先项目自带 .venv，其次 ComfyUI 的 venv，最后才是 PATH 里的 python。
# 必须实际 import PIL / numpy 才算可用，避免拿到没装依赖的系统 Python（例如只装了 py launcher 的裸 3.12）。
function Resolve-Python {
    $cands = @()
    if ($env:PB_PYTHON -and (Test-Path $env:PB_PYTHON)) { $cands += ,@($env:PB_PYTHON, @()) }
    if ($Cfg -and $Cfg.python_exe -and (Test-Path $Cfg.python_exe)) { $cands += ,@($Cfg.python_exe, @()) }
    # 默认装在 D 盘，避免占用项目盘/系统盘
    $dVenv = 'D:\AI\venvs\pixel-workbench\Scripts\python.exe'
    if (Test-Path $dVenv) { $cands += ,@($dVenv, @()) }
    $localVenv = Join-Path $Root '.venv\Scripts\python.exe'
    if (Test-Path $localVenv) { $cands += ,@($localVenv, @()) }
    if ($ComfyDir) {
        $comfyPy = Join-Path $ComfyDir 'venv\Scripts\python.exe'
        if (Test-Path $comfyPy) { $cands += ,@($comfyPy, @()) }
    }
    $pyLauncher = Join-Path $env:SystemRoot 'System32\py.exe'
    if (Test-Path $pyLauncher) { $cands += ,@($pyLauncher, @('-3')) }
    foreach ($p in @(
            (Join-Path $env:LOCALAPPDATA 'Programs\Python\Python313\python.exe'),
            (Join-Path $env:LOCALAPPDATA 'Programs\Python\Python312\python.exe'),
            (Join-Path $env:LOCALAPPDATA 'Programs\Python\Python311\python.exe'),
            (Join-Path $env:LOCALAPPDATA 'Programs\Python\Python310\python.exe'),
            'C:\Python313\python.exe', 'C:\Python312\python.exe',
            'C:\Python311\python.exe', 'C:\Python310\python.exe')) {
        if (Test-Path $p) { $cands += ,@($p, @()) }
    }
    $onPath = Get-Command python -ErrorAction SilentlyContinue
    if ($onPath) { $cands += ,@($onPath.Source, @()) }

    foreach ($c in $cands) {
        $exe = $c[0]; $pre = $c[1]
        try {
            $probe = & $exe @pre -c "import PIL, numpy" 2>&1
            if ($LASTEXITCODE -eq 0) { return @{ exe = $exe; pre = $pre } }
            Write-Log ('[提示] 跳过 ' + $exe + '：缺 Pillow/numpy')
        } catch {
            Write-Log ('[提示] 跳过 ' + $exe + '：' + $_.Exception.Message)
        }
    }
    return $null
}

function Ensure-Workbench {
    if (Test-Port 8765) { return $true }
    $py = Resolve-Python
    if (-not $py) {
        Write-Log '[错误] 找不到可用的 Python（需要 3.10+ 且已装 Pillow、numpy）。'
        Write-Log ('       修法：py -3 -m venv D:\AI\venvs\pixel-workbench; D:\AI\venvs\pixel-workbench\Scripts\python.exe -m pip install pillow numpy')
        return $false
    }
    $pyArgs = (@($py.pre) + @('server.py') | Where-Object { $_ }) -join ' '
    Write-Log ('[python] ' + $py.exe + ' ' + $pyArgs)
    $proc = Start-Background $py.exe $pyArgs $Root 'workbench'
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
        # -Silent 是协议/登录自启的静默入口：只拉服务，不额外弹一次浏览器
        $code = if ($Silent) { Invoke-Start } else { Invoke-Start -OpenPage }
        exit $code
    }
}
