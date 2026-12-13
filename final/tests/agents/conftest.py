import pytest

from orkestra.db import Graph


@pytest.fixture(scope="session")
def g():
    """The insurer's graph. Tests that need it are skipped when TuringDB is not running."""
    try:
        return Graph("insurance_claims")
    except Exception as exc:  # noqa: BLE001
        pytest.skip(f"TuringDB not reachable: {exc}")
