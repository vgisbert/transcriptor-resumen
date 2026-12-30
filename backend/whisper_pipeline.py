"""
Pipeline unificado de transcripción local con Faster-Whisper y post-procesamiento
tipográfico para Transcriptor-Resumen (`backend/whisper_pipeline.py`).

Unifica la carga del modelo (GPU CUDA con fallback seguro a CPU int8 y caché en memoria),
la decodificación de audio por tubería FFmpeg a 16 kHz mono float32, la llamada optimizada
a Whisper (sin repetition_penalty ni cortes forzados de VAD), y la normalización por
marcas de tiempo por palabra (`WordToken`) para WebVTT y texto corrido.
"""

from __future__ import annotations

import ctypes
import gc
import inspect
import json
import os
import re
import shutil
import subprocess
import sys
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Dict, Iterable, List, Optional, Sequence, Tuple

import numpy as np

MAX_CHARS_PER_LINE = 42
MAX_LINES_PER_CUE = 2

WHISPER_MODEL_REPOS: Dict[str, List[str]] = {
    "tiny": ["Systran/faster-whisper-tiny"],
    "base": ["Systran/faster-whisper-base"],
    "small": ["Systran/faster-whisper-small"],
    "medium": ["Systran/faster-whisper-medium"],
    "large-v3": ["Systran/faster-whisper-large-v3"],
    "large-v3-turbo": [
        "deepdml/faster-whisper-large-v3-turbo-ct2",
        "mobiuslabsgmbh/faster-whisper-large-v3-turbo",
    ],
}

WHISPER_MODEL_EXPECTED_MB: Dict[str, float] = {
    "tiny": 75.0,
    "base": 145.0,
    "small": 465.0,
    "medium": 1460.0,
    "large-v3-turbo": 1550.0,
    "large-v3": 2950.0,
}

_LANGUAGE_INITIAL_PROMPTS: Dict[str, str] = {
    "es": "Transcripción en español, con puntuación correcta, comas, puntos y signos de interrogación.",
    "en": "Transcript in English, with proper punctuation, commas, and periods.",
    "fr": "Transcription en français, avec une ponctuation correcte, des virgules et des points.",
    "de": "Transkription auf Deutsch, mit korrekter Zeichensetzung, Kommas und Punkten.",
    "it": "Trascrizione in italiano, con punteggiatura corretta, virgole e punti.",
    "pt": "Transcrição em português, com pontuação correta, vírgulas e pontos.",
    "ca": "Transcripció en català, amb puntuació correcta, comes i punts.",
}
_DEFAULT_INITIAL_PROMPT = "Transcript with proper punctuation, commas, and periods."

_PROMPT_ECHO_PATTERNS = [
    re.compile(
        r"^transcripci[oó]n en (español|ingl[eé]s|franc[eé]s|alem[aá]n|italiano|portugu[eé]s|catal[aá]n)"
        r"(,?\s*con puntuaci[oó]n correcta.*)?$",
        re.IGNORECASE,
    ),
    re.compile(
        r"^transcript(ion)? in (english|spanish|french|german|italian|portuguese)"
        r"(,?\s*with proper punctuation.*)?$",
        re.IGNORECASE,
    ),
    re.compile(r"^(,?\s*con puntuaci[oó]n correcta(,?\s*comas.*)?)+[.]?$", re.IGNORECASE),
    re.compile(r"^(,?\s*with proper punctuation(,?\s*commas.*)?)+[.]?$", re.IGNORECASE),
]

_CLOSING_QUOTE_PAREN_CHARS = "\"'”)]}"
_CLOSING_PUNCT_ONLY_RE = re.compile(r'^[\s.,;:!?…"\'”)\]}、。，！？：；]+$')
_OPENING_PUNCT_ONLY_RE = re.compile(r'^[\s"\'“¿¡(\[{]+$')

_CONJUNCTIONS_NO_COMMA = {
    "y",
    "e",
    "o",
    "u",
    "que",
    "and",
    "that",
}
_CONJUNCTIONS_WITH_COMMA = {
    "porque",
    "pero",
    "aunque",
    "cuando",
    "mientras",
    "sino",
    "or",
    "but",
    "because",
    "which",
    "while",
    "when",
}
_ABBREVIATIONS_LOWER = {
    "sr.",
    "sra.",
    "srta.",
    "dr.",
    "dra.",
    "mr.",
    "mrs.",
    "ms.",
    "st.",
    "etc.",
    "ej.",
    "p.ej.",
    "vs.",
}

_CUDA_DLL_DIR_HANDLES: List[Any] = []
_REGISTERED_CUDA_DLL_DIRS: set[str] = set()
_CUDA_SETUP_LOCK = threading.Lock()

_MODEL_CACHE_LOCK = threading.Lock()
_CACHED_MODEL: Any = None
_CACHED_KEY: Optional[Tuple[str, str, str]] = None


@dataclass
class WordToken:
    """Palabra individual con marcas de tiempo en segundos."""

    start: float
    end: float
    text: str


@dataclass
class SubtitleCue:
    """Bloque de subtítulo con índice, tiempos y líneas envueltas."""

    index: int
    start: float
    end: float
    lines: List[str]


def get_project_root() -> Path:
    """Devuelve la raíz del repositorio Transcriptor-Resumen."""
    return Path(__file__).resolve().parent.parent


def get_local_whisper_models_dir() -> Path:
    """
    Directorio destino para descargar modelos nuevos de Faster-Whisper (CTranslate2).
    Prioridad inteligente sin asumir unidades fijas:
    1. `%WHISPER_MODELS_DIR%` (variable explícita del usuario)
    2. `%ANTIGRAVITY_MODELS_DIR%/whisper` (ecosistema compartido si está configurado)
    3. `%HF_HOME%/whisper` (si el usuario ya centralizó Hugging Face en otra ruta)
    4. `D:\\Modelos\\whisper` (solo si ya existe esa carpeta compartida)
    5. `%USERPROFILE%\\.cache\\whisper-ct2` (estándar por usuario en Windows 10/11,
       compartible entre apps y fuera de la carpeta del programa)
    """
    env_whisper = os.environ.get("WHISPER_MODELS_DIR", "").strip()
    if env_whisper:
        models_dir = Path(env_whisper)
        models_dir.mkdir(parents=True, exist_ok=True)
        return models_dir

    env_models = os.environ.get("ANTIGRAVITY_MODELS_DIR", "").strip()
    if env_models:
        models_dir = Path(env_models) / "whisper"
        models_dir.mkdir(parents=True, exist_ok=True)
        return models_dir

    env_hf = os.environ.get("HF_HOME", "").strip()
    if env_hf:
        models_dir = Path(env_hf) / "whisper"
        models_dir.mkdir(parents=True, exist_ok=True)
        return models_dir

    shared_default = Path(r"D:\Modelos\whisper")
    if shared_default.parent.exists():
        shared_default.mkdir(parents=True, exist_ok=True)
        return shared_default

    user_cache = Path.home() / ".cache" / "whisper-ct2"
    user_cache.mkdir(parents=True, exist_ok=True)
    return user_cache


