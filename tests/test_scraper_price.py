from scraper.scraper import parse_price


def test_parse_price_takes_the_amount_not_every_digit():
    assert parse_price("\r\n R 699 000 \r\n 1 ") == 699_000
    assert parse_price("R699,000") == 699_000
    assert parse_price("R 450 000") == 450_000
    assert parse_price("From R 1 250 000") == 1_250_000
    assert parse_price("POA") == 0 and parse_price("Request price") == 0 and parse_price("") == 0
