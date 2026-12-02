# Penyiapan Customer Service di Windows. Jalankan dari akar repo: powershell -ExecutionPolicy Bypass -File scripts\cs-setup.ps1
# CATATAN: skrip ini belum diuji di Windows oleh pengembang (lingkungan pengembangan Linux). Periksa keluarannya.
$ErrorActionPreference = "Stop"
if (-not (Test-Path ".venv-cs")) { python -m venv .venv-cs }
& .\.venv-cs\Scripts\python.exe -m pip install --quiet -r customer_service\requirements.txt
& .\.venv-cs\Scripts\python.exe -m customer_service.cli setup
# Sama dengan Python: CS_DATA_DIR bila diatur, selain itu folder bawaan.
$data_dir = if ($env:CS_DATA_DIR) { $env:CS_DATA_DIR } else { "data\customer-service" }
$env_file = Join-Path $data_dir ".env"
if (Test-Path $env_file) {
    # Hanya pengguna ini yang boleh membaca .env (berisi token admin dan nanti webhook secret).
    icacls $env_file /inheritance:r /grant:r "$($env:USERNAME):(R,W)" | Out-Null
    Write-Host "Izin .env dibatasi untuk $($env:USERNAME)."
}
