"""Immune on Modal. Deployed by GitHub on every push to main (see .github/workflows/deploy.yml).

One container holds the payments desk, the Immune app, the agents and TuringDB with the insurer loaded.
"""
import modal

app = modal.App("immune")
image = (modal.Image.debian_slim(python_version="3.12")
         .apt_install("git")
         .pip_install("fastapi[standard]", "python-multipart", "turingdb==3.1", "pandas")
         .run_commands("git clone --depth 1 https://github.com/turing-db/orchestra-datasets /root/datasets")
         .add_local_dir("deploy", "/root/deploy")
         .add_local_dir("immune", "/root/immune")
         .add_local_dir("procedures", "/root/procedures"))


@app.function(image=image, max_containers=1, scaledown_window=1200, timeout=900, memory=4096,
              secrets=[modal.Secret.from_name("immune-keys")])
@modal.concurrent(max_inputs=50)
@modal.asgi_app()
def desk():
    from deploy.desk import web
    return web
