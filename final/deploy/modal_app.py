"""Orkestra on Modal: the app, the agents and TuringDB. Private team demo."""
import os

import modal

app = modal.App("orkestra")
image = (modal.Image.debian_slim(python_version="3.12")
         .apt_install("git")
         .pip_install("fastapi[standard]", "python-multipart", "turingdb==3.1", "pandas", "faster-whisper==1.2.1", "playwright==1.63.0")
         .run_commands("playwright install --with-deps chromium")
         .run_commands("python -c \"from faster_whisper import WhisperModel; WhisperModel('base.en', device='cpu', compute_type='int8')\"")
         .run_commands("git clone --depth 1 https://github.com/turing-db/orchestra-datasets /root/datasets")
         .env({"ORKESTRA_PRIVATE": "1", "DESK_URL": os.environ["DESK_URL"]})
         .add_local_dir("backend", "/root/backend")
         .add_local_dir("frontend", "/root/frontend")
         .add_local_dir("orkestra", "/root/orkestra")
         .add_local_dir("procedures", "/root/procedures"))


@app.function(image=image, max_containers=1, scaledown_window=1200, timeout=900, memory=4096, cpu=2,
              secrets=[modal.Secret.from_name("orkestra-keys")])
@modal.concurrent(max_inputs=50)
@modal.asgi_app(label="orkestra")
def orkestra_app():
    from backend.demo_auth import desk_credentials, private_demo
    desk_credentials(os.environ["DESK_URL"].rstrip("/"))
    from backend.server import web
    return private_demo(web)
