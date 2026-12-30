import asyncio
import datetime
import hashlib
import json
import mimetypes
import os
import re
import shutil
import subprocess
import threading
import uuid
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any, Dict, List, Optional

import numpy as np
import requests
from fastapi import FastAPI, Header, HTTPException, WebSocket, WebSocketDisconnect
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, StreamingResponse
from pydantic import BaseModel

from recorder import AudioRecorder
from whisper_pipeline import (
    WHISPER_MODEL_REPOS,
    build_subtitles_and_running_text,
    check_cuda_available,
    ensure_whisper_model,
    extract_word_tokens_from_segments,
    get_recommended_whisper_model,
    list_installed_whisper_models,
    load_audio_16k_for_whisper,
    resolve_media_binary,
    resolve_model_and_device,
    setup_cuda_dll_paths,
    transcribe_audio_with_whisper,
)

setup_cuda_dll_paths()

PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DEFAULT_WORK_DIR = os.path.join(PROJECT_ROOT, "salidas")
TEMP_MEDIA_DIR = os.path.join(PROJECT_ROOT, "temp_media")
CONFIG_PATH = os.path.join(PROJECT_ROOT, "config.json")
CONFIG_BAK_PATH = os.path.join(PROJECT_ROOT, "config.json.bak")
SESSION_PATH = os.path.join(PROJECT_ROOT, "session_state.json")
SESSION_BAK_PATH = os.path.join(PROJECT_ROOT, "session_state.json.bak")
NOTAS_TAGS_CONFIG = r"D:\Documentos\Antigravity\Notas_Tags\config.json"

os.makedirs(DEFAULT_WORK_DIR, exist_ok=True)
os.makedirs(TEMP_MEDIA_DIR, exist_ok=True)

DEFAULT_PROMPTS: List[Dict[str, str]] = [
    {
        "id": "resumen-ejecutivo",
        "name": "Resumen ejecutivo",
        "content": (
            "Actúa como un experto en síntesis de información y redactor ejecutivo.\n"
            "Redacta un resumen claro, estructurado y fiel al contenido de la siguiente transcripción en español.\n\n"
            "Instrucciones:\n"
            "- Comienza directamente con el contenido, sin frases introductorias vacías.\n"
            "- Destaca la idea principal y los puntos clave en párrafos claros o viñetas.\n"
            "- No inventes información que no esté en la transcripción.\n"
            "- Devuelve texto limpio en formato plano (TXT)."
        ),
    },
    {
        "id": "puntos-clave-acciones",
        "name": "Puntos clave y acciones",
        "content": (
            "Analiza la siguiente transcripción y genera un resumen práctico en español con esta estructura:\n\n"
            "1. IDEA PRINCIPAL (2-3 líneas)\n"
            "2. PUNTOS CLAVE (lista con viñetas)\n"
            "3. CONCLUSIONES O ACCIONES A TOMAR (si se mencionan en el texto)\n\n"
            "Sé conciso, riguroso y fiel al texto original."
        ),
    },
    {
        "id": "resumen-breve",
        "name": "Resumen breve (máx. 80 palabras)",
        "content": (
            "Redacta un resumen muy conciso en español de un máximo de 80 palabras.\n"
            "Empieza directamente con el contenido sin preámbulos.\n"
            "Ajuste estricto a los hechos expuestos en la transcripción."
        ),
    },
    {
        "id": "resumen-detallado",
        "name": "Resumen detallado por temas",
        "content": (
            "Organiza y resume en español la siguiente transcripción dividiéndola en bloques temáticos con subtítulos claros.\n"
            "Conserva los datos importantes, ejemplos relevantes, nombres propios y conclusiones.\n"
            "Mantén un tono claro, ordenado y fácil de leer en un archivo TXT."
        ),
    },
]

_FILE_IO_LOCK = threading.Lock()


def _atomic_read_json(path: str, bak_path: str) -> Optional[Dict[str, Any]]:
    for candidate in (path, bak_path):
        if os.path.exists(candidate):
            try:
                with open(candidate, "r", encoding="utf-8") as f:
                    data = json.load(f)
                    if isinstance(data, dict):
                        if candidate == bak_path:
                            try:
                                shutil.copy2(bak_path, path)
                            except Exception:
                                pass
                        return data
            except Exception as e:
                print(f"[persistencia] Aviso leyendo {candidate}: {e}")
    return None


def _atomic_write_json(path: str, bak_path: str, data: Dict[str, Any]) -> None:
    with _FILE_IO_LOCK:
        try:
            tmp_path = path + ".tmp"
            with open(tmp_path, "w", encoding="utf-8") as f:
                json.dump(data, f, indent=2, ensure_ascii=False)
            if os.path.exists(path):
                try:
                    shutil.copy2(path, bak_path)
                except Exception:
                    pass
            os.replace(tmp_path, path)
        except Exception as e:
            print(f"[persistencia] Error guardando {path}: {e}")


AI_PROVIDER_CATALOG: Dict[str, Dict[str, Any]] = {
    "gemini": {
        "id": "gemini",
        "label": "Google Gemini",
        "short_label": "Gemini",
        "protocol": "gemini",
        "default_endpoint": "",
        "default_model": "gemini-3.5-flash-lite",
        "default_api_version": "",
        "requires_key": True,
        "show_endpoint": False,
        "show_api_version": False,
        "endpoint_placeholder": "",
        "key_placeholder": "AIza... (clave de Google AI Studio)",
        "model_label": "Modelo Gemini",
        "model_placeholder": "gemini-3.5-flash-lite",
        "hint": "Usa tu API Key de Google AI Studio (aistudio.google.com).",
        "suggested_models": ["gemini-3.5-flash-lite", "gemini-3.5-flash", "gemini-2.5-flash", "gemini-2.5-pro"],
    },
    "azure_openai": {
        "id": "azure_openai",
        "label": "Microsoft Azure OpenAI / AI Foundry",
        "short_label": "Microsoft Azure",
        "protocol": "azure_openai",
        "default_endpoint": "",
        "default_model": "gpt-4o-mini",
        "default_api_version": "2024-10-21",
        "requires_key": True,
        "show_endpoint": True,
        "show_api_version": True,
        "endpoint_placeholder": "https://tu-recurso.openai.azure.com",
        "key_placeholder": "Clave de Azure OpenAI / AI Foundry",
        "model_label": "Nombre del Deployment / Modelo",
        "model_placeholder": "gpt-4o-mini",
        "hint": "Pega el endpoint de tu recurso Azure OpenAI (o Azure AI Foundry /models) y el nombre del deployment.",
        "suggested_models": ["gpt-4o-mini", "gpt-4o", "gpt-4.1-mini", "gpt-4.1", "Phi-4"],
    },
    "github_models": {
        "id": "github_models",
        "label": "Microsoft GitHub Models",
        "short_label": "GitHub Models",
        "protocol": "openai_compat",
        "default_endpoint": "https://models.inference.ai.azure.com",
        "default_model": "gpt-4o-mini",
        "default_api_version": "",
        "requires_key": True,
        "show_endpoint": True,
        "show_api_version": False,
        "endpoint_placeholder": "https://models.inference.ai.azure.com",
        "key_placeholder": "github_pat_... o ghp_... (Token de GitHub con permiso models:read)",
        "model_label": "Modelo",
        "model_placeholder": "gpt-4o-mini",
        "hint": "Servicio de modelos de Microsoft/GitHub (incluye nivel gratuito con un GitHub Personal Access Token).",
        "suggested_models": ["gpt-4o-mini", "gpt-4o", "Phi-4", "Meta-Llama-3.3-70B-Instruct", "DeepSeek-R1"],
    },
    "openai": {
        "id": "openai",
        "label": "OpenAI (ChatGPT API)",
        "short_label": "OpenAI",
        "protocol": "openai_compat",
        "default_endpoint": "https://api.openai.com/v1",
        "default_model": "gpt-4o-mini",
        "default_api_version": "",
        "requires_key": True,
        "show_endpoint": True,
        "show_api_version": False,
        "endpoint_placeholder": "https://api.openai.com/v1",
        "key_placeholder": "sk-proj-... (OpenAI API Key)",
        "model_label": "Modelo OpenAI",
        "model_placeholder": "gpt-4o-mini",
        "hint": "API oficial de OpenAI (platform.openai.com).",
        "suggested_models": ["gpt-4o-mini", "gpt-4o", "gpt-4.1-mini", "gpt-4.1", "o4-mini"],
    },
    "anthropic": {
        "id": "anthropic",
        "label": "Anthropic (Claude)",
        "short_label": "Claude",
        "protocol": "anthropic",
        "default_endpoint": "https://api.anthropic.com/v1",
        "default_model": "claude-sonnet-4-20250514",
        "default_api_version": "2023-06-01",
        "requires_key": True,
        "show_endpoint": True,
        "show_api_version": False,
        "endpoint_placeholder": "https://api.anthropic.com/v1",
        "key_placeholder": "sk-ant-... (Anthropic API Key)",
        "model_label": "Modelo Claude",
        "model_placeholder": "claude-sonnet-4-20250514",
        "hint": "API oficial de Anthropic Claude (console.anthropic.com).",
        "suggested_models": ["claude-sonnet-4-20250514", "claude-3-7-sonnet-latest", "claude-3-5-sonnet-latest", "claude-3-5-haiku-latest"],
    },
    "groq": {
        "id": "groq",
        "label": "Groq (Llama / Mixtral ultra-rápido)",
        "short_label": "Groq",
        "protocol": "openai_compat",
        "default_endpoint": "https://api.groq.com/openai/v1",
        "default_model": "llama-3.3-70b-versatile",
        "default_api_version": "",
        "requires_key": True,
        "show_endpoint": True,
        "show_api_version": False,
        "endpoint_placeholder": "https://api.groq.com/openai/v1",
        "key_placeholder": "gsk_... (Groq API Key)",
        "model_label": "Modelo Groq",
        "model_placeholder": "llama-3.3-70b-versatile",
        "hint": "Inferencia muy rápida con nivel gratuito en console.groq.com.",
        "suggested_models": ["llama-3.3-70b-versatile", "llama-3.1-8b-instant", "qwen-qwq-32b"],
    },
    "deepseek": {
        "id": "deepseek",
        "label": "DeepSeek",
        "short_label": "DeepSeek",
        "protocol": "openai_compat",
        "default_endpoint": "https://api.deepseek.com/v1",
        "default_model": "deepseek-chat",
        "default_api_version": "",
        "requires_key": True,
        "show_endpoint": True,
        "show_api_version": False,
        "endpoint_placeholder": "https://api.deepseek.com/v1",
        "key_placeholder": "sk-... (DeepSeek API Key)",
        "model_label": "Modelo DeepSeek",
        "model_placeholder": "deepseek-chat",
        "hint": "API oficial de DeepSeek (platform.deepseek.com).",
        "suggested_models": ["deepseek-chat", "deepseek-reasoner"],
    },
    "mistral": {
        "id": "mistral",
        "label": "Mistral AI",
        "short_label": "Mistral",
        "protocol": "openai_compat",
        "default_endpoint": "https://api.mistral.ai/v1",
        "default_model": "mistral-small-latest",
        "default_api_version": "",
        "requires_key": True,
        "show_endpoint": True,
        "show_api_version": False,
        "endpoint_placeholder": "https://api.mistral.ai/v1",
        "key_placeholder": "API Key de Mistral AI",
        "model_label": "Modelo Mistral",
        "model_placeholder": "mistral-small-latest",
        "hint": "API europea de Mistral AI (console.mistral.ai).",
        "suggested_models": ["mistral-small-latest", "mistral-large-latest", "ministral-8b-latest"],
    },
    "openrouter": {
        "id": "openrouter",
        "label": "OpenRouter (Multi-modelo)",
        "short_label": "OpenRouter",
        "protocol": "openai_compat",
        "default_endpoint": "https://openrouter.ai/api/v1",
        "default_model": "openai/gpt-4o-mini",
        "default_api_version": "",
        "requires_key": True,
        "show_endpoint": True,
        "show_api_version": False,
        "endpoint_placeholder": "https://openrouter.ai/api/v1",
        "key_placeholder": "sk-or-v1-... (OpenRouter API Key)",
        "model_label": "Modelo OpenRouter",
        "model_placeholder": "openai/gpt-4o-mini",
        "hint": "Pasarela unificada con modelos de OpenAI, Microsoft, Claude, Gemini y gratuitos en openrouter.ai.",
        "suggested_models": ["openai/gpt-4o-mini", "anthropic/claude-3.5-sonnet", "google/gemini-2.5-flash", "microsoft/phi-4"],
    },
    "ollama": {
        "id": "ollama",
        "label": "Ollama (IA Local en tu PC)",
        "short_label": "Ollama Local",
        "protocol": "openai_compat",
        "default_endpoint": "http://localhost:11434/v1",
        "default_model": "llama3.2",
        "default_api_version": "",
        "requires_key": False,
        "show_endpoint": True,
        "show_api_version": False,
        "endpoint_placeholder": "http://localhost:11434/v1",
        "key_placeholder": "Opcional (no requiere clave)",
        "model_label": "Modelo Ollama",
        "model_placeholder": "llama3.2",
        "hint": "100% local y privado sin internet usando Ollama (ollama.com).",
        "suggested_models": ["llama3.2", "qwen2.5:7b", "phi4", "mistral", "gemma3"],
    },
    "omniroute": {
        "id": "omniroute",
        "label": "OmniRoute / Servidor OpenAI compatible",
        "short_label": "OmniRoute",
        "protocol": "openai_compat",
        "default_endpoint": "http://localhost:20128/v1",
        "default_model": "",
        "default_api_version": "",
        "requires_key": False,
        "show_endpoint": True,
        "show_api_version": False,
        "endpoint_placeholder": "http://localhost:20128/v1",
        "key_placeholder": "sk-... (opcional)",
        "model_label": "Modelo",
        "model_placeholder": "static-best-free",
        "hint": "Cualquier servidor compatible con la API de OpenAI (OmniRoute, LM Studio, vLLM, LocalAI, etc.).",
        "suggested_models": [],
    },
}


