# Banco ampliado de la E5: todas las fases seguidas, para dejarlo corriendo de noche (Windows).
#
#   powershell -ExecutionPolicy Bypass -File bench\noche.ps1
#   powershell -ExecutionPolicy Bypass -File bench\noche.ps1 -SinParar      # no para la pasarela de la demo
#   powershell -ExecutionPolicy Bypass -File bench\noche.ps1 -Rapida        # 3 preguntas por fase (prueba de 10-15 min)
#
# Es reanudable: si se corta, se vuelve a lanzar el mismo comando y cada fase sigue donde se quedó.
# Por la mañana: bench\resultados\noche\resumen.md y la hoja de corrección (ver bench\README.md).
param([switch]$SinParar, [switch]$Rapida, [string]$Run = "noche", [string]$Modelo = "qwen3:8b")

$ErrorActionPreference = "Continue"
$root = Split-Path -Parent $PSScriptRoot
Set-Location $root
if ($Rapida -and $Run -eq "noche") { $Run = "prueba_rapida" }
$out = Join-Path $root "bench\resultados\$Run"
New-Item -ItemType Directory -Force -Path $out | Out-Null
$log = Join-Path $out "noche.log"

$env:LLM_BACKEND = "ollama"
$env:LLM_MODEL = $Modelo
if (-not $env:EMBEDDING_MODEL) { $env:EMBEDDING_MODEL = "qwen3-embedding:0.6b" }
$env:LLM_TIMEOUT = "900"
$env:PYTHONIOENCODING = "utf-8"
$env:PYTHONUTF8 = "1"

function Log($msg) { $line = "$(Get-Date -Format 'yyyy-MM-dd HH:mm:ss') $msg"; Write-Host $line -ForegroundColor Cyan; Add-Content -Path $log -Value $line -Encoding UTF8 }

$py = "python"; $pyArgs = @()
if (Get-Command py -ErrorAction SilentlyContinue) { $py = "py"; $pyArgs = @("-3") }
function Show { process { $line = "$_"; Write-Host $line; Add-Content -Path $log -Value $line -Encoding UTF8 } }

# 1. Ollama en marcha y con los dos modelos
try { Invoke-RestMethod -Uri "http://localhost:11434/api/tags" -TimeoutSec 5 | Out-Null }
catch {
  Log "Ollama no responde: lo arranco"
  Start-Process -WindowStyle Minimized ollama -ArgumentList "serve"
  Start-Sleep -Seconds 10
}
$tags = (Invoke-RestMethod -Uri "http://localhost:11434/api/tags" -TimeoutSec 10).models.name
foreach ($m in @($Modelo, $env:EMBEDDING_MODEL)) {
  if (-not ($tags | Where-Object { $_ -eq $m -or $_ -eq "${m}:latest" })) { Log "Descargando $m"; ollama pull $m }
}

# 2. La pasarela de la demo comparte la CPU: se para durante el banco y se vuelve a arrancar al final.
if (-not $SinParar) {
  Log "Paro la pasarela de la demo (ETSEIB-assistant-server) para que no compita por la CPU"
  Stop-ScheduledTask -TaskName "ETSEIB-assistant-server" -ErrorAction SilentlyContinue
  Get-CimInstance Win32_Process -Filter "Name like 'py%.exe'" |
    Where-Object { $_.CommandLine -like "*server\server.py*" -or $_.CommandLine -like "*server\watchdog.py*" } |
    ForEach-Object { Stop-Process -Id $_.ProcessId -Force }
}

function Fase([string[]]$a) {
  if ($Rapida) { $a += @("--limite", "3") }
  Log ("FASE " + ($a -join " "))
  & $py @pyArgs bench\ejecuta_banco.py @a --run $Run 2>&1 | Show
  Log "FIN (código $LASTEXITCODE)"
}

$t0 = Get-Date
# De más barata a más cara; si la noche no da para todo, lo que falta se completa otro día con el mismo comando.
Fase @("recuperacion")                                                     # ~25 min la primera vez (embeddings), luego segundos
Fase @("diagnostico", "--prompts", "e4,e5")                                # ~1 h: 127 preguntas x 2 prompts, una llamada corta
Fase @("supervisor")                                                       # ~1-2 h: ~110 verificaciones con 1-2 fragmentos
Fase @("completo", "--config", "e5")                                       # ~3-5 h: 127 preguntas, las adversariales no llaman al modelo
Fase @("completo", "--config", "e5", "--sin-supervisor", "--solo", "sin_supervisor")   # ~40 min
Fase @("completo", "--config", "e5", "--set", "RULES=-plazos", "--tipos", "plazo_fecha_simulada,version_caducada", "--tag", "sin_plazos")  # ~30 min

Log "Hojas de corrección y resumen"
& $py @pyArgs bench\corrige_banco.py hoja --run $Run 2>&1 | Show
& $py @pyArgs bench\corrige_banco.py hoja --run $Run --nombre completo_e5_sinsup 2>&1 | Show
& $py @pyArgs bench\corrige_banco.py metricas --run $Run 2>&1 | Show
Log ("Total: {0:N1} h" -f ((Get-Date) - $t0).TotalHours)

if (-not $SinParar) {
  Log "Vuelvo a arrancar la pasarela de la demo"
  Start-ScheduledTask -TaskName "ETSEIB-assistant-server" -ErrorAction SilentlyContinue
}
Log "Listo. Resumen: $out\resumen.md"
