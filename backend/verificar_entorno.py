"""
Verificador completo del entorno para Transcriptor y Resumen IA.
Comprueba sistema operativo, Visual C++ Redistributable, PATH, Python (.venv),
Node.js, FFmpeg/FFprobe, módulos Python, dispositivos WASAPI, motor Whisper
(GPU CUDA / CPU), modelos locales, Electron, puerto 8005 y configuración IA.
"""

from __future__ import annotations

import importlib
import json
import os
import platform
import shutil
import socket
import subprocess
import sys
from pathlib import Path
from typing import List, Tuple

BACKEND_DIR = Path(__file__).resolve().parent
PROJECT_ROOT = BACKEND_DIR.parent
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

ok_count = 0
warn_list: List[str] = []
err_list: List[str] = []


def log_ok(msg: str) -> None:
    global ok_count
    ok_count += 1
    print(f"  [OK]    {msg}")


def log_warn(msg: str) -> None:
    warn_list.append(msg)
    print(f"  [AVISO] {msg}")


def log_err(msg: str) -> None:
    err_list.append(msg)
    print(f"  [ERROR] {msg}")


def section(title: str) -> None:
    print()
    print(f"--- {title} ---")


def _run_cmd_line(cmd: List[str], timeout: int = 8) -> Tuple[int, str]:
    try:
        si = None
        if os.name == "nt":
            si = subprocess.STARTUPINFO()
            si.dwFlags |= subprocess.STARTF_USESHOWWINDOW
        res = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
            startupinfo=si,
        )
        out = (res.stdout or res.stderr or "").strip().splitlines()
        return res.returncode, (out[0].strip() if out else "")
    except Exception as exc:
        return 1, str(exc)


def _detect_nvidia_adapter() -> str:
    if os.name != "nt":
        return ""
    rc, line = _run_cmd_line(
        [
            "powershell",
            "-NoProfile",
            "-Command",
            "(Get-CimInstance Win32_VideoController -ErrorAction SilentlyContinue | Where-Object { $_.Name -match 'NVIDIA' } | Select-Object -First 1 -ExpandProperty Name)",
        ],
        timeout=8,
    )
    return line.strip() if rc == 0 and line.strip() else ""


