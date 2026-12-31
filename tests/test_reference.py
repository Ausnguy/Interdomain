import pytest

from interdomain.processing.reference import Rpki, parse_as_names, parse_built_at, parse_ris_whois


def test_ris_whois_keeps_every_origin_and_skips_the_rest():
    routes = parse_ris_whois(["% comment\n", "\n", "1\t10.0.0.0/8\t300\n", "2\t10.0.0.0/8\t12\n", "{3,4}\t10.1.0.0/16\t9\n"])
    assert routes == {"10.0.0.0/8": {1: 300, 2: 12}}


@pytest.mark.parametrize(
    "line, name, country",
    [
        ("13335 CLOUDFLARENET - Cloudflare, Inc., US", "Cloudflare, Inc.", "US"),
        ("8359 MTS MTS PJSC, RU", "MTS PJSC", "RU"),
        ('9049 ERTH-AS JSC "ER-Telecom Holding", RU', 'JSC "ER-Telecom Holding"', "RU"),
        ('5 DMKD-AS METALLURGICAL PLANT", UA', "METALLURGICAL PLANT", "UA"),
        ("1155 SURF B.V., NL", "SURF B.V.", "NL"),
        ("218095 akdeniznet33 Akdeniznet Limited Sirketi, TR", "Akdeniznet Limited Sirketi", "TR"),
        ("39603 P4NET P4 Sp. z o.o., PL", "P4 Sp. z o.o.", "PL"),
        ("8997 ASN-SPBNIT Some Telecom JSC, RU", "Some Telecom JSC", "RU"),
        ("7 UK-MOD, GB", "UK-MOD", "GB"),
        ("9 NOCOUNTRY", "NOCOUNTRY", None),
        ("10 UNKNOWN - Whoever, ZZ", "Whoever", None),
    ],
)
def test_as_names(line, name, country):
    network = next(iter(parse_as_names([line]).values()))
    assert (network.name, network.country) == (name, country)


@pytest.fixture
def rpki():
    return Rpki.from_csv(
        [
            "ASN,IP Prefix,Max Length,Trust Anchor,Expires\n",
            "AS1,192.0.2.0/24,24,ripe,1798726655\n",
            "AS2,2001:db8::/32,40,ripe,1798726655\n",
            "AS0,198.51.100.0/24,24,ripe,1798726655\n",
        ]
    )


@pytest.mark.parametrize(
    "prefix, origin, state",
    [
        ("192.0.2.0/24", 1, "valid"),
        ("192.0.2.0/24", 9, "invalid_origin"),
        ("192.0.2.128/25", 1, "invalid_length"),
        ("192.0.2.128/25", 9, "invalid_origin"),
        ("203.0.113.0/24", 1, "not_found"),
        ("192.0.0.0/16", 1, "not_found"),
        ("2001:db8:100::/40", 2, "valid"),
        ("2001:db8:100::/48", 2, "invalid_length"),
        # AS0 means nobody may announce it.
        ("198.51.100.0/24", 1, "invalid_origin"),
    ],
)
def test_route_origin_validation(rpki, prefix, origin, state):
    assert rpki.validate(prefix, origin)[0] == state


def test_the_dump_says_when_it_was_made():
    assert parse_built_at(["% \n", "% This file was generated at Fri Dec 25 07:59:22 UTC 2026.\n"]) == 1798185562
    assert parse_built_at(["% nothing\n"]) is None
