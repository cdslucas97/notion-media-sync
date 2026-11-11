@echo off
rem Duplo clique: sincroniza filmes e series com o Notion (roda o sincronizar.py).
rem Antes, exporte e baixe a sua lista no IMDb - o arquivo pode ficar em Downloads.
cd /d "%~dp0"
".venv\Scripts\python.exe" sincronizar.py %*
echo.
pause
