"""Immune on Modal. Deployed by GitHub on every push to main (see .github/workflows/deploy.yml)."""
import modal

app = modal.App("immune")
image = modal.Image.debian_slim(python_version="3.12").pip_install("fastapi[standard]")


@app.function(image=image)
@modal.fastapi_endpoint(method="GET")
def health():
    return {"ok": True, "service": "immune"}
