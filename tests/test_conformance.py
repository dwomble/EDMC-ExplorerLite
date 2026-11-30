"""
End-to-end conformance test for EDMC-ExplorerLite: replays a full honk -> FSS -> DSS ->
exobiology -> sell journal sequence and checks the resulting DB state.

Run with:
    .venv/bin/python -m pytest tests/test_conformance.py -v --tb=short

`harness` (session-scoped, one shared Tk root for the whole test run) comes from conftest.py
-- see its docstring for why. `plugin` here is function-scoped and cycles
plugin_start3/plugin_stop fresh per test on that shared root.
"""
import pytest

from harness import TestHarness

from explorer.constants import CFG_SCAN_VALUE_THRESHOLD

@pytest.fixture
def pre_start():
    """Low scan value threshold so modest test values clear it."""
    return lambda request, harness: harness.config.set(CFG_SCAN_VALUE_THRESHOLD, 50000)

class TestFullWalkthrough:

    def test_full_walkthrough(self, harness:TestHarness) -> None:
        from explorer.context import Context
        from explorer.state import state as explorer_state
        harness.load_events("explorer_events.json")
        harness.play_sequence("full_walkthrough", 0.02)

        assert Context.store is not None and Context.panel is not None

        assert explorer_state.system_name == "Deltius"
        assert explorer_state.cmdr == "Testy"

        cmdr_id = Context.store.get_or_create_cmdr("Testy")
        system_id = Context.store.get_or_create_system(cmdr_id, 999000111, "Deltius")

        system = Context.store.get_system(system_id)
        assert system is not None
        assert system["honk_body_count"] == 3
        assert system["honk_non_body_count"] == 2
        assert system["all_bodies_found"] == 1
        assert system["fss_body_count"] == 3
        assert system["sold_at"] is not None # MultiSellExplorationData named this system

        flagged = Context.store.get_flagged_bodies(system_id)
        flagged_body_ids = {b["body_id"] for b in flagged}
        assert 1 in flagged_body_ids # Deltius A 1, metal rich -- should clear the (lowered) threshold

        body2 = Context.store.get_or_create_body(cmdr_id, system_id, 2, "Deltius A 2")
        genuses = Context.store.get_body_genuses(body2)
        assert len(genuses) == 1
        assert genuses[0]["genus"] == "Bacterium"

        body2_row = Context.store.get_body(body2)
        assert body2_row is not None
        assert body2_row["flagged_exobio"] == 1 # Bacterium's range tops out at 9.1M, above the 5M default threshold

        progress = Context.store.get_species_progress(body2)
        assert len(progress) == 1
        assert progress[0]["genus"] == "Bacterium"
        assert progress[0]["species"] == "Bacterium Aurasus"
        assert progress[0]["samples_taken"] == 3
        assert progress[0]["completed_at"] is not None
        assert progress[0]["confirmed_value"] == 1_000_000 # Bacterium Aurasus base value
        assert progress[0]["sold"] == 1
        # sold_value is the sample's own confirmed_value (an estimate) plus the first-logged
        # bonus (this body has no WasFootfalled -- unset defaults to "nobody has yet"), not
        # BioData's exact per-item Value+Bonus -- see on_sell_organic_data's docstring.
        assert progress[0]["sold_value"] == 5_000_000

        totals = Context.store.get_cmdr_totals(cmdr_id)
        assert totals is not None
        assert totals["actual_cartography_credits"] == 600_000
        assert totals["actual_exobiology_credits"] == 5_000_000

    def test_honk_only_records_heuristic(self, harness:TestHarness) -> None:
        from explorer.context import Context
        harness.load_events("explorer_events.json")
        harness.play_sequence("honk_only", 0.02)

        assert Context.store is not None and Context.panel is not None
        cmdr_id = Context.store.get_or_create_cmdr("Testy")
        system_id = Context.store.get_or_create_system(cmdr_id, 555000222, "QuietSpace")
        system = Context.store.get_system(system_id)
        assert system is not None
        assert system["honk_body_count"] == 1
        assert system["honk_hint"] == "probably quiet"

if __name__ == '__main__':
    pytest.main([__file__, '-v', '--tb=short'])