def _is_valid_ct2_whisper_dir(candidate: Path) -> bool:
    """Valida que `candidate` sea un modelo CTranslate2 real para faster-whisper (y no whisper.cpp)."""
    try:
        model_bin = candidate / "model.bin"
        if not (model_bin.is_file() and model_bin.stat().st_size > 1_000_000):
            return False
        has_meta = any(
            (candidate / fname).is_file()
            for fname in ("config.json", "vocabulary.json", "vocabulary.txt", "tokenizer.json")
        )
        return has_meta
    except OSError:
        return False


def _collect_hf_hub_cache_dirs() -> List[Tuple[str, Path]]:
    """Recopila posibles directorios de caché Hugging Face Hub (variables de entorno + estándar de usuario)."""
    seen: set[str] = set()
    roots: List[Tuple[str, Path]] = []

    def _add(label: str, p: Optional[Path]) -> None:
        if not p:
            return
        try:
            key = str(p.resolve()).lower()
        except Exception:
            key = str(p).lower()
        if key not in seen and p.is_dir():
            seen.add(key)
            roots.append((label, p))

    for var_name in ("HF_HUB_CACHE", "HUGGINGFACE_HUB_CACHE"):
        val = os.environ.get(var_name, "").strip()
        if val:
            _add(f"Variable {var_name}", Path(val))

    hf_home = os.environ.get("HF_HOME", "").strip()
    if hf_home:
        _add("Variable HF_HOME", Path(hf_home) / "hub")

    xdg_cache = os.environ.get("XDG_CACHE_HOME", "").strip()
    if xdg_cache:
        _add("XDG_CACHE_HOME", Path(xdg_cache) / "huggingface" / "hub")

    try:
        from huggingface_hub import constants as hf_constants

        _add("Caché Hugging Face", Path(hf_constants.HF_HUB_CACHE))
    except Exception:
        pass

    _add("Caché Hugging Face usuario", Path.home() / ".cache" / "huggingface" / "hub")
    return roots


def discover_whisper_search_roots() -> List[Tuple[str, Path]]:
    """
    Devuelve una lista ordenada de `(etiqueta_origen, directorio)` donde pueden existir
    modelos CTranslate2 de Whisper instalados por esta u otras aplicaciones en Windows:
    - Variables de entorno (`WHISPER_MODELS_DIR`, `ANTIGRAVITY_MODELS_DIR`, `HF_HOME`)
    - Caché de usuario (`%USERPROFILE%\\.cache\\whisper-ct2`, `%LOCALAPPDATA%\\whisper-models`)
    - Carpeta local del proyecto (`./models/whisper`)
    - Aplicaciones conocidas en Windows (Subtitle Edit Faster-Whisper XXL, Buzz)
    - Herramientas/rutas reflejadas en `PATH` (`<dir>/models/whisper`, `<dir>/_models`, `<dir>/../models/whisper`)
    """
    seen: set[str] = set()
    roots: List[Tuple[str, Path]] = []

    def _add(label: str, p: Optional[Path]) -> None:
        if not p:
            return
        try:
            if not p.is_dir():
                return
            key = str(p.resolve()).lower()
        except OSError:
            return
        if key not in seen:
            seen.add(key)
            roots.append((label, p))

    # 1. Variables explícitas
    if os.environ.get("WHISPER_MODELS_DIR", "").strip():
        _add("Variable WHISPER_MODELS_DIR", Path(os.environ["WHISPER_MODELS_DIR"].strip()))
    if os.environ.get("ANTIGRAVITY_MODELS_DIR", "").strip():
        _add("Variable ANTIGRAVITY_MODELS_DIR", Path(os.environ["ANTIGRAVITY_MODELS_DIR"].strip()) / "whisper")
    if os.environ.get("HF_HOME", "").strip():
        _add("Variable HF_HOME", Path(os.environ["HF_HOME"].strip()) / "whisper")

    # 2. Caché estándar del usuario y carpeta local del proyecto
    _add("Caché usuario (.cache\\whisper-ct2)", Path.home() / ".cache" / "whisper-ct2")
    _add("Proyecto local (./models/whisper)", get_project_root() / "models" / "whisper")

    if os.name == "nt":
        local_app = os.environ.get("LOCALAPPDATA", "").strip()
        roaming_app = os.environ.get("APPDATA", "").strip()

        if local_app:
            la = Path(local_app)
            _add("LocalAppData (whisper-models)", la / "whisper-models")
            _add("Buzz (AppData)", la / "Buzz" / "Buzz" / "Cache")
            _add("Buzz (AppData)", la / "Buzz")
        if roaming_app:
            ra = Path(roaming_app)
            _add(
                "Subtitle Edit (Faster-Whisper XXL)",
                ra / "Subtitle Edit" / "SpeechToText" / "Purfview-Faster-Whisper-XXL" / "_models",
            )
            _add("Subtitle Edit (Whisper)", ra / "Subtitle Edit" / "Whisper" / "Purfview-Faster-Whisper-XXL" / "_models")

        # 3. Directorios de herramientas ya presentes en PATH (ej. Faster-Whisper-XXL, apps CLI/GUI)
        raw_path = os.environ.get("PATH", "")
        for entry in raw_path.split(os.pathsep):
            entry = entry.strip().strip('"')
            if not entry:
                continue
            ep = Path(entry)
            # Evitar escanear System32/Windows
            low = entry.lower()
            if "\\windows\\" in low or low.endswith("\\windows"):
                continue
            _add(f"PATH ({ep.name})", ep / "_models")
            _add(f"PATH ({ep.name})", ep / "models" / "whisper")
            _add(f"PATH ({ep.parent.name})", ep.parent / "models" / "whisper")

        # 4. Carpeta compartida D:\Modelos solo si ya existe en el equipo
        if Path(r"D:\Modelos\whisper").is_dir():
            _add("Compartida (D:\\Modelos\\whisper)", Path(r"D:\Modelos\whisper"))

    return roots


def _subprocess_startupinfo() -> Any:
    if os.name == "nt":
        si = subprocess.STARTUPINFO()
        si.dwFlags |= subprocess.STARTF_USESHOWWINDOW
        return si
    return None


def setup_cuda_dll_paths() -> None:
    """
    Registra de forma idempotente las carpetas binarias de cuBLAS y cuDNN 12
    del entorno virtual en `PATH` y `os.add_dll_directory` (Windows).
    """
    with _CUDA_SETUP_LOCK:
        project_root = get_project_root()
        site_candidates = [
            project_root / "backend" / ".venv" / "Lib" / "site-packages",
            project_root / "backend" / "venv" / "Lib" / "site-packages",
            Path(sys.prefix) / "Lib" / "site-packages",
        ]
        dll_dirs: List[Path] = []
        for site_dir in site_candidates:
            nvidia_dir = site_dir / "nvidia"
            dll_dirs.extend(
                [
                    nvidia_dir / "cublas" / "bin",
                    nvidia_dir / "cudnn" / "bin",
                    nvidia_dir / "cuda_nvrtc" / "bin",
                ]
            )

        for dll_dir in dll_dirs:
            if not dll_dir.is_dir():
                continue
            dir_str = str(dll_dir.resolve())
            cur_path = os.environ.get("PATH", "")
            if dir_str.lower() not in cur_path.lower():
                os.environ["PATH"] = dir_str + os.pathsep + cur_path
            if hasattr(os, "add_dll_directory") and dir_str not in _REGISTERED_CUDA_DLL_DIRS:
                try:
                    handle = os.add_dll_directory(dir_str)
                    _CUDA_DLL_DIR_HANDLES.append(handle)
                    _REGISTERED_CUDA_DLL_DIRS.add(dir_str)
                except Exception:
                    pass


