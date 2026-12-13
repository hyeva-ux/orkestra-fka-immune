"""Harbourline Mutual's shared documents on Modal: its own website, separate from the payment system and from Orkestra."""
import modal

app = modal.App("harbourline-docs")
image = (modal.Image.debian_slim(python_version="3.12")
         .pip_install("fastapi[standard]")
         .add_local_dir("backend", "/root/backend"))


@app.function(image=image, max_containers=1, scaledown_window=1200,
              secrets=[modal.Secret.from_name("orkestra-demo-auth")])
@modal.concurrent(max_inputs=50)
@modal.asgi_app(label="harbourline-docs")
def documents():
    from backend.docs import docs
    from backend.demo_auth import private_demo
    return private_demo(docs)
