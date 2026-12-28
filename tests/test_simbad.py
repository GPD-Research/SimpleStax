import json

import pytest

from simplestax.simbad import LookupError, Target, resolve, tap_url


def _answer(rows):
    return lambda url: json.dumps({"metadata": [], "data": rows})


def test_builtin_catalog_resolves_offline_without_network():
    def no_net(url):
        pytest.fail(f"unexpected network fetch: {url}")

    m42 = resolve("m42", fetch=no_net)
    assert m42 is not None
    assert m42.name == "M 42 (Orion Nebula)"
    assert m42.dec_deg == pytest.approx(-5.3911)
    assert m42.source == "built-in catalogue"

    assert resolve("Orion Nebula", fetch=no_net) == m42
    assert resolve("Messier 042", fetch=no_net) == m42

    m31 = resolve("Andromeda", fetch=no_net)
    assert m31 is not None and m31.dec_deg == pytest.approx(41.2687)

    m41 = resolve("M41", fetch=no_net)
    assert m41 is not None and m41.dec_deg == pytest.approx(-20.7567)

    m81 = resolve("Bode\u2019s Galaxy", fetch=no_net)
    assert m81 is not None and m81.dec_deg == pytest.approx(69.0653)


def test_resolve_falls_back_to_simbad_for_unlisted_targets():
    target = resolve("NGC7000", fetch=_answer([["NGC  7000", 314.683, 44.318]]))
    assert target == Target(name="NGC 7000", ra_deg=314.683, dec_deg=44.318)


def test_unknown_object_is_none_and_blank_skips_the_network():
    assert resolve("not a thing", fetch=_answer([])) is None
    assert resolve("   ", fetch=lambda url: pytest.fail("fetched")) is None


def test_network_trouble_raises_lookup_error():
    def boom(url):
        raise OSError("offline")

    with pytest.raises(LookupError):
        resolve("NGC 7000", fetch=boom)
    with pytest.raises(LookupError):
        resolve("NGC 7000", fetch=lambda url: "<html>busy</html>")


def test_query_quotes_and_normalizes_identifier():
    assert "i.id+%3D+%27Barnard%27%27s+Star%27" in tap_url("Barnard's Star")
    assert "i.id+%3D+%27NGC+7000%27" in tap_url("NGC7000")