def _check_cuda_runtime_dlls() -> Tuple[bool, str]:
    """Verifica que las DLLs runtime CUDA 12 requeridas por CTranslate2 pueden cargarse."""
    setup_cuda_dll_paths()
    if os.name != "nt":
        return True, ""

    try:
        ctypes.WinDLL("cublas64_12.dll")
    except OSError:
        return False, "cublas64_12.dll"

    for cudnn_dll in ("cudnn64_9.dll", "cudnn_ops64_9.dll", "cudnn_ops_infer64_8.dll"):
        try:
            ctypes.WinDLL(cudnn_dll)
            return True, ""
        except OSError:
            continue
    return False, "cudnn64_9.dll"


def check_cuda_available() -> Tuple[bool, int, str]:
    """
    Comprueba disponibilidad real de GPU CUDA para CTranslate2 (dispositivo + DLLs).
    Devuelve `(cuda_ok, gpu_count, summary_str)`.
    """
    setup_cuda_dll_paths()
    gpu_count = 0
    try:
        import ctranslate2

        gpu_count = int(ctranslate2.get_cuda_device_count())
    except Exception as exc:
        return False, 0, f"Modo CPU int8 (CTranslate2 no disponible: {exc})"

    if gpu_count <= 0:
        return False, 0, "Modo CPU int8 (sin GPU CUDA detectada)"

    dlls_ok, missing_dll = _check_cuda_runtime_dlls()
    if not dlls_ok:
        return (
            False,
            gpu_count,
            f"GPU CUDA detectada ({gpu_count}), pero falta '{missing_dll}' — Modo CPU int8",
        )

    return True, gpu_count, f"GPU CUDA activa ({gpu_count} disp. CTranslate2 • float16)"


def get_recommended_whisper_model(cuda_ok: Optional[bool] = None) -> str:
    """Devuelve `large-v3-turbo` en GPU CUDA y `small` en CPU."""
    if cuda_ok is None:
        cuda_ok, _, _ = check_cuda_available()
    return "large-v3-turbo" if cuda_ok else "small"


def resolve_model_and_device(config: Optional[Dict[str, Any]] = None) -> Tuple[str, str, str]:
    """
    Resuelve `(model_size, device, compute_type)` a partir de `config` y el hardware real.
    En `auto`: CUDA `float16` + `large-v3-turbo` si hay GPU válida; si no, CPU `int8` + `small`.
    """
    cfg = config if isinstance(config, dict) else {}
    cuda_ok, _, _ = check_cuda_available()

    raw_dev = str(cfg.get("whisper_device") or "").strip().lower()
    if not raw_dev:
        env_dev = str(os.environ.get("WHISPER_DEVICE") or "").strip().lower()
        raw_dev = env_dev if env_dev in ("cuda", "cpu", "auto") else "auto"

    if raw_dev == "cuda" and cuda_ok:
        device, compute_type = "cuda", "float16"
    elif raw_dev == "cpu":
        device, compute_type = "cpu", "int8"
    elif raw_dev == "auto" and cuda_ok:
        device, compute_type = "cuda", "float16"
    else:
        device, compute_type = "cpu", "int8"

    raw_model = str(cfg.get("whisper_model") or "auto").strip().lower()
    if raw_model in ("", "auto") or raw_model not in WHISPER_MODEL_REPOS:
        model_size = "large-v3-turbo" if device == "cuda" else "small"
    else:
        model_size = raw_model

    return model_size, device, compute_type


def find_installed_whisper_model_with_source(model_size: str) -> Tuple[Optional[Path], str]:
    """
    Busca un modelo Whisper CTranslate2 ya descargado en disco sin asumir unidad fija:
    1. En raíces descubiertas (`WHISPER_MODELS_DIR`, `ANTIGRAVITY_MODELS_DIR`, `HF_HOME`,
       `%USERPROFILE%\\.cache\\whisper-ct2`, `./models/whisper`, Subtitle Edit, Buzz, rutas en `PATH`, etc.).
    2. En cachés de Hugging Face Hub (`HF_HUB_CACHE`, `HF_HOME/hub`, `%USERPROFILE%\\.cache\\huggingface\\hub`).
    Devuelve `(ruta_modelo, etiqueta_origen)`.
    """
    raw_size = (model_size or "small").strip().lower()
    if raw_size not in WHISPER_MODEL_REPOS:
        return None, ""

    folder_aliases = [
        raw_size,
        f"faster-whisper-{raw_size}",
        f"faster-whisper-{raw_size}-ct2",
    ]
    if raw_size == "large-v3-turbo":
        folder_aliases.extend(["faster-whisper-large-v3-turbo", "faster-whisper-turbo", "turbo"])

    # 1. Buscar en carpetas planas de modelos descubiertas (variables, caché usuario, Subtitle Edit, Buzz, PATH...)
    for source_label, root_dir in discover_whisper_search_roots():
        for alias in folder_aliases:
            cand = root_dir / alias
            if _is_valid_ct2_whisper_dir(cand):
                return cand.resolve(), source_label

    # 2. Buscar en cachés de Hugging Face Hub (formato models--org--repo/snapshots/<rev>)
    for source_label, hf_cache_dir in _collect_hf_hub_cache_dirs():
        for repo_id in WHISPER_MODEL_REPOS[raw_size]:
            cache_repo_name = f"models--{repo_id.replace('/', '--')}"
            repo_cache_dir = hf_cache_dir / cache_repo_name
            snapshots_dir = repo_cache_dir / "snapshots"
            if not snapshots_dir.is_dir():
                continue

            candidates: List[Path] = []
            ref_main = repo_cache_dir / "refs" / "main"
            if ref_main.is_file():
                try:
                    rev = ref_main.read_text(encoding="utf-8").strip()
                    if rev:
                        candidates.append(snapshots_dir / rev)
                except Exception:
                    pass

            for snap in sorted(snapshots_dir.iterdir(), reverse=True):
                if snap.is_dir() and snap not in candidates:
                    candidates.append(snap)

            for cand in candidates:
                if _is_valid_ct2_whisper_dir(cand):
                    return cand.resolve(), source_label

    return None, ""


def find_installed_whisper_model_dir(model_size: str) -> Optional[Path]:
    """Devuelve la ruta de un modelo Whisper CTranslate2 ya disponible en el equipo."""
    found, _ = find_installed_whisper_model_with_source(model_size)
    return found


