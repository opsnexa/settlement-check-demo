"""Headless check that the Streamlit page runs end to end on the sample data."""

from pathlib import Path

from streamlit.testing.v1 import AppTest

APP = str(Path(__file__).resolve().parent.parent / "streamlit_app.py")


def test_sample_run_shows_summary_and_tables():
    app = AppTest.from_file(APP, default_timeout=60).run()
    assert not app.exception
    assert not app.metric  # nothing shown before a run

    next(b for b in app.button if b.label == "Run on sample data").click().run()
    assert not app.exception
    assert not app.error

    metrics = {m.label: m.value for m in app.metric}
    assert metrics["Orders checked"] == "98"
    assert set(metrics) == {
        "Orders checked", "Expected payout", "Actual payout", "Short-paid", "Possible return claims",
    }
    assert len(app.dataframe) == 3  # by reason, exceptions, ledger
