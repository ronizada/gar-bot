$ErrorActionPreference = "Stop"

$rootDir = $PSScriptRoot
Set-Location -LiteralPath $rootDir

try {
    $Host.UI.RawUI.WindowTitle = "Bot GAR - Discord"
} catch {
    # Ignora quando o host não suporta alterar o título da janela
}

$envFile = Join-Path $rootDir ".env"
$envExample = Join-Path $rootDir ".env.example"
$venvDir = Join-Path $rootDir ".venv"
$venvPython = Join-Path $venvDir "Scripts\python.exe"
$reqFile = Join-Path $rootDir "requirements.txt"
$botScript = Join-Path $rootDir "bot.py"

function Test-CommandSuccess {
    param(
        [Parameter(Mandatory = $true)][string]$FilePath,
        [string[]]$Arguments = @()
    )
    if (-not (Test-Path -LiteralPath $FilePath -PathType Leaf)) {
        if (-not (Get-Command -Name $FilePath -ErrorAction SilentlyContinue)) {
            return $false
        }
    }
    $prevEap = $ErrorActionPreference
    $ErrorActionPreference = "Continue"
    try {
        $global:LASTEXITCODE = 1
        & $FilePath @Arguments *> $null
        return ($LASTEXITCODE -eq 0)
    } catch {
        return $false
    } finally {
        $ErrorActionPreference = $prevEap
    }
}

function Test-VenvHealthy {
    param([Parameter(Mandatory = $true)][string]$PythonPath)
    if (-not (Test-Path -LiteralPath $PythonPath -PathType Leaf)) {
        return $false
    }
    if (-not (Test-CommandSuccess -FilePath $PythonPath -Arguments @("--version"))) {
        return $false
    }
    if (-not (Test-CommandSuccess -FilePath $PythonPath -Arguments @("-c", "import sys; assert sys.prefix != sys.base_prefix"))) {
        return $false
    }
    return $true
}

function Test-CoreDependencies {
    param([Parameter(Mandatory = $true)][string]$PythonPath)
    return (Test-CommandSuccess -FilePath $PythonPath -Arguments @(
        "-c", "import discord, sqlalchemy, aiosqlite, dotenv, tzdata"
    ))
}

function Install-Requirements {
    param(
        [Parameter(Mandatory = $true)][string]$PythonPath,
        [Parameter(Mandatory = $true)][string]$RequirementsPath
    )
    if (-not (Test-Path -LiteralPath $RequirementsPath -PathType Leaf)) {
        throw "Arquivo requirements.txt não encontrado em: $RequirementsPath"
    }
    Write-Host "[INFO] Instalando dependências de requirements.txt..." -ForegroundColor Cyan
    $prevEap = $ErrorActionPreference
    $ErrorActionPreference = "Continue"
    try {
        $global:LASTEXITCODE = 1
        & $PythonPath -m pip install -r $RequirementsPath
        $pipExit = $LASTEXITCODE
    } finally {
        $ErrorActionPreference = $prevEap
    }
    if ($pipExit -ne 0) {
        throw "Falha ao instalar dependências (código: $pipExit)."
    }
}

function New-PortableVenv {
    param(
        [Parameter(Mandatory = $true)][string]$VenvPath,
        [Parameter(Mandatory = $true)][string]$PythonPath,
        [Parameter(Mandatory = $true)][string]$RequirementsPath
    )
    if (Test-Path -LiteralPath $VenvPath) {
        Write-Host "[AVISO] Ambiente virtual .venv inválido ou incompatível com este PC. Removendo e recriando..." -ForegroundColor Yellow
        Remove-Item -LiteralPath $VenvPath -Recurse -Force
        if (Test-Path -LiteralPath $VenvPath) {
            throw "Não foi possível remover a pasta .venv antiga. Feche processos Python e tente novamente."
        }
    } else {
        Write-Host "[INFO] Ambiente virtual .venv não encontrado. Criando automaticamente..." -ForegroundColor Cyan
    }

    $candidates = @(
        @{ Label = "python"; Command = "python"; Prefix = @() },
        @{ Label = "py -3"; Command = "py"; Prefix = @("-3") }
    )

    $created = $false
    foreach ($candidate in $candidates) {
        $probeArgs = @($candidate.Prefix + @("-c", "import sys"))
        if (-not (Test-CommandSuccess -FilePath $candidate.Command -Arguments $probeArgs)) {
            continue
        }

        if (Test-Path -LiteralPath $VenvPath) {
            Remove-Item -LiteralPath $VenvPath -Recurse -Force
        }

        Write-Host "[INFO] Criando .venv usando `"$($candidate.Label)`"..." -ForegroundColor Cyan
        $venvArgs = @($candidate.Prefix + @("-m", "venv", $VenvPath))
        $prevEap = $ErrorActionPreference
        $ErrorActionPreference = "Continue"
        try {
            $global:LASTEXITCODE = 1
            & $candidate.Command @venvArgs
            $createExit = $LASTEXITCODE
        } catch {
            $createExit = 1
        } finally {
            $ErrorActionPreference = $prevEap
        }

        if ($createExit -eq 0 -and (Test-VenvHealthy -PythonPath $PythonPath)) {
            $created = $true
            break
        }
    }

    if (-not $created) {
        throw "Não foi possível criar um .venv funcional com `"python`" nem `"py -3`". Verifique se o Python 3 está instalado."
    }

    Install-Requirements -PythonPath $PythonPath -RequirementsPath $RequirementsPath
}

Write-Host "==========================================" -ForegroundColor White
Write-Host "        INICIANDO BOT GAR (LOCAL)         " -ForegroundColor White
Write-Host "==========================================" -ForegroundColor White
Write-Host ""

$exitCode = 0
try {
    if (-not (Test-Path -LiteralPath $envFile -PathType Leaf) -and (Test-Path -LiteralPath $envExample -PathType Leaf)) {
        Copy-Item -LiteralPath $envExample -Destination $envFile
        Write-Host "[AVISO] Arquivo .env criado automaticamente a partir de .env.example." -ForegroundColor Yellow
        Write-Host "Abra o .env, cole seu DISCORD_TOKEN e rode este script novamente." -ForegroundColor Yellow
        $exitCode = 1
    } else {
        if (-not (Test-VenvHealthy -PythonPath $venvPython)) {
            New-PortableVenv -VenvPath $venvDir -PythonPath $venvPython -RequirementsPath $reqFile
        }

        if (-not (Test-CoreDependencies -PythonPath $venvPython)) {
            Write-Host "[INFO] Dependências ausentes ou incompletas. Instalando requirements.txt..." -ForegroundColor Yellow
            Install-Requirements -PythonPath $venvPython -RequirementsPath $reqFile
            if (-not (Test-CoreDependencies -PythonPath $venvPython)) {
                throw "As dependências principais continuam indisponíveis após a instalação."
            }
        }

        if (-not (Test-Path -LiteralPath $botScript -PathType Leaf)) {
            throw "Arquivo bot.py não encontrado em: $botScript"
        }

        $prevEap = $ErrorActionPreference
        $ErrorActionPreference = "Continue"
        try {
            $global:LASTEXITCODE = 1
            & $venvPython $botScript
            $exitCode = $LASTEXITCODE
        } finally {
            $ErrorActionPreference = $prevEap
        }

        Write-Host ""
        Write-Host "[INFO] O bot foi encerrado (código: $exitCode)." -ForegroundColor Yellow
    }
} catch {
    Write-Host ""
    Write-Host "[ERRO] $($_.Exception.Message)" -ForegroundColor Red
    $exitCode = 1
}

Read-Host "Pressione Enter para fechar"
exit $exitCode
