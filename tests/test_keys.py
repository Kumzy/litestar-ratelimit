import pytest
from litestar.testing import RequestFactory

from litestar_ratelimit import remote_address


def test_remote_address_is_the_client_host() -> None:
    request = RequestFactory().get("/")
    request.scope["client"] = ("203.0.113.7", 5000)
    assert remote_address(request) == "203.0.113.7"


@pytest.mark.parametrize("client", [None, ("", 0)])
def test_remote_address_without_client_address_is_unknown(client: tuple[str, int] | None) -> None:
    request = RequestFactory().get("/")
    request.scope["client"] = client
    assert remote_address(request) == "unknown"