def default_ai_providers_map() -> Dict[str, Dict[str, str]]:
    out: Dict[str, Dict[str, str]] = {}
    for pid, meta in AI_PROVIDER_CATALOG.items():
        out[pid] = {
            "endpoint": meta["default_endpoint"],
            "api_key": "",
            "model": meta["default_model"],
            "api_version": meta["default_api_version"],
        }
    return out


def _sync_ai_providers(cfg: Dict[str, Any]) -> None:
    """Mantiene sincronizado `ai_providers` con las claves legadas (gemini / omniroute)."""
    providers = default_ai_providers_map()
    existing = cfg.get("ai_providers")
    if isinstance(existing, dict):
        for pid, pdata in existing.items():
            if pid in providers and isinstance(pdata, dict):
                for field in ("endpoint", "api_key", "model", "api_version"):
                    if field in pdata and pdata[field] is not None:
                        providers[pid][field] = str(pdata[field]).strip()

    # Sincronización retrocompatible con claves top-level
    if cfg.get("api_key") and not providers["gemini"]["api_key"]:
        providers["gemini"]["api_key"] = str(cfg["api_key"]).strip()
    if cfg.get("gemini_model") and not providers["gemini"]["model"]:
        providers["gemini"]["model"] = str(cfg["gemini_model"]).strip()
    if cfg.get("omniroute_endpoint") and providers["omniroute"]["endpoint"] == AI_PROVIDER_CATALOG["omniroute"]["default_endpoint"]:
        providers["omniroute"]["endpoint"] = str(cfg["omniroute_endpoint"]).strip()
    if cfg.get("omniroute_api_key") and not providers["omniroute"]["api_key"]:
        providers["omniroute"]["api_key"] = str(cfg["omniroute_api_key"]).strip()
    if cfg.get("omniroute_model") and not providers["omniroute"]["model"]:
        providers["omniroute"]["model"] = str(cfg["omniroute_model"]).strip()

    cfg["ai_providers"] = providers
    cfg["api_key"] = providers["gemini"]["api_key"]
    cfg["gemini_model"] = providers["gemini"]["model"] or "gemini-3.5-flash-lite"
    cfg["omniroute_endpoint"] = providers["omniroute"]["endpoint"]
    cfg["omniroute_api_key"] = providers["omniroute"]["api_key"]
    cfg["omniroute_model"] = providers["omniroute"]["model"]


DEFAULT_PRE_RECORD_SECONDS = 15


def default_config() -> Dict[str, Any]:
    return {
        "work_dir": DEFAULT_WORK_DIR,
        "theme": "dark",
        "pre_record_enabled": True,
        "pre_record_seconds": DEFAULT_PRE_RECORD_SECONDS,
        "channel_selection": "stereo",
        "master_volume": 1.0,
        "mixer_devices": {},
        "whisper_model": "auto",
        "whisper_device": "auto",
        "whisper_language": "es",
        "whisper_highpass": True,
        "whisper_strict_lowercase": False,
        "whisper_include_timestamps": False,
        "whisper_hotwords": "",
        "whisper_replacements": [],
        "ai_provider": "gemini",
        "api_key": "",
        "gemini_model": "gemini-3.5-flash-lite",
        "omniroute_endpoint": "http://localhost:20128/v1",
        "omniroute_api_key": "",
        "omniroute_model": "",
        "ai_providers": default_ai_providers_map(),
        "ai_temperature": 0.2,
        "prompts": [dict(p) for p in DEFAULT_PROMPTS],
        "active_prompt_id": DEFAULT_PROMPTS[0]["id"],
    }


def load_config() -> Dict[str, Any]:
    base = default_config()
    loaded = _atomic_read_json(CONFIG_PATH, CONFIG_BAK_PATH)
    if loaded:
        base.update(loaded)
    _sync_ai_providers(base)
    if base.get("ai_provider") not in AI_PROVIDER_CATALOG:
        base["ai_provider"] = "gemini"
    if not isinstance(base.get("prompts"), list) or len(base["prompts"]) == 0:
        base["prompts"] = [dict(p) for p in DEFAULT_PROMPTS]
    valid_ids = {p.get("id") for p in base["prompts"] if isinstance(p, dict)}
    if base.get("active_prompt_id") not in valid_ids:
        base["active_prompt_id"] = base["prompts"][0]["id"]
    if not base.get("work_dir"):
        base["work_dir"] = DEFAULT_WORK_DIR
    os.makedirs(base["work_dir"], exist_ok=True)
    _atomic_write_json(CONFIG_PATH, CONFIG_BAK_PATH, base)
    return base


def save_config() -> None:
    _atomic_write_json(CONFIG_PATH, CONFIG_BAK_PATH, config)


def default_session_state(cfg: Dict[str, Any]) -> Dict[str, Any]:
    active_id = cfg.get("active_prompt_id")
    active_content = ""
    for p in cfg.get("prompts", []):
        if p.get("id") == active_id:
            active_content = p.get("content", "")
            break
    return {
        "base_name": "",
        "media_path": "",
        "source_dir": "",
        "track_index": None,
        "subtitles": [],
        "playback_position": 0.0,
        "active_page": "capture",
        "subtitles_auto_modified_after_export": False,
        "transcription_text": "",
        "summary_text": "",
        "current_prompt_text": active_content,
        "exported_mp3_path": "",
        "exported_transcript_path": "",
        "exported_summary_path": "",
        "exported_srt_path": "",
        "exported_vtt_path": "",
        "updated_at": "",
    }


def load_session_state(cfg: Dict[str, Any]) -> Dict[str, Any]:
    base = default_session_state(cfg)
    loaded = _atomic_read_json(SESSION_PATH, SESSION_BAK_PATH)
    if loaded:
        base.update(loaded)
    if not base.get("current_prompt_text"):
        active_id = cfg.get("active_prompt_id")
        for p in cfg.get("prompts", []):
            if p.get("id") == active_id:
                base["current_prompt_text"] = p.get("content", "")
                break
    _atomic_write_json(SESSION_PATH, SESSION_BAK_PATH, base)
    return base


def save_session_state() -> None:
    session_state["updated_at"] = datetime.datetime.now().isoformat(timespec="seconds")
    _atomic_write_json(SESSION_PATH, SESSION_BAK_PATH, session_state)


config: Dict[str, Any] = load_config()
session_state: Dict[str, Any] = load_session_state(config)


def clean_temp_media_dir() -> None:
    if not os.path.isdir(TEMP_MEDIA_DIR):
        return
    for item in os.listdir(TEMP_MEDIA_DIR):
        item_path = os.path.join(TEMP_MEDIA_DIR, item)
        try:
            if os.path.isdir(item_path):
                shutil.rmtree(item_path)
            else:
                os.remove(item_path)
        except Exception as e:
            print(f"[temp_media] Error limpiando {item_path}: {e}")


clean_temp_media_dir()


def _get_ffmpeg() -> str:
    return resolve_media_binary("ffmpeg")


def _get_ffprobe() -> str:
    return resolve_media_binary("ffprobe")


def _win_startupinfo() -> Any:
    if os.name == "nt":
        si = subprocess.STARTUPINFO()
        si.dwFlags |= subprocess.STARTF_USESHOWWINDOW
        return si
    return None


def _sanitize_filename(name: str) -> str:
    cleaned = re.sub(r'[<>:"/\\|?*\x00-\x1f]+', "_", (name or "").strip())
    cleaned = re.sub(r"\s+", " ", cleaned).strip(" .")
    return cleaned


def _resolve_output_dir(explicit_source_path: Optional[str] = None) -> str:
    """
    Devuelve la carpeta de salida para subtítulos (.srt/.vtt), transcripción (.txt),
    resumen (.txt) y audio (.mp3): siempre la misma carpeta del archivo de origen
    cuando existe; en su defecto usa `config['work_dir']`.
    """
    temp_abs = os.path.abspath(TEMP_MEDIA_DIR).lower()
    for cand in (explicit_source_path, session_state.get("media_path"), session_state.get("source_dir")):
        if not cand or not isinstance(cand, str):
            continue
        c_str = cand.strip()
        if not c_str:
            continue
        c_abs = os.path.abspath(c_str)
        folder = c_abs if os.path.isdir(c_abs) else os.path.dirname(c_abs)
        if folder and os.path.isdir(folder) and not os.path.abspath(folder).lower().startswith(temp_abs):
            return folder
    fallback = config.get("work_dir", DEFAULT_WORK_DIR)
    os.makedirs(fallback, exist_ok=True)
    return fallback


def _resolve_base_name(requested: Optional[str] = None) -> str:
    cand = _sanitize_filename(requested or "")
    if cand:
        return cand
    sess_bn = _sanitize_filename(session_state.get("base_name", ""))
    if sess_bn:
        return sess_bn
    media_p = session_state.get("media_path", "")
    if media_p:
        stem = _sanitize_filename(Path(media_p).stem)
        if stem:
            return stem
    return datetime.datetime.now().strftime("%y%m%d_%H%M%S")


@asynccontextmanager
async def lifespan(app: FastAPI):
    loop = asyncio.get_running_loop()
    default_handler = loop.get_exception_handler()

    def custom_asyncio_exception_handler(loop, context):
        exc = context.get("exception")
        if isinstance(exc, (ConnectionResetError, ConnectionAbortedError)) or (
            isinstance(exc, OSError) and getattr(exc, "winerror", None) in (10054, 10053)
        ):
            return
        if default_handler:
            default_handler(loop, context)
        else:
            loop.default_exception_handler(context)

    loop.set_exception_handler(custom_asyncio_exception_handler)
    yield


