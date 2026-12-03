# Lanceur du poste de commandement (Windows). Appelé par DEMARRER.bat et DEMARRER-AVEC-ROS.bat.
# Fait tout : secrets (1re fois), certificat de confiance, démarrage Docker, attente, ouverture du dashboard.
param([ValidateSet('sim', 'ros', 'vm')][string]$Mode = 'sim')

$ErrorActionPreference = 'Continue'
$Root = Split-Path -Parent $PSScriptRoot
Set-Location $Root
$Profiles = @('--profile', 'sim', '--profile', 'ros')

function Etape($texte) { Write-Host "`n  $texte" -ForegroundColor Cyan }

function Diagnostic {
    $f = Join-Path $Root 'diagnostic.txt'
    "=== $(Get-Date) - mode $Mode ===" | Out-File $f -Encoding utf8
    (docker version 2>&1) | Out-File $f -Append -Encoding utf8
    (docker compose @Profiles ps -a 2>&1) | Out-File $f -Append -Encoding utf8
    "--- sante du poste ---" | Out-File $f -Append -Encoding utf8
    (& curl.exe -sk --max-time 5 'https://localhost:3001/api/health' 2>&1) | Out-File $f -Append -Encoding utf8
    (docker compose @Profiles logs --tail 80 2>&1) | Out-File $f -Append -Encoding utf8
    Write-Host "  Un fichier diagnostic.txt a été créé dans $Root : envoyez-le à Claude." -ForegroundColor Yellow
}

function Journaux {
    # Toujours enregistré : permet à Claude de lire l'état des services directement dans le dossier
    $f = Join-Path $Root 'logs\demarrage.txt'
    "=== $(Get-Date) - mode $Mode ===" | Out-File $f -Encoding utf8
    (docker compose @Profiles ps -a 2>&1) | Out-File $f -Append -Encoding utf8
    "--- sante du poste ---" | Out-File $f -Append -Encoding utf8
    (& curl.exe -sk --max-time 5 'https://localhost:3001/api/health' 2>&1) | Out-File $f -Append -Encoding utf8
    (docker compose @Profiles logs --tail 60 2>&1) | Out-File $f -Append -Encoding utf8
}

function Echec($texte) {
    Write-Host "`n  PROBLÈME : $texte" -ForegroundColor Red
    Diagnostic
    Journaux
    exit 1
}

Write-Host ''
Write-Host '  ==============================================' -ForegroundColor White
Write-Host '   The Living Map - poste de commandement' -ForegroundColor White
Write-Host '  ==============================================' -ForegroundColor White

# 1. Docker Desktop doit tourner
Etape '1/5  Vérification de Docker...'
docker info *> $null
if ($LASTEXITCODE -ne 0) {
    Echec "Docker Desktop n'est pas lancé. Ouvrez Docker Desktop, attendez qu'il soit prêt, puis relancez ce fichier."
}

# 2. Secrets (première fois seulement) : générés dans un conteneur Python, rien à installer
if (-not (Test-Path (Join-Path $Root '.env'))) {
    Etape '2/5  Première installation : création des certificats et des mots de passe (1 à 2 min)...'
    docker run --rm -v "${Root}:/repo" -w /repo python:3.12-slim sh -c "pip install -q 'cryptography>=42' && python scripts/setup.py"
    if ($LASTEXITCODE -ne 0) { Echec 'création des certificats impossible.' }
} else {
    Etape '2/5  Certificats et mots de passe déjà créés.'
}

# 3. Certificat de confiance : HTTPS sans avertissement dans Chrome / Edge et dans Foxglove
$ca = Join-Path $Root 'broker\certs\ca.crt'
try {
    $thumb = (New-Object System.Security.Cryptography.X509Certificates.X509Certificate2 $ca).Thumbprint
    if (-not (Get-ChildItem Cert:\CurrentUser\Root | Where-Object { $_.Thumbprint -eq $thumb })) {
        Etape "3/5  Installation du certificat du poste. Windows va demander une confirmation : cliquez sur Oui."
        Import-Certificate -FilePath $ca -CertStoreLocation Cert:\CurrentUser\Root | Out-Null
    } else {
        Etape '3/5  Certificat déjà installé.'
    }
} catch {
    Write-Host "  Certificat non installé ($($_.Exception.Message)) : le navigateur affichera un avertissement." -ForegroundColor Yellow
}

