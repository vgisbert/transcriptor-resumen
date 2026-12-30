# Transcriptor y Resumen IA

Aplicación de escritorio (Electron + FastAPI + Faster-Whisper) derivada de la base técnica de `Notas_Tags`, simplificada y enfocada exclusivamente en:

1. **Capturar audio en vivo desde streaming / entradas del PC** (WASAPI Loopback del sistema y micrófonos, con mezclador, vúmetros y pregrabación) o **cargar archivos locales de vídeo o audio** (incluyendo vídeos multipista).
2. **Transcribir localmente con Faster-Whisper** (usando GPU CUDA si está disponible o CPU `int8`, detectando y reutilizando automáticamente modelos locales existentes en el PC, en cachés de HuggingFace/Whisper o en `D:\Modelos\whisper`).
3. **Resumir con IA usando instrucciones (Prompts) completamente editables y persistentes** (con gestión de plantillas/presets guardables y soporte para **11 proveedores de IA**: Google Gemini, Microsoft Azure OpenAI / AI Foundry, Microsoft GitHub Models, OpenAI, Anthropic Claude, Groq, DeepSeek, Mistral AI, OpenRouter, Ollama Local y OmniRoute / OpenAI-compatible).
4. **Generar exclusivamente las 3 salidas útiles**, sin bases de datos, sin tags ni metadatos innecesarios:
   - Audio en **`.mp3`**
   - Transcripción en **`.txt`**
   - Resumen IA en **`.txt`**

---

## Estructura del proyecto

```text
Transcriptor-Resumen/
├── backend/
│   ├── .venv/                # Entorno virtual aislado Python 3.12 (generado por el instalador/lanzador)
│   ├── main.py               # API FastAPI, WebSocket VU/progreso, IA y persistencia JSON
│   ├── recorder.py           # Grabador WASAPI Loopback (predet. Windows) + micrófonos, buffer 15s y MP3
│   ├── whisper_pipeline.py   # Pipeline Faster-Whisper con descubrimiento inteligente de modelos locales
│   ├── check_gpu.py          # Detección de GPU CUDA
│   ├── verificar_entorno.py  # Verificador completo de entorno, PATH, audio y modelos
│   └── requirements.txt      # Dependencias selladas con versiones exactas (==)
├── frontend/
│   ├── main.js               # Proceso principal Electron (diálogos nativos, icono, apagado limpio)
│   ├── preload.js            # Puente IPC seguro (contextIsolation + getPathForFile)
│   ├── index.html            # Interfaz de 4 pestañas (Captura, Subtítulos, Texto Completo, Prompt + IA)
│   ├── styles.css            # Tema oscuro/claro offline sin dependencias CDN
│   ├── app.js                # Lógica UI, onda Canvas, sincronización bidireccional, hints y WebSocket
│   ├── package.json
│   ├── pnpm-workspace.yaml
│   └── pnpm-lock.yaml
├── assets/                   # Icono de la aplicación (icon.png / icon.ico)
├── Capturas/                 # Capturas de pantalla mostradas en README.md
├── salidas/                  # Carpeta por defecto para grabaciones .mp3
├── .gitattributes            # Fuerza saltos CRLF en .bat/.cmd/.ps1 para Git y ZIPs de GitHub
├── arrancar.bat              # Lanzador autoconfigurable (puerto 8005)
├── instalar_en_win10.bat     # Instalador completo para Windows 10 limpio (con log instalacion_win10.log)
├── verificar_entorno.bat     # Diagnóstico rápido del entorno y requisitos
├── revisar_e_instalar_dependencias.bat # Comprueba, descarga e instala dependencias
├── crear_acceso_directo.bat  # Crea el acceso directo con icono propio
├── preparar_exportacion_win10.py # Genera la carpeta limpia exportable para Windows 10
├── backup.py                 # Copia de seguridad usando _shared/backup_common.py
├── README.md                 # Guía rápida con capturas de pantalla
├── LEEME_WINDOWS10.txt       # Instrucciones detalladas para Windows 10 limpio
└── DOCUMENTACION.md
```

---

## Arranque rápido

