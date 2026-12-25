import pytest

from litestar_ratelimit._rate import Rate, parse_rate, split_rates


@pytest.mark.parametrize(
    ("text", "rate"),
    [
        ("10/second", Rate(10, 1)),
        ("10/minute", Rate(10, 60)),
        ("10/hour", Rate(10, 3600)),
        ("10/day", Rate(10, 86_400)),
        ("10/week", Rate(10, 604_800)),
        ("10/2 minutes", Rate(10, 120)),
        ("10 per 2 hours", Rate(10, 7200)),
        ("10per2hours", Rate(10, 7200)),
        ("  5 PER Minute  ", Rate(5, 60)),
        ("1/30 days", Rate(1, 2_592_000)),
        ("1000000000/366 days", Rate(1_000_000_000, 31_622_400)),
    ],
)
def test_parse_rate(text: str, rate: Rate) -> None:
    assert parse_rate(text) == rate


@pytest.mark.parametrize(
    "text",
    [
        "",
        "   ",
        "10",
        "minute",
        "10/",
        "/minute",
        "10/month",
        "10/year",
        "10/fortnight",
        "10 minute",
        "-1/minute",
        "1.5/minute",
        "0/minute",
        "10/0 minutes",
        "10/minute extra",
        "5/second;100/day",
        "10/\u017fecond",
        "\u0661/minute",
        "1000000001/minute",
        "1/367 days",
        "1/53 weeks",
    ],
)
def test_parse_rate_rejects(text: str) -> None:
    with pytest.raises(ValueError, match="rate"):
        parse_rate(text)


@pytest.mark.parametrize(
    ("text", "rates"),
    [
        ("10/minute", ["10/minute"]),
        ("5/second;100/day", ["5/second", "100/day"]),
        (" 5/second , 100 per day ;1000/week ", ["5/second", "100 per day", "1000/week"]),
    ],
)
def test_split_rates(text: str, rates: list[str]) -> None:
    assert split_rates(text) == rates


@pytest.mark.parametrize("text", ["", " ", ";", "5/second;", ",5/second", "5/second;;1/day"])
def test_split_rates_rejects_empty_parts(text: str) -> None:
    with pytest.raises(ValueError, match="rate"):
        split_rates(text)
