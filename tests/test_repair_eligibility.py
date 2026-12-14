import pytest

from prima_act.benchmarks import correction_io, registration
from prima_act.wire import digest, encode


def test_underpowered_zero_harm_is_not_eligible():
    rows = [dict(id=str(i), group=str(i), harmed=False) for i in range(512)]
    four = registration.calibration_decision(rows[:4])
    assert four["upper95"] > .52 and not four["gate_passed"]
    almost = registration.calibration_decision(rows[:-1])
    assert almost["upper95"] < .01 and not almost["gate_passed"]
    full = registration.calibration_decision(rows)
    assert full["gate_passed"] and full["upper95"] == pytest.approx(.005834, abs=.000001)
    assert not registration.calibration_decision(rows, diagnostic=True)["gate_passed"]
    rows[0]["harmed"] = rows[1]["harmed"] = True
    failed = registration.calibration_decision(rows)
    assert not failed["gate_passed"] and failed["fallback"] == "full100"
    with pytest.raises(ValueError, match="duplicate"):
        registration.calibration_decision(rows[:-1] + rows[:1])


def test_private_frame_counts_families_without_opening_truth(tmp_path):
    cases = [dict(id=str(i), group=str(i), question=str(i), candidates=[dict(answer=str(i))]) for i in range(200)]
    frame = dict(schema=1, kind="B06-development-frame", packet_sha256="c" * 64,
                 families={c["group"]: digest(encode(c["group"])) for c in cases}, exposed=[], held_out=[])
    def check(rows):
        path = tmp_path / "frame.json"
        path.write_bytes(encode(frame))
        return correction_io.check_frame(rows, "c" * 64, path, digest(encode(frame)))
    assert check(cases)["missing_groups"] == 0
    assert check(cases[:1])["missing_groups"] == 199
    with pytest.raises(ValueError, match="duplicate"):
        check(cases + cases[:1])
    with pytest.raises(ValueError, match="relabel"):
        check(cases[:-1] + [cases[0] | dict(id="199", group="199")])
    for key in ("exposed", "held_out"):
        frame[key] = [frame["families"]["0"]]
        with pytest.raises(ValueError, match="overlap"):
            check(cases)
        frame[key] = []
    frame["families"]["1"] = frame["families"]["0"]
    assert check(cases)["missing_groups"] == 1
