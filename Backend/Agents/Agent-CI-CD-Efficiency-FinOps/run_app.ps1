# Script de lancement PowerShell pour l'interface Streamlit BO07
Set-Location -Path $PSScriptRoot
Write-Host "========================================================================" -ForegroundColor Cyan
Write-Host "  Lancement de l'interface Streamlit BO07 Optimizer & Assistant IA" -ForegroundColor Cyan
Write-Host "========================================================================" -ForegroundColor Cyan
& "..\.venv\Scripts\python.exe" -m streamlit run app.py
