@echo off
chcp 65001 >nul 2>&1
title Power Sequence Generator

cd /d "%~dp0"

where python >nul 2>&1
if errorlevel 1 (
    echo [ERROR] 找不到 Python，請先安裝 Python 3.10 以上版本
    pause
    exit /b 1
)

python -m pip show PySide6-Essentials >nul 2>&1
if errorlevel 1 (
    echo 正在安裝相依套件...
    python -m pip install -r requirements.txt
    if errorlevel 1 (
        echo [ERROR] 套件安裝失敗，請手動執行: python -m pip install -r requirements.txt
        pause
        exit /b 1
    )
)

echo 啟動 Power Sequence Generator...
python src\main.py
if errorlevel 1 (
    echo.
    echo [ERROR] 程式異常結束 (exit code: %errorlevel%)
    pause
)
