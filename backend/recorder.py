import os
import shutil
import time
import wave
import threading
import subprocess
from collections import deque
import numpy as np
import pyaudiowpatch as pyaudio

class DeviceReader:
    def __init__(self, recorder, device_index, native_rate, native_channels):
        self.recorder = recorder
        self.device_index = device_index
        self.native_rate = native_rate
        self.native_channels = native_channels
        self.queue = deque(maxlen=20)
        self.active = False
        self.volume = 1.0
        self.running = True
        self.stream = None
        
        # Consultamos el tipo de dispositivo una única vez al crearse para evitar llamadas repetidas a PortAudio en el hilo de tiempo real
        self.is_loopback = False
        try:
            with self.recorder.pa_lock:
                dev_info = self.recorder.pa.get_device_info_by_index(device_index)
            self.is_loopback = dev_info.get("isLoopbackDevice", False)
        except:
            pass

        self.thread = threading.Thread(target=self._run, daemon=True)
        self.thread.start()

    def _run(self):
        try:
            with self.recorder.pa_lock:
                stream = self.recorder.pa.open(
                    format=pyaudio.paInt16,
                    channels=self.native_channels,
                    rate=self.native_rate,
                    input=True,
                    input_device_index=self.device_index,
                    frames_per_buffer=1024
                )
            self.stream = stream
        except Exception as e:
            print(f"[DeviceReader] Error abriendo dispositivo {self.device_index}: {e}")
            return

        samples_to_read = int(self.recorder.chunk_size * (self.native_rate / self.recorder.sample_rate))

        while self.running and not self.recorder.stop_pre_record:
            try:
                if not self.stream:
                    time.sleep(0.01)
                    continue
                # Lectura de tramas de audio (bloqueante, marca el ritmo natural del hardware)
                data = self.stream.read(samples_to_read, exception_on_overflow=False)
                if not data:
                    time.sleep(0.001)
                    continue

                audio_data_raw = np.frombuffer(data, dtype=np.int16)

                # Calcular nivel en dB (post-fader)
                vol = self.volume
                rms_val = np.sqrt(np.mean((audio_data_raw.astype(np.float32) * vol)**2)) if len(audio_data_raw) > 0 else 0
                if rms_val > 0:
                    db = float(20 * np.log10(rms_val / 32768.0)) + 15.0
                    self.recorder.device_db_levels[self.device_index] = min(0.0, db)
                else:
                    self.recorder.device_db_levels[self.device_index] = -60.0

                if self.active:
                    audio_data = audio_data_raw.astype(np.float32).reshape(-1, self.native_channels)

                    # Resampling lineal al tamaño de chunk requerido
                    if len(audio_data) != self.recorder.chunk_size and len(audio_data) > 1:
                        x_old = np.linspace(0, 1, len(audio_data))
                        x_new = np.linspace(0, 1, self.recorder.chunk_size)
                        resampled = np.zeros((self.recorder.chunk_size, self.native_channels), dtype=np.float32)
                        for c in range(self.native_channels):
                            resampled[:, c] = np.interp(x_new, x_old, audio_data[:, c])
                        audio_data = resampled

                    # Conversión a mono/stereo de salida
                    if self.native_channels == 2 and self.recorder.channels == 1:
                        if self.recorder.channel_selection == 'left':
                            audio_data = audio_data[:, 0:1]
                        elif self.recorder.channel_selection == 'right':
                            audio_data = audio_data[:, 1:2]
                        else:
                            audio_data = np.mean(audio_data, axis=1, keepdims=True)
                    elif self.native_channels == 1 and self.recorder.channels == 2:
                        audio_data = np.column_stack((audio_data, audio_data))
                    elif self.native_channels > self.recorder.channels:
                        audio_data = audio_data[:, :self.recorder.channels]

                    # Multiplicar por volumen
                    audio_data *= vol
                    self.queue.append(audio_data)
                else:
                    # Si no está activo el canal, limpiamos la cola para no retener audio viejo y dormimos
                    self.queue.clear()
                    time.sleep(0.01)

            except Exception as e:
                time.sleep(0.02)

        try:
            if self.stream:
                # Al cerrar, no mantener el lock durante la llamada de stop/close que puede bloquear
                stream_to_close = self.stream
                self.stream = None
                stream_to_close.stop_stream()
                stream_to_close.close()
        except: pass


