"""A fault of the technical-standard parser during automatic recognition (fictional documents)."""

import pytest
from technical_standard_synthetic import standard
from test_technical_standard_parser import Doc

import odos.pipeline as pipeline
from odos.artifact_names import DOCLING_RAW
from odos.pipeline import Outcome


def failing_standard_parser(monkeypatch):
    original = pipeline.parse

    def parse(raw, profile):
        if profile.mode == "technical_standard":
            raise IndexError("broken standard")
        return original(raw, profile)

    monkeypatch.setattr(pipeline, "parse", parse)


def run(tmp_path, modes=None):
    profiles = [pipeline.get(m) for m in modes] if modes else list(pipeline.PROFILES.values())
    return pipeline._run_structured(profiles, tmp_path, {}, lambda stage: None)


def test_a_fault_of_the_standard_parser_does_not_cost_a_law_its_result(tmp_path, monkeypatch, caplog):
    d = Doc(pages=1, header="")
    d.h("§ 1 Anwendungsbereich", 1).x("(1) Dieses erfundene Gesetz gilt fuer Quirlophone.", 1).h("§ 2 Begriffe", 1).x("(1) Quirlophone sind erdachte Instrumente.", 1)
    d.save(tmp_path / DOCLING_RAW)
    failing_standard_parser(monkeypatch)
    assert run(tmp_path).outcome == Outcome.COMPLETED
    assert "technical_standard parser failed" in caplog.text


@pytest.mark.parametrize("modes", [None, ["technical_standard"]])
def test_a_fault_of_the_standard_parser_stays_a_fault_when_nothing_else_reads_the_document(tmp_path, monkeypatch, modes):
    standard().save(tmp_path / DOCLING_RAW)
    failing_standard_parser(monkeypatch)
    with pytest.raises(IndexError):  # the API reports the job as failed and logs the traceback
        run(tmp_path, modes)
