@echo off
setlocal enabledelayedexpansion
title Offenso QuizPulse - Real-Time Quiz Platform Launcher

echo ============================================================
echo   Offenso QuizPulse - Production Docker Launcher
echo ============================================================

docker info >nul 2>&1
if errorlevel 1 (
    echo [ERROR] Docker daemon is not running. Please start Docker Desktop first.
    pause
    exit /b 1
)

if not exist ".env" (
    echo [INFO] Creating .env from .env.example with generated secrets...
    powershell -NoProfile -Command "$secret = -join ((48..57) + (65..90) + (97..122) | Get-Random -Count 56 | ForEach-Object {[char]$_}); $pgpass = -join ((48..57) + (65..90) + (97..122) | Get-Random -Count 24 | ForEach-Object {[char]$_}); $c = (Get-Content '.env.example' -Raw).Replace('replace-with-a-long-random-50-plus-char-secret-key', $secret).Replace('replace-with-strong-postgres-password', $pgpass); Set-Content -Path '.env' -Value $c -NoNewline"
)

echo [INFO] Building and starting all services via Docker Compose...
docker compose up -d --build
if errorlevel 1 (
    echo [ERROR] Failed to start Docker Compose services.
    pause
    exit /b 1
)

echo.
echo [SUCCESS] Offenso QuizPulse is running!
echo   - App URL:        http://localhost
echo   - Health Check:   http://localhost/health/
echo   - Admin Studio:   http://localhost/analytics/admin/
echo.
echo   Check .env for seeded local development demo accounts.
echo   To view logs:     docker compose logs -f
echo   To stop:          docker compose down
echo ============================================================
pause
