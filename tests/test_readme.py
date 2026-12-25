import re
from pathlib import Path
from typing import TYPE_CHECKING, Any

import pytest
from litestar.testing import AsyncTestClient

if TYPE_CHECKING:
    from litestar import Litestar

README = Path(__file__).parent.parent / "README.md"
EXAMPLES = re.findall(r"^```python\n(.*?)^```", README.read_text(encoding="utf-8"), re.DOTALL | re.MULTILINE)


def run(example: str) -> dict[str, Any]:
    # a real module name, as Litestar resolves annotations through it
    namespace: dict[str, Any] = {"__name__": __name__}
    exec(compile(example, str(README), "exec"), namespace)  # noqa: S102
    return namespace


@pytest.mark.parametrize("example", EXAMPLES)
def test_example_runs(example: str) -> None:
    run(example)


async def test_failed_logins_example() -> None:
    [example] = [example for example in EXAMPLES if "FAILED_LOGINS" in example]
    app: Litestar = run(example)["app"]

    async with AsyncTestClient(app) as client:

        async def login(password: str) -> int:
            response = await client.post("/login", json={"email": "ann@example.com", "password": password})
            return response.status_code

        assert [await login("wrong") for _ in range(4)] == [401] * 4
        assert await login("correct") == 201
        assert [await login("wrong") for _ in range(6)] == [401] * 5 + [429]
        assert await login("correct") == 429
