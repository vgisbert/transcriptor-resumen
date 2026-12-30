"""
Genera una carpeta limpia y lista para exportar a otro ordenador con Windows 10
sin ningun requisito previo instalado (`paquete_win10_limpio/`).

Excluye automaticamente entornos virtuales (`.venv`), `node_modules`, claves
personales (`config.json`), sesiones previas (`session_state.json`), salidas,
temporales y copias de seguridad.

Uso:
    python preparar_exportacion_win10.py          # genera carpeta limpia
    python preparar_exportacion_win10.py --zip    # genera carpeta limpia + .zip
"""

from __future__ import annotations

import shutil
import sys
import zipfile
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent
EXPORT_DIR = BASE_DIR / "paquete_win10_limpio"

EXPORT_FILES = [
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
    "instalar_en_win10.bat",
    "verificar_entorno.bat",
    "arrancar.bat",
    "crear_acceso_directo.bat",
    "README.md",
    "LEEME_WINDOWS10.txt",
    "DOCUMENTACION.md",
]


def build_export(make_zip: bool = False) -> Path:
    if EXPORT_DIR.exists():
        shutil.rmtree(EXPORT_DIR)
    EXPORT_DIR.mkdir(parents=True, exist_ok=True)
    (EXPORT_DIR / "salidas").mkdir(exist_ok=True)

    missing = []
    total_bytes = 0
    for rel in EXPORT_FILES:
        src = BASE_DIR / rel
        if not src.is_file():
            missing.append(rel)
            continue
        dst = EXPORT_DIR / rel
        dst.parent.mkdir(parents=True, exist_ok=True)
        if src.suffix.lower() in (".bat", ".cmd", ".ps1"):
            raw = src.read_bytes().replace(b"\r\n", b"\n").replace(b"\n", b"\r\n")
            dst.write_bytes(raw)
        else:
            shutil.copy2(src, dst)
        total_bytes += dst.stat().st_size

    if missing:
        raise FileNotFoundError(f"Faltan archivos requeridos para exportar: {missing}")

    print("====================================================================")
    print("  PAQUETE LIMPIO PARA WINDOWS 10 GENERADO")
    print("====================================================================")
    print(f"  Carpeta : {EXPORT_DIR}")
    print(f"  Archivos: {len(EXPORT_FILES)} (~{total_bytes / 1024:.1f} KB)")
    print("  Excluido: .venv, node_modules, config.json, session_state.json, salidas, backups")

    if make_zip:
        zip_path = BASE_DIR / "Transcriptor-Resumen_Win10_limpio.zip"
        if zip_path.exists():
            zip_path.unlink()
        with zipfile.ZipFile(zip_path, "w", compression=zipfile.ZIP_DEFLATED) as zf:
            for rel in EXPORT_FILES:
                zf.write(EXPORT_DIR / rel, arcname=f"Transcriptor-Resumen/{rel}")
        print(f"  ZIP     : {zip_path} ({zip_path.stat().st_size / 1024:.1f} KB)")

    print("====================================================================")
    return EXPORT_DIR


if __name__ == "__main__":
    build_export(make_zip="--zip" in sys.argv)