class AudioRecorder:
    def __init__(self, sample_rate=44100, channels=1, chunk_size=1024):
        self.sample_rate = sample_rate
        self.channels = channels
        self.chunk_size = chunk_size
        self.pa = pyaudio.PyAudio()
        
        self.is_recording = False
        self.pre_recording_enabled = True
        
        # Buffer circular de pregrabación (15 segundos por defecto)
        self.buffer_duration = 15.0
        self.max_buffer_chunks = max(1, int((self.buffer_duration * self.sample_rate) / self.chunk_size))
        self.pre_record_buffer = deque(maxlen=self.max_buffer_chunks)
        self.buffer_lock = threading.Lock()
        
        self.recording_file_path = None
        self.wav_frames = []
        self.active_sources = {}  # {device_index: {"volume": 1.0, "active": False, "name": "..."}}
        self.master_volume = 1.0
        self.channel_selection = 'stereo' # 'stereo', 'left', or 'right'
        
        self.db_level = -60.0  # VU Master level in dB
        self.device_db_levels = {} # {device_index: db_level}
        
        self.readers = {}
        self.pa_lock = threading.Lock()
        
        # Pre-cargar lista de dispositivos en caché para evitar llamadas concurrentes a PortAudio
        self.cached_devices = []
        try:
            self.cached_devices = self.get_devices()
        except:
            pass
        
        # Iniciar thread de monitoreo de pregrabación / mezcla
        self.stop_pre_record = False
        self.pre_record_thread = threading.Thread(target=self._mix_and_buffer_loop, daemon=True)
        self.pre_record_thread.start()

    def set_pre_record(self, enabled: bool, seconds: float):
        """Actualiza el estado y la duración del buffer circular de pregrabación."""
        clamped_sec = max(1.0, min(60.0, float(seconds)))
        new_max_chunks = max(1, int((clamped_sec * self.sample_rate) / self.chunk_size))
        with self.buffer_lock:
            self.pre_recording_enabled = bool(enabled)
            self.buffer_duration = clamped_sec
            if new_max_chunks != self.max_buffer_chunks:
                self.max_buffer_chunks = new_max_chunks
                self.pre_record_buffer = deque(self.pre_record_buffer, maxlen=new_max_chunks)
            if not self.pre_recording_enabled:
                self.pre_record_buffer.clear()

    def _find_default_loopback_index_locked(self):
        """Devuelve el índice WASAPI Loopback de la salida predeterminada en Windows.
        Debe invocarse con self.pa_lock adquirido."""
        try:
            if hasattr(self.pa, "get_default_wasapi_loopback"):
                def_lb = self.pa.get_default_wasapi_loopback()
                if isinstance(def_lb, dict) and "index" in def_lb:
                    return int(def_lb["index"])
        except Exception as e:
            print(f"[AudioRecorder] Aviso get_default_wasapi_loopback: {e}")

        try:
            wasapi_info = self.pa.get_host_api_info_by_type(pyaudio.paWASAPI)
            default_out_idx = wasapi_info.get("defaultOutputDevice", -1)
            default_out_name = ""
            if default_out_idx is not None and default_out_idx >= 0:
                default_out = self.pa.get_device_info_by_index(default_out_idx)
                default_out_name = str(default_out.get("name", "")).strip()
            first_lb_idx = None
            for i in range(self.pa.get_device_count()):
                dev_info = self.pa.get_device_info_by_index(i)
                if dev_info.get("hostApi") == wasapi_info["index"] and dev_info.get("isLoopbackDevice"):
                    if first_lb_idx is None:
                        first_lb_idx = i
                    lb_name = str(dev_info.get("name", ""))
                    if default_out_name and default_out_name in lb_name:
                        return i
            return first_lb_idx
        except Exception as e:
            print(f"[AudioRecorder] Error resolviendo loopback predeterminado: {e}")
        return None

    def get_default_loopback_index(self):
        with self.pa_lock:
            return self._find_default_loopback_index_locked()

    def get_devices(self):
        """Devuelve una lista de todos los dispositivos de audio disponibles con su estado y volumen."""
        loopback_devices = []
        input_devices = []
        with self.pa_lock:
            default_lb_idx = self._find_default_loopback_index_locked()
            try:
                wasapi_info = self.pa.get_host_api_info_by_type(pyaudio.paWASAPI)
                for i in range(self.pa.get_device_count()):
                    dev_info = self.pa.get_device_info_by_index(i)
                    if dev_info["hostApi"] == wasapi_info["index"] and dev_info["isLoopbackDevice"]:
                        name = f"[Sistema] {dev_info['name']}"
                        # Recuperar estado/volumen actual si existe
                        state = self.active_sources.get(i, {"active": False, "volume": 1.0})
                        loopback_devices.append({
                            "index": i,
                            "name": name,
                            "type": "loopback",
                            "channels": dev_info["maxInputChannels"],
                            "active": state["active"],
                            "volume": state["volume"],
                            "is_default": (i == default_lb_idx),
                        })
            except Exception as e:
                print(f"Error detectando WASAPI loopback: {e}")

            for i in range(self.pa.get_device_count()):
                try:
                    dev_info = self.pa.get_device_info_by_index(i)
                    if dev_info["maxInputChannels"] > 0 and not dev_info["isLoopbackDevice"]:
                        name = dev_info["name"]
                        state = self.active_sources.get(i, {"active": False, "volume": 1.0})
                        input_devices.append({
                            "index": i,
                            "name": name,
                            "type": "input",
                            "channels": dev_info["maxInputChannels"],
                            "active": state["active"],
                            "volume": state["volume"],
                            "is_default": False,
                        })
                except:
                    pass

        # Colocar primero el dispositivo de salida predeterminado de Windows
        loopback_devices.sort(key=lambda d: (0 if d.get("is_default") else 1))
        devices = loopback_devices + input_devices
        self.cached_devices = devices
        return devices

    def activate_default_windows_loopback(self, deactivate_others: bool = True):
        """Activa el dispositivo de audio del PC configurado como predeterminado en Windows."""
        devs = self.get_devices()
        default_dev = next((d for d in devs if d.get("type") == "loopback" and d.get("is_default")), None)
        if default_dev is None:
            default_dev = next((d for d in devs if d.get("type") == "loopback"), None)

        if deactivate_others:
            for d in devs:
                self.set_source_state(d["index"], False, float(d.get("volume", 1.0)))

        if default_dev is not None:
            self.set_source_state(default_dev["index"], True, 1.0)
            refreshed = self.get_devices()
            return next((d for d in refreshed if d["index"] == default_dev["index"]), default_dev)

        self.get_devices()
        return None

    def set_source_state(self, device_index, active, volume=1.0):
        """Activa/desactiva y ajusta el volumen de un dispositivo."""
        # Almacenar también el nombre para poder emparejarlo si el índice cambia
        name = ""
        try:
            with self.pa_lock:
                dev_info = self.pa.get_device_info_by_index(device_index)
            if dev_info.get("isLoopbackDevice", False):
                name = f"[Sistema] {dev_info['name']}"
            else:
                name = dev_info["name"]
        except: pass
        
        self.active_sources[device_index] = {"active": active, "volume": volume, "name": name}

    def _mix_and_buffer_loop(self):
        """Bucle continuo de mezcla a frecuencia constante (~31ms) libre de APIs PortAudio lentas en tiempo real."""
        loop_count = 0
        available_devices = []
        available_indices = []

        while not self.stop_pre_record:
            # Leer de la caché de dispositivos únicamente cada 3 segundos (unas 100 vueltas)
            # para evitar ralentizaciones masivas y colisiones con el hilo de mezcla en tiempo real.
            if loop_count % 100 == 0:
                try:
                    available_devices = list(self.cached_devices)
                    available_indices = [d["index"] for d in available_devices]
                except:
                    pass

            # Iniciar lectores únicamente para dispositivos activos, y detener si se desactivan
            for dev in available_devices:
                idx = dev["index"]
                src_config = self.active_sources.get(idx, {"active": False, "volume": 1.0})
                
                if src_config["active"]:
                    if idx not in self.readers:
                        try:
                            with self.pa_lock:
                                dev_info = self.pa.get_device_info_by_index(idx)
                            native_rate = int(dev_info.get("defaultSampleRate", 44100))
                            native_channels = int(dev_info.get("maxInputChannels", 2))
                            # Inicializar y arrancar el lector con los valores correctos desde el principio
                            self.readers[idx] = DeviceReader(self, idx, native_rate, native_channels)
                        except:
                            pass
                else:
                    if idx in self.readers:
                        self.readers[idx].running = False
                        del self.readers[idx]
                        if idx in self.device_db_levels:
                            del self.device_db_levels[idx]

            # Detener lectores para dispositivos desconectados
            for idx in list(self.readers.keys()):
                if idx not in available_indices:
                    self.readers[idx].running = False
                    del self.readers[idx]
                    if idx in self.device_db_levels:
                        del self.device_db_levels[idx]

            # Sincronizar volumen e inicialización activa
            for idx, reader in self.readers.items():
                src_config = self.active_sources.get(idx, {"active": False, "volume": 1.0})
                reader.active = src_config["active"]
                reader.volume = src_config["volume"]

            active_readers = [r for idx, r in self.readers.items() if r.active]
            
            if not active_readers:
                time.sleep(0.02)
                loop_count += 1
                continue

            # Esperar reactivamente a que haya al menos un chunk listo proveniente del hardware
            if all(len(r.queue) == 0 for r in active_readers):
                time.sleep(0.002)
                continue

            # Mezclar buffers de las colas
            mixed_chunk = np.zeros((self.chunk_size, self.channels), dtype=np.float32)
            active_count = 0

            for reader in active_readers:
                if len(reader.queue) > 0:
                    chunk = reader.queue.popleft()
                    if chunk.shape == mixed_chunk.shape:
                        mixed_chunk += chunk
                        active_count += 1
                    else:
                        print(f"[Mixer] Shape mismatch: chunk.shape={chunk.shape} vs mixed_chunk.shape={mixed_chunk.shape}")

            # Aplicar master fader
            mixed_chunk *= self.master_volume
            mixed_chunk = np.clip(mixed_chunk, -32768, 32767).astype(np.int16)

            # Master VU
            if active_count > 0:
                rms = np.sqrt(np.mean(mixed_chunk.astype(np.float32)**2))
                if rms > 0:
                    master_db = float(20 * np.log10(rms / 32768.0)) + 15.0
                    self.db_level = min(0.0, master_db)
                else:
                    self.db_level = -60.0
            else:
                self.db_level = -60.0

            # Guardar en buffer circular y/o frames de grabación
            with self.buffer_lock:
                if self.pre_recording_enabled:
                    self.pre_record_buffer.append(mixed_chunk)
                if self.is_recording:
                    self.wav_frames.append(mixed_chunk.tobytes())

            loop_count += 1

    def start_recording(self, file_path):
        """Comienza la grabación real guardando el buffer acumulado."""
        if self.is_recording:
            return
        
        self.recording_file_path = file_path
        self.wav_frames = []
        
        with self.buffer_lock:
            if self.pre_recording_enabled:
                for chunk in self.pre_record_buffer:
                    self.wav_frames.append(chunk.tobytes())
            self.is_recording = True
        
        print(f"[AudioRecorder] Grabación iniciada con {len(self.wav_frames)} frames pregrabados.")

    def stop_recording(self):
        """Detiene la grabación y convierte a mp3 utilizando FFmpeg."""
        if not self.is_recording:
            return None
        
        with self.buffer_lock:
            self.is_recording = False
            frames_to_save = list(self.wav_frames)
            self.wav_frames = []
        
        # Guardar temporal WAV
        temp_wav = self.recording_file_path.replace(".mp3", ".wav")
        wf = wave.open(temp_wav, 'wb')
        wf.setnchannels(self.channels)
        with self.pa_lock:
            sampwidth = self.pa.get_sample_size(pyaudio.paInt16)
        wf.setsampwidth(sampwidth)
        wf.setframerate(self.sample_rate)
        wf.writeframes(b''.join(frames_to_save))
        wf.close()
        
        # Convertir a MP3 con FFmpeg (local ./bin, PATH global o rutas estándar Win10)
        try:
            try:
                from whisper_pipeline import resolve_media_binary
                ffmpeg_exe = resolve_media_binary("ffmpeg")
            except Exception:
                ffmpeg_exe = shutil.which("ffmpeg") or "ffmpeg"
            cmd = [ffmpeg_exe, "-y", "-i", temp_wav, "-codec:a", "libmp3lame", "-qscale:a", "2", self.recording_file_path]
            startupinfo = subprocess.STARTUPINFO()
            startupinfo.dwFlags |= subprocess.STARTF_USESHOWWINDOW
            subprocess.run(cmd, startupinfo=startupinfo, check=True)
            
            if os.path.exists(temp_wav):
                os.remove(temp_wav)
            print(f"[AudioRecorder] Grabación exportada con éxito a {self.recording_file_path}")
            return self.recording_file_path
        except Exception as e:
            print(f"[AudioRecorder] Error convirtiendo a MP3: {e}")
            return temp_wav

    def close(self):
        self.stop_pre_record = True
        
        # Primero, señalar parada y cerrar activamente los streams de todos los lectores
        # para forzar la salida de stream.read() bloqueante
        for reader in list(self.readers.values()):
            reader.running = False
            try:
                if reader.stream:
                    # Al cerrar, no mantener el lock durante la llamada de stop/close que puede bloquear
                    stream_to_close = reader.stream
                    reader.stream = None
                    stream_to_close.stop_stream()
                    stream_to_close.close()
            except:
                pass
        
        # Esperar a que el hilo de mezcla finalice
        if self.pre_record_thread.is_alive():
            self.pre_record_thread.join(timeout=2.0)
            
        # Esperar a que todos los hilos de lectura finalicen
        for reader in list(self.readers.values()):
            if reader.thread.is_alive():
                reader.thread.join(timeout=1.0)
                
        # Ahora que no hay ningún hilo activo usando la instancia pa, podemos terminar PortAudio
        with self.pa_lock:
            try:
                self.pa.terminate()
            except:
                pass
