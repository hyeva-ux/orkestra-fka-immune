"""Harbourline Mutual's shared documents on Modal: its own website, separate from the payment system and from Immune."""
import modal

app = modal.App("harbourline-docs")
image = (modal.Image.debian_slim(python_version="3.12")
         .pip_install("fastapi[standard]")
         .add_local_dir("deploy", "/root/deploy"))


@app.function(image=image, max_containers=1, scaledown_window=1200)
@modal.concurrent(max_inputs=50)
@modal.asgi_app(label="harbourline-docs")
def documents():
    from deploy.docs import docs
    return docs