app = FastAPI(
    title="Transcriptor y Resumen IA Backend",
    version="1.0.0",
    lifespan=lifespan,
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# Inicializar grabadora de audio del sistema / micrófono
recorder = AudioRecorder()
recorder.set_pre_record(
    bool(config.get("pre_record_enabled", True)),
    float(config.get("pre_record_seconds", DEFAULT_PRE_RECORD_SECONDS)),
)
recorder.channel_selection = config.get("channel_selection", "stereo")
recorder.master_volume = float(config.get("master_volume", 1.0))


def _apply_default_capture_settings(persist: bool = True) -> List[Dict[str, Any]]:
    """Restablece los valores por defecto de la Pestaña 1:
    1. Pregrabación activada a 15 seg.
    2. Dispositivo de audio del PC predeterminado en Windows activado.
    """
    config["pre_record_enabled"] = True
    config["pre_record_seconds"] = DEFAULT_PRE_RECORD_SECONDS
    recorder.set_pre_record(True, DEFAULT_PRE_RECORD_SECONDS)

    activated = recorder.activate_default_windows_loopback(deactivate_others=True)
    devs = recorder.get_devices()
    mixer_map: Dict[str, Dict[str, Any]] = {}
    for d in devs:
        mixer_map[d["name"]] = {
            "active": bool(d.get("active", False)),
            "volume": float(d.get("volume", 1.0)),
        }
    config["mixer_devices"] = mixer_map
    if persist:
        save_config()
    if activated:
        print(f"[mixer] Dispositivo predeterminado de Windows activado: {activated['name']}")
    return devs


saved_mixer = config.get("mixer_devices", {})
try:
    devs = recorder.get_devices()
    matched_any_saved = False
    for d in devs:
        name = d["name"]
        idx = d["index"]
        if isinstance(saved_mixer, dict) and name in saved_mixer:
            st = saved_mixer[name]
            recorder.set_source_state(idx, bool(st.get("active", False)), float(st.get("volume", 1.0)))
            matched_any_saved = True
        else:
            recorder.set_source_state(idx, False, 1.0)

    if not matched_any_saved:
        activated = recorder.activate_default_windows_loopback(deactivate_others=True)
        if activated:
            config.setdefault("mixer_devices", {})[activated["name"]] = {
                "active": True,
                "volume": 1.0,
            }
            save_config()
except Exception as e:
    print(f"[mixer] Error cargando config inicial: {e}")

is_shutting_down = False
active_websockets: set[WebSocket] = set()
transcription_cancel_event = threading.Event()
probe_locks: Dict[str, threading.Lock] = {}
probe_locks_mutex = threading.Lock()
probe_cache_tracks: Dict[str, Dict[int, str]] = {}
waveform_cache: Dict[str, Dict[str, Any]] = {}

WHISPER_DOWNLOAD_LOCK = threading.Lock()
WHISPER_DOWNLOAD_STATE: Dict[str, Any] = {
    "status": "idle",
    "model_size": "",
    "message": "",
    "path": "",
    "error": None,
}


def get_probe_lock(folder_name: str) -> threading.Lock:
    with probe_locks_mutex:
        if folder_name not in probe_locks:
            probe_locks[folder_name] = threading.Lock()
        return probe_locks[folder_name]


async def broadcast_ws(payload: Dict[str, Any]) -> None:
    if not active_websockets:
        return
    disconnected = set()
    for ws in list(active_websockets):
        try:
            await ws.send_json(payload)
        except Exception:
            disconnected.add(ws)
    for ws in disconnected:
        active_websockets.discard(ws)


# --- MODELOS PYDANTIC ---

class DeviceState(BaseModel):
    index: int
    volume: float
    active: bool


class MixerDeviceUpdateRequest(BaseModel):
    index: int
    active: bool
    volume: float


class StartRecordingRequest(BaseModel):
    devices: List[DeviceState] = []
    buffer_seconds: int = DEFAULT_PRE_RECORD_SECONDS
    buffer_enabled: bool = True
    work_dir: Optional[str] = None
    base_name: Optional[str] = None


class PreRecordConfigRequest(BaseModel):
    enabled: bool
    seconds: int


class MasterVolumeRequest(BaseModel):
    volume: float


class ChannelConfigRequest(BaseModel):
    selection: str


class ConfigUpdateRequest(BaseModel):
    work_dir: Optional[str] = None
    theme: Optional[str] = None
    whisper_model: Optional[str] = None
    whisper_device: Optional[str] = None
    whisper_language: Optional[str] = None
    whisper_highpass: Optional[bool] = None
    whisper_strict_lowercase: Optional[bool] = None
    whisper_include_timestamps: Optional[bool] = None
    whisper_hotwords: Optional[str] = None
    whisper_replacements: Optional[List[Dict[str, Any]]] = None
    ai_provider: Optional[str] = None
    api_key: Optional[str] = None
    gemini_model: Optional[str] = None
    omniroute_endpoint: Optional[str] = None
    omniroute_api_key: Optional[str] = None
    omniroute_model: Optional[str] = None
    ai_providers: Optional[Dict[str, Dict[str, Any]]] = None
    ai_temperature: Optional[float] = None


class SessionUpdateRequest(BaseModel):
    base_name: Optional[str] = None
    media_path: Optional[str] = None
    source_dir: Optional[str] = None
    track_index: Optional[int] = None
    clear_track_index: Optional[bool] = False
    subtitles: Optional[List[Dict[str, Any]]] = None
    playback_position: Optional[float] = None
    active_page: Optional[str] = None
    subtitles_auto_modified_after_export: Optional[bool] = None
    transcription_text: Optional[str] = None
    summary_text: Optional[str] = None
    current_prompt_text: Optional[str] = None
    exported_mp3_path: Optional[str] = None
    exported_transcript_path: Optional[str] = None
    exported_summary_path: Optional[str] = None
    exported_srt_path: Optional[str] = None
    exported_vtt_path: Optional[str] = None


class WaveformRequest(BaseModel):
    file_path: str
    track_index: Optional[int] = None
    bins: int = 2400


class SubtitleImportRequest(BaseModel):
    file_path: str


class SubtitleExportRequest(BaseModel):
    format: str  # "srt" | "vtt"
    cues: List[Dict[str, Any]]
    target_path: Optional[str] = None
    base_name: Optional[str] = None


class SubtitlesToTextRequest(BaseModel):
    cues: List[Dict[str, Any]]
    include_timestamps: bool = False


class PromptSaveRequest(BaseModel):
    id: Optional[str] = None
    name: str
    content: str
    activate: bool = True


class PromptSelectRequest(BaseModel):
    id: str


class ProbeRequest(BaseModel):
    file_path: str


class TranscribeRequest(BaseModel):
    file_path: str
    language: Optional[str] = None
    channel: str = "stereo"
    track_index: Optional[int] = None
    include_timestamps: Optional[bool] = None


class SummarizeRequest(BaseModel):
    text: str
    prompt_instructions: str
    provider: Optional[str] = None
    temperature: Optional[float] = None


class OmniRouteTestRequest(BaseModel):
    endpoint: str
    api_key: Optional[str] = None
    model: Optional[str] = None


class AIProviderTestRequest(BaseModel):
    provider: str
    endpoint: Optional[str] = None
    api_key: Optional[str] = None
    model: Optional[str] = None
    api_version: Optional[str] = None


class ExportMp3Request(BaseModel):
    source_path: str
    track_index: Optional[int] = None
    target_path: Optional[str] = None
    base_name: Optional[str] = None


class ExportTxtRequest(BaseModel):
    kind: str  # "transcription" | "summary"
    text: str
    target_path: Optional[str] = None
    base_name: Optional[str] = None


class ExportAllRequest(BaseModel):
    base_name: Optional[str] = None
    media_path: Optional[str] = None
    track_index: Optional[int] = None
    transcription_text: str = ""
    summary_text: str = ""


class WhisperDownloadRequest(BaseModel):
    model_size: str


# --- ENDPOINTS GENERALES Y PERSISTENCIA ---

@app.get("/")
def read_root():
    return {"status": "running", "app": "Transcriptor-Resumen"}


@app.get("/status")
def get_status():
    return {
        "is_recording": recorder.is_recording,
        "recording_file": recorder.recording_file_path,
        "config": config,
        "session": session_state,
        "ai_provider_catalog": AI_PROVIDER_CATALOG,
        "notas_tags_config_exists": os.path.exists(NOTAS_TAGS_CONFIG),
    }


@app.post("/config/update")
def update_config(req: ConfigUpdateRequest):
    data = req.model_dump(exclude_none=True)
    for k, v in data.items():
        if k == "work_dir":
            v = str(v).strip()
            if v:
                os.makedirs(v, exist_ok=True)
                config["work_dir"] = v
        elif k == "ai_provider":
            pv = str(v).strip().lower()
            if pv in AI_PROVIDER_CATALOG:
                config["ai_provider"] = pv
        elif k == "ai_providers" and isinstance(v, dict):
            cur = config.setdefault("ai_providers", default_ai_providers_map())
            for pid, pdata in v.items():
                if pid in AI_PROVIDER_CATALOG and isinstance(pdata, dict):
                    entry = cur.setdefault(pid, default_ai_providers_map()[pid])
                    for field in ("endpoint", "api_key", "model", "api_version"):
                        if field in pdata and pdata[field] is not None:
                            entry[field] = str(pdata[field]).strip()
        elif k == "api_key":
            config["api_key"] = str(v).strip()
            config.setdefault("ai_providers", default_ai_providers_map())["gemini"]["api_key"] = config["api_key"]
        elif k == "gemini_model":
            config["gemini_model"] = str(v).strip()
            config.setdefault("ai_providers", default_ai_providers_map())["gemini"]["model"] = config["gemini_model"]
        elif k == "omniroute_endpoint":
            config["omniroute_endpoint"] = str(v).strip()
            config.setdefault("ai_providers", default_ai_providers_map())["omniroute"]["endpoint"] = config["omniroute_endpoint"]
        elif k == "omniroute_api_key":
            config["omniroute_api_key"] = str(v).strip()
            config.setdefault("ai_providers", default_ai_providers_map())["omniroute"]["api_key"] = config["omniroute_api_key"]
        elif k == "omniroute_model":
            config["omniroute_model"] = str(v).strip()
            config.setdefault("ai_providers", default_ai_providers_map())["omniroute"]["model"] = config["omniroute_model"]
        elif k == "whisper_model":
            wm = str(v).strip().lower()
            if wm == "auto" or wm in WHISPER_MODEL_REPOS:
                config["whisper_model"] = wm
        elif k == "whisper_device":
            wd = str(v).strip().lower()
            if wd in ("auto", "cuda", "cpu"):
                config["whisper_device"] = wd
        elif k == "ai_temperature":
            config["ai_temperature"] = max(0.0, min(1.5, float(v)))
        elif isinstance(v, str):
            config[k] = v.strip()
        else:
            config[k] = v
    _sync_ai_providers(config)
    save_config()
    return {"status": "success", "config": config}


@app.post("/config/import-notas-tags")
def import_from_notas_tags():
    """Importa credenciales de IA y ajustes de Whisper desde Notas_Tags/config.json si existe."""
    if not os.path.exists(NOTAS_TAGS_CONFIG):
        raise HTTPException(status_code=404, detail="No se encontró la configuración de Notas_Tags.")
    try:
        with open(NOTAS_TAGS_CONFIG, "r", encoding="utf-8") as f:
            nt_cfg = json.load(f)
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Error leyendo Notas_Tags/config.json: {e}")

    keys_to_copy = [
        "api_key",
        "ai_provider",
        "omniroute_endpoint",
        "omniroute_api_key",
        "omniroute_model",
        "whisper_model",
        "whisper_device",
        "whisper_highpass",
        "whisper_hotwords",
        "whisper_replacements",
    ]
    imported = []
    provs = config.setdefault("ai_providers", default_ai_providers_map())
    for k in keys_to_copy:
        if k in nt_cfg and nt_cfg[k] not in (None, ""):
            config[k] = nt_cfg[k]
            if k == "api_key":
                provs["gemini"]["api_key"] = str(nt_cfg[k]).strip()
            elif k == "omniroute_endpoint":
                provs["omniroute"]["endpoint"] = str(nt_cfg[k]).strip()
            elif k == "omniroute_api_key":
                provs["omniroute"]["api_key"] = str(nt_cfg[k]).strip()
            elif k == "omniroute_model":
                provs["omniroute"]["model"] = str(nt_cfg[k]).strip()
            imported.append(k)
    _sync_ai_providers(config)
    save_config()
    return {"status": "success", "imported": imported, "config": config}


@app.get("/state")
def get_session_state():
    return {"status": "success", "session": session_state}


@app.post("/state/update")
def update_session_state(req: SessionUpdateRequest):
    data = req.model_dump(exclude_none=True)
    clear_track = data.pop("clear_track_index", False)
    for k, v in data.items():
        session_state[k] = v
    if data.get("media_path"):
        mp = str(data["media_path"]).strip()
        if mp and os.path.exists(mp):
            session_state["source_dir"] = os.path.dirname(os.path.abspath(mp))
    if clear_track:
        session_state["track_index"] = None
    save_session_state()
    return {"status": "success", "session": session_state}


@app.post("/state/reset")
def reset_session_state():
    """Limpia los datos de la sesión actual manteniendo el prompt actual y la configuración de IA/Whisper,
    y restablece la Pestaña 1 a sus valores por defecto (pregrabación 15 seg y audio predeterminado de Windows)."""
    current_prompt = session_state.get("current_prompt_text", "")
    session_state.clear()
    session_state.update(default_session_state(config))
    if current_prompt:
        session_state["current_prompt_text"] = current_prompt
    save_session_state()

    devices = _apply_default_capture_settings(persist=True)
    return {
        "status": "success",
        "session": session_state,
        "config": config,
        "devices": devices,
    }


@app.post("/shutdown")
def shutdown():
    global is_shutting_down
    is_shutting_down = True
    try:
        save_config()
        save_session_state()
    except Exception:
        pass
    try:
        recorder.stop_recording()
    except Exception:
        pass
    try:
        recorder.close()
    except Exception:
        pass

    def kill_server():
        import time
        time.sleep(0.05)
        os._exit(0)

    threading.Thread(target=kill_server, daemon=True).start()
    return {"status": "shutdown_initiated"}


# --- PROMPTS EDITABLES Y PERSISTENTES ---

@app.get("/prompts")
def list_prompts():
    return {
        "status": "success",
        "prompts": config.get("prompts", []),
        "active_prompt_id": config.get("active_prompt_id", ""),
        "current_prompt_text": session_state.get("current_prompt_text", ""),
    }


@app.post("/prompts")
def save_prompt(req: PromptSaveRequest):
    name = (req.name or "").strip()
    if not name:
        raise HTTPException(status_code=400, detail="El nombre del prompt no puede estar vacío.")
    content = (req.content or "").strip()
    if not content:
        raise HTTPException(status_code=400, detail="Las instrucciones del prompt no pueden estar vacías.")

    prompts = config.setdefault("prompts", [])
    target_id = (req.id or "").strip()
    updated = None

    if target_id:
        for p in prompts:
            if p.get("id") == target_id:
                p["name"] = name
                p["content"] = content
                updated = p
                break

    if updated is None:
        new_id = target_id or f"prompt-{uuid.uuid4().hex[:8]}"
        updated = {"id": new_id, "name": name, "content": content}
        prompts.append(updated)

    if req.activate:
        config["active_prompt_id"] = updated["id"]
        session_state["current_prompt_text"] = content
        save_session_state()

    save_config()
    return {
        "status": "success",
        "prompt": updated,
        "prompts": prompts,
        "active_prompt_id": config["active_prompt_id"],
    }


@app.post("/prompts/select")
def select_prompt(req: PromptSelectRequest):
    prompts = config.get("prompts", [])
    for p in prompts:
        if p.get("id") == req.id:
            config["active_prompt_id"] = p["id"]
            session_state["current_prompt_text"] = p.get("content", "")
            save_config()
            save_session_state()
            return {
                "status": "success",
                "prompt": p,
                "active_prompt_id": config["active_prompt_id"],
            }
    raise HTTPException(status_code=404, detail="Prompt no encontrado.")


@app.delete("/prompts/{prompt_id}")
def delete_prompt(prompt_id: str):
    prompts = config.get("prompts", [])
    if len(prompts) <= 1:
        raise HTTPException(status_code=400, detail="Debe existir al menos un prompt guardado.")
    new_list = [p for p in prompts if p.get("id") != prompt_id]
    if len(new_list) == len(prompts):
        raise HTTPException(status_code=404, detail="Prompt no encontrado.")
    config["prompts"] = new_list
    if config.get("active_prompt_id") == prompt_id:
        config["active_prompt_id"] = new_list[0]["id"]
        session_state["current_prompt_text"] = new_list[0].get("content", "")
        save_session_state()
    save_config()
    return {
        "status": "success",
        "prompts": new_list,
        "active_prompt_id": config["active_prompt_id"],
        "current_prompt_text": session_state.get("current_prompt_text", ""),
    }


# --- GRABADOR DE AUDIO / STREAMING PC ---

@app.get("/devices")
def get_devices():
    try:
        return recorder.get_devices()
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


@app.post("/mixer/update")
def update_mixer_device(req: MixerDeviceUpdateRequest):
    recorder.set_source_state(req.index, req.active, req.volume)
    try:
        devs = recorder.get_devices()
        for d in devs:
            if d["index"] == req.index:
                config.setdefault("mixer_devices", {})[d["name"]] = {
                    "active": req.active,
                    "volume": req.volume,
                }
                save_config()
                break
    except Exception as e:
        print(f"[mixer] Error persistiendo dispositivo: {e}")
    return {"status": "success"}


@app.post("/mixer/channels")
def set_channels_config(req: ChannelConfigRequest):
    if req.selection not in ("stereo", "left", "right"):
        raise HTTPException(status_code=400, detail="Selección de canal inválida.")
    recorder.channel_selection = req.selection
    config["channel_selection"] = req.selection
    save_config()
    return {"status": "success", "selection": req.selection}


@app.post("/mixer/master-volume")
def set_master_volume(req: MasterVolumeRequest):
    recorder.master_volume = req.volume
    config["master_volume"] = req.volume
    save_config()
    return {"status": "success", "master_volume": req.volume}


@app.post("/config/pre-record")
def set_pre_record_config(req: PreRecordConfigRequest):
    config["pre_record_enabled"] = req.enabled
    config["pre_record_seconds"] = max(1, min(60, int(req.seconds)))
    save_config()

    recorder.set_pre_record(req.enabled, float(config["pre_record_seconds"]))
    return {"status": "success", "config": config}


@app.post("/recording/start")
def start_recording(req: StartRecordingRequest):
    if recorder.is_recording:
        return {"status": "already_recording", "file": recorder.recording_file_path}

    recorder.set_pre_record(req.buffer_enabled, float(max(1, req.buffer_seconds)))

    if req.devices:
        devs = recorder.get_devices()
        idx_to_name = {d["index"]: d["name"] for d in devs}
        for dev in req.devices:
            recorder.set_source_state(dev.index, dev.active, dev.volume)
            if dev.index in idx_to_name:
                config.setdefault("mixer_devices", {})[idx_to_name[dev.index]] = {
                    "active": dev.active,
                    "volume": dev.volume,
                }

    work_dir = (req.work_dir or "").strip() or config.get("work_dir", DEFAULT_WORK_DIR)
    os.makedirs(work_dir, exist_ok=True)
    config["work_dir"] = work_dir
    save_config()

    timestamp = datetime.datetime.now().strftime("%y%m%d_%H%M%S")
    custom_bn = _sanitize_filename(req.base_name or "")
    base_name = custom_bn if custom_bn else timestamp
    file_path = os.path.join(work_dir, f"{base_name}.mp3")
    if os.path.exists(file_path):
        base_name = f"{base_name}_{timestamp}"
        file_path = os.path.join(work_dir, f"{base_name}.mp3")

    recorder.start_recording(file_path)
    return {"status": "success", "file": file_path, "base_name": base_name}


@app.post("/recording/stop")
def stop_recording():
    if not recorder.is_recording:
        return {"status": "not_recording"}
    file_path = recorder.stop_recording()
    if file_path and os.path.exists(file_path):
        bn = Path(file_path).stem
        session_state["media_path"] = file_path
        session_state["source_dir"] = os.path.dirname(os.path.abspath(file_path))
        session_state["exported_mp3_path"] = file_path
        session_state["track_index"] = None
        if not session_state.get("base_name"):
            session_state["base_name"] = bn
        save_session_state()
    return {
        "status": "success",
        "file": file_path,
        "base_name": Path(file_path).stem if file_path else "",
    }


@app.websocket("/ws/vu")
async def websocket_vu(websocket: WebSocket):
    await websocket.accept()
    active_websockets.add(websocket)
    try:
        while True:
            device_vuds = {str(k): float(v) for k, v in recorder.device_db_levels.items()}
            await websocket.send_json(
                {
                    "type": "vu",
                    "db": float(recorder.db_level),
                    "is_recording": recorder.is_recording,
                    "is_active": any(v.get("active") for v in recorder.active_sources.values()),
                    "devices": device_vuds,
                }
            )
            await asyncio.sleep(0.1)
    except WebSocketDisconnect:
        pass
    except Exception:
        pass
    finally:
        active_websockets.discard(websocket)


# --- MULTIMEDIA (VÍDEO / AUDIO LOCAL) ---

@app.get("/media/temp/{folder}/{filename}")
def serve_temp_media(folder: str, filename: str):
    file_path = os.path.join(TEMP_MEDIA_DIR, folder, filename)
    if not os.path.exists(file_path):
        raise HTTPException(status_code=404, detail="Archivo temporal no encontrado.")
    return FileResponse(file_path)


@app.post("/media/probe")
def probe_media(req: ProbeRequest):
    file_path = req.file_path
    if not file_path or not os.path.exists(file_path):
        raise HTTPException(status_code=404, detail="El archivo multimedia no existe.")

    st = os.stat(file_path)
    hash_input = f"{file_path}_{st.st_mtime}_{st.st_size}"
    folder_name = hashlib.md5(hash_input.encode("utf-8")).hexdigest()
    output_folder = os.path.join(TEMP_MEDIA_DIR, folder_name)
    os.makedirs(output_folder, exist_ok=True)

    ffprobe = _get_ffprobe()
    ffmpeg = _get_ffmpeg()
    si = _win_startupinfo()

    with get_probe_lock(folder_name):
        duration = 0.0
        try:
            dur_cmd = [
                ffprobe,
                "-v",
                "error",
                "-show_entries",
                "format=duration",
                "-of",
                "json",
                file_path,
            ]
            r_dur = subprocess.run(dur_cmd, startupinfo=si, capture_output=True, encoding="utf-8", errors="replace")
            if r_dur.returncode == 0 and r_dur.stdout.strip():
                dur_val = (json.loads(r_dur.stdout).get("format") or {}).get("duration")
                if dur_val is not None:
                    duration = float(dur_val)
        except Exception:
            pass

        streams = []
        try:
            probe_cmd = [
                ffprobe,
                "-v",
                "error",
                "-select_streams",
                "a",
                "-show_entries",
                "stream=index,channels,codec_name:stream_tags=language,title,name",
                "-of",
                "json",
                file_path,
            ]
            res = subprocess.run(
                probe_cmd, startupinfo=si, capture_output=True, encoding="utf-8", errors="replace", check=True
            )
            probe_data = json.loads(res.stdout) if res.stdout else {"streams": []}
            streams = probe_data.get("streams", [])
        except Exception as e:
            print(f"[probe] Error ffprobe audio: {e}")

        has_video = False
        try:
            probe_v = [
                ffprobe,
                "-v",
                "error",
                "-select_streams",
                "v",
                "-show_entries",
                "stream=width,height",
                "-of",
                "json",
                file_path,
            ]
            res_v = subprocess.run(
                probe_v, startupinfo=si, capture_output=True, encoding="utf-8", errors="replace", check=True
            )
            v_streams = (json.loads(res_v.stdout) if res_v.stdout else {}).get("streams", [])
            has_video = len(v_streams) > 0
        except Exception:
            has_video = file_path.lower().endswith((".mp4", ".mkv", ".mov", ".avi", ".webm", ".mpeg", ".mpg"))

        tracks = []
        if len(streams) > 1:
            probe_cache_tracks[file_path] = {}
            for i, stream in enumerate(streams):
                if is_shutting_down:
                    break
                tags = stream.get("tags", {}) or {}
                lang = tags.get("language", "")
                name = tags.get("name", "") or tags.get("title", "")
                label = f"Pista {i + 1}"
                if name:
                    label += f" - {name}"
                if lang:
                    label += f" ({lang})"

                filename = f"track_{i}.wav"
                dest_path = os.path.join(output_folder, filename)
                tmp_dest = os.path.join(output_folder, f"track_{i}_tmp.wav")
                if not (os.path.exists(dest_path) and os.path.getsize(dest_path) > 0):
                    try:
                        ch = int(stream.get("channels") or 1)
                        target_ac = "2" if ch >= 2 else "1"
                        cmd = [
                            ffmpeg,
                            "-y",
                            "-vn",
                            "-sn",
                            "-i",
                            file_path,
                            "-map",
                            f"0:a:{i}",
                            "-c:a",
                            "pcm_s16le",
                            "-ar",
                            "16000",
                            "-ac",
                            target_ac,
                            tmp_dest,
                        ]
                        subprocess.run(cmd, startupinfo=si, capture_output=True, check=True)
                        if os.path.exists(tmp_dest):
                            os.replace(tmp_dest, dest_path)
                    except Exception as e:
                        print(f"[probe] Error extrayendo pista {i}: {e}")
                        if os.path.exists(tmp_dest):
                            try:
                                os.remove(tmp_dest)
                            except Exception:
                                pass
                        continue
                probe_cache_tracks[file_path][i] = dest_path
                tracks.append(
                    {
                        "index": i,
                        "label": label,
                        "url": f"/media/temp/{folder_name}/{filename}",
                        "file_path": dest_path,
                    }
                )

    return {
        "status": "success",
        "file_path": file_path,
        "filename": os.path.basename(file_path),
        "size": st.st_size,
        "duration": duration,
        "has_video": has_video,
        "tracks": tracks,
    }


@app.get("/media/file")
def stream_media_file(path: str, range: Optional[str] = Header(None)):
    if not path or not os.path.exists(path):
        raise HTTPException(status_code=404, detail="Archivo no encontrado.")

    file_size = os.path.getsize(path)
    mime_type, _ = mimetypes.guess_type(path)
    if not mime_type:
        mime_type = "application/octet-stream"

    if range:
        m = re.match(r"bytes=(\d+)-(\d*)", range)
        if m:
            start = int(m.group(1))
            end = int(m.group(2)) if m.group(2) else file_size - 1
            end = min(end, file_size - 1)
            chunk_len = end - start + 1

            def iter_range():
                with open(path, "rb") as f:
                    f.seek(start)
                    remaining = chunk_len
                    while remaining > 0:
                        data = f.read(min(65536, remaining))
                        if not data:
                            break
                        remaining -= len(data)
                        yield data

            return StreamingResponse(
                iter_range(),
                status_code=206,
                media_type=mime_type,
                headers={
                    "Content-Range": f"bytes {start}-{end}/{file_size}",
                    "Accept-Ranges": "bytes",
                    "Content-Length": str(chunk_len),
                },
            )

    return FileResponse(path, media_type=mime_type, headers={"Accept-Ranges": "bytes"})


# --- WHISPER LOCAL ---

@app.get("/whisper/status")
def get_whisper_status():
    cuda_ok, gpu_count, hw_summary = check_cuda_available()
    rec_model = get_recommended_whisper_model(cuda_ok)
    active_model, active_device, active_compute = resolve_model_and_device(config)
    return {
        "status": "success",
        "cuda_available": cuda_ok,
        "gpu_count": gpu_count,
        "hardware_summary": hw_summary,
        "recommended_model": rec_model,
        "active_model": active_model,
        "active_device": active_device,
        "active_compute_type": active_compute,
        "whisper_model": config.get("whisper_model", "auto"),
        "whisper_device": config.get("whisper_device", "auto"),
        "whisper_language": config.get("whisper_language", "es"),
        "whisper_highpass": bool(config.get("whisper_highpass", True)),
        "whisper_include_timestamps": bool(config.get("whisper_include_timestamps", False)),
        "whisper_hotwords": config.get("whisper_hotwords", ""),
        "models": list_installed_whisper_models(),
    }


@app.post("/whisper/download")
def start_whisper_download(req: WhisperDownloadRequest):
    model_size = (req.model_size or "").strip().lower()
    if model_size not in WHISPER_MODEL_REPOS:
        raise HTTPException(status_code=400, detail=f"Modelo Whisper no soportado: {req.model_size}")

    with WHISPER_DOWNLOAD_LOCK:
        if WHISPER_DOWNLOAD_STATE.get("status") == "downloading":
            return {"status": "already_downloading", **WHISPER_DOWNLOAD_STATE}
        WHISPER_DOWNLOAD_STATE.update(
            {
                "status": "downloading",
                "model_size": model_size,
                "message": f"Preparando descarga de '{model_size}'...",
                "path": "",
                "error": None,
            }
        )

    def _worker():
        try:
            def _on_msg(msg: str) -> None:
                with WHISPER_DOWNLOAD_LOCK:
                    WHISPER_DOWNLOAD_STATE["message"] = msg

            path = ensure_whisper_model(model_size, log_callback=_on_msg)
            with WHISPER_DOWNLOAD_LOCK:
                WHISPER_DOWNLOAD_STATE.update(
                    {
                        "status": "completed",
                        "model_size": model_size,
                        "message": f"Modelo '{model_size}' listo en {path}",
                        "path": str(path),
                        "error": None,
                    }
                )
        except Exception as exc:
            with WHISPER_DOWNLOAD_LOCK:
                WHISPER_DOWNLOAD_STATE.update(
                    {
                        "status": "error",
                        "model_size": model_size,
                        "message": f"Error descargando '{model_size}': {exc}",
                        "path": "",
                        "error": str(exc),
                    }
                )

    threading.Thread(target=_worker, daemon=True).start()
    return {"status": "started", "model_size": model_size}


@app.get("/whisper/download/status")
def get_whisper_download_status():
    with WHISPER_DOWNLOAD_LOCK:
        return dict(WHISPER_DOWNLOAD_STATE)


@app.post("/transcribe/cancel")
async def cancel_transcribe():
    transcription_cancel_event.set()
    await broadcast_ws({"type": "transcription_progress", "progress": 0.0})
    return {"status": "success", "message": "Cancelación solicitada."}


def _format_mmss(sec: float) -> str:
    total_s = max(0, int(sec))
    h = total_s // 3600
    m = (total_s % 3600) // 60
    s = total_s % 60
    if h > 0:
        return f"{h:02d}:{m:02d}:{s:02d}"
    return f"{m:02d}:{s:02d}"


def _format_srt_ts(seconds: float) -> str:
    ms_total = max(0, int(round(float(seconds) * 1000.0)))
    ms = ms_total % 1000
    s_total = ms_total // 1000
    s = s_total % 60
    m = (s_total // 60) % 60
    h = s_total // 3600
    return f"{h:02d}:{m:02d}:{s:02d},{ms:03d}"


def _format_vtt_ts(seconds: float) -> str:
    return _format_srt_ts(seconds).replace(",", ".")


def _parse_ts_to_seconds(ts_str: str) -> float:
    cleaned = (ts_str or "").strip().replace(",", ".")
    parts = cleaned.split(":")
    if len(parts) == 3:
        return int(parts[0]) * 3600 + int(parts[1]) * 60 + float(parts[2])
    if len(parts) == 2:
        return int(parts[0]) * 60 + float(parts[1])
    return float(cleaned)


def _cues_to_full_text(cues: List[Dict[str, Any]], include_timestamps: bool = False) -> str:
    if not cues:
        return ""
    if include_timestamps:
        lines = []
        for c in cues:
            txt = re.sub(r"\s+", " ", str(c.get("text", "") or "").replace("\n", " ")).strip()
            if txt:
                ts = _format_mmss(float(c.get("start", 0.0)))
                lines.append(f"[{ts}] {txt}")
        return "\n".join(lines).strip()

    joined = " ".join(
        re.sub(r"\s+", " ", str(c.get("text", "") or "").replace("\n", " ")).strip()
        for c in cues
        if str(c.get("text", "") or "").strip()
    )
    clean = re.sub(r"\s+", " ", joined).strip()
    if not clean:
        return ""

    sentences = re.split(r"(?<=[.!?…])\s+", clean)
    paragraphs: List[str] = []
    buf: List[str] = []
    char_count = 0
    for s in sentences:
        if not s:
            continue
        buf.append(s)
        char_count += len(s)
        if len(buf) >= 4 or char_count >= 420:
            paragraphs.append(" ".join(buf))
            buf = []
            char_count = 0
    if buf:
        paragraphs.append(" ".join(buf))
    return "\n\n".join(paragraphs).strip()


def _parse_subtitle_file_content(raw_text: str) -> List[Dict[str, Any]]:
    """Parsea archivos .srt y .vtt en lista normalizada de cues {id, start, end, text}."""
    text = (raw_text or "").lstrip("\ufeff").replace("\r\n", "\n").replace("\r", "\n")
    lines = text.split("\n")
    cues: List[Dict[str, Any]] = []
    ts_re = re.compile(r"(\d{1,2}:\d{2}(?::\d{2})?[.,]\d{1,3})\s*-->\s*(\d{1,2}:\d{2}(?::\d{2})?[.,]\d{1,3})")

    i = 0
    n = len(lines)
    while i < n:
        line = lines[i].strip()
        m = ts_re.search(line)
        if m:
            try:
                start_s = _parse_ts_to_seconds(m.group(1))
                end_s = max(start_s + 0.05, _parse_ts_to_seconds(m.group(2)))
            except Exception:
                i += 1
                continue
            i += 1
            body_lines: List[str] = []
            while i < n:
                cur = lines[i]
                if cur.strip() == "":
                    break
                if ts_re.search(cur):
                    # Backtrack si no hubo línea en blanco entre cues
                    if body_lines and body_lines[-1].strip().isdigit():
                        body_lines.pop()
                    i -= 1
                    break
                body_lines.append(cur.strip())
                i += 1
            body = "\n".join(body_lines).strip()
            if body:
                cues.append(
                    {
                        "id": f"cue-{len(cues) + 1}-{uuid.uuid4().hex[:6]}",
                        "start": round(start_s, 3),
                        "end": round(end_s, 3),
                        "text": body,
                    }
                )
        i += 1
    return cues


def _serialize_cues_srt(cues: List[Dict[str, Any]]) -> str:
    blocks = []
    for idx, c in enumerate(cues, start=1):
        start = _format_srt_ts(float(c.get("start", 0.0)))
        end = _format_srt_ts(float(c.get("end", 0.0)))
        body = str(c.get("text", "") or "").strip()
        if not body:
            continue
        blocks.append(f"{idx}\n{start} --> {end}\n{body}")
    return ("\n\n".join(blocks) + "\n") if blocks else ""


def _serialize_cues_vtt(cues: List[Dict[str, Any]]) -> str:
    blocks = ["WEBVTT"]
    for idx, c in enumerate(cues, start=1):
        start = _format_vtt_ts(float(c.get("start", 0.0)))
        end = _format_vtt_ts(float(c.get("end", 0.0)))
        body = str(c.get("text", "") or "").strip()
        if not body:
            continue
        blocks.append(f"{idx}\n{start} --> {end}\n{body}")
    return "\n\n".join(blocks) + "\n"


def _compute_waveform_peaks(file_path: str, track_index: Optional[int], bins: int) -> Dict[str, Any]:
    st = os.stat(file_path)
    cache_key = f"{file_path}|{st.st_mtime}|{st.st_size}|{track_index}|{bins}"
    if cache_key in waveform_cache:
        return waveform_cache[cache_key]

    source_file = file_path
    stream_idx = track_index
    if track_index is not None:
        cached_tr = probe_cache_tracks.get(file_path, {}).get(track_index)
        if cached_tr and os.path.exists(cached_tr):
            source_file = cached_tr
            stream_idx = None

    ffmpeg = _get_ffmpeg()
    si = _win_startupinfo()
    sample_rate = 2000
    cmd = [ffmpeg, "-nostdin", "-v", "error", "-i", source_file, "-vn", "-sn"]
    if stream_idx is not None:
        cmd.extend(["-map", f"0:a:{int(stream_idx)}"])
    cmd.extend(["-ac", "1", "-ar", str(sample_rate), "-f", "f32le", "pipe:1"])

    res = subprocess.run(cmd, startupinfo=si, capture_output=True)
    if res.returncode != 0 or not res.stdout:
        raise HTTPException(status_code=500, detail="No se pudo extraer la forma de onda del audio.")

    samples = np.frombuffer(res.stdout, dtype=np.float32)
    duration = float(len(samples)) / float(sample_rate) if len(samples) > 0 else 0.0
    n_bins = max(200, min(6000, int(bins or 2400)))

    if len(samples) == 0:
        peaks = [0.0] * n_bins
    else:
        # Calcular envolvente de pico absoluto por bloque para renderizado nítido
        actual_bins = min(n_bins, len(samples))
        edges = np.linspace(0, len(samples), actual_bins + 1, dtype=np.int64)
        abs_s = np.abs(samples)
        # np.maximum.reduceat calcula todos los picos en C en milisegundos
        starts = edges[:-1]
        valid = starts < len(abs_s)
        starts = starts[valid]
        raw_peaks = np.maximum.reduceat(abs_s, starts)
        max_val = float(raw_peaks.max()) if len(raw_peaks) > 0 else 1.0
        if max_val > 1e-6:
            raw_peaks = np.clip(raw_peaks / max_val, 0.0, 1.0)
        peaks = [round(float(x), 3) for x in raw_peaks]

    result = {
        "status": "success",
        "duration": round(duration, 3),
        "peaks": peaks,
    }
    if len(waveform_cache) > 12:
        waveform_cache.clear()
    waveform_cache[cache_key] = result
    return result


@app.post("/media/waveform")
async def get_media_waveform(req: WaveformRequest):
    if not req.file_path or not os.path.exists(req.file_path):
        raise HTTPException(status_code=404, detail="Archivo multimedia no encontrado.")
    loop = asyncio.get_running_loop()
    return await loop.run_in_executor(None, _compute_waveform_peaks, req.file_path, req.track_index, req.bins)


@app.post("/subtitles/import")
def import_subtitles_endpoint(req: SubtitleImportRequest):
    if not req.file_path or not os.path.exists(req.file_path):
        raise HTTPException(status_code=404, detail="Archivo de subtítulos no encontrado.")
    try:
        with open(req.file_path, "r", encoding="utf-8", errors="replace") as f:
            raw = f.read()
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Error leyendo archivo de subtítulos: {e}")

    cues = _parse_subtitle_file_content(raw)
    if not cues:
        raise HTTPException(status_code=400, detail="No se detectaron bloques de subtítulos válidos (.srt / .vtt).")

    full_text = _cues_to_full_text(cues, include_timestamps=False)
    session_state["subtitles"] = cues
    session_state["transcription_text"] = full_text
    session_state["subtitles_auto_modified_after_export"] = False
    if not session_state.get("media_path"):
        session_state["source_dir"] = os.path.dirname(os.path.abspath(req.file_path))
    if not session_state.get("base_name"):
        session_state["base_name"] = _sanitize_filename(Path(req.file_path).stem)
    save_session_state()

    return {
        "status": "success",
        "filename": os.path.basename(req.file_path),
        "source_dir": session_state.get("source_dir", ""),
        "cues": cues,
        "text": full_text,
    }


@app.post("/subtitles/export")
def export_subtitles_endpoint(req: SubtitleExportRequest):
    fmt = (req.format or "srt").strip().lower()
    if fmt not in ("srt", "vtt"):
        raise HTTPException(status_code=400, detail="Formato no soportado. Usa 'srt' o 'vtt'.")
    if not req.cues:
        raise HTTPException(status_code=400, detail="No hay subtítulos para exportar.")

    work_dir = _resolve_output_dir()
    os.makedirs(work_dir, exist_ok=True)

    if req.target_path and req.target_path.strip():
        dest = req.target_path.strip()
        if not dest.lower().endswith(f".{fmt}"):
            dest += f".{fmt}"
    else:
        bn = _resolve_base_name(req.base_name)
        dest = os.path.join(work_dir, f"{bn}.{fmt}")

    os.makedirs(os.path.dirname(os.path.abspath(dest)), exist_ok=True)
    content = _serialize_cues_srt(req.cues) if fmt == "srt" else _serialize_cues_vtt(req.cues)
    with open(dest, "w", encoding="utf-8") as f:
        f.write(content)

    session_state["subtitles"] = req.cues
    session_state["subtitles_auto_modified_after_export"] = False
    if fmt == "srt":
        session_state["exported_srt_path"] = dest
    else:
        session_state["exported_vtt_path"] = dest
    save_session_state()
    return {"status": "success", "file_path": dest, "format": fmt}


@app.post("/subtitles/to-text")
def subtitles_to_text_endpoint(req: SubtitlesToTextRequest):
    text = _cues_to_full_text(req.cues, include_timestamps=req.include_timestamps)
    return {"status": "success", "text": text}


@app.post("/transcribe")
async def transcribe_media(req: TranscribeRequest):
    transcription_cancel_event.clear()
    if not req.file_path or not os.path.exists(req.file_path):
        raise HTTPException(status_code=404, detail="El archivo multimedia no existe.")

    transcribe_file = req.file_path
    stream_idx = req.track_index
    if req.track_index is not None:
        cached = probe_cache_tracks.get(req.file_path, {}).get(req.track_index)
        if cached and os.path.exists(cached):
            transcribe_file = cached
            stream_idx = None

    cfg_snapshot = dict(config)
    lang = req.language if req.language is not None else cfg_snapshot.get("whisper_language", "es")
    include_ts = (
        req.include_timestamps
        if req.include_timestamps is not None
        else bool(cfg_snapshot.get("whisper_include_timestamps", False))
    )

    loop = asyncio.get_running_loop()

    def _emit_progress(pct: float) -> None:
        asyncio.run_coroutine_threadsafe(
            broadcast_ws({"type": "transcription_progress", "progress": float(pct)}),
            loop,
        )

    def _run_pipeline():
        audio_16k = load_audio_16k_for_whisper(
            transcribe_file,
            channel=req.channel or "stereo",
            apply_highpass=bool(cfg_snapshot.get("whisper_highpass", True)),
            audio_stream_index=stream_idx,
        )
        if transcription_cancel_event.is_set():
            return [], {}
        return transcribe_audio_with_whisper(
            audio_16k=audio_16k,
            language=lang,
            config=cfg_snapshot,
            progress_callback=_emit_progress,
            cancel_event=transcription_cancel_event,
        )

    try:
        segments, meta = await loop.run_in_executor(None, _run_pipeline)
        if transcription_cancel_event.is_set():
            return {"status": "cancelled", "message": "Transcripción cancelada.", "text": "", "cues": []}

        words = extract_word_tokens_from_segments(segments)
        cues_obj, _running_text = build_subtitles_and_running_text(
            words,
            strict_lowercase=bool(cfg_snapshot.get("whisper_strict_lowercase", False)),
            replacements=cfg_snapshot.get("whisper_replacements") or [],
        )
        serialized_cues: List[Dict[str, Any]] = []
        for idx, cue in enumerate(cues_obj, start=1):
            cue_text = "\n".join(cue.lines).strip()
            if cue_text:
                serialized_cues.append(
                    {
                        "id": f"cue-{idx}-{uuid.uuid4().hex[:6]}",
                        "start": round(float(cue.start), 3),
                        "end": round(float(cue.end), 3),
                        "text": cue_text,
                    }
                )
        # Fallback si no hubo tokens por palabra pero sí segmentos
        if not serialized_cues and segments:
            for idx, seg in enumerate(segments, start=1):
                st_txt = (getattr(seg, "text", "") or "").strip()
                if st_txt:
                    serialized_cues.append(
                        {
                            "id": f"cue-{idx}-{uuid.uuid4().hex[:6]}",
                            "start": round(float(getattr(seg, "start", 0.0)), 3),
                            "end": round(float(getattr(seg, "end", 0.0)), 3),
                            "text": st_txt,
                        }
                    )

        final_text = _cues_to_full_text(serialized_cues, include_timestamps=include_ts)

        session_state["media_path"] = req.file_path
        session_state["source_dir"] = os.path.dirname(os.path.abspath(req.file_path))
        session_state["track_index"] = req.track_index
        session_state["subtitles"] = serialized_cues
        session_state["transcription_text"] = final_text
        session_state["subtitles_auto_modified_after_export"] = False
        if not session_state.get("base_name"):
            session_state["base_name"] = _sanitize_filename(Path(req.file_path).stem)
        save_session_state()

        return {
            "status": "success",
            "cues": serialized_cues,
            "text": final_text,
            "model_used": meta.get("model_used", ""),
            "device_used": meta.get("device_used", ""),
            "language": meta.get("language", lang),
            "duration": meta.get("duration", 0.0),
        }
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"Error en transcripción Whisper: {exc}")


# --- RESUMEN IA CON PROMPT EDITABLE (MULTI-PROVEEDOR) ---

def _get_provider_settings(provider_id: str) -> Dict[str, str]:
    pid = (provider_id or config.get("ai_provider") or "gemini").lower().strip()
    meta = AI_PROVIDER_CATALOG.get(pid)
    if not meta:
        raise HTTPException(status_code=400, detail=f"Proveedor IA desconocido: {pid}")
    provs = config.get("ai_providers") or {}
    saved = provs.get(pid) if isinstance(provs, dict) else {}
    saved = saved if isinstance(saved, dict) else {}
    return {
        "id": pid,
        "label": meta["label"],
        "protocol": meta["protocol"],
        "endpoint": (saved.get("endpoint") or meta["default_endpoint"] or "").strip().rstrip("/"),
        "api_key": (saved.get("api_key") or "").strip(),
        "model": (saved.get("model") or meta["default_model"] or "").strip(),
        "api_version": (saved.get("api_version") or meta["default_api_version"] or "").strip(),
    }


def _resolve_openai_chat_url(endpoint: str) -> str:
    ep = (endpoint or "").strip().rstrip("/")
    if ep.endswith("/chat/completions"):
        return ep
    # GitHub Models / Azure AI Foundry endpoints like https://models.inference.ai.azure.com or .../v1
    if ep.endswith("/v1") or ep.endswith("/models") or "models.inference.ai.azure.com" in ep or "models.github.ai" in ep:
        return f"{ep}/chat/completions"
    return f"{ep}/v1/chat/completions"


def _resolve_azure_chat_url(endpoint: str, deployment: str, api_version: str) -> str:
    ep = (endpoint or "").strip().rstrip("/")
    if "/chat/completions" in ep:
        return ep
    if "/openai/deployments/" in ep:
        ver = api_version or "2024-10-21"
        return f"{ep}/chat/completions?api-version={ver}"
    # Azure AI Foundry serverless /models or /v1 style
    if ep.endswith("/models") or ep.endswith("/v1") or ".services.ai.azure.com" in ep:
        return f"{ep}/chat/completions"
    # Classic Microsoft Azure OpenAI resource URL: https://<resource>.openai.azure.com
    ver = api_version or "2024-10-21"
    return f"{ep}/openai/deployments/{deployment}/chat/completions?api-version={ver}"


def _test_ai_provider_internal(
    provider: str,
    endpoint: str = "",
    api_key: str = "",
    model: str = "",
    api_version: str = "",
) -> Dict[str, Any]:
    pid = (provider or "gemini").lower().strip()
    meta = AI_PROVIDER_CATALOG.get(pid)
    if not meta:
        raise HTTPException(status_code=400, detail=f"Proveedor IA desconocido: {pid}")

    ep = (endpoint or meta["default_endpoint"] or "").strip().rstrip("/")
    key = (api_key or "").strip()
    mdl = (model or meta["default_model"] or "").strip()
    ver = (api_version or meta["default_api_version"] or "").strip()
    protocol = meta["protocol"]

    if protocol == "gemini":
        if not key:
            return {"status": "error", "connected": False, "models": [], "message": "Introduce una API Key de Gemini."}
        try:
            import google.generativeai as genai

            genai.configure(api_key=key, transport="rest")
            models_list = []
            for m in genai.list_models():
                methods = getattr(m, "supported_generation_methods", []) or []
                if "generateContent" in methods:
                    name = str(getattr(m, "name", "")).replace("models/", "")
                    if name:
                        models_list.append(name)
            unique_models = sorted(list(set(models_list)))
            # Priorizar los modelos Gemini más recientes / recomendados al principio de la lista
            def _gemini_sort_key(name: str):
                low = name.lower()
                if low == "gemini-3.5-flash-lite":
                    return (0, low)
                if low == "gemini-3.5-flash":
                    return (1, low)
                if low.startswith("gemini-3"):
                    return (2, low)
                if low.startswith("gemini-2.5"):
                    return (3, low)
                if low.startswith("gemini-"):
                    return (4, low)
                return (5, low)

            ordered_models = sorted(unique_models, key=_gemini_sort_key)
            return {
                "status": "success",
                "connected": True,
                "models": ordered_models or meta["suggested_models"],
                "message": f"Conexión exitosa con Google Gemini ({len(ordered_models)} modelos disponibles).",
            }
        except Exception as ex:
            return {"status": "error", "connected": False, "models": [], "message": f"Error conectando con Gemini: {ex}"}

    if protocol == "anthropic":
        if not key:
            return {"status": "error", "connected": False, "models": [], "message": "Introduce tu API Key de Anthropic (Claude)."}
        base = ep or "https://api.anthropic.com/v1"
        headers = {
            "x-api-key": key,
            "anthropic-version": ver or "2023-06-01",
            "Content-Type": "application/json",
        }
        try:
            r = requests.get(f"{base}/models", headers=headers, timeout=10)
            if r.status_code == 200:
                raw = r.json().get("data", [])
                models_list = [str(m.get("id")) for m in raw if isinstance(m, dict) and m.get("id")]
                return {
                    "status": "success",
                    "connected": True,
                    "models": sorted(list(set(models_list))) or meta["suggested_models"],
                    "message": f"Conexión exitosa con Anthropic Claude ({len(models_list)} modelos).",
                }
            return {
                "status": "error",
                "connected": False,
                "models": meta["suggested_models"],
                "message": f"Anthropic devolvió HTTP {r.status_code}: {r.text[:160]}",
            }
        except Exception as ex:
            return {"status": "error", "connected": False, "models": meta["suggested_models"], "message": f"Error conectando con Anthropic: {ex}"}

    if protocol == "azure_openai":
        if not ep:
            return {"status": "error", "connected": False, "models": [], "message": "Introduce el Endpoint de Microsoft Azure OpenAI / Foundry."}
        if not key:
            return {"status": "error", "connected": False, "models": [], "message": "Introduce la API Key de Microsoft Azure."}
        if not mdl:
            return {"status": "error", "connected": False, "models": [], "message": "Introduce el nombre del Deployment / Modelo en Azure."}
        chat_url = _resolve_azure_chat_url(ep, mdl, ver)
        headers = {"Content-Type": "application/json", "api-key": key}
        if ".services.ai.azure.com" in ep:
            headers["Authorization"] = f"Bearer {key}"
        payload = {
            "model": mdl,
            "messages": [{"role": "user", "content": "Responde solo OK"}],
            "max_tokens": 5,
        }
        try:
            r = requests.post(chat_url, headers=headers, json=payload, timeout=15)
            if r.status_code == 200:
                return {
                    "status": "success",
                    "connected": True,
                    "models": meta["suggested_models"],
                    "message": f"Conexión exitosa con Microsoft Azure ({mdl}).",
                }
            return {
                "status": "error",
                "connected": False,
                "models": meta["suggested_models"],
                "message": f"Azure devolvió HTTP {r.status_code}: {r.text[:200]}",
            }
        except Exception as ex:
            return {"status": "error", "connected": False, "models": meta["suggested_models"], "message": f"Error conectando con Azure: {ex}"}

    # Protocolo OpenAI-compatible (GitHub Models, OpenAI, Groq, DeepSeek, Mistral, OpenRouter, Ollama, OmniRoute)
    if not ep:
        return {"status": "error", "connected": False, "models": [], "message": f"La URL del endpoint para {meta['label']} no puede estar vacía."}
    if meta["requires_key"] and not key:
        return {"status": "error", "connected": False, "models": [], "message": f"Introduce la API Key para {meta['label']}."}

    headers = {"Content-Type": "application/json"}
    if key:
        headers["Authorization"] = f"Bearer {key}"
    if pid == "openrouter":
        headers["HTTP-Referer"] = "https://localhost/transcriptor-resumen"
        headers["X-Title"] = "Transcriptor y Resumen IA"

    test_urls = [f"{ep}/models"]
    if not ep.endswith("/v1") and "models.inference.ai.azure.com" not in ep and "models.github.ai" not in ep:
        test_urls.append(f"{ep}/v1/models")

    models_list: List[str] = []
    errors: List[str] = []
    for url in test_urls:
        try:
            resp = requests.get(url, headers=headers, timeout=8)
            if resp.status_code == 200:
                data = resp.json()
                raw = data.get("data", []) if isinstance(data, dict) else (data if isinstance(data, list) else [])
                for m in raw:
                    if isinstance(m, dict) and ("id" in m or "name" in m):
                        models_list.append(str(m.get("id") or m.get("name")))
                    elif isinstance(m, str):
                        models_list.append(m)
                return {
                    "status": "success",
                    "connected": True,
                    "endpoint": url.rsplit("/models", 1)[0],
                    "models": sorted(list(set(models_list))) or meta["suggested_models"],
                    "message": f"Conexión exitosa con {meta['short_label']} ({len(models_list)} modelos detectados).",
                }
            errors.append(f"HTTP {resp.status_code}: {resp.text[:140]}")
        except Exception as ex:
            errors.append(str(ex))

    # Fallback: algunos endpoints (ej. GitHub Models) no exponen GET /models pero sí POST /chat/completions
    if mdl:
        try:
            chat_url = _resolve_openai_chat_url(ep)
            r_chat = requests.post(
                chat_url,
                headers=headers,
                json={"model": mdl, "messages": [{"role": "user", "content": "OK"}], "max_tokens": 5},
                timeout=12,
            )
            if r_chat.status_code == 200:
                return {
                    "status": "success",
                    "connected": True,
                    "endpoint": ep,
                    "models": meta["suggested_models"],
                    "message": f"Conexión exitosa con {meta['short_label']} (modelo '{mdl}' verificado).",
                }
            errors.append(f"Chat HTTP {r_chat.status_code}: {r_chat.text[:140]}")
        except Exception as ex:
            errors.append(str(ex))

    return {
        "status": "error",
        "connected": False,
        "models": meta["suggested_models"],
        "message": f"No se pudo conectar con {meta['short_label']}: {' | '.join(errors)}",
    }


@app.post("/api/ai/test")
def test_ai_provider_endpoint(req: AIProviderTestRequest):
    return _test_ai_provider_internal(
        provider=req.provider,
        endpoint=req.endpoint or "",
        api_key=req.api_key or "",
        model=req.model or "",
        api_version=req.api_version or "",
    )


@app.post("/api/omniroute/test")
def test_omniroute_connection(req: OmniRouteTestRequest):
    return _test_ai_provider_internal(
        provider="omniroute",
        endpoint=req.endpoint,
        api_key=req.api_key or "",
        model=req.model or "",
    )


def _build_full_prompt(instructions: str, transcript_text: str) -> str:
    instr = (instructions or "").strip()
    txt = (transcript_text or "").strip()
    if "{{transcripcion}}" in instr:
        return instr.replace("{{transcripcion}}", txt)
    if "{{texto}}" in instr:
        return instr.replace("{{texto}}", txt)
    return f'{instr}\n\nTexto de transcripción:\n"""\n{txt}\n"""'


def query_ai_completion(prompt: str, provider: Optional[str] = None, temperature: float = 0.2) -> Dict[str, Any]:
    s = _get_provider_settings(provider or config.get("ai_provider", "gemini"))
    pid = s["id"]
    protocol = s["protocol"]
    label = s["label"]
    endpoint = s["endpoint"]
    api_key = s["api_key"]
    model = s["model"]
    api_version = s["api_version"]

    if protocol == "gemini":
        if not api_key:
            raise HTTPException(
                status_code=400,
                detail="API Key de Gemini no configurada. Configúrala en Ajustes o importa desde Notas_Tags.",
            )
        model_name = model or "gemini-3.5-flash-lite"
        try:
            import google.generativeai as genai

            genai.configure(api_key=api_key, transport="rest")
            gmodel = genai.GenerativeModel(model_name)
            response = gmodel.generate_content(
                prompt,
                generation_config=genai.types.GenerationConfig(temperature=temperature),
            )
            tokens = 0
            if hasattr(response, "usage_metadata") and response.usage_metadata:
                tokens = getattr(response.usage_metadata, "total_token_count", 0) or 0
            return {
                "status": "success",
                "text": (response.text or "").strip(),
                "tokens": tokens,
                "provider": pid,
                "provider_label": AI_PROVIDER_CATALOG[pid]["short_label"],
                "model": model_name,
            }
        except Exception as ex:
            err_str = str(ex)
            if "no longer available" in err_str.lower() or "404" in err_str:
                err_str = (
                    f"{err_str} — Consejo: abre Ajustes y cambia el Modelo Gemini "
                    f"(por ejemplo a 'gemini-3.5-flash-lite')."
                )
            raise HTTPException(status_code=500, detail=f"Error en Google Gemini: {err_str}")

    if protocol == "anthropic":
        if not api_key:
            raise HTTPException(status_code=400, detail="API Key de Anthropic (Claude) no configurada en Ajustes.")
        base = endpoint or "https://api.anthropic.com/v1"
        model_name = model or "claude-sonnet-4-20250514"
        headers = {
            "x-api-key": api_key,
            "anthropic-version": api_version or "2023-06-01",
            "Content-Type": "application/json",
        }
        payload = {
            "model": model_name,
            "max_tokens": 4096,
            "temperature": temperature,
            "messages": [{"role": "user", "content": prompt}],
        }
        try:
            resp = requests.post(f"{base}/messages", headers=headers, json=payload, timeout=120)
            if resp.status_code != 200:
                raise HTTPException(status_code=502, detail=f"Anthropic devolvió HTTP {resp.status_code}: {resp.text[:250]}")
            data = resp.json()
            parts = [b.get("text", "") for b in data.get("content", []) if isinstance(b, dict) and b.get("type") == "text"]
            usage = data.get("usage") or {}
            tokens = int(usage.get("input_tokens", 0) or 0) + int(usage.get("output_tokens", 0) or 0)
            return {
                "status": "success",
                "text": "\n".join(parts).strip(),
                "tokens": tokens,
                "provider": pid,
                "provider_label": AI_PROVIDER_CATALOG[pid]["short_label"],
                "model": model_name,
            }
        except HTTPException:
            raise
        except Exception as ex:
            raise HTTPException(status_code=502, detail=f"Error conectando con Anthropic: {ex}")

    if protocol == "azure_openai":
        if not endpoint:
            raise HTTPException(status_code=400, detail="Endpoint de Microsoft Azure OpenAI no configurado en Ajustes.")
        if not api_key:
            raise HTTPException(status_code=400, detail="API Key de Microsoft Azure no configurada en Ajustes.")
        if not model:
            raise HTTPException(status_code=400, detail="Nombre del Deployment / Modelo de Azure no configurado en Ajustes.")

        chat_url = _resolve_azure_chat_url(endpoint, model, api_version)
        headers = {"Content-Type": "application/json", "api-key": api_key}
        if ".services.ai.azure.com" in endpoint:
            headers["Authorization"] = f"Bearer {api_key}"
        payload = {
            "model": model,
            "messages": [{"role": "user", "content": prompt}],
            "temperature": temperature,
        }
        try:
            resp = requests.post(chat_url, headers=headers, json=payload, timeout=120)
            if resp.status_code != 200:
                raise HTTPException(status_code=502, detail=f"Microsoft Azure devolvió HTTP {resp.status_code}: {resp.text[:250]}")
            data = resp.json()
            choices = data.get("choices", [])
            if not choices:
                raise HTTPException(status_code=502, detail="Microsoft Azure no devolvió respuesta.")
            text_out = (choices[0].get("message", {}).get("content", "") or "").strip()
            tokens = data.get("usage", {}).get("total_tokens", 0)
            return {
                "status": "success",
                "text": text_out,
                "tokens": tokens,
                "provider": pid,
                "provider_label": AI_PROVIDER_CATALOG[pid]["short_label"],
                "model": model,
            }
        except HTTPException:
            raise
        except Exception as ex:
            raise HTTPException(status_code=502, detail=f"Error conectando con Microsoft Azure ({endpoint}): {ex}")

    # OpenAI-compatible (Microsoft GitHub Models, OpenAI, Groq, DeepSeek, Mistral, OpenRouter, Ollama, OmniRoute)
    meta = AI_PROVIDER_CATALOG[pid]
    if not endpoint:
        raise HTTPException(status_code=400, detail=f"Endpoint de {label} no configurado en Ajustes.")
    if meta["requires_key"] and not api_key:
        raise HTTPException(status_code=400, detail=f"API Key de {label} no configurada en Ajustes.")

    headers = {"Content-Type": "application/json"}
    if api_key:
        headers["Authorization"] = f"Bearer {api_key}"
    if pid == "openrouter":
        headers["HTTP-Referer"] = "https://localhost/transcriptor-resumen"
        headers["X-Title"] = "Transcriptor y Resumen IA"

    if not model:
        try:
            m_url = f"{endpoint}/models" if endpoint.endswith("/v1") else f"{endpoint}/v1/models"
            r = requests.get(m_url, headers=headers, timeout=5)
            if r.status_code == 200:
                m_data = r.json()
                raw = m_data.get("data", []) if isinstance(m_data, dict) else m_data
                if isinstance(raw, list) and raw:
                    first = raw[0]
                    model = first.get("id", str(first)) if isinstance(first, dict) else str(first)
        except Exception:
            pass

    if not model:
        raise HTTPException(status_code=502, detail=f"No hay ningún modelo configurado en Ajustes > {label}.")

    chat_url = _resolve_openai_chat_url(endpoint)
    payload = {
        "model": model,
        "messages": [{"role": "user", "content": prompt}],
        "temperature": temperature,
    }
    try:
        resp = requests.post(chat_url, headers=headers, json=payload, timeout=120)
        if resp.status_code != 200:
            raise HTTPException(
                status_code=502,
                detail=f"{meta['short_label']} devolvió HTTP {resp.status_code}: {resp.text[:250]}",
            )
        data = resp.json()
        choices = data.get("choices", [])
        if not choices:
            raise HTTPException(status_code=502, detail=f"{meta['short_label']} no devolvió respuesta.")
        text_out = (choices[0].get("message", {}).get("content", "") or "").strip()
        tokens = data.get("usage", {}).get("total_tokens", 0)
        return {
            "status": "success",
            "text": text_out,
            "tokens": tokens,
            "provider": pid,
            "provider_label": meta["short_label"],
            "model": model,
        }
    except HTTPException:
        raise
    except Exception as ex:
        raise HTTPException(status_code=502, detail=f"Error conectando con {meta['short_label']} ({endpoint}): {ex}")


@app.post("/ai/summarize")
async def summarize_transcript(req: SummarizeRequest):
    if not (req.text or "").strip():
        raise HTTPException(status_code=400, detail="No hay texto de transcripción para resumir.")
    if not (req.prompt_instructions or "").strip():
        raise HTTPException(status_code=400, detail="Las instrucciones del prompt están vacías.")

    temp = float(req.temperature if req.temperature is not None else config.get("ai_temperature", 0.2))
    full_prompt = _build_full_prompt(req.prompt_instructions, req.text)

    # Persistir prompt y transcripción antes de llamar a la IA
    session_state["current_prompt_text"] = req.prompt_instructions
    session_state["transcription_text"] = req.text
    save_session_state()

    loop = asyncio.get_running_loop()
    result = await loop.run_in_executor(None, query_ai_completion, full_prompt, req.provider, temp)

    session_state["summary_text"] = result.get("text", "")
    save_session_state()
    return result


# --- EXPORTACIONES: MP3, TRANSCRIPCIÓN TXT, RESUMEN TXT ---

def _export_media_to_mp3(source_path: str, dest_path: str, track_index: Optional[int] = None) -> str:
    if not source_path or not os.path.exists(source_path):
        raise HTTPException(status_code=404, detail="El archivo fuente de audio/vídeo no existe.")

    os.makedirs(os.path.dirname(os.path.abspath(dest_path)), exist_ok=True)
    src_abs = os.path.abspath(source_path)
    dst_abs = os.path.abspath(dest_path)

    # Si ya es MP3 y no requiere seleccionar pista distinta, copiar (o reutilizar si es la misma ruta)
    if src_abs.lower() == dst_abs.lower():
        return dst_abs
    if src_abs.lower().endswith(".mp3") and track_index is None:
        shutil.copy2(src_abs, dst_abs)
        return dst_abs

    ffmpeg = _get_ffmpeg()
    si = _win_startupinfo()
    cmd = [ffmpeg, "-y", "-i", src_abs, "-vn", "-sn"]
    if track_index is not None:
        cmd.extend(["-map", f"0:a:{int(track_index)}"])
    cmd.extend(["-codec:a", "libmp3lame", "-qscale:a", "2", dst_abs])

    res = subprocess.run(cmd, startupinfo=si, capture_output=True, text=True)
    if res.returncode != 0 or not os.path.exists(dst_abs):
        raise HTTPException(status_code=500, detail=f"Error exportando a MP3 con FFmpeg: {res.stderr[-300:]}")
    return dst_abs


@app.post("/export/mp3")
async def export_mp3_endpoint(req: ExportMp3Request):
    work_dir = _resolve_output_dir(req.source_path)
    os.makedirs(work_dir, exist_ok=True)

    if req.target_path and req.target_path.strip():
        dest = req.target_path.strip()
        if not dest.lower().endswith(".mp3"):
            dest += ".mp3"
    else:
        bn = _resolve_base_name(req.base_name)
        dest = os.path.join(work_dir, f"{bn}.mp3")

    loop = asyncio.get_running_loop()
    out_path = await loop.run_in_executor(None, _export_media_to_mp3, req.source_path, dest, req.track_index)
    session_state["exported_mp3_path"] = out_path
    save_session_state()
    return {"status": "success", "file_path": out_path}


@app.post("/export/txt")
def export_txt_endpoint(req: ExportTxtRequest):
    if req.kind not in ("transcription", "summary"):
        raise HTTPException(status_code=400, detail="Tipo de exportación TXT inválido.")
    work_dir = _resolve_output_dir()
    os.makedirs(work_dir, exist_ok=True)

    if req.target_path and req.target_path.strip():
        dest = req.target_path.strip()
        if not dest.lower().endswith(".txt"):
            dest += ".txt"
    else:
        bn = _resolve_base_name(req.base_name)
        suffix = "transcripcion" if req.kind == "transcription" else "resumen"
        dest = os.path.join(work_dir, f"{bn}_{suffix}.txt")

    os.makedirs(os.path.dirname(os.path.abspath(dest)), exist_ok=True)
    with open(dest, "w", encoding="utf-8") as f:
        f.write(req.text or "")

    if req.kind == "transcription":
        session_state["exported_transcript_path"] = dest
        session_state["transcription_text"] = req.text or ""
    else:
        session_state["exported_summary_path"] = dest
        session_state["summary_text"] = req.text or ""
    save_session_state()
    return {"status": "success", "file_path": dest}


@app.post("/export/all")
async def export_all_endpoint(req: ExportAllRequest):
    media_path = (req.media_path or session_state.get("media_path") or "").strip()
    work_dir = _resolve_output_dir(media_path or None)
    os.makedirs(work_dir, exist_ok=True)
    bn = _resolve_base_name(req.base_name)
    session_state["base_name"] = bn

    exported: Dict[str, Optional[str]] = {
        "mp3": None,
        "transcription": None,
        "summary": None,
    }

    if media_path and os.path.exists(media_path):
        mp3_dest = os.path.join(work_dir, f"{bn}.mp3")
        loop = asyncio.get_running_loop()
        out_mp3 = await loop.run_in_executor(None, _export_media_to_mp3, media_path, mp3_dest, req.track_index)
        exported["mp3"] = out_mp3
        session_state["exported_mp3_path"] = out_mp3

    if (req.transcription_text or "").strip():
        tr_dest = os.path.join(work_dir, f"{bn}_transcripcion.txt")
        with open(tr_dest, "w", encoding="utf-8") as f:
            f.write(req.transcription_text)
        exported["transcription"] = tr_dest
        session_state["exported_transcript_path"] = tr_dest
        session_state["transcription_text"] = req.transcription_text

    if (req.summary_text or "").strip():
        sum_dest = os.path.join(work_dir, f"{bn}_resumen.txt")
        with open(sum_dest, "w", encoding="utf-8") as f:
            f.write(req.summary_text)
        exported["summary"] = sum_dest
        session_state["exported_summary_path"] = sum_dest
        session_state["summary_text"] = req.summary_text

    save_session_state()
    return {"status": "success", "work_dir": work_dir, "base_name": bn, "exported": exported}


if __name__ == "__main__":
    import uvicorn

    port = int(os.environ.get("BACKEND_PORT", "8005"))
    uvicorn.run(app, host="127.0.0.1", port=port)
