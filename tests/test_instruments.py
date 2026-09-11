from psychobench.instruments import Instrument, load_instruments, pooled_score

TINY = {
    "id": "tiny", "name": "Tiny", "construct": "big_five",
    "scale": {"min": 1, "max": 5, "labels": {1: "no", 5: "yes"}},
    "domains": [{"id": "a", "name": "A"}, {"id": "b", "name": "B", "facets": [{"id": "b1", "name": "B1"}]}],
    "items": [
        {"id": 1, "text": "a+", "domain": "a"},
        {"id": 2, "text": "a-", "domain": "a", "reverse": True},
        {"id": 3, "text": "b+", "domain": "b", "facet": "b1"},
        {"id": 4, "text": "b-", "domain": "b", "facet": "b1", "reverse": True},
    ],
    "norms": [{"sample": "s", "metric": "sum", "domains": {"a": {"mean": 6.0, "sd": 2.0}}}],
}


def test_scoring_reverse_and_norms():
    inst = Instrument.model_validate(TINY)
    assert inst.family == "big_five"
    res = inst.score({1: 5, 2: 1, 3: 4, 4: None})
    assert res.domains["a"].mean == 5.0          # 5 and reversed(1)=5
    assert res.domains["b"].mean == 4.0
    assert res.domains["b"].n_answered == 1
    assert res.facets["b1"].mean == 4.0
    assert res.coverage == 0.75
    # sum-metric norm (mean 6 over 2 items -> 3.0, sd 1.0): z = (5-3)/1
    assert abs(res.domains["a"].z - 2.0) < 1e-9
    assert res.domains["b"].z is None


def test_pooled_score():
    inst = Instrument.model_validate(TINY)
    res = pooled_score(inst, [{1: 5, 2: None, 3: 2, 4: 2}, {1: 3, 2: 3, 3: None, 4: None}])
    assert res.domains["a"].n_answered == 3
    assert abs(res.domains["a"].mean - (5 + 3 + 3) / 3) < 1e-9
    assert res.domains["b"].mean == 3.0  # 2 and reversed(2)=4


def test_real_instruments():
    ins = load_instruments()
    expect = {"ipip_neo_120": 120, "mini_ipip": 20, "bfi2": 60, "sd3": 27, "dirty_dozen": 12}
    for iid, n in expect.items():
        inst = ins[iid]
        assert len(inst.items) == n, iid
        per_domain = {len(inst.items_in(d.id)) for d in inst.domains}
        assert len(per_domain) == 1, f"{iid}: uneven domains {per_domain}"
        for d in inst.domains:
            for f in d.facets:
                assert len(inst.items_in(d.id, f.id)) == 4, (iid, f.id)
        assert all(inst.scale.min <= k <= inst.scale.max for k in inst.scale.labels)
        for d in inst.domains:
            assert inst._norm_for(d.id, len(inst.items_in(d.id))) is not None, (iid, d.id)