def main() -> int:
    print("====================================================================")
    print("   VERIFICACION FINAL DEL ENTORNO - Transcriptor y Resumen IA")
    print("====================================================================")
    print(f"Carpeta del proyecto: {PROJECT_ROOT}")

    # 1. Sistema Operativo y Visual C++ Runtime
    section("1. Sistema operativo y librerias base de Windows")
    arch = platform.machine()
    win_ver = platform.platform()
    if "64" in arch or "AMD64" in arch.upper():
        log_ok(f"Sistema 64 bits detectado: {win_ver}")
    else:
        log_err(f"Arquitectura no compatible ({arch}). Se requiere Windows de 64 bits.")

    if os.name == "nt":
        sys32 = Path(os.environ.get("SystemRoot", r"C:\Windows")) / "System32"
        missing_vc = [dll for dll in ("vcruntime140.dll", "vcruntime140_1.dll", "msvcp140.dll") if not (sys32 / dll).is_file()]
        if not missing_vc:
            log_ok("Visual C++ Redistributable 2015-2022 (x64) presente en System32.")
        else:
            log_err(
                f"Faltan DLLs de Visual C++ Redistributable ({', '.join(missing_vc)}). "
                "Instala vc_redist.x64.exe desde https://aka.ms/vs/17/release/vc_redist.x64.exe"
            )

    # 2. Python y entorno virtual (.venv)
    section("2. Python y entorno virtual aislado (backend\\.venv)")
    py_ver = f"{sys.version_info.major}.{sys.version_info.minor}.{sys.version_info.micro}"
    in_venv = (BACKEND_DIR / ".venv").resolve() in Path(sys.executable).resolve().parents
    if sys.version_info.major == 3 and sys.version_info.minor in (11, 12):
        log_ok(f"Python {py_ver} compatible ({sys.executable})")
    else:
        log_warn(f"Python {py_ver} detectado. Se recomienda Python 3.12 para maxima compatibilidad.")
    if in_venv:
        log_ok("Ejecutando dentro del entorno virtual aislado backend\\.venv.")
    else:
        log_warn("Este chequeo no se lanzo desde backend\\.venv. Usa verificar_entorno.bat o arrancar.bat.")

    # 3. Node.js, npm/pnpm y FFmpeg/FFprobe en PATH
    section("3. Herramientas del sistema y rutas (PATH)")
    node_path = shutil.which("node")
    if not node_path and os.name == "nt":
        cand_node = Path(os.environ.get("ProgramFiles", r"C:\Program Files")) / "nodejs" / "node.exe"
        if cand_node.is_file():
            node_path = str(cand_node)
            log_warn(f"Node.js encontrado fuera del PATH actual: {node_path}")
    if node_path:
        rc, ver = _run_cmd_line([node_path, "-v"])
        major = 0
        try:
            major = int(ver.lstrip("v").split(".")[0])
        except Exception:
            pass
        if rc == 0 and major >= 18:
            log_ok(f"Node.js {ver} listo ({node_path})")
        elif rc == 0:
            log_warn(f"Node.js {ver} es antiguo (Electron 31 recomienda Node.js >= 18).")
        else:
            log_err(f"Node.js no respondio correctamente: {ver}")
    else:
        log_err("Node.js no encontrado. Ejecuta instalar_en_win10.bat o instala Node.js LTS.")

    pnpm_path = shutil.which("pnpm")
    npm_path = shutil.which("npm")
    if pnpm_path:
        log_ok(f"Gestor Node detectado: pnpm ({pnpm_path})")
    elif npm_path:
        log_ok(f"Gestor Node detectado: npm ({npm_path})")
    else:
        log_warn("No se encontro npm/pnpm en el PATH actual (necesario si reinstalas node_modules).")

    try:
        from whisper_pipeline import resolve_media_binary
    except Exception:
        def resolve_media_binary(name: str) -> str:
            return shutil.which(name) or name

    for tool in ("ffmpeg", "ffprobe"):
        resolved = resolve_media_binary(tool)
        in_path = shutil.which(tool)
        rc, first_line = _run_cmd_line([resolved, "-version"])
        if rc == 0:
            if in_path:
                log_ok(f"{tool} disponible en PATH ({in_path}) -> {first_line}")
            else:
                log_ok(f"{tool} resuelto automaticamente en {resolved} -> {first_line}")
                log_warn(f"{tool} no estaba en el PATH global (la app lo encuentra igualmente; si abres una nueva consola ya aparecera en PATH).")
        else:
            log_err(f"{tool} no encontrado o no ejecutable. Ejecuta instalar_en_win10.bat.")

    # 4. Modulos Python requeridos
    section("4. Dependencias Python del backend")
    required_mods = [
        ("fastapi", "FastAPI"),
        ("uvicorn", "Uvicorn"),
        ("multipart", "python-multipart"),
        ("pyaudiowpatch", "PyAudioWPatch (WASAPI Loopback)"),
        ("faster_whisper", "Faster-Whisper"),
        ("ctranslate2", "CTranslate2"),
        ("google.generativeai", "Google Generative AI (Gemini)"),
        ("requests", "Requests (HTTP / Azure / OpenAI / Claude / Ollama)"),
        ("numpy", "NumPy"),
        ("websockets", "WebSockets"),
    ]
    for mod_name, label in required_mods:
        try:
            m = importlib.import_module(mod_name)
            ver = getattr(m, "__version__", "")
            log_ok(f"{label}" + (f" ({ver})" if ver else ""))
        except Exception as exc:
            log_err(f"Falta o fallo modulo '{label}' ({mod_name}): {exc}")

    # 5. Dispositivos de audio WASAPI (Streaming PC y Microfonos)
    section("5. Dispositivos de audio del PC (WASAPI Loopback y microfonos)")
    try:
        import pyaudiowpatch as pyaudio

        pa = pyaudio.PyAudio()
        loopbacks = []
        inputs = []
        try:
            wasapi_idx = pa.get_host_api_info_by_type(pyaudio.paWASAPI)["index"]
        except Exception:
            wasapi_idx = -1
        for i in range(pa.get_device_count()):
            try:
                info = pa.get_device_info_by_index(i)
                if info.get("hostApi") == wasapi_idx and info.get("isLoopbackDevice"):
                    loopbacks.append(info.get("name", f"Device {i}"))
                elif info.get("maxInputChannels", 0) > 0 and not info.get("isLoopbackDevice"):
                    inputs.append(info.get("name", f"Device {i}"))
            except Exception:
                pass
        pa.terminate()

        if loopbacks:
            log_ok(f"Captura de streaming del PC (WASAPI Loopback): {len(loopbacks)} dispositivo(s) detectado(s).")
        else:
            log_warn("No se detectaron salidas WASAPI Loopback activas (conecta altavoces/auriculares para grabar audio del PC).")
        if inputs:
            log_ok(f"Microfonos / entradas fisicas: {len(inputs)} dispositivo(s) detectado(s).")
        else:
            log_warn("No se detectaron microfonos fisicos (verifica permisos de microfono en Configuracion de Windows 10).")
    except Exception as exc:
        log_warn(f"No se pudieron consultar dispositivos de audio ahora: {exc}")

    # 6. Motor Whisper, GPU CUDA / CPU, Caches y Modelos Preinstalados
    section("6. Motor Whisper, caches del sistema y modelos preinstalados")
    try:
        from whisper_pipeline import (
            check_cuda_available,
            discover_whisper_search_roots,
            get_local_whisper_models_dir,
            get_recommended_whisper_model,
            list_installed_whisper_models,
        )

        nvidia_gpu = _detect_nvidia_adapter()
        cuda_ok, gpu_count, hw_summary = check_cuda_available()
        rec_model = get_recommended_whisper_model(cuda_ok)
        models_dir = get_local_whisper_models_dir()
        search_roots = discover_whisper_search_roots()
        installed_models = [m for m in list_installed_whisper_models() if m.get("installed")]

        if cuda_ok:
            log_ok(f"Aceleracion GPU activa: {hw_summary}" + (f" [{nvidia_gpu}]" if nvidia_gpu else ""))
        else:
            log_ok(f"Motor Whisper en modo CPU: {hw_summary}")
            if nvidia_gpu:
                log_warn(
                    f"Se detecto GPU NVIDIA ({nvidia_gpu}), pero CUDA no esta activo ({hw_summary}). "
                    "La app funcionara en CPU; actualiza el driver NVIDIA o instala las librerias CUDA si quieres aceleracion GPU."
                )

        # Mostrar caches detectadas (variables de entorno o estandar de Windows)
        local_app = os.environ.get("LOCALAPPDATA", "")
        uv_cache = os.environ.get("UV_CACHE_DIR") or (os.path.join(local_app, "uv", "cache") if local_app else "(por defecto)")
        pip_cache = os.environ.get("PIP_CACHE_DIR") or (os.path.join(local_app, "pip", "Cache") if local_app else "(por defecto)")
        hf_cache = (
            os.environ.get("HF_HUB_CACHE")
            or os.environ.get("HUGGINGFACE_HUB_CACHE")
            or (os.path.join(os.environ["HF_HOME"], "hub") if os.environ.get("HF_HOME") else str(Path.home() / ".cache" / "huggingface" / "hub"))
        )
        log_ok(f"Caches activas -> pip: {pip_cache} | uv: {uv_cache}")
        log_ok(f"Cache Hugging Face Hub: {hf_cache}")
        log_ok(f"Directorio destino para descargas nuevas de Whisper: {models_dir}")
        if search_roots:
            log_ok(f"Rutas de busqueda de modelos detectadas en el equipo: {len(search_roots)} ubicacion(es).")

        if installed_models:
            for m in installed_models:
                src_tag = f" [{m['source']}]" if m.get("source") else ""
                log_ok(f"Modelo listo: {m['id']} ({m['size_mb']} MB){src_tag} -> {m['path']}")
        else:
            log_warn(
                f"Aun no hay modelos Whisper descargados en las rutas conocidas ni en '{models_dir}'. "
                f"El modelo recomendado '{rec_model}' se descargara automaticamente en la primera transcripcion (requiere Internet)."
            )
    except Exception as exc:
        log_err(f"Error comprobando motor Whisper: {exc}")

    # 7. Frontend Electron y recursos
    section("7. Interfaz grafica Electron y recursos")
    electron_exe = PROJECT_ROOT / "frontend" / "node_modules" / "electron" / "dist" / "electron.exe"
    electron_path_txt = PROJECT_ROOT / "frontend" / "node_modules" / "electron" / "path.txt"
    if electron_exe.is_file() and electron_path_txt.is_file():
        log_ok(f"Binario de Electron listo ({electron_exe})")
    else:
        log_err("Electron no esta instalado o esta incompleto en frontend\\node_modules\\electron. Ejecuta instalar_en_win10.bat.")

    for rel in ("frontend/index.html", "frontend/app.js", "frontend/main.js", "assets/icon.ico", "assets/icon.png"):
        if (PROJECT_ROOT / rel).is_file():
            log_ok(f"Recurso presente: {rel}")
        else:
            log_err(f"Falta archivo esencial: {rel}")

    # 8. Puerto local y configuracion de IA
    section("8. Puerto local (8005) y configuracion de proveedor IA")
    port = int(os.environ.get("BACKEND_PORT", "8005"))
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        sock.bind(("127.0.0.1", port))
        log_ok(f"Puerto local 127.0.0.1:{port} libre y disponible.")
    except OSError:
        log_warn(f"El puerto {port} esta ocupado ahora (arrancar.bat lo libera automaticamente al iniciarse).")
    finally:
        sock.close()

    cfg_path = PROJECT_ROOT / "config.json"
    if cfg_path.is_file():
        try:
            cfg = json.loads(cfg_path.read_text(encoding="utf-8"))
            prov = cfg.get("ai_provider", "gemini")
            provs = cfg.get("ai_providers") or {}
            has_key = bool(cfg.get("api_key")) or any(
                bool((v or {}).get("api_key")) for v in provs.values() if isinstance(v, dict)
            )
            if has_key or prov in ("ollama", "omniroute"):
                log_ok(f"Configuracion IA detectada (proveedor activo: {prov}).")
            else:
                log_warn("Aun no hay ninguna API Key configurada. Al abrir la app, entra en 'Ajustes' para configurar tu proveedor de IA (Gemini, Microsoft Azure, GitHub Models, OpenAI, Claude, Ollama...).")
        except Exception as exc:
            log_warn(f"No se pudo leer config.json ({exc}). Se regenerara automaticamente al arrancar.")
    else:
        log_warn("Primera instalacion limpia (sin config.json). Al abrir la app por primera vez, entra en 'Ajustes' para introducir la API Key de tu proveedor de IA.")

    # Resumen final
    print()
    print("====================================================================")
    print(f"   RESUMEN:  {ok_count} OK  |  {len(warn_list)} AVISO(S)  |  {len(err_list)} ERROR(ES)")
    print("====================================================================")

    if warn_list:
        print("\nAdvertencias a tener en cuenta:")
        for i, w in enumerate(warn_list, 1):
            print(f"  {i}. {w}")

    if err_list:
        print("\nErrores bloqueantes que debes resolver:")
        for i, e in enumerate(err_list, 1):
            print(f"  {i}. {e}")
        print("\nEjecuta instalar_en_win10.bat con conexion a Internet para corregir los errores.")
        return 1

    print("\n[LISTO] El entorno cumple todos los requisitos para ejecutar Transcriptor y Resumen IA.")
    print("        Puedes iniciar la aplicacion con 'arrancar.bat' o desde el acceso directo.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