Haz doble clic en **`arrancar.bat`**.

El lanzador realiza automáticamente:
1. Comprueba y crea (si no existe) el entorno aislado `backend\.venv` con `uv` (Python 3.12, caché en `D:\Caches\uv` si el proyecto está en `D:`) o *fallback* automático con `python -m venv` (incluyendo reintento en dos pasos `--without-pip` + `ensurepip` si hay bloqueos de OneDrive/antivirus).
2. Valida e instala las dependencias selladas de `backend\requirements.txt` (omitiendo librerías `nvidia-*` si el PC no tiene GPU NVIDIA, con *fallback* automático `uv` → `pip`).
3. Comprueba e instala Electron en `frontend\node_modules` usando `pnpm` o `npm`.
4. Detecta GPU CUDA para acelerar Faster-Whisper.
5. Arranca el backend en `http://127.0.0.1:8005` (puerto independiente de `Notas_Tags`) y abre la ventana de Electron.

---

## Flujo de uso (4 páginas / pestañas)

1. **Pestaña 1 — Captura Streaming / Fuente**:
   - **Valores por defecto al iniciar una nueva sesión (o en arranque limpio)**:
     - **Pregrabación activada a `15` segundos** (buffer circular previo real de 15 s).
     - **Dispositivo de audio del PC predeterminado en Windows** (`WASAPI Loopback`, destacado en primer lugar con la etiqueta **`Predet.`**) **activado automáticamente**.
   - **Captura en Streaming / PC**: graba el audio del PC (navegador, YouTube, Teams, Zoom...) y/o tu micrófono ajustando el mezclador, los vúmetros y la pregrabación, y pulsa **Grabar Streaming / PC**. Al detener, se guarda automáticamente como `.mp3`.
   - **Vídeo / Audio local**: arrastra y suelta o abre un vídeo (`.mp4`, `.mkv`, `.mov`, etc.) o audio (`.mp3`, `.wav`, `.m4a`, etc.), con soporte multipista y exportación directa a `.mp3`.
2. **Pestaña 2 — Transcripción y Subtítulos (estilo *Laboratorio de transcripciones*)**:
   - Transcribe con Whisper y visualiza la **forma de onda interactiva del audio** (clic/arrastre para saltar con aguja roja en tiempo real, rueda para zoom, clic derecho/Shift para desplazar y mini-vídeo opcional).
   - **Tabla de subtítulos sincronizada y editable** (`#`, `Inicio`, `Fin`, `Dur.`, `Texto`, acciones `▶`, `+`, `⛓ Unir`, `✕`) con resaltado de la fila activa y *Auto-scroll*.
   - **Sincronización bidireccional de reproducción y edición**:
     - Al hacer clic en un subtítulo mientras se reproduce, **se pausa automáticamente** y la aguja de la onda salta a su inicio para corregir con comodidad.
     - Al pulsar **`ESC`** (estés o no editando un subtítulo), sale del modo edición y reanuda/pausa la reproducción siguiendo automáticamente los subtítulos.
     - Otros atajos: `Alt+↑` / `Alt+↓` (subtítulo anterior/siguiente), `Ctrl+F` / `Ctrl+H` (**Buscar y Sustituir** centrado en pantalla sin perder foco), `Ctrl+Z` / `Ctrl+Y` (**Deshacer / Rehacer**).
   - **Importación y exportación opcional a `.srt` y `.vtt`** directamente en la **carpeta del archivo de origen** (`Shift+clic` para elegir otra ruta).
