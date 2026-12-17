@echo off
setlocal EnableExtensions
chcp 65001 >nul
title Bot GAR - Discord

set "ROOT_DIR=%~dp0"
if "%ROOT_DIR:~-1%"=="\" set "ROOT_DIR=%ROOT_DIR:~0,-1%"
cd /d "%ROOT_DIR%"
if not "%ERRORLEVEL%"=="0" (
    echo [ERRO] Nao foi possivel acessar o diretorio do script.
    pause
    exit /b 1
)

set "ENV_FILE=%ROOT_DIR%\.env"
set "ENV_EXAMPLE=%ROOT_DIR%\.env.example"
set "VENV_DIR=%ROOT_DIR%\.venv"
set "VENV_PYTHON=%VENV_DIR%\Scripts\python.exe"
set "REQ_FILE=%ROOT_DIR%\requirements.txt"
set "BOT_SCRIPT=%ROOT_DIR%\bot.py"

if not exist "%ENV_FILE%" (
    if exist "%ENV_EXAMPLE%" (
        copy "%ENV_EXAMPLE%" "%ENV_FILE%" >nul
        echo [AVISO] Arquivo .env criado automaticamente a partir de .env.example!
        echo Abra o arquivo .env, cole seu DISCORD_TOKEN e execute este script novamente.
        echo.
        pause
        exit /b 1
    )
)

call :check_venv
if not "%ERRORLEVEL%"=="0" (
    call :recreate_venv
    if errorlevel 1 goto :fail
)

call :check_deps
if not "%ERRORLEVEL%"=="0" (
    echo [INFO] Dependencias ausentes ou incompletas. Instalando requirements.txt...
    call :install_reqs
    if errorlevel 1 goto :fail
    call :check_deps
    if errorlevel 1 (
        echo [ERRO] As dependencias principais continuam indisponiveis apos a instalacao.
        goto :fail
    )
)

if not exist "%BOT_SCRIPT%" (
    echo [ERRO] Arquivo bot.py nao encontrado no diretorio do projeto.
    goto :fail
)

"%VENV_PYTHON%" "%BOT_SCRIPT%"
set "BOT_EXIT=%ERRORLEVEL%"

echo.
echo [INFO] O bot foi encerrado (codigo: %BOT_EXIT%).
pause
exit /b %BOT_EXIT%

:check_venv
if not exist "%VENV_PYTHON%" exit /b 1
"%VENV_PYTHON%" --version >nul 2>&1
if not "%ERRORLEVEL%"=="0" exit /b 1
"%VENV_PYTHON%" -c "import sys; assert sys.prefix != sys.base_prefix" >nul 2>&1
if not "%ERRORLEVEL%"=="0" exit /b 1
exit /b 0

:check_deps
"%VENV_PYTHON%" -c "import discord, sqlalchemy, aiosqlite, dotenv, tzdata" >nul 2>&1
if not "%ERRORLEVEL%"=="0" exit /b 1
exit /b 0

:recreate_venv
if exist "%VENV_DIR%" (
    echo [AVISO] Ambiente virtual .venv invalido ou incompativel com este PC. Removendo e recriando...
    rmdir /s /q "%VENV_DIR%"
    if exist "%VENV_DIR%" (
        echo [ERRO] Nao foi possivel remover a pasta .venv antiga. Feche processos Python e tente novamente.
        exit /b 1
    )
) else (
    echo [INFO] Ambiente virtual .venv nao encontrado. Criando automaticamente...
)

set "VENV_CREATED=0"
call :try_create_venv python
if "%VENV_CREATED%"=="0" call :try_create_venv py -3

if "%VENV_CREATED%"=="0" (
    echo [ERRO] Nao foi possivel criar o .venv com "python" nem "py -3". Verifique se o Python 3 esta instalado.
    exit /b 1
)

call :check_venv
if not "%ERRORLEVEL%"=="0" (
    echo [ERRO] O ambiente virtual .venv foi criado, mas o executavel Python nao esta saudavel.
    exit /b 1
)

call :install_reqs
exit /b %ERRORLEVEL%

:try_create_venv
if exist "%VENV_DIR%" rmdir /s /q "%VENV_DIR%"
%* -c "import sys" >nul 2>&1
if not "%ERRORLEVEL%"=="0" exit /b 1
echo [INFO] Criando .venv usando "%*"...
%* -m venv "%VENV_DIR%"
if not "%ERRORLEVEL%"=="0" exit /b 1
set "VENV_CREATED=1"
exit /b 0

:install_reqs
if not exist "%REQ_FILE%" (
    echo [ERRO] Arquivo requirements.txt nao encontrado no diretorio do projeto.
    exit /b 1
)
echo [INFO] Instalando dependencias de requirements.txt...
"%VENV_PYTHON%" -m pip install -r "%REQ_FILE%"
if not "%ERRORLEVEL%"=="0" (
    echo [ERRO] Falha ao instalar dependencias.
    exit /b 1
)
exit /b 0

:fail
echo.
pause
exit /b 1
