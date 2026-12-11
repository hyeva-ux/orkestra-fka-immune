"""Immune on Modal: the app, the agents and TuringDB. Deployed by GitHub on every push to main."""
import modal

app = modal.App("immune")
image = (modal.Image.debian_slim(python_version="3.12")
         .apt_install("git")
         .pip_install("fastapi[standard]", "python-multipart", "turingdb==3.1", "pandas", "faster-whisper==1.2.1", "playwright==1.63.0")
         .run_commands("playwright install --with-deps chromium")
         .run_commands("python -c \"from faster_whisper import WhisperModel; WhisperModel('base.en', device='cpu', compute_type='int8')\"")
         .run_commands("git clone --depth 1 https://github.com/turing-db/orchestra-datasets /root/datasets")
         .env({"DESK_URL": "https://a-elifkara--harbourline-payments.us-east.modal.run"})
         .add_local_dir("deploy", "/root/deploy")
         .add_local_dir("immune", "/root/immune")
         .add_local_dir("procedures", "/root/procedures"))


@app.function(image=image, max_containers=1, scaledown_window=1200, timeout=900, memory=4096, cpu=2,
              secrets=[modal.Secret.from_name("immune-keys")])
@modal.concurrent(max_inputs=50)
@modal.asgi_app(label="immune")
def immune_app():
    from deploy.server import web
    return web