def ensure_whisper_model(
    model_size: str,
    log_callback: Optional[Callable[[str], None]] = None,
) -> Path:
    """
    Devuelve la ruta local al modelo Whisper CTranslate2 solicitado.
    Si no existe en `./models/whisper/<modelo>` ni en la caché HuggingFace,
    lo descarga sin symlinks (compatible con Windows).
    """
    setup_cuda_dll_paths()

    raw_size = (model_size or "small").strip().lower()
    local_candidate = Path(model_size)
    if model_size and local_candidate.is_dir() and (local_candidate / "model.bin").is_file():
        return local_candidate.resolve()

    if raw_size not in WHISPER_MODEL_REPOS:
        supported = ", ".join(WHISPER_MODEL_REPOS.keys())
        raise ValueError(
            f"Modelo Whisper no soportado: '{model_size}'. Modelos válidos: {supported}."
        )

    installed_dir = find_installed_whisper_model_dir(raw_size)
    if installed_dir is not None:
        return installed_dir

    # Usar descarga HTTP directa estándar (evita bloqueos de hf-xet en redes/antivirus Windows 10
    # y permite mostrar progreso real en MB aunque la salida esté redirigida a un log)
    os.environ.setdefault("HF_HUB_DISABLE_XET", "1")
    from huggingface_hub import constants as hf_constants
    from huggingface_hub import snapshot_download

    if os.environ.get("HF_HUB_DISABLE_XET", "1") == "1" and hasattr(hf_constants, "HF_HUB_DISABLE_XET"):
        hf_constants.HF_HUB_DISABLE_XET = True

    model_dir = get_local_whisper_models_dir() / raw_size
    model_bin = model_dir / "model.bin"
    model_dir.mkdir(parents=True, exist_ok=True)
    sig_params = inspect.signature(snapshot_download).parameters
    expected_mb = WHISPER_MODEL_EXPECTED_MB.get(raw_size, 500.0)

    def _dir_size_bytes(root: Path) -> int:
        total = 0
        try:
            for f in root.rglob("*"):
                try:
                    if f.is_file():
                        total += f.stat().st_size
                except OSError:
                    pass
        except OSError:
            pass
        return total

    last_exc: Optional[Exception] = None
    for repo_id in WHISPER_MODEL_REPOS[raw_size]:
        msg = (
            f"Descargando modelo Whisper '{raw_size}' (~{int(expected_mb)} MB, {repo_id}) "
            f"en '{model_dir}'..."
        )
        print(f"[whisper] {msg}", flush=True)
        if log_callback is not None:
            log_callback(msg)

        dl_kwargs: Dict[str, Any] = {
            "repo_id": repo_id,
            "local_dir": str(model_dir),
        }
        if "local_dir_use_symlinks" in sig_params:
            dl_kwargs["local_dir_use_symlinks"] = False
        if "max_workers" in sig_params:
            dl_kwargs["max_workers"] = 2

        stop_monitor = threading.Event()
        start_ts = time.monotonic()
        initial_bytes = _dir_size_bytes(model_dir)

        def _progress_monitor() -> None:
            last_reported_bytes = initial_bytes
            last_report_ts = start_ts
            while not stop_monitor.wait(5.0):
                cur_bytes = _dir_size_bytes(model_dir)
                now = time.monotonic()
                elapsed = max(0.1, now - start_ts)
                delta_mb = max(0.0, (cur_bytes - initial_bytes) / (1024 * 1024))
                cur_mb = cur_bytes / (1024 * 1024)
                speed_mbs = delta_mb / elapsed
                pct = min(99, int((cur_mb / max(1.0, expected_mb)) * 100))
                if cur_bytes != last_reported_bytes or (now - last_report_ts) >= 15.0:
                    if speed_mbs >= 0.01:
                        prog_msg = (
                            f"Descargando '{raw_size}': {cur_mb:.1f} / ~{int(expected_mb)} MB "
                            f"(~{pct}% · {speed_mbs:.2f} MB/s)..."
                        )
                    else:
                        prog_msg = (
                            f"Descargando '{raw_size}': {cur_mb:.1f} / ~{int(expected_mb)} MB "
                            f"(~{pct}% · conectando con Hugging Face)..."
                        )
                    print(f"[whisper] {prog_msg}", flush=True)
                    if log_callback is not None:
                        try:
                            log_callback(prog_msg)
                        except Exception:
                            pass
                    last_reported_bytes = cur_bytes
                    last_report_ts = now

        mon_thread = threading.Thread(target=_progress_monitor, daemon=True)
        mon_thread.start()
        try:
            snapshot_download(**dl_kwargs)
            if model_bin.is_file() and model_bin.stat().st_size > 1_000_000:
                return model_dir.resolve()
            last_exc = FileNotFoundError(
                f"Descarga de '{repo_id}' completada pero falta '{model_bin}'."
            )
        except Exception as exc:
            last_exc = exc
            print(f"[whisper] Aviso descargando '{repo_id}': {exc}", flush=True)
        finally:
            stop_monitor.set()
            mon_thread.join(timeout=1.0)

    raise RuntimeError(
        f"No se pudo descargar el modelo Whisper '{raw_size}': {last_exc}"
    )


def list_installed_whisper_models() -> List[Dict[str, Any]]:
    """Lista todos los modelos Whisper soportados junto con su estado en disco, origen y tamaño."""
    items: List[Dict[str, Any]] = []
    for model_id in WHISPER_MODEL_REPOS:
        found, source = find_installed_whisper_model_with_source(model_id)
        size_mb = 0.0
        if found is not None:
            try:
                total_bytes = sum(
                    f.stat().st_size for f in found.rglob("*") if f.is_file()
                )
                size_mb = round(total_bytes / (1024 * 1024), 1)
            except Exception:
                size_mb = 0.0
        items.append(
            {
                "id": model_id,
                "installed": found is not None,
                "size_mb": size_mb,
                "path": str(found) if found is not None else "",
                "source": source,
            }
        )
    return items


def clear_whisper_model_cache() -> None:
    """Libera de memoria/VRAM el modelo Whisper actualmente cacheado."""
    global _CACHED_MODEL, _CACHED_KEY
    with _MODEL_CACHE_LOCK:
        _CACHED_MODEL = None
        _CACHED_KEY = None
    gc.collect()


def get_whisper_model(
    model_size: str,
    device: str,
    compute_type: str,
    log_callback: Optional[Callable[[str], None]] = None,
) -> Tuple[Any, str, str, Path]:
    """
    Obtiene o carga una instancia cacheada de `faster_whisper.WhisperModel`.
    Realiza fallback automático a CPU (`int8`) si CUDA falla al inicializar.
    Devuelve `(model, actual_device, actual_compute_type, model_dir)`.
    """
    global _CACHED_MODEL, _CACHED_KEY

    setup_cuda_dll_paths()
    if device == "cuda":
        cuda_ok, _, reason = check_cuda_available()
        if not cuda_ok:
            msg = f"CUDA no disponible ({reason}). Usando CPU (int8)."
            print(f"[whisper] {msg}")
            if log_callback:
                log_callback(msg)
            device, compute_type = "cpu", "int8"

    model_dir = ensure_whisper_model(model_size, log_callback=log_callback)
    target_key = (str(model_dir), device, compute_type)

    with _MODEL_CACHE_LOCK:
        if _CACHED_MODEL is not None and _CACHED_KEY == target_key:
            return _CACHED_MODEL, device, compute_type, model_dir

        if _CACHED_MODEL is not None:
            _CACHED_MODEL = None
            _CACHED_KEY = None
            gc.collect()

        from faster_whisper import WhisperModel

        try:
            model = WhisperModel(
                str(model_dir),
                device=device,
                compute_type=compute_type,
            )
            _CACHED_MODEL = model
            _CACHED_KEY = target_key
            return model, device, compute_type, model_dir
        except Exception as exc:
            if device != "cuda":
                raise
            warn_msg = (
                f"Error inicializando Whisper '{model_size}' en GPU CUDA ({exc}). "
                "Cambiando automáticamente a CPU (int8)..."
            )
            print(f"[whisper] {warn_msg}")
            if log_callback:
                log_callback(warn_msg)

            device, compute_type = "cpu", "int8"
            fallback_key = (str(model_dir), device, compute_type)
            model = WhisperModel(
                str(model_dir),
                device=device,
                compute_type=compute_type,
            )
            _CACHED_MODEL = model
            _CACHED_KEY = fallback_key
            return model, device, compute_type, model_dir