3. **Pestaña 3 — Texto Completo**:
   - Se genera y mantiene **sincronizado bidireccionalmente en modo automático** con los subtítulos de la Pestaña 2 (párrafos legibles o con marcas `[mm:ss]` opcionales).
   - Incluye las mismas herramientas de edición que la Pestaña 2: **Deshacer (`Ctrl+Z`)**, **Rehacer (`Ctrl+Y` / `Ctrl+Shift+Z`)** y barra **Buscar / Sustituir (`Ctrl+F` / `Ctrl+H`, `ESC` para cerrar)** con navegación entre coincidencias, desplazamiento automático al resultado, sustitución individual y **Sustituir todo**.
   - Cualquier corrección o sustitución hecha aquí se proyecta automáticamente sobre el subtítulo correspondiente en la Pestaña 2 (conservando sus tiempos `Inicio`/`Fin` y con soporte completo de **Deshacer / Rehacer**).
   - Si ya habías exportado `.srt` o `.vtt` en la Pestaña 2 y posteriormente modificas el texto en la Pestaña 3, aparece una **marca ámbar (`● Modif.` / aviso en pie de página)** recordando que los subtítulos se modificaron automáticamente y conviene re-exportarlos.
   - Permite copiar y guardar `<nombre>_transcripcion.txt` en la carpeta de origen (o con **Como...**).
4. **Pestaña 4 — Prompt y Resumen IA**:
   - Edita libremente las instrucciones (Prompt), guarda o crea plantillas persistentes y elige enviar el **Texto completo** o los **Subtítulos con tiempos `[mm:ss]`**.
   - Botones **✨ Enviar instrucciones a la IA (Generar Resumen)** y **+ Guardar al resumen.txt** (para encadenar varios prompts sobre la misma transcripción).
   - En **Ajustes**, selecciona y configura tu proveedor de IA preferido (cada proveedor guarda sus propias credenciales de forma independiente en `config.json` y dispone de botón **Probar conexión y listar modelos**, que rellena un desplegable completo con todos los modelos devueltos junto al campo de edición manual):
     - **Google Gemini** (`gemini-3.5-flash-lite` por defecto, ordenando primero los modelos más recientes)
     - **Microsoft Azure OpenAI / AI Foundry** (endpoint de recurso, clave, deployment/modelo y `api-version`)
     - **Microsoft GitHub Models** (token de GitHub, con modelos como `gpt-4o-mini`, `gpt-4o`, `Phi-4`, `Llama 3.3`, `DeepSeek-R1`)
     - **OpenAI (ChatGPT API)**
     - **Anthropic (Claude)**
     - **Groq**, **DeepSeek**, **Mistral AI**, **OpenRouter**
     - **Ollama (IA Local)** y **OmniRoute / Servidor OpenAI compatible**
   - Descarga de modelos Whisper con `HF_HUB_DISABLE_XET=1` (descarga HTTP directa reanudable) y reporte de progreso en vivo (MB descargados, porcentaje aproximado y velocidad en MB/s) tanto en consola/instalador como en **Ajustes**.
   - También dispones de un botón para importar en 1 clic tus claves de IA y ajustes de Whisper desde `D:\Documentos\Antigravity\Notas_Tags\config.json` si existe.
5. **Salidas**:
   - Pulsa **Guardar Todo (MP3 + TXT)** en la barra superior para exportar de una vez `<nombre>.mp3`, `<nombre>_transcripcion.txt` y `<nombre>_resumen.txt` en la **carpeta del archivo de origen** (o en la carpeta de salida por defecto si aún no hay archivo de origen), y opcionalmente `.srt` / `.vtt` desde la Pestaña 2.

---

## Persistencia de Prompt y Datos

Todos los cambios se guardan de forma automática y atómica (con archivo temporal `.tmp` y respaldo `.bak`):
- **`config.json`**: carpeta de grabaciones, tema, fuentes del mezclador, configuración de Whisper, credenciales independientes de los 11 proveedores IA y **todos los prompts guardados** + prompt activo.
- **`session_state.json`**: nombre base actual, ruta y carpeta de origen del archivo multimedia cargado, subtítulos sincronizados, posición del cursor de audio, pestaña activa, aviso de subtítulos modificados automáticamente tras exportar, texto completo, resumen, prompt editado actual y rutas de los últimos archivos exportados.

Al cerrar y volver a abrir la aplicación, recuperas exactamente tu trabajo y tus prompts tal como los dejaste.

---

## Copias de seguridad

Ejecuta:
```bash
python backup.py
```
Utiliza `D:\Documentos\Antigravity\_shared\backup_common.py` (rotación automática de las últimas 5 copias, excluyendo `.venv`, `node_modules`, `salidas` y cachés).
