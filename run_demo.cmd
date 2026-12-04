@echo off
rem  Windows 侧一键入口：在 WSL Ubuntu 中运行 run_demo.sh（评测脚本也可直接调用 wsl 命令）
setlocal
set "DISTRO=Ubuntu-26.04"
set "HERE=%~dp0"
wsl.exe -d %DISTRO% --cd "%HERE:~0,-1%" --exec /bin/bash -lc "bash run_demo.sh"
exit /b %errorlevel%