def resolve_media_binary(tool_name: str) -> str:
    """
    Resuelve `ffmpeg` / `ffprobe` priorizando:
    1) Carpeta local `./bin/<tool>.exe` (paquetes portables)
    2) `PATH` del sistema (`shutil.which`)
    3) Rutas estándar de instalación en Windows 10 (WinGet, LocalAppData, C:\\ffmpeg\\bin)
    """
    exe_name = f"{tool_name}.exe" if os.name == "nt" and not tool_name.lower().endswith(".exe") else tool_name
    local_bin = get_project_root() / "bin" / exe_name
    if local_bin.is_file():
        return str(local_bin)

    found = shutil.which(tool_name)
    if found:
        return found

    if os.name == "nt":
        local_app = os.environ.get("LOCALAPPDATA", "")
        prog_files = os.environ.get("ProgramFiles", r"C:\Program Files")
        candidates = [
            Path(local_app) / "Programs" / "ffmpeg" / "bin" / exe_name if local_app else None,
            Path(local_app) / "Microsoft" / "WinGet" / "Links" / exe_name if local_app else None,
            Path(r"C:\ffmpeg\bin") / exe_name,
            Path(prog_files) / "ffmpeg" / "bin" / exe_name,
        ]
        for cand in candidates:
            if cand and cand.is_file():
                return str(cand)

    return tool_name


def _probe_stream_channels(file_path: str, stream_idx: Optional[int] = None) -> int:
    sel = f"a:{max(0, int(stream_idx))}" if stream_idx is not None else "a:0"
    cmd = [
        resolve_media_binary("ffprobe"),
        "-v",
        "error",
        "-select_streams",
        sel,
        "-show_entries",
        "stream=channels",
        "-of",
        "json",
        file_path,
    ]
    try:
        res = subprocess.run(
            cmd,
            startupinfo=_subprocess_startupinfo(),
            capture_output=True,
            encoding="utf-8",
            errors="replace",
            check=True,
        )
        data = json.loads(res.stdout or "{}")
        streams = data.get("streams") or []
        if streams:
            return int(streams[0].get("channels") or 2)
    except Exception:
        pass
    return 2


def load_audio_16k_for_whisper(
    file_path: str,
    channel: str = "both",
    apply_highpass: bool = True,
    audio_stream_index: Optional[int] = None,
) -> np.ndarray:
    """
    Decodifica cualquier archivo multimedia por tubería FFmpeg directa a 16 kHz mono
    `float32` en memoria, aplicando opcionalmente selección de canal (`l`/`r`/`both`)
    y filtro pasa-altos suave (`highpass=f=70`).
    """
    path_str = str(file_path or "").strip()
    if not path_str or not os.path.exists(path_str):
        raise FileNotFoundError(f"No existe el archivo de audio/vídeo: {file_path}")

    ch_mode = (channel or "both").strip().lower()
    filters: List[str] = []

    if ch_mode in ("l", "left", "r", "right"):
        ch_count = _probe_stream_channels(path_str, audio_stream_index)
        if ch_count > 1 and ch_mode in ("r", "right"):
            filters.append("pan=mono|c0=c1")
        else:
            filters.append("pan=mono|c0=c0")

    if apply_highpass:
        filters.append("highpass=f=70")

    cmd = [resolve_media_binary("ffmpeg"), "-nostdin", "-v", "error", "-i", path_str]
    if audio_stream_index is not None:
        cmd.extend(["-map", f"0:a:{max(0, int(audio_stream_index))}"])
    cmd.append("-vn")
    if filters:
        cmd.extend(["-af", ",".join(filters)])
    cmd.extend(["-ac", "1", "-ar", "16000", "-f", "f32le", "-acodec", "pcm_f32le", "pipe:1"])

    proc = subprocess.run(
        cmd,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        startupinfo=_subprocess_startupinfo(),
    )
    if proc.returncode != 0:
        err_txt = proc.stderr.decode("utf-8", errors="replace").strip()
        raise RuntimeError(f"FFmpeg falló al decodificar '{os.path.basename(path_str)}': {err_txt}")

    audio_16k = np.frombuffer(proc.stdout, dtype=np.float32).copy()
    if audio_16k.size == 0:
        raise RuntimeError(f"El archivo '{os.path.basename(path_str)}' no produjo muestras de audio válidas.")
    return audio_16k


