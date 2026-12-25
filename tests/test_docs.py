"""The examples of the documentation and the README."""

import re
import runpy
from pathlib import Path
from typing import Any

import pytest
from litestar import Litestar
from litestar.testing import AsyncTestClient

ROOT = Path(__file__).parent.parent
EXAMPLES = ROOT / "docs" / "examples"


def load(name: str) -> dict[str, Any]:
    return runpy.run_path(str(EXAMPLES / f"{name}.py"))


@pytest.mark.parametrize("name", sorted(path.stem for path in EXAMPLES.glob("*.py")))
def test_example_is_an_app_shown_in_the_docs(name: str) -> None:
    assert isinstance(load(name)["app"], Litestar)
    assert any(f"examples/{name}.py" in page.read_text(encoding="utf-8") for page in (ROOT / "docs").glob("*.rst"))


def test_the_readme_has_the_quick_start() -> None:
    [example] = re.findall(
        r"^```python\n(.*?)^```", (ROOT / "README.md").read_text(encoding="utf-8"), re.DOTALL | re.MULTILINE
    )
    assert example == (EXAMPLES / "quick_start.py").read_text(encoding="utf-8")


async def test_failed_logins() -> None:
    async with AsyncTestClient(load("failed_logins")["app"]) as client:

        async def login(password: str) -> int:
            response = await client.post("/login", json={"email": "ann@example.com", "password": password})
            return response.status_code

        assert [await login("wrong") for _ in range(4)] == [401] * 4
        assert await login("correct") == 201
        assert [await login("wrong") for _ in range(6)] == [401] * 5 + [429]
        assert await login("correct") == 429


async def test_users() -> None:
    example = load("users")
    async with AsyncTestClient(example["app"]) as client:

        async def policy(user: str) -> str:
            token = example["auth"].create_token(user)
            return (await client.get("/", headers={"Authorization": f"Bearer {token}"})).headers["RateLimit-Policy"]

        assert "plan_rate" in await policy("ann")
        assert "plan_rate" not in await policy("admin")
        assert (await client.get("/")).status_code == 401


async def test_shared_cost() -> None:
    async with AsyncTestClient(load("shared")["app"]) as client:
        await client.get("/reports/sales", params={"format": "pdf"})
        assert ";a=89" in (await client.get("/reports/stock")).headers["RateLimit"]


async def test_custom_response() -> None:
    async with AsyncTestClient(load("custom_response")["app"]) as client:
        response = [await client.get("/") for _ in range(3)][-1]
        assert (response.status_code, response.json()) == (429, {"error": "slow down", "limits": ["2/minute"]})
        assert int(response.headers["Retry-After"]) > 0


async def test_several_limits() -> None:
    async with AsyncTestClient(load("several_limits")["app"]) as client:
        responses = [await client.get("/export") for _ in range(4)]
        assert [response.status_code for response in responses] == [200, 200, 200, 429]
        # the refused request used nothing of the other limit
        assert '"3/minute";a=0' in responses[-1].headers["RateLimit"]
        assert '"5/day";a=2' in responses[-1].headers["RateLimit"]
