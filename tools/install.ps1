# Установка и обновление бота на сервере. PowerShell от администратора, из папки бота:
#   powershell -ExecutionPolicy Bypass -File tools\install.ps1
# -Remove  остановить бота и убрать автозапуск;  -NoTask  всё проверить, но бота не запускать.
param([switch]$Remove, [switch]$NoTask)
$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $PSScriptRoot
Set-Location $root
$task = "SkladBot"
$bot = Join-Path $root "bot.py"
$log = Join-Path $root "logs\bot.log"
$py = Join-Path $root ".venv\Scripts\python.exe"

$me = [Security.Principal.WindowsPrincipal][Security.Principal.WindowsIdentity]::GetCurrent()
if (-not $NoTask -and -not $me.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)) {
    throw "Откройте PowerShell от имени администратора и повторите."
}

function Stop-OwnBot {      # только этот бот: ищем полный путь к его bot.py
    if (Get-ScheduledTask -TaskName $task -ErrorAction SilentlyContinue) { Stop-ScheduledTask -TaskName $task }
    Get-CimInstance Win32_Process -Filter "Name LIKE 'python%'" |
        Where-Object { $_.CommandLine -and $_.CommandLine.ToLower().Contains($bot.ToLower()) } |
        ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }
}
function Get-Starts {       # сколько раз бот написал в лог, что запустился
    if (Test-Path $log) { @(Select-String -Path $log -Pattern "Бот @\S+ запущен" -Encoding UTF8).Count } else { 0 }
}

if ($Remove) {
    Stop-OwnBot
    if (Get-ScheduledTask -TaskName $task -ErrorAction SilentlyContinue) { Unregister-ScheduledTask -TaskName $task -Confirm:$false }
    Write-Output "Бот остановлен, автозапуск убран."
    exit 0
}

Write-Output "1/4 Файлы первой установки..."
$first = Join-Path $root "first"
if (Test-Path $first) {
    foreach ($f in Get-ChildItem $first -Recurse -File -Force) {
        $to = Join-Path $root $f.FullName.Substring($first.Length + 1)
        if (Test-Path $to) { continue }                  # на сервере уже есть своё, не трогаем
        New-Item -ItemType Directory -Force (Split-Path -Parent $to) | Out-Null
        Copy-Item $f.FullName $to
    }
    Remove-Item $first -Recurse -Force
}

Write-Output "2/4 Python и библиотеки (в папке бота, другие проекты не затрагиваются)..."
if (-not (Test-Path $py)) {
    if (-not (Get-Command python -ErrorAction SilentlyContinue)) { throw "Нет Python в PATH: поставьте Python 3.11+ и повторите." }
    & python -c "import sys; sys.exit(sys.version_info < (3, 10))"
    if ($LASTEXITCODE -ne 0) { throw "Нужен Python 3.10 или новее." }
    & python -m venv .venv
    if ($LASTEXITCODE -ne 0) { throw "Не удалось создать .venv" }
}
if (-not $NoTask) { Stop-OwnBot }          # иначе Windows не даст заменить библиотеки, которыми бот занят
& $py -m pip install -q --disable-pip-version-check -r requirements.txt
if ($LASTEXITCODE -ne 0) { throw "Библиотеки не установились (нет интернета?)" }

Write-Output "3/4 Telegram и 1С..."
& $py tools\check.py
if ($LASTEXITCODE -ne 0) { throw "Проверка не прошла, причина строкой выше. Бот не запущен." }
if ($NoTask) { Write-Output "4/4 Запуск пропущен (-NoTask)."; exit 0 }

Write-Output "4/4 Автозапуск..."
$action = New-ScheduledTaskAction -Execute (Join-Path $root ".venv\Scripts\pythonw.exe") -Argument "`"$bot`"" -WorkingDirectory $root
$triggers = @(
    (New-ScheduledTaskTrigger -AtStartup),
    (New-ScheduledTaskTrigger -Once -At (Get-Date).AddMinutes(1) -RepetitionInterval (New-TimeSpan -Minutes 10) -RepetitionDuration (New-TimeSpan -Days 3650))
)
$settings = New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -StartWhenAvailable `
    -MultipleInstances IgnoreNew -ExecutionTimeLimit ([TimeSpan]::Zero)
$ok = $false
# S4U работает и без входа в Windows (после перезагрузки сервера). Не получилось: как в других проектах, пока выполнен вход.
foreach ($logon in "S4U", "Interactive") {
    Stop-OwnBot
    $before = Get-Starts
    try {
        $who = New-ScheduledTaskPrincipal -UserId "$env:USERDOMAIN\$env:USERNAME" -LogonType $logon
        Register-ScheduledTask -TaskName $task -Action $action -Trigger $triggers -Principal $who -Settings $settings -Force -ErrorAction Stop | Out-Null
        Start-ScheduledTask -TaskName $task -ErrorAction Stop
    } catch { Write-Output "   ${logon}: $($_.Exception.Message)"; continue }
    for ($i = 0; $i -lt 20 -and -not $ok; $i++) { Start-Sleep 2; $ok = (Get-Starts) -gt $before }
    if ($ok) { Write-Output "   режим запуска: $logon"; break }
}
Write-Output ""
if (-not $ok) { throw "БОТ НЕ ЗАПУСТИЛСЯ, смотрите logs\bot.log" }
Write-Output "BOT OK"
