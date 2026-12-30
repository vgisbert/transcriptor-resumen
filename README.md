<p align="center">
  <img src="assets/icon.png" alt="Transcriptor y Resumen IA" width="96" />
</p>

<h1 align="center">Transcriptor y Resumen IA</h1>

<p align="center">
  Aplicación de escritorio para Windows que graba audio en streaming del PC o carga vídeos y audios locales, los transcribe localmente con <strong>Faster-Whisper</strong> sobre una onda sincronizada por subtítulos y genera resúmenes con <strong>IA mediante prompts editables y persistentes</strong>.
</p>

---

## ¿Qué hace esta aplicación?

Diseñada para un flujo sencillo, sin bases de datos ni metadatos innecesarios, enfocada en obtener únicamente las salidas útiles:

- **Audio en `.mp3`** (grabado en vivo del PC o extraído de cualquier vídeo/audio).
- **Transcripción en `.txt`** (y opcionalmente subtítulos en `.srt` y `.vtt`).
- **Resumen IA en `.txt`** generado con tus propias instrucciones editables.
- **Persistencia automática**: tus prompts, la sesión actual, subtítulos, posición del audio y ajustes se guardan solos al instante.

---

## Recorrido visual

### 1. Captura en Streaming o Archivo de Vídeo / Audio
Graba directamente lo que suena en tu PC (**WASAPI Loopback**: navegador, reuniones, YouTube, clases online...) y/o tu micrófono con mezclador, vúmetros y pregrabación; o arrastra cualquier vídeo o audio local (incluso multipista) para extraer su `.mp3`. Al iniciar una **nueva sesión**, se activa automáticamente el **dispositivo de audio del PC predeterminado en Windows** (`Predet.`) con **15 segundos de pregrabación** por defecto.

![Pestaña 1 - Captura Streaming y Fuente](Capturas/1%20Fuente.png)

### 2. Transcripción y Revisión por Subtítulos Sincronizados
Transcribe localmente con **Faster-Whisper** (acelerado por GPU NVIDIA CUDA o CPU) y corrige cómodamente escuchando el original sobre la forma de onda interactiva:
- **Clic en un subtítulo**: pausa automáticamente la reproducción y lleva la aguja de la onda a ese instante.
- **Tecla `ESC`**: sale de edición y reanuda/pausa la reproducción siguiendo automáticamente los subtítulos siguientes.
- **Buscar y Sustituir (`Ctrl+F`)**, **Deshacer/Rehacer (`Ctrl+Z`/`Ctrl+Y`)**, zoom de onda e importación/exportación opcional a **`.srt`** y **`.vtt`**.

![Pestaña 2 - Transcripción y Subtítulos](Capturas/Transcripci%C3%B3n.png)

### 3. Texto Completo (sincronizado automáticamente)
Agrupa los subtítulos en párrafos legibles listos para guardar en `.txt` (con opción de incluir marcas `[mm:ss]`). Incluye las mismas herramientas de edición que la Pestaña 2 — **Deshacer (`Ctrl+Z`)**, **Rehacer (`Ctrl+Y`)** y **Buscar / Sustituir (`Ctrl+F`)** — y cualquier corrección hecha aquí se sincroniza automáticamente de vuelta con los subtítulos de la Pestaña 2.

![Pestaña 3 - Texto Completo](Capturas/Texto.png)

### 4. Prompt Editable y Resumen IA
Edita libremente las instrucciones del resumen, guarda tus propias plantillas reutilizables y envíalas a la IA con un clic (pudiendo encadenar varios prompts con **+ Guardar al resumen.txt**).

![Pestaña 4 - Prompt y Resumen IA](Capturas/Resumen%20IA.png)

### 5. Ajustes: Multi-proveedor IA y Whisper Local
Compatible con **11 proveedores de IA** (guardando las credenciales de cada uno por separado): **Google Gemini** (`gemini-3.5-flash-lite` por defecto), **Microsoft Azure OpenAI / AI Foundry**, **Microsoft GitHub Models**, **OpenAI**, **Anthropic Claude**, **Groq**, **DeepSeek**, **Mistral AI**, **OpenRouter**, **Ollama (Local)** y **OmniRoute / OpenAI compatible**. Al pulsar **Probar conexión y listar modelos**, todos los modelos disponibles se cargan en un desplegable completo sincronizado con el campo editable. Además detecta y reutiliza modelos Whisper locales ya existentes en el equipo y muestra progreso en vivo (MB y velocidad) durante las descargas.

![Ajustes de Transcripción e IA](Capturas/Ajustes.png)

---

## Instalación rápida en Windows 10 / 11

1. Descarga o clona este repositorio en una carpeta local corta y permanente fuera de OneDrive (por ejemplo `C:\Transcriptor-Resumen` o `C:\Programas\Transcriptor-Resumen`).
2. **Primera vez (con conexión a Internet)** — haz doble clic en:
   ```text
   instalar_en_win10.bat
   ```
   Instala y configura automáticamente todo lo que falte (Visual C++ Redistributable, Python 3.12, Node.js LTS, FFmpeg/FFprobe, entorno aislado `backend\.venv` con *fallback* automático si falla `uv` o `ensurepip`, Electron, modelo Whisper recomendado y acceso directo con icono), guardando un registro en `instalacion_win10.log` y ejecutando una verificación final completa.
3. **Uso diario** — abre el acceso directo **`Transcriptor y Resumen IA`** o ejecuta:
   ```text
   arrancar.bat
   ```
4. Entra en **Ajustes** para configurar tu proveedor de IA preferido y pulsar **Probar conexión y listar modelos**.

---

## Atajos útiles en la revisión y edición

| Atajo / Acción | Pestaña | Función |
| --- | --- | --- |
| `ESC` | 2 (Subtítulos) | Play / Pause (sale de edición y continúa siguiendo los subtítulos) |
| Clic en un subtítulo | 2 (Subtítulos) | Pausa la reproducción y coloca la onda al inicio de ese subtítulo |
| Clic / arrastre en la onda | 2 (Subtítulos) | Salta al instante exacto y centra el subtítulo correspondiente |
| Rueda del ratón en la onda | 2 (Subtítulos) | Zoom in / Zoom out centrado en el cursor |
| `Alt + ↑` / `Alt + ↓` | 2 (Subtítulos) | Salta al subtítulo anterior / siguiente posicionando el audio |
| `Ctrl + F` / `Ctrl + H` | 2 y 3 | Abrir Buscar y Sustituir (en Pestaña 3 `ESC` cierra la barra) |
| `Ctrl + Z` / `Ctrl + Y` | 2 y 3 | Deshacer / Rehacer cambios (con sincronización automática entre Pestañas 2 y 3) |

---

## Documentación adicional

- [DOCUMENTACION.md](DOCUMENTACION.md) — Arquitectura, persistencia y detalle técnico completo.
- [LEEME_WINDOWS10.txt](LEEME_WINDOWS10.txt) — Guía paso a paso para instalación en un PC Windows 10 limpio.
- `verificar_entorno.bat` — Diagnóstico rápido del entorno, rutas `PATH`, GPU/CPU, audio WASAPI y modelos.