def format_vtt_timestamp(seconds: float) -> str:
    """Formatea segundos como `HH:MM:SS.mmm` usando milisegundos enteros."""
    total_ms = max(0, int(round(float(seconds) * 1000.0)))
    ms = total_ms % 1000
    total_s = total_ms // 1000
    s = total_s % 60
    m = (total_s // 60) % 60
    h = total_s // 3600
    return f"{h:02d}:{m:02d}:{s:02d}.{ms:03d}"


def format_srt_timestamp(seconds: float) -> str:
    """Formatea segundos como `HH:MM:SS,mmm` usando milisegundos enteros."""
    total_ms = max(0, int(round(float(seconds) * 1000.0)))
    ms = total_ms % 1000
    total_s = total_ms // 1000
    s = total_s % 60
    m = (total_s // 60) % 60
    h = total_s // 3600
    return f"{h:02d}:{m:02d}:{s:02d},{ms:03d}"


def _is_prompt_echo_segment(text: str) -> bool:
    """Detecta exclusivamente repeticiones literales del `initial_prompt` en segmentos vacíos."""
    cleaned = re.sub(r"\s+", " ", str(text or "")).strip()
    if not cleaned:
        return True
    for pat in _PROMPT_ECHO_PATTERNS:
        if pat.match(cleaned):
            return True
    return False


def _split_trailing_closers(text: str) -> Tuple[str, str]:
    idx = len(text)
    while idx > 0 and text[idx - 1] in _CLOSING_QUOTE_PAREN_CHARS:
        idx -= 1
    return text[:idx], text[idx:]


def _split_outer_punct(text: str) -> Tuple[str, str, str]:
    """Separa `(puntuación_apertura, núcleo, puntuación_cierre)` de un token."""
    s = str(text or "")
    lead_chars = "\"'“¿¡([{-—"
    trail_chars = "\"'”.,;:!?…)]}、"
    i = 0
    while i < len(s) and s[i] in lead_chars:
        i += 1
    j = len(s)
    while j > i and s[j - 1] in trail_chars:
        j -= 1
    return s[:i], s[i:j], s[j:]


def _word_ends_with_dot(text: str) -> bool:
    core, _ = _split_trailing_closers(text.strip())
    if not core:
        return False
    if core.lower() in _ABBREVIATIONS_LOWER:
        return False
    return core[-1] in (".", "…")


def _word_ends_with_sentence_terminal(text: str) -> bool:
    core, _ = _split_trailing_closers(text.strip())
    if not core:
        return False
    if core.lower() in _ABBREVIATIONS_LOWER:
        return False
    return core[-1] in (".", "…", "?", "!")


def _ensure_ends_with_dot(text: str) -> str:
    core, closers = _split_trailing_closers(text.strip())
    if not core:
        return text.strip()
    if core[-1] in (".", "…", "?", "!"):
        return core + closers
    if core[-1] in (",", ";", ":"):
        return core[:-1] + "." + closers
    return core + "." + closers


def _strip_false_dot(text: str, replacement: str = "") -> str:
    core, closers = _split_trailing_closers(text.strip())
    if not core:
        return text.strip()
    if core.endswith("...") or core.endswith("…"):
        return core + closers
    if core.lower() in _ABBREVIATIONS_LOWER:
        return core + closers
    if core.endswith(".") and len(core) >= 2 and core[-2] != ".":
        base = core[:-1]
        if any(ch.isalnum() for ch in base):
            return base + replacement + closers
    return core + closers


def _apply_case_rule(
    word_text: str,
    capitalize: bool,
    strict_lowercase: bool = False,
) -> str:
    """
    Si `capitalize=True`, convierte a mayúscula la primera letra alfabética (respetando `¿`, `¡`, comillas).
    Si `capitalize=False`:
      - con `strict_lowercase=False` (por defecto), preserva nombres propios y siglas.
      - con `strict_lowercase=True`, convierte a minúscula la primera letra (salvo siglas de 2+ mayúsculas).
    """
    first_alpha_idx = -1
    for idx, ch in enumerate(word_text):
        if ch.isalpha():
            first_alpha_idx = idx
            break

    if first_alpha_idx < 0:
        return word_text

    if capitalize:
        return (
            word_text[:first_alpha_idx]
            + word_text[first_alpha_idx].upper()
            + word_text[first_alpha_idx + 1 :]
        )

    if not strict_lowercase:
        return word_text

    alphas = "".join(ch for ch in word_text if ch.isalpha())
    if len(alphas) >= 2 and alphas.isupper():
        return word_text

    return (
        word_text[:first_alpha_idx]
        + word_text[first_alpha_idx].lower()
        + word_text[first_alpha_idx + 1 :]
    )


def _coerce_word_tokens(
    raw_words: Sequence[WordToken | Tuple[float, float, str] | Dict[str, Any]],
) -> List[WordToken]:
    """Normaliza la entrada de palabras y fusiona signos de puntuación huérfanos."""
    raw_list: List[WordToken] = []
    for item in raw_words:
        if isinstance(item, WordToken):
            s, e, txt = item.start, item.end, item.text
        elif isinstance(item, dict):
            s = float(item.get("start", 0.0))
            e = float(item.get("end", s))
            txt = str(item.get("text", item.get("word", "")))
        else:
            s = float(item[0])
            e = float(item[1])
            txt = str(item[2])

        clean_txt = re.sub(r"\s+", " ", txt).strip()
        if not clean_txt:
            continue
        s_val = max(0.0, float(s))
        e_val = max(s_val, float(e))
        raw_list.append(WordToken(start=s_val, end=e_val, text=clean_txt))

    merged: List[WordToken] = []
    pending_prefix = ""
    for tok in raw_list:
        if _OPENING_PUNCT_ONLY_RE.match(tok.text):
            pending_prefix += tok.text
            continue
        if _CLOSING_PUNCT_ONLY_RE.match(tok.text) and merged and not pending_prefix:
            prev = merged[-1]
            prev.text = prev.text + tok.text
            prev.end = max(prev.end, tok.end)
            continue
        if pending_prefix:
            tok = WordToken(start=tok.start, end=tok.end, text=pending_prefix + tok.text)
            pending_prefix = ""
        merged.append(tok)

    if pending_prefix and merged:
        merged[-1].text += pending_prefix

    return merged


def extract_word_tokens_from_segments(segments: Iterable[Any]) -> List[WordToken]:
    """
    Extrae una lista plana de `WordToken` a partir de los segmentos devueltos por `faster-whisper`,
    descartando ecos del `initial_prompt` y con respaldo proporcional si falta `words`.
    """
    collected: List[WordToken] = []
    for seg in segments:
        seg_raw_text = str(getattr(seg, "text", "") or "")
        if _is_prompt_echo_segment(seg_raw_text):
            continue

        seg_words = getattr(seg, "words", None)
        if seg_words:
            for w in seg_words:
                w_txt = re.sub(r"\s+", " ", str(getattr(w, "word", "") or "")).strip()
                if not w_txt:
                    continue
                w_start = max(0.0, float(getattr(w, "start", seg.start)))
                w_end = max(w_start + 0.01, float(getattr(w, "end", seg.end)))
                collected.append(WordToken(start=w_start, end=w_end, text=w_txt))
        else:
            seg_text = re.sub(r"\s+", " ", seg_raw_text).strip()
            if not seg_text:
                continue
            parts = seg_text.split(" ")
            s0 = max(0.0, float(getattr(seg, "start", 0.0)))
            e0 = max(s0 + 0.05 * len(parts), float(getattr(seg, "end", s0 + 0.5)))
            total_dur = max(0.05, e0 - s0)
            total_chars = max(1, sum(len(p) for p in parts))
            cur_t = s0
            for p in parts:
                w_dur = total_dur * (len(p) / total_chars)
                collected.append(WordToken(start=cur_t, end=cur_t + max(0.02, w_dur), text=p))
                cur_t += w_dur

    return _coerce_word_tokens(collected)


def parse_replacements_config(raw: Any) -> List[Dict[str, Any]]:
    """Normaliza una lista o texto multilínea (`erróneo => correcto`) de reemplazos deterministas."""
    entries: List[Dict[str, Any]] = []
    if isinstance(raw, str):
        for line in raw.splitlines():
            line = line.strip()
            if not line or line.startswith("#"):
                continue
            sep = "=>" if "=>" in line else ("->" if "->" in line else None)
            if not sep:
                continue
            left, right = line.split(sep, 1)
            find_s = re.sub(r"\s+", " ", left).strip()
            rep_s = re.sub(r"\s+", " ", right).strip()
            if find_s:
                entries.append({"find": find_s, "replace": rep_s, "case_sensitive": False})
    elif isinstance(raw, list):
        for item in raw:
            if not isinstance(item, dict):
                continue
            find_s = re.sub(r"\s+", " ", str(item.get("find") or "")).strip()
            rep_s = re.sub(r"\s+", " ", str(item.get("replace") or "")).strip()
            if find_s:
                entries.append(
                    {
                        "find": find_s,
                        "replace": rep_s,
                        "case_sensitive": bool(item.get("case_sensitive", False)),
                    }
                )

    # Priorizar frases más largas primero para evitar reemplazos parciales prematuros
    entries.sort(key=lambda e: (len(e["find"].split()), len(e["find"])), reverse=True)
    return entries


def apply_custom_replacements(
    tokens: List[WordToken],
    replacements: Any,
) -> List[WordToken]:
    """
    Aplica sustituciones deterministas de una o varias palabras sobre `tokens`,
    preservando puntuación exterior y marcas de tiempo sincronizadas.
    """
    rules = parse_replacements_config(replacements)
    if not rules or not tokens:
        return tokens

    compiled_rules: List[Tuple[List[str], List[str], bool]] = []
    for r in rules:
        f_parts = r["find"].split()
        rep_parts = r["replace"].split() if r["replace"] else []
        if f_parts:
            compiled_rules.append((f_parts, rep_parts, bool(r.get("case_sensitive", False))))

    result: List[WordToken] = []
    n = len(tokens)
    i = 0

    while i < n:
        matched = False
        for f_parts, rep_parts, case_sens in compiled_rules:
            k = len(f_parts)
            if i + k > n:
                continue

            window = tokens[i : i + k]
            split_window = [_split_outer_punct(t.text) for t in window]

            ok = True
            for j in range(k):
                lead_j, core_j, trail_j = split_window[j]
                target_part = f_parts[j]
                # Si no es el primer token no debe haber apertura; si no es el último no debe haber cierre
                if j > 0 and lead_j:
                    ok = False
                    break
                if j < k - 1 and trail_j:
                    ok = False
                    break

                # Si la regla incluye puntuación literal al final (p. ej. "etc.")
                tok_compare = core_j + trail_j if any(ch in target_part for ch in ".,;:!?") else core_j
                if case_sens:
                    if tok_compare != target_part:
                        ok = False
                        break
                else:
                    if tok_compare.lower() != target_part.lower():
                        ok = False
                        break

            if not ok:
                continue

            first_lead, first_core, _ = split_window[0]
            _, _, last_trail = split_window[-1]
            # Si la regla ya incluía la puntuación final del último token, evitar duplicarla
            if any(ch in f_parts[-1] for ch in ".,;:!?"):
                last_trail = ""

            if not rep_parts:
                i += k
                matched = True
                break

            out_words = list(rep_parts)
            if (
                not case_sens
                and first_core
                and first_core[0].isupper()
                and out_words[0]
                and out_words[0][0].islower()
            ):
                out_words[0] = out_words[0][0].upper() + out_words[0][1:]

            out_words[0] = first_lead + out_words[0]
            out_words[-1] = out_words[-1] + last_trail

            if k == 1 and len(out_words) == 1:
                result.append(
                    WordToken(start=window[0].start, end=window[0].end, text=out_words[0])
                )
            else:
                s0 = window[0].start
                e0 = max(s0 + 0.02 * len(out_words), window[-1].end)
                total_dur = max(0.02, e0 - s0)
                total_chars = max(1, sum(len(w) for w in out_words))
                cur_t = s0
                for w_txt in out_words:
                    w_dur = total_dur * (len(w_txt) / total_chars)
                    result.append(
                        WordToken(
                            start=cur_t,
                            end=cur_t + max(0.01, w_dur),
                            text=w_txt,
                        )
                    )
                    cur_t += w_dur

            i += k
            matched = True
            break

        if not matched:
            result.append(tokens[i])
            i += 1

    return result


def build_subtitles_and_running_text(
    words: Sequence[WordToken | Tuple[float, float, str] | Dict[str, Any]],
    max_chars_per_line: int = MAX_CHARS_PER_LINE,
    max_lines_per_cue: int = MAX_LINES_PER_CUE,
    strict_lowercase: bool = False,
    replacements: Any = None,
) -> Tuple[List[SubtitleCue], str]:
    """
    Normaliza puntuación, reemplazos y mayúsculas sobre `words` y genera:
    1. Lista de `SubtitleCue` (máximo `max_lines_per_cue` líneas de `max_chars_per_line` chars,
       cerrando línea tras puntuación terminal y respetando nombres propios salvo `strict_lowercase=True`).
    2. Texto corrido uniendo todas las líneas de subtítulo con exactamente un espacio `" "`.
    """
    max_chars = max(10, int(max_chars_per_line or MAX_CHARS_PER_LINE))
    max_lines = max(1, int(max_lines_per_cue or MAX_LINES_PER_CUE))

    tokens = _coerce_word_tokens(words)
    if replacements:
        tokens = apply_custom_replacements(tokens, replacements)
    if not tokens:
        return [], ""

    # 1. Normalización de puntuación según pausas acústicas y conjunciones
    n_tok = len(tokens)
    for idx in range(n_tok - 1):
        cur = tokens[idx]
        nxt = tokens[idx + 1]
        gap = max(0.0, nxt.start - cur.end)

        if gap >= 2.5:
            if not _word_ends_with_sentence_terminal(cur.text):
                cur.text = _ensure_ends_with_dot(cur.text)
        elif gap < 0.30 and _word_ends_with_dot(cur.text):
            next_clean = re.sub(
                r'^[\"\'“¿¡(\[]+|[\"\'”.,;:!?…)\]]+$',
                "",
                nxt.text,
            ).lower()
            if next_clean in _CONJUNCTIONS_NO_COMMA:
                cur.text = _strip_false_dot(cur.text, "")
            elif next_clean in _CONJUNCTIONS_WITH_COMMA:
                cur.text = _strip_false_dot(cur.text, ",")

    if not _word_ends_with_sentence_terminal(tokens[-1].text):
        tokens[-1].text = _ensure_ends_with_dot(tokens[-1].text)

    # 2. Regla de mayúsculas: inicio + tras fin de frase (., …, ?, !), preservando nombres propios por defecto
    after_terminal = True
    for tok in tokens:
        tok.text = _apply_case_rule(
            tok.text,
            capitalize=after_terminal,
            strict_lowercase=strict_lowercase,
        )
        after_terminal = _word_ends_with_sentence_terminal(tok.text)

    # 3. Empaquetado en líneas (<= max_chars) y bloques de subtítulos (<= max_lines)
    cues: List[SubtitleCue] = []
    cue_lines: List[str] = []
    cue_start: Optional[float] = None
    cue_end: Optional[float] = None
    line_words: List[WordToken] = []

    def _flush_cue() -> None:
        nonlocal cue_lines, cue_start, cue_end, line_words
        if line_words:
            cue_lines.append(" ".join(w.text for w in line_words))
            line_words = []
        if cue_lines and cue_start is not None and cue_end is not None:
            safe_end = max(cue_start + 0.10, cue_end)
            cues.append(
                SubtitleCue(
                    index=len(cues) + 1,
                    start=cue_start,
                    end=safe_end,
                    lines=list(cue_lines),
                )
            )
        cue_lines = []
        cue_start = None
        cue_end = None

    def _flush_line() -> None:
        nonlocal line_words
        if not line_words:
            return
        cue_lines.append(" ".join(w.text for w in line_words))
        line_words = []
        if len(cue_lines) >= max_lines:
            _flush_cue()

    def _append_token_to_line(tok: WordToken) -> None:
        nonlocal cue_start, cue_end
        if cue_start is None:
            cue_start = tok.start
        cue_end = tok.end if cue_end is None else max(cue_end, tok.end)
        line_words.append(tok)

    for tok in tokens:
        if cue_start is not None and cue_end is not None:
            gap = max(0.0, tok.start - cue_end)
            if gap >= 1.2:
                _flush_cue()
            elif (
                len(cue_lines) >= 1
                and not line_words
                and _word_ends_with_sentence_terminal(cue_lines[-1])
                and (gap >= 0.45 or (tok.end - cue_start) > 6.5)
            ):
                _flush_cue()

        if line_words:
            candidate = " ".join(w.text for w in line_words) + " " + tok.text
            if len(candidate) > max_chars:
                _flush_line()

        if not line_words and len(tok.text) > max_chars:
            chunks = [tok.text[i : i + max_chars] for i in range(0, len(tok.text), max_chars)]
            total_c = max(1, len(tok.text))
            dur = max(0.05, tok.end - tok.start)
            cur_t = tok.start
            for c_idx, chunk in enumerate(chunks):
                c_dur = dur * (len(chunk) / total_c)
                sub_tok = WordToken(start=cur_t, end=cur_t + c_dur, text=chunk)
                cur_t += c_dur
                _append_token_to_line(sub_tok)
                if c_idx < len(chunks) - 1 or _word_ends_with_sentence_terminal(chunk):
                    _flush_line()
            continue

        _append_token_to_line(tok)

        if _word_ends_with_sentence_terminal(tok.text):
            _flush_line()

    _flush_cue()

    # Evitar solapes temporales entre subtítulos consecutivos
    for i in range(len(cues) - 1):
        if cues[i].end > cues[i + 1].start:
            cues[i].end = max(cues[i].start + 0.05, cues[i + 1].start - 0.001)

    all_lines = [line for cue in cues for line in cue.lines]
    running_text = " ".join(all_lines)
    return cues, running_text


def render_vtt(cues: Sequence[SubtitleCue], include_index: bool = True) -> str:
    """Serializa los subtítulos en formato estándar WebVTT (`.vtt`)."""
    blocks: List[str] = ["WEBVTT"]
    for idx, cue in enumerate(cues, start=1):
        start_s = format_vtt_timestamp(cue.start)
        end_s = format_vtt_timestamp(cue.end)
        body = "\n".join(cue.lines)
        if include_index:
            blocks.append(f"{idx}\n{start_s} --> {end_s}\n{body}")
        else:
            blocks.append(f"{start_s} --> {end_s}\n{body}")
    return ("\n\n".join(blocks) + "\n") if blocks else "WEBVTT\n"


def cues_to_running_text(cues: Sequence[SubtitleCue]) -> str:
    """Une todas las líneas no vacías de los subtítulos con exactamente un espacio."""
    all_lines = [line.strip() for cue in cues for line in cue.lines if line and line.strip()]
    return " ".join(all_lines)


def transcribe_audio_with_whisper(
    audio_16k: np.ndarray,
    language: Optional[str] = "es",
    config: Optional[Dict[str, Any]] = None,
    progress_callback: Optional[Callable[[float], None]] = None,
    cancel_event: Optional[threading.Event] = None,
    preloaded: Optional[Tuple[Any, str, str, Path, str]] = None,
    log_callback: Optional[Callable[[str], None]] = None,
) -> Tuple[List[Any], Dict[str, Any]]:
    """
    Ejecuta la transcripción con `faster-whisper` usando la configuración óptima
    (sin `repetition_penalty`, sin `no_repeat_ngram_size`, VAD por defecto Silero v5,
    `initial_prompt` por idioma, `word_timestamps=True`, y `hotwords` opcionales),
    con fallback automático de CUDA a CPU durante la carga o inferencia.
    """
    cfg = config if isinstance(config, dict) else {}

    if preloaded is not None:
        model, device, compute_type, model_dir, model_size = preloaded
    else:
        model_size, device, compute_type = resolve_model_and_device(cfg)
        model, device, compute_type, model_dir = get_whisper_model(
            model_size=model_size,
            device=device,
            compute_type=compute_type,
            log_callback=log_callback,
        )

    req_lang = str(language or "").strip().lower()
    whisper_lang = None if req_lang in ("", "auto") else req_lang

    initial_prompt = (
        _LANGUAGE_INITIAL_PROMPTS.get(whisper_lang, _DEFAULT_INITIAL_PROMPT)
        if whisper_lang
        else _DEFAULT_INITIAL_PROMPT
    )

    raw_hotwords = str(cfg.get("whisper_hotwords") or "").strip()
    hotwords_clean = re.sub(r"[\r\n]+", ", ", raw_hotwords)
    hotwords_clean = re.sub(r"\s+", " ", hotwords_clean).strip(" ,")

    beam_size = max(1, int(cfg.get("whisper_beam_size", 5) or 5))
    audio_dur = float(audio_16k.size) / 16000.0 if isinstance(audio_16k, np.ndarray) else 0.0

    while True:
        try:
            transcribe_kwargs: Dict[str, Any] = {
                "language": whisper_lang,
                "task": "transcribe",
                "beam_size": beam_size,
                "vad_filter": True,
                "vad_parameters": dict(min_silence_duration_ms=2000, speech_pad_ms=400),
                "word_timestamps": True,
                "condition_on_previous_text": False,
                "initial_prompt": initial_prompt,
                "prepend_punctuations": "\"'“¿¡([{-",
                "append_punctuations": "\"'.。,，!！?？:：;；…)]}、",
            }
            if hotwords_clean:
                sig_params = inspect.signature(model.transcribe).parameters
                if "hotwords" in sig_params:
                    transcribe_kwargs["hotwords"] = hotwords_clean

            segments_gen, info = model.transcribe(audio_16k, **transcribe_kwargs)
            resolved_lang = str(
                whisper_lang or getattr(info, "language", "") or "es"
            ).strip().lower()
            total_dur = max(0.1, float(getattr(info, "duration", 0.0) or audio_dur))

            collected_segments: List[Any] = []
            last_emit_ts = 0.0

            for seg in segments_gen:
                if cancel_event is not None and cancel_event.is_set():
                    break
                collected_segments.append(seg)
                if progress_callback is not None and total_dur > 0:
                    now = time.perf_counter()
                    if now - last_emit_ts >= 0.2:
                        pct = min(99.0, max(0.0, (float(seg.end) / total_dur) * 100.0))
                        progress_callback(pct)
                        last_emit_ts = now

            if (
                progress_callback is not None
                and (cancel_event is None or not cancel_event.is_set())
            ):
                progress_callback(100.0)

            meta = {
                "model_used": model_size,
                "device_used": device,
                "compute_type_used": compute_type,
                "language": resolved_lang,
                "language_probability": float(getattr(info, "language_probability", 1.0) or 1.0),
                "duration": total_dur,
                "model_dir": str(model_dir),
            }
            return collected_segments, meta

        except (RuntimeError, OSError) as cuda_exc:
            if device != "cuda":
                raise
            warn_msg = (
                f"Error CUDA durante la transcripción con '{model_size}' ({cuda_exc}). "
                "Cambiando automáticamente a CPU (int8)..."
            )
            print(f"[whisper] {warn_msg}")
            if log_callback:
                log_callback(warn_msg)

            model, device, compute_type, model_dir = get_whisper_model(
                model_size=model_size,
                device="cpu",
                compute_type="int8",
                log_callback=log_callback,
            )
