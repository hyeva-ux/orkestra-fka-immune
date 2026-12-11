"""Immune on Modal. Deployed by GitHub on every push to main (see .github/workflows/deploy.yml)."""
import modal

app = modal.App("immune")
image = (modal.Image.debian_slim(python_version="3.12")
         .pip_install("fastapi[standard]", "python-multipart")
         .add_local_dir("deploy", "/root/deploy"))


@app.function(image=image, max_containers=1, scaledown_window=1200)   # one container, so the log is one log
@modal.asgi_app()
def desk():
    from deploy.desk import web
    return web
