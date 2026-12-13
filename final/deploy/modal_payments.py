"""Harbourline Mutual's payment system on Modal: a separate website from Orkestra, as a customer's system would be."""
import modal

app = modal.App("harbourline")
image = (modal.Image.debian_slim(python_version="3.12")
         .pip_install("fastapi[standard]", "python-multipart")
         .add_local_dir("backend", "/root/backend"))


@app.function(image=image, max_containers=1, scaledown_window=1200,
              secrets=[modal.Secret.from_name("orkestra-demo-auth")])   # one container, so there is one payments list
@modal.concurrent(max_inputs=50)
@modal.asgi_app(label="harbourline-payments")
def payments():
    from backend.payments import site
    from backend.demo_auth import private_demo
    return private_demo(site)
