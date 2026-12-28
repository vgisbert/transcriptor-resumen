import os
import sys


def check_gpu():
    # Detectar directorios de CUDA DLLs en .venv, venv o sys.prefix
    backend_dir = os.path.dirname(os.path.abspath(__file__))
    site_candidates = [
        os.path.join(backend_dir, ".venv", "Lib", "site-packages"),
        os.path.join(backend_dir, "venv", "Lib", "site-packages"),
        os.path.join(sys.prefix, "Lib", "site-packages"),
    ]

    for site_dir in site_candidates:
        for sub in (("nvidia", "cublas", "bin"), ("nvidia", "cudnn", "bin"), ("nvidia", "cuda_nvrtc", "bin")):
            dll_dir = os.path.join(site_dir, *sub)
            if os.path.isdir(dll_dir):
                os.environ["PATH"] = dll_dir + os.path.pathsep + os.environ.get("PATH", "")
                if hasattr(os, "add_dll_directory"):
                    try:
                        os.add_dll_directory(dll_dir)
                    except Exception:
                        pass

    try:
        import ctranslate2
        gpus = ctranslate2.get_cuda_device_count()
        if gpus > 0:
            print("CUDA GPU detectada.")
            sys.exit(0)
        else:
            print("No se detectaron CUDA GPUs.")
            sys.exit(1)
    except Exception as e:
        print(f"Error al verificar GPU (CUDA): {e}")
        sys.exit(1)


if __name__ == "__main__":
    check_gpu()
