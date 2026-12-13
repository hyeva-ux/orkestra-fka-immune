"""Trusted staging entry points. Candidate code is mounted as data, never imported by the deployer."""

from backend.modal_hosts import STAGING_APP, STAGING_DESK, STAGING_DOCS

LABELS = (STAGING_DESK, STAGING_DOCS, STAGING_APP)
DIRECTORIES = ("backend", "frontend", "orkestra", "procedures")


def service(root, label, password, workspace, desk):
    import modal

    if label not in LABELS:
        raise ValueError("Unknown staging service")
    app = modal.App(label)
    settings = {"ORKESTRA_STAGING_WORKSPACE": workspace or "pending"}
    if label == STAGING_APP:
        from backend.modal_hosts import modal_workspace
        if not workspace or modal_workspace(desk, STAGING_DESK) != workspace:
            raise ValueError("Invalid staging desk")
        settings["DESK_URL"] = desk
    image = (modal.Image.debian_slim(python_version="3.12")
             .pip_install("fastapi==0.136.3", "python-multipart==0.0.32", "httpx==0.28.1")
             .env(settings))
    for folder in DIRECTORIES if label == STAGING_APP else ("backend",):
        image = image.add_local_dir(root / folder, "/root/" + folder)

    # The serialized factory closes over labels only. No candidate code runs here.
    @app.function(name="endpoint", image=image, max_containers=1, scaledown_window=300, serialized=True,
                  secrets=[modal.Secret.from_dict({"STAGING_DEMO_PASSWORD": password})])
    @modal.concurrent(max_inputs=50)
    @modal.asgi_app(label=label)
    def endpoint():
        from backend.demo_auth import private_demo
        if label == STAGING_DESK:
            from backend.payments import site as web
        elif label == STAGING_DOCS:
            from backend.docs import docs as web
        else:
            from backend.server import web
        return private_demo(web)

    return app, endpoint
