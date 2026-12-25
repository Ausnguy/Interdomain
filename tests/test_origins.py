from interdomain.processing.origins import flatten_path, origin_asn


def test_origin_is_the_last_hop():
    assert origin_asn([64500, 64501, "64502"]) == 64502


def test_an_aggregate_has_no_single_origin():
    assert origin_asn([64500, [64501, 64502]]) is None
    assert origin_asn([]) is None
    assert origin_asn(None) is None


def test_flatten_path_inlines_as_sets():
    assert flatten_path([1, [2, 3], 4]) == [1, 2, 3, 4]
    assert flatten_path(None) is None
