import sys
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent
SHARED_DIR = BASE_DIR.parent / "_shared"
if str(SHARED_DIR) not in sys.path:
    sys.path.insert(0, str(SHARED_DIR))

from backup_common import run_project_backup

FILES_TO_BACKUP = [
    "backend/main.py",
    "backend/recorder.py",
    "backend/whisper_pipeline.py",
    "backend/check_gpu.py",
    "backend/verificar_entorno.py",
    "backend/requirements.txt",
    "frontend/index.html",
    "frontend/styles.css",
    "frontend/app.js",
    "frontend/main.js",
    "frontend/preload.js",
    "frontend/package.json",
    "frontend/pnpm-workspace.yaml",
    "frontend/pnpm-lock.yaml",
    "assets/icon.png",
    "assets/icon.ico",
    "arrancar.bat",
    "instalar_en_win10.bat",
    "verificar_entorno.bat",
    "revisar_e_instalar_dependencias.bat",
    "crear_acceso_directo.bat",
    "preparar_exportacion_win10.py",
    "README.md",
    "LEEME_WINDOWS10.txt",
    "backup.py",
    ".gitignore",
    "DOCUMENTACION.md",
]


def make_backup(dry_run: bool = False):
    return run_project_backup(
        base_dir=BASE_DIR,
        project_name="Transcriptor-Resumen",
        files_to_backup=FILES_TO_BACKUP,
        max_keep=5,
        dry_run=dry_run,
    )


if __name__ == "__main__":
    make_backup(dry_run="--dry-run" in sys.argv)
