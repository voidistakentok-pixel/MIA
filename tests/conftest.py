import os

import pytest


@pytest.fixture
def integration_db_url() -> str:
    url = os.environ.get("MIA_TEST_DATABASE_URL")
    if not url:
        pytest.skip("set MIA_TEST_DATABASE_URL to run integration tests")
    return url