# 4. Démarrage
if ($Mode -eq 'ros') {
    Etape '4/5  Démarrage avec ROS 2 complet. Première fois : environ 15 minutes (construction de l''image ROS).'
    docker compose --profile sim stop sim *> $null
    docker compose --profile ros up -d --build
} elseif ($Mode -eq 'vm') {
    Etape '4/5  Démarrage du poste seul : les données viendront de la VM ROS 2 (bash DEMARRER-VM.sh).'
    # La VM se connecte avec l'adresse IP de ce PC : on l'ajoute au certificat du broker (même autorité)
    $ipList = @(Get-NetIPAddress -AddressFamily IPv4 -ErrorAction SilentlyContinue |
        Where-Object { $_.IPAddress -notlike '127.*' -and $_.IPAddress -notlike '169.254.*' } |
        ForEach-Object { $_.IPAddress }) + '10.0.2.2'
    $hostArgs = ($ipList | ForEach-Object { "--host $_" }) -join ' '
    docker run --rm -v "${Root}:/repo" -w /repo python:3.12-slim sh -c "pip install -q 'cryptography>=42' && python scripts/setup.py --add-hosts $hostArgs"
    if ($LASTEXITCODE -ne 0) { Echec 'mise à jour du certificat du broker impossible.' }
    docker compose --profile sim --profile ros stop sim ros *> $null
    docker compose up -d --build
    docker compose up -d --force-recreate mosquitto *> $null
} else {
    Etape '4/5  Démarrage avec la simulation légère. Première fois : 2 à 3 minutes.'
    docker compose --profile ros stop ros *> $null
    docker compose --profile sim up -d --build
}
if ($LASTEXITCODE -ne 0) { Echec 'Docker n''a pas pu démarrer les services.' }

# 5. Attente du poste de commandement
Etape '5/5  Attente du poste de commandement'
$curl = Get-Command curl.exe -ErrorAction SilentlyContinue
if (-not $curl) {
    [Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12
    [Net.ServicePointManager]::ServerCertificateValidationCallback = { $true }
}
$limite = (Get-Date).AddMinutes(5)
$pret = $false
$sante = ''
while (-not $pret -and (Get-Date) -lt $limite) {
    Start-Sleep -Seconds 3
    Write-Host -NoNewline '.'
    try {
        if ($curl) {
            # curl.exe est fourni avec Windows 10/11 : test fiable, sans dépendre de PowerShell
            $sante = (& curl.exe -sk --max-time 3 'https://localhost:3001/api/health' 2>$null) -join ''
        } elseif ($PSVersionTable.PSVersion.Major -ge 6) {
            $sante = (Invoke-WebRequest 'https://localhost:3001/api/health' -UseBasicParsing -TimeoutSec 3 -SkipCertificateCheck).Content
        } else {
            $sante = (Invoke-WebRequest 'https://localhost:3001/api/health' -UseBasicParsing -TimeoutSec 3).Content
        }
        $pret = $sante -match '"broker_connected":true'
    } catch { }
}
Write-Host ''
if (-not $pret) {
    if ($sante) { Echec "le poste répond mais n'est pas relié au broker MQTT ($sante)." }
    Echec 'le poste de commandement ne répond pas après 5 minutes.'
}

# Les données arrivent-elles ? (lien ONA et IA)
if ($Mode -eq 'vm') {
    Write-Host ''
    Write-Host '  Maintenant, sur la VM Ubuntu, dans le dossier TSYP-AESS :  bash DEMARRER-VM.sh' -ForegroundColor White
    Write-Host "  (adresses de ce PC, si la VM ne le trouve pas toute seule : $(($ipList | Where-Object { $_ -ne '10.0.2.2' }) -join ', '))" -ForegroundColor Gray
}
Write-Host -NoNewline '  Attente des premières données'
$limite = (Get-Date).AddSeconds($(if ($Mode -eq 'vm') { 300 } else { 90 }))
$donnees = $false
while (-not $donnees -and (Get-Date) -lt $limite) {
    Start-Sleep -Seconds 3
    Write-Host -NoNewline '.'
    $sante = (& curl.exe -sk --max-time 3 'https://localhost:3001/api/health' 2>$null) -join ''
    $donnees = ($sante -match '"link":"OK"') -and ($sante -match '"ai_ok":true')
}
Write-Host ''
Journaux
if (-not $donnees) {
    Write-Host "  ATTENTION : le poste tourne mais ne reçoit pas encore de données ($sante)." -ForegroundColor Yellow
    Write-Host "  L'état des services est enregistré dans logs\demarrage.txt : dites-le à Claude." -ForegroundColor Yellow
}

$creds = Get-Content (Join-Path $Root 'secrets\dashboard-credentials.txt')
Write-Host ''
Write-Host '  C''EST PRÊT : https://localhost:3001' -ForegroundColor Green
Write-Host ''
Write-Host '  Identifiants :' -ForegroundColor White
$creds | ForEach-Object { Write-Host "    $_" -ForegroundColor White }
Write-Host ''
if ($Mode -eq 'ros') {
    Write-Host '  Foxglove : Open connection > Foxglove WebSocket > wss://localhost:8765' -ForegroundColor White
    Write-Host '             puis importer les layouts du dossier foxglove\' -ForegroundColor White
}
Write-Host '  Les données arrivent dans les secondes qui suivent. Pour tout arrêter : ARRETER.bat' -ForegroundColor White
Start-Process 'https://localhost:3001'
