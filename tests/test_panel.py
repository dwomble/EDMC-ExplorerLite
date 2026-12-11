"""
Unit tests for the compact panel (explorer/ui/panel.py) and prefs (explorer/ui/prefs.py).

Run with:
    .venv/bin/python -m pytest tests/test_panel.py -v --tb=short

`harness` (a fresh plugin per test) comes from conftest.py.
"""
import tkinter as tk
from tkinter import ttk
import sqlite3
import pytest
from pathlib import Path
from typing import Any, Generator, cast

from harness import TestHarness
import tests.edmc.requests as mock_requests
from explorer.db.store import ExplorerStore
from explorer.ui.panel import _credits_range, system_status_text, system_header_line, system_body_count_text, MAX_SPECIES_LABEL_CHARS, GENUS_COLOR, ExplorerPanel, LINE_HEIGHT_PX
from explorer.state import ExplorerState
from explorer.util import now_iso
from explorer.constants import PLUGIN_NAME, CFG_PANEL_ENABLED, CFG_SCAN_VALUE_THRESHOLD, CFG_OVERLAY_RADAR_ENABLED, CFG_EXOBIO_VALUE_THRESHOLD, DEFAULT_EXOBIO_VALUE_THRESHOLD, CFG_BODY_SORT, DEFAULT_BODY_SORT

@pytest.fixture
def store(tmp_path) -> Generator[ExplorerStore, None, None]:
    s = ExplorerStore(tmp_path / "explorer.sqlite")
    yield s
    s.close()

def _panel_lines() -> list[str]:
    """
    Flatten the panel's children into one string per visual "line", for substring assertions.
    Plain rows are a single th.Label with a "text" option; a gridded table (see panel.py's
    _render_table) is a Frame whose grid children get grouped by row and space-joined back into
    an equivalent line, so callers don't need to know whether a given row is columnar or not.
    """
    from explorer.context import Context
    assert Context.panel is not None
    lines:list[str] = []
    # sorted by grid row, not creation order -- a widget rebuilt out of sync with its siblings
    # (e.g. the header changing while a body row stays put) otherwise lands at the wrong index
    children:list[tk.Widget] = sorted(cast(list[tk.Widget], Context.panel.scroll.interior.winfo_children()), key=lambda c: int(c.grid_info()["row"]))
    for child in children:
        if isinstance(child, tk.Frame):
            rows:dict[int, dict[int, str]] = {}
            for cell in child.winfo_children():
                widget:tk.Widget = cast(tk.Widget, cell) # always a Label here, never a Toplevel
                info = widget.grid_info()
                rows.setdefault(int(info["row"]), {})[int(info["column"])] = widget["text"]
            for row_index in sorted(rows):
                cells = rows[row_index]
                lines.append(" ".join(cells[c] for c in sorted(cells)))
        else:
            lines.append(child["text"])
    return lines

def _find_label(widget:tk.Widget, text:str) -> tk.Widget|None:
    """ Depth-first search for the th.Label showing this text. """
    for child in widget.winfo_children():
        if isinstance(child, tk.Toplevel): continue
        if "text" in child.keys() and child.cget("text") == text:
            return child
        found:tk.Widget|None = _find_label(child, text)
        if found is not None:
            return found
    return None

def _row_cell(label:tk.Widget, column:int) -> tk.Widget:
    """ The cell at a given column in label's own gridded row. """
    row:int = int(label.grid_info()["row"])
    return next(
        c for c in label.master.winfo_children()
        if not isinstance(c, tk.Toplevel) and int(c.grid_info()["row"]) == row and int(c.grid_info()["column"]) == column
    )

class TestCreditsRange:

    def test_shared_unit_suffix_is_shown_once(self) -> None:
        assert _credits_range(12_200_000, 16_300_000) == "12.2-16.3M Cr"

    def test_mismatched_unit_suffix_shows_both_in_full(self) -> None:
        assert _credits_range(500_000, 16_300_000) == "500K Cr-16.3M Cr"

    def test_collapses_to_a_single_value_when_min_equals_max(self) -> None:
        assert _credits_range(1_000_000, 1_000_000) == "1M Cr"

def _system(store:ExplorerStore, system_id:int) -> sqlite3.Row:
    row:sqlite3.Row|None = store.get_system(system_id)
    assert row is not None
    return row

class TestSystemStatusText:
    """ Honk -> FSS -> DSS/Sample/"DSS + Sample" -> Done. Needs a real store now (checking
    per-body DSS/sample status), not just a dict standing in for a sqlite3.Row. """

    def test_before_honking(self, store:ExplorerStore) -> None:
        cmdr_id = store.get_or_create_cmdr("Testy")
        system_id = store.get_or_create_system(cmdr_id, 1, "Deltius")
        assert system_status_text(store, _system(store, system_id)) == "Honk"

    def test_quiet_system_is_done_even_mid_fss(self, store:ExplorerStore) -> None:
        cmdr_id = store.get_or_create_cmdr("Testy")
        system_id = store.get_or_create_system(cmdr_id, 1, "Deltius")
        store.update_system(system_id, honk_body_count=1, honk_hint="probably quiet", all_bodies_found=0)
        assert system_status_text(store, _system(store, system_id)) == "Done"

    def test_fss_shown_until_all_bodies_found(self, store:ExplorerStore) -> None:
        """ FSS stays shown for the whole pass, even once a body is already flagged -- FSS
        must finish before DSS/Sample/Done are even considered. """
        cmdr_id = store.get_or_create_cmdr("Testy")
        system_id = store.get_or_create_system(cmdr_id, 1, "Deltius")
        store.update_system(system_id, honk_body_count=7, honk_hint="worth a full scan", all_bodies_found=0)
        body_pk = store.get_or_create_body(cmdr_id, system_id, 1, "Deltius A 1", "Planet")
        store.update_body(body_pk, flagged_value=1, estimated_scan_value=1_000_000)
        assert system_status_text(store, _system(store, system_id)) == "FSS"

    def test_dss_once_fss_completes_with_an_unmapped_flagged_body(self, store:ExplorerStore) -> None:
        cmdr_id = store.get_or_create_cmdr("Testy")
        system_id = store.get_or_create_system(cmdr_id, 1, "Deltius")
        store.update_system(system_id, honk_body_count=1, honk_hint="worth a full scan", all_bodies_found=1)
        body_pk = store.get_or_create_body(cmdr_id, system_id, 1, "Deltius A 1", "Planet")
        store.update_body(body_pk, flagged_value=1, estimated_scan_value=1_000_000)
        assert system_status_text(store, _system(store, system_id)) == "DSS"

    def test_sample_once_mapped_with_active_species(self, store:ExplorerStore) -> None:
        cmdr_id = store.get_or_create_cmdr("Testy")
        system_id = store.get_or_create_system(cmdr_id, 1, "Deltius")
        store.update_system(system_id, honk_body_count=1, honk_hint="worth a full scan", all_bodies_found=1)
        body_pk = store.get_or_create_body(cmdr_id, system_id, 1, "Deltius A 1", "Planet")
        store.update_body(body_pk, has_biological_signals=1, mapped_at="2026-08-17T00:00:00Z")
        store.get_or_create_species_progress(body_pk, "Bacterium")
        assert system_status_text(store, _system(store, system_id)) == "Sample"

    def test_dss_and_sample_combine(self, store:ExplorerStore) -> None:
        cmdr_id = store.get_or_create_cmdr("Testy")
        system_id = store.get_or_create_system(cmdr_id, 1, "Deltius")
        store.update_system(system_id, honk_body_count=2, honk_hint="worth a full scan", all_bodies_found=1)
        unmapped_pk = store.get_or_create_body(cmdr_id, system_id, 1, "Deltius A 1", "Planet")
        store.update_body(unmapped_pk, flagged_value=1, estimated_scan_value=1_000_000)
        mapped_pk = store.get_or_create_body(cmdr_id, system_id, 2, "Deltius A 2", "Planet")
        store.update_body(mapped_pk, has_biological_signals=1, mapped_at="2026-08-17T00:00:00Z")
        store.get_or_create_species_progress(mapped_pk, "Bacterium")
        assert system_status_text(store, _system(store, system_id)) == "DSS + Sample"

    def test_done_once_fully_sampled_and_mapped(self, store:ExplorerStore) -> None:
        cmdr_id = store.get_or_create_cmdr("Testy")
        system_id = store.get_or_create_system(cmdr_id, 1, "Deltius")
        store.update_system(system_id, honk_body_count=1, honk_hint="worth a full scan", all_bodies_found=1)
        body_pk = store.get_or_create_body(cmdr_id, system_id, 1, "Deltius A 1", "Planet")
        store.update_body(body_pk, has_biological_signals=1, mapped_at="2026-08-17T00:00:00Z")
        progress_id = store.get_or_create_species_progress(body_pk, "Bacterium")
        store.update_species_progress(progress_id, completed_at="2026-08-17T00:00:00Z")
        assert system_status_text(store, _system(store, system_id)) == "Done"

    def test_header_line_prepends_the_system_name(self, store:ExplorerStore) -> None:
        cmdr_id = store.get_or_create_cmdr("Testy")
        system_id = store.get_or_create_system(cmdr_id, 1, "Deltius")
        store.update_system(system_id, honk_body_count=7, honk_hint="worth a full scan", all_bodies_found=0)
        assert system_header_line(store, _system(store, system_id)) == "Deltius — 7 bodies — FSS"

    def test_body_count_text_is_the_known_count_not_fss_progress(self, store:ExplorerStore) -> None:
        cmdr_id = store.get_or_create_cmdr("Testy")
        system_id = store.get_or_create_system(cmdr_id, 1, "Deltius")
        assert system_body_count_text(_system(store, system_id)) == "" # not honked yet

        store.update_system(system_id, honk_body_count=1)
        assert system_body_count_text(_system(store, system_id)) == "1 body"

        store.update_system(system_id, honk_body_count=7)
        assert system_body_count_text(_system(store, system_id)) == "7 bodies"

class TestPanelStates:

    def test_idle_state_is_a_single_line(self, harness:TestHarness) -> None:
        from explorer.context import Context
        assert Context.store is not None and Context.panel is not None
        lines = _panel_lines()
        assert lines == ["Explorer — idle"]

    def test_refresh_does_not_rebuild_widgets_when_content_is_unchanged(self, harness:TestHarness) -> None:
        """
        Real-world regression: refresh() used to destroy and recreate every Label/Frame on
        every single call, even when the new content was identical to what was already
        showing -- a visible flicker on essentially any journal/dashboard event (landing,
        flying, scanning...), not just ones that actually changed the display. refresh()
        should leave the existing widgets alone when nothing actually changed.
        """
        from explorer.context import Context
        harness.load_events("explorer_events.json")
        harness.play_sequence("honk_only", 0.02)

        assert Context.panel is not None
        before = list(Context.panel.scroll.interior.winfo_children())
        assert before # sanity check: something is actually showing

        Context.panel.refresh() # same state, nothing changed

        after = list(Context.panel.scroll.interior.winfo_children())
        assert before == after # same widget objects, not just equal text -- never destroyed

    def test_refresh_only_rebuilds_the_row_that_changed(self, harness:TestHarness) -> None:
        """
        A row unrelated to whatever changed shouldn't be touched either -- e.g. scanning a
        sample on one body, or a new flagged body appearing, shouldn't flicker the system
        summary line above it.
        """
        from explorer.context import Context
        from explorer.state import state as explorer_state

        harness.load_events("explorer_events.json")
        harness.play_sequence("honk_only", 0.02)

        assert Context.store is not None and Context.panel is not None
        assert explorer_state.cmdr_id is not None and explorer_state.system_id is not None
        summary_row_before = Context.panel.scroll.interior.winfo_children()[0]

        # Add a flagged body -- a new row should appear, but the summary line's own widget
        # (row 0, unrelated to this body) must not be touched.
        body_pk:int = Context.store.get_or_create_body(explorer_state.cmdr_id, explorer_state.system_id, 1, "QuietSpace A 1")
        Context.store.update_body(body_pk, flagged_value=1, estimated_scan_value=1_000_000)
        Context.panel.refresh()

        rows_after = Context.panel.scroll.interior.winfo_children()
        assert len(rows_after) == 2, rows_after
        assert rows_after[0] is summary_row_before # untouched -- same object

    def test_honk_state_shows_counts_and_verdict(self, harness:TestHarness) -> None:
        from explorer.context import Context
        harness.load_events("explorer_events.json")
        harness.play_sequence("honk_only", 0.02)

        assert Context.store is not None and Context.panel is not None
        lines = _panel_lines()
        assert lines[0] == "QuietSpace — 1 body — Done"

    def test_full_walkthrough_shows_flagged_bodies_section(self, harness:TestHarness) -> None:
        from explorer.context import Context
        harness.config.set("EDMCExplorerLite_ScanValueThreshold", 50000)
        harness.load_events("explorer_events.json")
        harness.play_sequence("full_walkthrough", 0.02)

        assert Context.store is not None and Context.panel is not None
        lines = _panel_lines()
        assert lines[0].startswith("Deltius —")
        assert any(line.startswith("A 1 ") for line in lines)

    def test_flagged_body_shows_before_full_system_fss_sweep(self, harness:TestHarness) -> None:
        """
        Regression test: flagged bodies (value/exobio) used to be gated behind
        FSSAllBodiesFound, so a body scanned directly (without sweeping the whole system map
        first) never showed up. This sequence never fires FSSAllBodiesFound at all.
        """
        from explorer.context import Context
        harness.config.set("EDMCExplorerLite_ScanValueThreshold", 50000)
        harness.load_events("explorer_events.json")
        harness.play_sequence("partial_scan_no_full_fss", 0.02)

        assert Context.store is not None and Context.panel is not None
        lines = _panel_lines()
        assert any(line.endswith("FSS") for line in lines)
        assert any(line.startswith("A 1 ") for line in lines)

    def test_sort_pref_orders_the_bodies(self, harness:TestHarness) -> None:
        from explorer.context import Context
        from explorer.state import state as explorer_state
        harness.load_events("explorer_events.json")
        harness.play_sequence("honk_only", 0.02)

        assert Context.store is not None and Context.panel is not None
        assert explorer_state.cmdr_id is not None and explorer_state.system_id is not None

        for body_id, num, value, dist in ((1, 9, 1_000_000, 100), (2, 10, 3_000_000, 300), (3, 2, 2_000_000, 200)):
            pk:int = Context.store.get_or_create_body(explorer_state.cmdr_id, explorer_state.system_id, body_id, f"QuietSpace {num}")
            Context.store.update_body(pk, flagged_value=1, estimated_scan_value=value, was_discovered=1, was_mapped=1, distance_ls=dist)

        for mode, expected in (("Name", [2, 9, 10]), ("Value", [10, 2, 9]), ("Distance", [9, 2, 10])): # name order is numeric-aware
            harness.config.set(CFG_BODY_SORT, mode)
            Context.panel.refresh()
            lines = _panel_lines()
            pos:dict[int, int] = {n: next(i for i, line in enumerate(lines) if line.startswith(f"{n} ")) for n in (2, 9, 10)}
            assert sorted(pos, key=lambda n: pos[n]) == expected, (mode, lines)

        harness.config.set(CFG_BODY_SORT, DEFAULT_BODY_SORT) # shared config would leak into later tests

    def test_long_names_fall_back_to_genus_codes(self, harness:TestHarness) -> None:
        """ Same two genera must not read "2 possibilities" just because a tied species made the names too long. """
        from explorer.context import Context
        assert Context.panel is not None
        items:list[dict] = [
            {"name": "Bacterium Cerbrus/Tela", "genera": ["Bacterium"]},
            {"name": "Stratum Tectonicas", "genera": ["Stratum"]},
        ]

        assert Context.panel._collapse_prediction_names(items, joiner="+") == "Bac.+Str."

    def test_binary_star_system_is_quiet(self, harness:TestHarness) -> None:
        """ A system with no planets at all (e.g. a bare binary) has nothing to flag -- just the
        top summary line, no extra "nothing found" commentary. """
        from explorer.context import Context
        harness.load_events("explorer_events.json")
        harness.play_sequence("binary_star_only_system", 0.02)

        assert Context.store is not None and Context.panel is not None
        lines = _panel_lines()
        assert lines == ["Starrock — 2 bodies — Done"], lines

    def test_exobio_line_shows_progress_then_drops_once_done(self, harness:TestHarness) -> None:
        """
        Regression test for the progressive-detail redesign: a flagged body's exobio line
        should read as a generic "genus ~value" guess, become "species, sampling distance,
        value" once sampling starts, and disappear once that genus is fully sampled -- not
        keep showing a stale "exobio~9M Cr" label throughout.
        """
        from explorer.context import Context
        harness.load_events("explorer_events.json")
        events = harness.events["full_walkthrough"]

        # "Log" and "Sample" ScanType both count as real samples (see SAMPLE_SCAN_TYPES in
        # handlers_exobiology.py) -- stop after the 2nd one (Log, then the first Sample) for 2/3.
        increments_seen:int = 0
        cutoff:int = len(events)
        for i, event in enumerate(events):
            if event.get("event") == "ScanOrganic" and event.get("ScanType") in ("Log", "Sample"):
                increments_seen += 1
                if increments_seen == 2:
                    cutoff = i + 1
                    break

        for event in events[:cutoff]:
            harness.fire_event(event)

        assert Context.store is not None and Context.panel is not None
        lines = _panel_lines()
        # 5M Cr, not 1M -- this fixture's body has no WasFootfalled (unset defaults to "nobody
        # has yet"), so the shown value is Full (base 1M x5 first-logged bonus), not Base.
        assert any("2/3 Bacterium Aurasus 500m 5M Cr" in line for line in lines)

        for event in events[cutoff:]:
            harness.fire_event(event)

        lines = _panel_lines()
        # Both the flagged-list line and the on-body detail table should vanish once the
        # genus is fully sampled -- not just one or the other.
        assert not any("Bacterium" in line for line in lines)

    def test_confirmed_unsampled_genus_lists_possible_species(self, harness:TestHarness) -> None:
        """
        A genus confirmed via SAASignalsFound but not yet sampled used to show a generic
        "Bacterium sp." placeholder -- not useful, since we already have a Scan-time
        prediction (still sitting in genus_predictions) narrowing which species it's likely
        to be. Should list those instead, genus once + species epithets joined by "/".
        """
        from explorer.context import Context
        from explorer.state import state as explorer_state

        harness.load_events("explorer_events.json")
        harness.play_sequence("honk_only", 0.02)

        assert Context.store is not None and Context.panel is not None
        assert explorer_state.cmdr_id is not None and explorer_state.system_id is not None
        body_pk:int = Context.store.get_or_create_body(explorer_state.cmdr_id, explorer_state.system_id, 1, "QuietSpace A 1")
        Context.store.replace_genus_predictions(body_pk, [
            ("Bacterium", "Bacterium Acies", 0.9),
            ("Bacterium", "Bacterium Aurasus", 0.8),
        ])

        assert Context.panel._possible_species_label(body_pk, "Bacterium") == "Bacterium Acies/Aurasus"

    def test_confirmed_genus_value_narrows_not_widens(self, harness:TestHarness) -> None:
        """
        Real-world regression: confirming a genus via SAASignalsFound used to fall back to that
        genus's FULL unnarrowed value range (estimate_genus_range), discarding the Scan-time
        species-level prediction that had already narrowed it down -- so the estimate widened
        after mapping instead of narrowing. Concha's full range is ~2.35-16.78M, but this body's
        conditions only ever matched "Concha Aureolas" (~7.77M exact) -- confirming the genus
        should keep that narrowed range, not fall back to the wider one.
        """
        from explorer.context import Context
        from explorer.state import state as explorer_state

        harness.load_events("explorer_events.json")
        harness.play_sequence("honk_only", 0.02)

        assert Context.store is not None and Context.panel is not None
        assert explorer_state.cmdr_id is not None and explorer_state.system_id is not None
        body_pk:int = Context.store.get_or_create_body(explorer_state.cmdr_id, explorer_state.system_id, 1, "QuietSpace A 1")
        Context.store.replace_genus_predictions(body_pk, [("Concha", "Concha Aureolas", 1.0)])
        progress_id:int = Context.store.get_or_create_species_progress(body_pk, "Concha") # SAASignalsFound: genus confirmed

        row = Context.store.get_species_progress_row(progress_id)
        assert row is not None
        value_min, value_max = Context.panel._exobio_row_range(row)
        assert (value_min, value_max) == (7_774_700, 7_774_700), (value_min, value_max)

    def test_possible_species_label_falls_back_without_any_prediction(self, harness:TestHarness) -> None:
        """ A genus with no species-level prediction data (or none matching this body) falls
        back to the old generic placeholder rather than an empty label. """
        from explorer.context import Context
        from explorer.state import state as explorer_state

        harness.load_events("explorer_events.json")
        harness.play_sequence("honk_only", 0.02)

        assert Context.store is not None and Context.panel is not None
        assert explorer_state.cmdr_id is not None and explorer_state.system_id is not None
        body_pk:int = Context.store.get_or_create_body(explorer_state.cmdr_id, explorer_state.system_id, 1, "QuietSpace A 1")

        assert Context.panel._possible_species_label(body_pk, "Anemone") == "Anemone sp."

    def test_possible_species_label_truncates_when_too_long(self, harness:TestHarness) -> None:
        """ Many tied candidates should truncate rather than run the row on indefinitely. """
        from explorer.context import Context
        from explorer.state import state as explorer_state

        harness.load_events("explorer_events.json")
        harness.play_sequence("honk_only", 0.02)

        assert Context.store is not None and Context.panel is not None
        assert explorer_state.cmdr_id is not None and explorer_state.system_id is not None
        body_pk:int = Context.store.get_or_create_body(explorer_state.cmdr_id, explorer_state.system_id, 1, "QuietSpace A 1")
        Context.store.replace_genus_predictions(body_pk, [
            ("Bacterium", "Bacterium Acies", 0.99),
            ("Bacterium", "Bacterium Alcyoneum", 0.98),
            ("Bacterium", "Bacterium Aurasus", 0.97),
            ("Bacterium", "Bacterium Bullaris", 0.96),
            ("Bacterium", "Bacterium Cerbrus", 0.95),
        ])

        label:str = Context.panel._possible_species_label(body_pk, "Bacterium")
        assert len(label) <= MAX_SPECIES_LABEL_CHARS
        assert label.startswith("Bacterium Acies"), label # best-confidence candidate survives truncation

    def test_predicted_genus_line_is_superseded_by_confirmed_genus(self, harness:TestHarness) -> None:
        """
        Regression test for the pre-DSS genus predictor: a landable body whose Scan properties
        match known genera's conditions should show a "?<genus/species> ..." guess (unconfirmed,
        marked with "?") in the flagged-body list before any DSS data exists, and once
        SAASignalsFound later confirms what's there, the tag should switch to a scanned/total
        count (see _flagged_body_row) rather than the predicted guess (and the body should
        stay listed, not read as "nothing flagged").
        """
        from explorer.context import Context
        harness.load_events("explorer_events.json")
        events = harness.events["predicted_then_confirmed"]

        confirm_index:int = next(i for i, e in enumerate(events) if e.get("event") == "SAASignalsFound")
        for event in events[:confirm_index]:
            harness.fire_event(event)

        assert Context.store is not None and Context.panel is not None
        lines = _panel_lines()
        assert any(line.startswith("A 1 ") and "?" in line for line in lines), lines
        # Regression: a predicted-only (unconfirmed) body used to still count as "nothing
        # flagged", printing that line right above the predicted body below it.
        assert not any("Nothing flagged" in line for line in lines), lines

        harness.fire_event(events[confirm_index])

        lines = _panel_lines()
        assert any(line.startswith("A 1 ") and "0 of 1 scanned" in line for line in lines), lines

    def test_unconfirmed_genus_guess_shows_a_value_range_not_a_single_number(self, harness:TestHarness) -> None:
        """
        Regression test: a genus-only guess (no species-level narrowing available for that
        genus, e.g. Anemone -- see species_conditions.py's scope) used to show just the top of
        that genus's value range as a single "estimated" number, reading as more precise than
        it really is -- the actual species present could be worth far less. Should show the
        full min-max range instead.
        """
        from explorer.context import Context
        from explorer.state import state as explorer_state

        harness.load_events("explorer_events.json")
        harness.play_sequence("honk_only", 0.02)

        assert Context.store is not None and Context.panel is not None
        assert explorer_state.cmdr_id is not None and explorer_state.system_id is not None
        body_pk:int = Context.store.get_or_create_body(explorer_state.cmdr_id, explorer_state.system_id, 1, "QuietSpace A 1")
        Context.store.replace_genus_predictions(body_pk, [("Anemone", None, 0.9)])

        best:list[dict] = Context.panel._best_predictions(body_pk)
        assert len(best) == 1, best
        assert best[0]["value_min"] < best[0]["value_max"], "test premise: Anemone should have a real min-max spread"

        rendered:tuple[str, str, str] = Context.panel._predicted_genus_row(best[0], confirmed_signal=False, was_footfalled=True)
        assert "-" in rendered[2], rendered # e.g. "1.5-3.4M Cr", not a single number

    def test_predicted_row_has_no_uncertainty_marker_once_narrowed_to_one_species(self, harness:TestHarness) -> None:
        """
        Regression: "~" used to be prepended unconditionally for any not-yet-confirmed genus,
        even once Scan-time narrowing had already collapsed the candidates to a single species
        -- species values are fixed, so that number is already exact, not an estimate.
        """
        from explorer.context import Context
        from explorer.state import state as explorer_state

        harness.load_events("explorer_events.json")
        harness.play_sequence("honk_only", 0.02)

        assert Context.store is not None and Context.panel is not None
        assert explorer_state.cmdr_id is not None and explorer_state.system_id is not None
        body_pk:int = Context.store.get_or_create_body(explorer_state.cmdr_id, explorer_state.system_id, 1, "QuietSpace A 1")
        Context.store.replace_genus_predictions(body_pk, [("Bacterium", "Bacterium Alcyoneum", 1.0)])

        best:list[dict] = Context.panel._best_predictions(body_pk)
        assert len(best) == 1, best
        assert best[0]["value_min"] == best[0]["value_max"], "test premise: a single candidate is already exact"

        rendered:tuple[str, str, str] = Context.panel._predicted_genus_row(best[0], confirmed_signal=False, was_footfalled=True)
        assert not rendered[2].startswith("~"), rendered

    def test_confirmed_genus_row_has_no_uncertainty_marker_once_narrowed_to_one_species(self, harness:TestHarness) -> None:
        """ Same fix, on the on-body detail row (_exobio_progress_row): a genus confirmed via
        SAASignalsFound but not yet sampled, narrowed to one surviving candidate species, is
        already an exact value -- not an estimate. """
        from explorer.context import Context
        from explorer.state import state as explorer_state

        harness.load_events("explorer_events.json")
        harness.play_sequence("honk_only", 0.02)

        assert Context.store is not None and Context.panel is not None
        assert explorer_state.cmdr_id is not None and explorer_state.system_id is not None
        body_pk:int = Context.store.get_or_create_body(explorer_state.cmdr_id, explorer_state.system_id, 1, "QuietSpace A 1")
        Context.store.replace_genus_predictions(body_pk, [("Bacterium", "Bacterium Alcyoneum", 1.0)])
        progress_id:int = Context.store.get_or_create_species_progress(body_pk, "Bacterium")

        row:sqlite3.Row|None = Context.store.get_species_progress_row(progress_id)
        assert row is not None
        rendered:tuple[str, str, str, str] = Context.panel._exobio_progress_row(row, was_footfalled=True)
        assert not rendered[3].startswith("~"), rendered

        # Contrast: still-tied candidates with DIFFERENT values keep the marker.
        Context.store.replace_genus_predictions(body_pk, [
            ("Bacterium", "Bacterium Cerbrus", 1.0),
            ("Bacterium", "Bacterium Tela", 1.0),
        ])
        rendered = Context.panel._exobio_progress_row(row, was_footfalled=True)

    def test_scan_narrows_prediction_to_species_when_data_available(self, harness:TestHarness) -> None:
        """
        Regression/coverage for species-level narrowing (valuation/species_conditions.py): a
        Scan matching a specific species' own spawn conditions -- not just its genus's wider
        range -- should store that species name and its exact confirmed value, not just a
        generic genus guess. Checked at the store level (not the panel's capped top-3 display)
        since a body can plausibly match several genera/species at once and we only care that
        this one specific species is *among* what got stored, not that it's the only one.
        Fixture includes an FSSBodySignals confirming biology first -- Tussock's rulesets are
        all `unmodeled`, so they need that before contributing a prediction at all.
        """
        from explorer.context import Context
        from explorer.state import state as explorer_state

        harness.config.set("EDMCExplorerLite_ExobioValueThreshold", 500_000) # Tussock Ignis is 1.85M Cr, below the 5M default
        harness.load_events("explorer_events.json")
        harness.play_sequence("species_level_prediction", 0.02)

        assert Context.store is not None and Context.panel is not None
        assert explorer_state.system_id is not None
        flagged = Context.store.get_flagged_bodies(explorer_state.system_id)
        body = next(b for b in flagged if b["body_name"] == "Speciesia A 1")
        predictions = Context.store.get_genus_predictions(body["id"])
        assert any(
            p["genus"] == "Tussock" and p["species"] == "Tussock Ignis" and p["confidence"] >= 0.99
            for p in predictions
        ), [dict(p) for p in predictions]

    def test_confirmed_biological_signal_still_shows_a_guess_below_value_threshold(self, harness:TestHarness) -> None:
        """
        Real-world regression: FSSBodySignals confirmed a biological signal exists (ground
        truth) BEFORE the body's own Scan (Detailed) arrived -- the common order when a full FSS
        sweep of the system happens before flying to each body. This body's conditions are
        generic enough that 8 genera tie at top confidence (a real, common occurrence -- hard
        categorical gates alone decide eligibility for most rulesets), so the shown guess is a
        "N possibilities" summary rather than any one species name -- but it must still show
        SOMETHING, not silently vanish into a bare "biological signal" line just because the
        underlying species-level values happen to be low.
        """
        from explorer.context import Context
        harness.load_events("explorer_events.json")
        harness.play_sequence("confirmed_biology_below_threshold", 0.02)

        assert Context.store is not None and Context.panel is not None
        lines = _panel_lines()
        assert any(line.startswith("A 1 ") and "possibilities" in line for line in lines), lines
        assert not any("biological signal" in line for line in lines), lines

    def test_many_tied_genera_collapse_to_count(self, harness:TestHarness) -> None:
        """
        Real-world regression: a body with several signals and many genera tied at the same
        confidence used to render every one of them "A or B or C..." on one line, badly
        overflowing the panel's width (a real ~180-character line was reported in play).
        Collapsing to a short count keeps the row readable; the individual names are still
        knowable on-body once SAASignalsFound narrows it down.
        """
        from explorer.context import Context
        from explorer.state import state as explorer_state

        harness.config.set("EDMCExplorerLite_ScanValueThreshold", 50000)
        harness.config.set("EDMCExplorerLite_ExobioFilter", "None")
        harness.load_events("explorer_events.json")
        harness.play_sequence("confirmed_biology_below_threshold", 0.02)

        assert Context.store is not None and Context.panel is not None
        assert explorer_state.system_id is not None
        flagged = Context.store.get_flagged_bodies(explorer_state.system_id)
        body = next(b for b in flagged if b["body_name"] == "Speciesia A 1")
        best = Context.panel._best_predictions(body["id"])
        assert len(best) == 1, best # only 1 real signal -- everything tied collapses to 1 slot
        assert best[0]["name"] == "7 possibilities", best

    def test_predicted_value_does_not_double_count_same_genus_species_guesses(self, harness:TestHarness) -> None:
        """
        Regression test for _best_predictions(): a body can have several candidate
        SPECIES stored within the SAME genus (alternative guesses at one real signal, not
        separate ones -- see genus_prediction.predict_species()). The flagged-list/on-body total
        must count that genus once, via its best-confidence candidate, not every guess -- and
        the overall list should cap to the body's real biological_signal_count once known,
        rather than an arbitrary top-3.
        """
        from explorer.context import Context
        from explorer.state import state as explorer_state

        harness.load_events("explorer_events.json")
        harness.play_sequence("honk_only", 0.02)

        assert Context.store is not None and Context.panel is not None
        assert explorer_state.cmdr_id is not None and explorer_state.system_id is not None
        body_pk:int = Context.store.get_or_create_body(explorer_state.cmdr_id, explorer_state.system_id, 1, "QuietSpace A 1")
        Context.store.update_body(body_pk, biological_signal_count=2, has_biological_signals=1)
        Context.store.replace_genus_predictions(body_pk, [
            ("Tussock", "Tussock Ignis", 0.95),
            ("Tussock", "Tussock Pennata", 0.80),
            ("Bacterium", "Bacterium Aurasus", 0.90),
        ])

        best = Context.panel._best_predictions(body_pk)
        assert len(best) == 2, best # capped to the body's known biological_signal_count
        names = [slot["name"] for slot in best]
        assert "Tussock Ignis" in names, best # kept the higher-confidence Tussock candidate
        assert "Tussock Pennata" not in names, best

    def test_tied_species_widen_value_range(self, harness:TestHarness) -> None:
        """
        Real-world regression: on a real body, Frutexa Flabellum and Frutexa Flammasis both
        tied at confidence 1.0 (Frutexa's own rulesets don't distinguish them for these
        conditions), but Flammasis (~10.3M Cr) is worth far more than Flabellum (~1.8M Cr).
        Picking just one as "the" representative and computing its value alone silently
        understated the true range -- both tied alternates must widen value_min/value_max,
        even though only one name is shown.
        """
        from explorer.context import Context
        from explorer.state import state as explorer_state

        harness.load_events("explorer_events.json")
        harness.play_sequence("honk_only", 0.02)

        assert Context.store is not None and Context.panel is not None
        assert explorer_state.cmdr_id is not None and explorer_state.system_id is not None
        body_pk:int = Context.store.get_or_create_body(explorer_state.cmdr_id, explorer_state.system_id, 1, "QuietSpace A 1")
        Context.store.replace_genus_predictions(body_pk, [
            ("Frutexa", "Frutexa Flabellum", 1.0),
            ("Frutexa", "Frutexa Flammasis", 1.0),
        ])

        best = Context.panel._best_predictions(body_pk)
        assert len(best) == 1, best
        assert best[0]["value_max"] >= 10_000_000, best # must reflect Flammasis, not just the shown Flabellum

    def test_chain_tiers_get_own_slots(self, harness:TestHarness) -> None:
        """
        Real-world regression: a 7-signal body had 9 genera all tie at confidence 1.0 (common --
        most rulesets only use hard categorical gates, no numeric axis to break a tie). With 7
        slots available, collapsing straight to "9 possibilities" throws away information we
        actually have: the chain's priority order (Bacterium/Stratum/Tussock/Osseus-or-Tubus/
        Concha-or-Frutexa) still applies even past signal count 5 -- tiers 1-5 remain expected,
        the extra 2 signals are just unclassified. Each matching tier should get its own
        individual slot; only the genuine excess (non-chain genera beyond the slot budget)
        collapses into one merged slot.
        """
        from explorer.context import Context
        from explorer.state import state as explorer_state

        harness.load_events("explorer_events.json")
        harness.play_sequence("honk_only", 0.02)

        assert Context.store is not None and Context.panel is not None
        assert explorer_state.cmdr_id is not None and explorer_state.system_id is not None
        body_pk:int = Context.store.get_or_create_body(explorer_state.cmdr_id, explorer_state.system_id, 1, "QuietSpace A 1")
        Context.store.update_body(body_pk, biological_signal_count=7, atmosphere_type="Ammonia", planet_class="Rocky body")
        Context.store.replace_genus_predictions(body_pk, [
            (genus, f"{genus} X", 1.0) for genus in
            ["Aleoida", "Bacterium", "Cactoida", "Concha", "Frutexa", "Fungoida", "Osseus", "Stratum", "Tussock"]
        ])

        best = Context.panel._best_predictions(body_pk)
        assert len(best) == 7, best # capped to the real signal count
        names = [slot["name"] for slot in best]
        for chain_genus in ("Bacterium X", "Stratum X", "Tussock X", "Osseus X"):
            assert chain_genus in names, best # each chain tier got its own dedicated slot
        assert any("Concha X" in n and "Frutexa X" in n for n in names), best # tier 5's own pair, merged as one slot
        assert not any("possibilities" in n for n in names), best # room enough that nothing needed to collapse to a count

    def test_flagged_row_genus_count_is_distinct_genera_not_slot_count(self, harness:TestHarness) -> None:
        """
        An 8-signal body with Osseus-or-Tubus and Concha-or-Frutexa each tied for their own tier
        has 10 distinct possible genus names spread across 8 real signal slots. "10
        possibilities" is the right label -- it tells the player 10 different kinds could
        turn up here, even though only 8 of them actually will. The summed value alongside it
        still only adds up 8 slots (one per real signal); the two numbers describe different
        things and aren't meant to match.
        """
        from explorer.context import Context
        from explorer.state import state as explorer_state

        harness.load_events("explorer_events.json")
        harness.play_sequence("honk_only", 0.02)

        assert Context.store is not None and Context.panel is not None
        assert explorer_state.cmdr_id is not None and explorer_state.system_id is not None
        body_pk:int = Context.store.get_or_create_body(explorer_state.cmdr_id, explorer_state.system_id, 1, "QuietSpace A 1")
        Context.store.update_body(
            body_pk, has_biological_signals=1, biological_signal_count=8, atmosphere_type="Ammonia", planet_class="Rocky body"
        )
        Context.store.replace_genus_predictions(body_pk, [
            (genus, f"{genus} X", 1.0) for genus in
            ["Aleoida", "Bacterium", "Cactoida", "Concha", "Frutexa", "Fungoida", "Osseus", "Tubus", "Stratum", "Tussock"]
        ])

        body:sqlite3.Row|None = Context.store.get_body(body_pk)
        assert body is not None
        row = Context.panel._flagged_body_row("QuietSpace", body)
        assert row is not None
        assert row[4] == "8 of 10 possibilities", row

    def test_flagged_row_joins_distinct_slots_with_plus_not_slash(self, harness:TestHarness) -> None:
        """ Regression: separate concurrent signals read as an
        either/or with "/" -- "+" makes clear it's both, not one. """
        from explorer.context import Context
        from explorer.state import state as explorer_state

        harness.load_events("explorer_events.json")
        harness.play_sequence("honk_only", 0.02)

        assert Context.store is not None and Context.panel is not None
        assert explorer_state.cmdr_id is not None and explorer_state.system_id is not None
        body_pk:int = Context.store.get_or_create_body(explorer_state.cmdr_id, explorer_state.system_id, 1, "QuietSpace A 1")
        Context.store.update_body(body_pk, has_biological_signals=1, biological_signal_count=2)
        Context.store.replace_genus_predictions(body_pk, [
            ("Bacterium", "Bacterium Cerbrus", 1.0),
            ("Stratum", "Stratum Tectonicas", 0.9),
        ])

        body:sqlite3.Row|None = Context.store.get_body(body_pk)
        assert body is not None
        row = Context.panel._flagged_body_row("QuietSpace", body)
        assert row is not None
        assert row[4] == "2 – Bac.+Str.", row # species names would be too long here

    def test_confirmed_zero_signals_suppresses_a_stale_prediction(self, harness:TestHarness) -> None:
        """
        Real-world report: a Terraformable HMC still showed a "?3 genera" guess even though
        FSSBodySignals had already confirmed zero biological signals. genus_predictions rows
        are written at Scan time from planetary conditions alone, unaware of what
        FSSBodySignals later confirms (or already confirmed) -- a stale guess must never
        override a confirmed zero.
        """
        from explorer.context import Context
        from explorer.state import state as explorer_state

        harness.load_events("explorer_events.json")
        harness.play_sequence("honk_only", 0.02)

        assert Context.store is not None and Context.panel is not None
        assert explorer_state.cmdr_id is not None and explorer_state.system_id is not None
        body_pk:int = Context.store.get_or_create_body(explorer_state.cmdr_id, explorer_state.system_id, 1, "QuietSpace A 1")
        Context.store.update_body(body_pk, has_biological_signals=0, biological_signal_count=0)
        Context.store.replace_genus_predictions(body_pk, [("Bacterium", "Bacterium X", 1.0)])

        assert Context.panel._best_predictions(body_pk) == []

    def test_signal_count_bias_prefers_chain_expected_genus_over_raw_confidence(self, harness:TestHarness) -> None:
        """
        Regression/coverage for the signal-count chain bias (valuation/signal_count_bias.py): on
        a lone (count=1) signal, Bacterium is the "usually" expected genus even when a different,
        unrelated genus scored higher confidence from Scan conditions alone -- the chain is a
        tiebreak among already-eligible candidates, so it should still win that one slot.
        """
        from explorer.context import Context
        from explorer.state import state as explorer_state

        harness.load_events("explorer_events.json")
        harness.play_sequence("honk_only", 0.02)

        assert Context.store is not None and Context.panel is not None
        assert explorer_state.cmdr_id is not None and explorer_state.system_id is not None
        body_pk:int = Context.store.get_or_create_body(explorer_state.cmdr_id, explorer_state.system_id, 1, "QuietSpace A 1")
        Context.store.update_body(body_pk, biological_signal_count=1, atmosphere_type="CarbonDioxide", planet_class="Rocky body")
        Context.store.replace_genus_predictions(body_pk, [
            ("Frutexa", "Frutexa Acus", 0.99), # highest raw confidence, but not the tier-1 expected genus
            ("Bacterium", "Bacterium Aurasus", 0.50),
        ])

        best = Context.panel._best_predictions(body_pk)
        assert len(best) == 1, best
        assert best[0]["name"] == "Bacterium Aurasus", best

    def test_signal_count_bias_disabled_on_exception_atmospheres(self, harness:TestHarness) -> None:
        """ Thin Water/Oxygen/Nitrogen bodies don't follow the chain at all (direct field
        report) -- selection should fall back to plain confidence ordering there. """
        from explorer.context import Context
        from explorer.state import state as explorer_state

        harness.load_events("explorer_events.json")
        harness.play_sequence("honk_only", 0.02)

        assert Context.store is not None and Context.panel is not None
        assert explorer_state.cmdr_id is not None and explorer_state.system_id is not None
        body_pk:int = Context.store.get_or_create_body(explorer_state.cmdr_id, explorer_state.system_id, 1, "QuietSpace A 1")
        Context.store.update_body(body_pk, biological_signal_count=1, atmosphere_type="Water", planet_class="Rocky body")
        Context.store.replace_genus_predictions(body_pk, [
            ("Frutexa", "Frutexa Acus", 0.99),
            ("Bacterium", "Bacterium Aurasus", 0.50),
        ])

        best = Context.panel._best_predictions(body_pk)
        assert len(best) == 1, best
        assert best[0]["name"] == "Frutexa Acus", best # highest confidence wins -- no chain bias here

    def test_tied_genera_are_merged_not_silently_resolved_by_chain_bias(self, harness:TestHarness) -> None:
        """
        Regression test from a real journal case: an HMC single-signal body scored Bacterium
        and Stratum Tectonicas EQUALLY on physics-based confidence. The old tier-1 chain bias
        picked Stratum outright (a ~19M Cr guess) when the confirmed answer was Bacterium
        (~1.7M Cr) -- genuinely tied candidates must merge into one slot spanning both
        possibilities, not let the chain silently choose between them.
        """
        from explorer.context import Context
        from explorer.state import state as explorer_state

        harness.load_events("explorer_events.json")
        harness.play_sequence("honk_only", 0.02)

        assert Context.store is not None and Context.panel is not None
        assert explorer_state.cmdr_id is not None and explorer_state.system_id is not None
        body_pk:int = Context.store.get_or_create_body(explorer_state.cmdr_id, explorer_state.system_id, 1, "QuietSpace A 1")
        Context.store.update_body(body_pk, biological_signal_count=1, atmosphere_type="SulphurDioxide", planet_class="High metal content body")
        Context.store.replace_genus_predictions(body_pk, [
            ("Bacterium", "Bacterium Cerbrus", 1.0),
            ("Stratum", "Stratum Tectonicas", 1.0),
        ])

        best = Context.panel._best_predictions(body_pk)
        assert len(best) == 1, best # still exactly one real signal
        assert best[0]["name"] == "Bac./Str.", best # both tied genera kept, as short codes
        assert best[0]["value_min"] < best[0]["value_max"], best # spans both possibilities

    def test_tied_genera_get_separate_slots_when_there_is_room_for_both(self, harness:TestHarness) -> None:
        """
        Regression test from a real journal case: a body with biological_signal_count=2 had
        Frutexa and Recepta both scoring confidence 1.0. The tie-merge fix above used to merge
        ANY tie into one slot regardless of how many slots were actually available, collapsing
        this 2-signal body down to a single displayed "Frutexa or Recepta" guess. A tie should
        only merge when it doesn't fit in the remaining slots -- here there's room for both.
        """
        from explorer.context import Context
        from explorer.state import state as explorer_state

        harness.load_events("explorer_events.json")
        harness.play_sequence("honk_only", 0.02)

        assert Context.store is not None and Context.panel is not None
        assert explorer_state.cmdr_id is not None and explorer_state.system_id is not None
        body_pk:int = Context.store.get_or_create_body(explorer_state.cmdr_id, explorer_state.system_id, 1, "QuietSpace A 1")
        Context.store.update_body(body_pk, biological_signal_count=2, atmosphere_type="CarbonDioxide", planet_class="Rocky body")
        Context.store.replace_genus_predictions(body_pk, [
            ("Frutexa", "Frutexa Acus", 1.0),
            ("Recepta", "Recepta Conditivus", 1.0),
            ("Tubus", "Tubus Cavas", 0.29),
        ])

        best = Context.panel._best_predictions(body_pk)
        assert len(best) == 2, best # two real signals -- Frutexa and Recepta each get their own slot
        names = [slot["name"] for slot in best]
        assert names == ["Frutexa Acus", "Recepta Conditivus"], best # not merged, Tubus dropped (lower confidence)

    def test_known_bio_signals_count_even_without_dss_or_prediction(self, harness:TestHarness) -> None:
        """
        Regression test: FSSBodySignals can confirm a body has biological signals well before
        it's DSS'd (SAASignalsFound) or even Scanned (so no genus_prediction guess exists yet
        either). Those bodies used to vanish from the flagged list entirely -- only the one
        body actually DSS'd in the system showed up at all -- even though we already know for
        certain that other bodies in the system have biology too.
        """
        from explorer.context import Context
        harness.load_events("explorer_events.json")
        harness.play_sequence("known_bio_signals_before_dss", 0.02)

        assert Context.store is not None and Context.panel is not None
        lines = _panel_lines()
        assert any(line.startswith("A 1 ") and "biological signals" in line and "? Cr" in line for line in lines), lines
        assert any(line.startswith("A 3 ") and "biological signals" in line and "? Cr" in line for line in lines), lines

    def test_mapped_body_drops_off_the_list(self, harness:TestHarness) -> None:
        """
        A value-flagged body with no biological interest should disappear from the flagged
        list once it's been mapped -- there's nothing left to do there, so it's no longer
        "of interest" (still visible in History, which is a permanent record, not a to-do list).
        """
        from explorer.context import Context
        harness.config.set("EDMCExplorerLite_ScanValueThreshold", 50000)
        harness.load_events("explorer_events.json")
        harness.play_sequence("mapped_body_drops_off_list", 0.02)

        assert Context.store is not None and Context.panel is not None
        lines = _panel_lines()
        assert not any(line.startswith("A 1 ") for line in lines), lines

    def test_type_label_shown_on_flagged_body_line(self, harness:TestHarness) -> None:
        from explorer.context import Context
        harness.config.set("EDMCExplorerLite_ScanValueThreshold", 50000)
        harness.load_events("explorer_events.json")
        events = harness.events["mapped_body_drops_off_list"]
        scan_index:int = next(i for i, e in enumerate(events) if e.get("event") == "Scan" and e.get("BodyID") == 1)
        for event in events[:scan_index + 1]:
            harness.fire_event(event)

        assert Context.store is not None and Context.panel is not None
        lines = _panel_lines()
        assert any(line.startswith("A 1 (MR) ") for line in lines), lines

    def test_flagged_row_shows_gravity(self, harness:TestHarness) -> None:
        """ Gravity is stored raw (m/s^2, matching the journal) and shown converted to G. """
        from explorer.context import Context
        from explorer.state import state as explorer_state

        harness.load_events("explorer_events.json")
        harness.play_sequence("honk_only", 0.02)

        assert Context.store is not None and Context.panel is not None
        assert explorer_state.cmdr_id is not None and explorer_state.system_id is not None
        body_pk:int = Context.store.get_or_create_body(explorer_state.cmdr_id, explorer_state.system_id, 1, "QuietSpace A 1")
        Context.store.update_body(body_pk, flagged_value=1, estimated_scan_value=1_000_000, surface_gravity=9.797759 * 1.5)

        body:sqlite3.Row|None = Context.store.get_body(body_pk)
        assert body is not None
        row = Context.panel._flagged_body_row("QuietSpace", body)
        assert row is not None
        assert row[2] == "1.50g", row

    def test_flagged_row_shows_unknown_gravity(self, harness:TestHarness) -> None:
        """ No Scan (Detailed) yet -- gravity is unknown, not a bogus zero. """
        from explorer.context import Context
        from explorer.state import state as explorer_state

        harness.load_events("explorer_events.json")
        harness.play_sequence("honk_only", 0.02)

        assert Context.store is not None and Context.panel is not None
        assert explorer_state.cmdr_id is not None and explorer_state.system_id is not None
        body_pk:int = Context.store.get_or_create_body(explorer_state.cmdr_id, explorer_state.system_id, 1, "QuietSpace A 1")
        Context.store.update_body(body_pk, has_biological_signals=1, biological_signal_count=1)

        body:sqlite3.Row|None = Context.store.get_body(body_pk)
        assert body is not None
        row = Context.panel._flagged_body_row("QuietSpace", body)
        assert row is not None
        assert row[2] == "?g", row

    def test_flagged_row_shows_scanned_count_once_genus_confirmed(self, harness:TestHarness) -> None:
        """
        A confirmed-but-unsampled genus used to show its species-level narrowing (e.g.
        "Cerbrus/Tela") directly in the flagged row -- replaced by a compact scanned/total
        count (see _flagged_body_row): a full name list became illegible once several genera
        were confirmed on the same body at once. The species-level guess itself still shows in
        full on-body (_exobio_progress_row/_possible_species_label), just not in this summary.
        """
        from explorer.context import Context
        from explorer.state import state as explorer_state

        harness.load_events("explorer_events.json")
        harness.play_sequence("honk_only", 0.02)

        assert Context.store is not None and Context.panel is not None
        assert explorer_state.cmdr_id is not None and explorer_state.system_id is not None
        body_pk:int = Context.store.get_or_create_body(explorer_state.cmdr_id, explorer_state.system_id, 1, "QuietSpace A 1")
        Context.store.replace_genus_predictions(body_pk, [
            ("Bacterium", "Bacterium Cerbrus", 1.0),
            ("Bacterium", "Bacterium Tela", 1.0),
        ])
        Context.store.get_or_create_species_progress(body_pk, "Bacterium") # SAASignalsFound: genus confirmed, not yet sampled

        body:sqlite3.Row|None = Context.store.get_body(body_pk)
        assert body is not None
        row = Context.panel._flagged_body_row("QuietSpace", body)
        assert row is not None
        assert row[4] == "0 of 1 scanned", row

    def test_flagged_row_shows_scanned_count_while_actively_sampling(self, harness:TestHarness) -> None:
        """
        Real-world regression: a body with has_biological_signals=1 (its ground-truth signal
        count is always set once FSSBodySignals fires, and never clears) whose genus is
        already confirmed and partway through sampling used to show the raw "N biological
        signals" fallback instead of the "X of Y scanned" progress -- the fallback's condition
        only checked `not predictions`, but predictions is also [] whenever sampling is already
        active, so it clobbered the progress text that had just been set moments earlier.
        """
        from explorer.context import Context
        from explorer.state import state as explorer_state

        harness.load_events("explorer_events.json")
        harness.play_sequence("honk_only", 0.02)

        assert Context.store is not None and Context.panel is not None
        assert explorer_state.cmdr_id is not None and explorer_state.system_id is not None
        body_pk:int = Context.store.get_or_create_body(explorer_state.cmdr_id, explorer_state.system_id, 1, "QuietSpace A 1")
        Context.store.update_body(body_pk, has_biological_signals=1, biological_signal_count=7, flagged_exobio=1)
        progress_id:int = Context.store.get_or_create_species_progress(body_pk, "Bacterium")
        Context.store.update_species_progress(progress_id, species="Bacterium Aurasus", samples_taken=2)

        body:sqlite3.Row|None = Context.store.get_body(body_pk)
        assert body is not None
        row = Context.panel._flagged_body_row("QuietSpace", body)
        assert row is not None
        assert row[4] == "0 of 1 scanned", row
        assert "biological signal" not in row[4], row

    def test_exobio_section_persists_after_leaving_the_dssed_body(self, harness:TestHarness) -> None:
        """
        Regression: leaving a DSSed body (LeaveBody, or a system jump) used to blank the
        on-body section entirely, since it was keyed strictly to state.body_id. It should
        keep showing the last body DSSed with confirmed biology until another becomes current.
        """
        from explorer.context import Context
        from explorer.state import state as explorer_state
        from explorer.journal import handlers_context

        harness.load_events("explorer_events.json")
        harness.play_sequence("honk_only", 0.02)

        assert Context.store is not None and Context.panel is not None
        assert explorer_state.cmdr_id is not None and explorer_state.system_id is not None
        body_pk:int = Context.store.get_or_create_body(explorer_state.cmdr_id, explorer_state.system_id, 1, "QuietSpace A 1")
        progress_id:int = Context.store.get_or_create_species_progress(body_pk, "Bacterium")
        Context.store.update_species_progress(progress_id, species="Bacterium Aurasus", samples_taken=1)

        explorer_state.body_id = 1
        explorer_state.body_name = "QuietSpace A 1"
        explorer_state.last_bio_body_id = 1
        explorer_state.last_bio_body_name = "QuietSpace A 1"

        handlers_context.on_leave_body(Context.store, explorer_state, {"event": "LeaveBody"})
        assert explorer_state.body_id is None
        assert explorer_state.exobio_focus_body_id == 1

        Context.panel.refresh()
        lines = _panel_lines()
        assert any("Bacterium Aurasus" in line for line in lines), lines

    def test_active_species_line_styling(self, harness:TestHarness) -> None:
        """ The whole line reads GENUS_COLOR in both themes; the progress
        cell also bolds once sampling has actually started. """
        from explorer.context import Context
        from explorer.state import state as explorer_state
        import tkinter.font as tkfont

        harness.load_events("explorer_events.json")
        harness.play_sequence("honk_only", 0.02)

        assert Context.store is not None and Context.panel is not None
        assert explorer_state.cmdr_id is not None and explorer_state.system_id is not None
        body_pk:int = Context.store.get_or_create_body(explorer_state.cmdr_id, explorer_state.system_id, 1, "QuietSpace A 1")
        started_id:int = Context.store.get_or_create_species_progress(body_pk, "Bacterium")
        Context.store.update_species_progress(started_id, species="Bacterium Aurasus", samples_taken=1)
        unstarted_id:int = Context.store.get_or_create_species_progress(body_pk, "Tussock")
        Context.store.update_species_progress(unstarted_id, species="Tussock Stigmasis")

        explorer_state.body_id = 1
        explorer_state.body_name = "QuietSpace A 1"
        Context.panel.refresh()

        started_name = _find_label(Context.panel.scroll.interior, "Bacterium Aurasus")
        unstarted_name = _find_label(Context.panel.scroll.interior, "Tussock Stigmasis")
        assert started_name is not None and unstarted_name is not None

        # Every cell in the row, not just the name, reads GENUS_COLOR
        for label in (started_name, unstarted_name):
            for column in range(4):
                cell = _row_cell(label, column=column)
                assert str(cell.cget("foreground")) == GENUS_COLOR, (column, cell.cget("text"))

        started_progress = _row_cell(started_name, column=0)
        unstarted_progress = _row_cell(unstarted_name, column=0)
        assert started_progress.cget("text") == "1/3", started_progress.cget("text")
        assert unstarted_progress.cget("text") == "-", unstarted_progress.cget("text")
        assert tkfont.Font(font=started_progress.cget("font")).actual("weight") == "bold"
        assert tkfont.Font(font=unstarted_progress.cget("font")).actual("weight") == "normal"

    def test_flagged_row_drops_off_once_every_confirmed_genus_is_fully_sampled(self, harness:TestHarness) -> None:
        """
        Real-world regression: once every confirmed genus on a body is fully sampled, the row
        used to fall through to the raw FSSBodySignals count ("8 biological signals", "? Cr")
        instead of dropping off -- has_biological_signals stays 1 forever, and that fallback
        didn't check whether the confirmed genus(es) were already done.
        """
        from explorer.context import Context
        from explorer.state import state as explorer_state

        harness.load_events("explorer_events.json")
        harness.play_sequence("honk_only", 0.02)

        assert Context.store is not None and Context.panel is not None
        assert explorer_state.cmdr_id is not None and explorer_state.system_id is not None
        body_pk:int = Context.store.get_or_create_body(explorer_state.cmdr_id, explorer_state.system_id, 1, "QuietSpace A 1")
        Context.store.update_body(body_pk, has_biological_signals=1, biological_signal_count=8, flagged_exobio=1)
        progress_id:int = Context.store.get_or_create_species_progress(body_pk, "Bacterium")
        Context.store.update_species_progress(progress_id, species="Bacterium Aurasus", completed_at=now_iso())

        body:sqlite3.Row|None = Context.store.get_body(body_pk)
        assert body is not None
        assert Context.panel._flagged_body_row("QuietSpace", body) is None

    def test_current_body_detail_nests_under_its_own_row_not_the_last_flagged_row(self, harness:TestHarness) -> None:
        """
        Real-world regression: the current-body detail used to render after the WHOLE flagged
        table, so when the current body wasn't the last one listed (sorted by body_id), its
        species list visually read as belonging to whichever body happened to sort last. It
        must nest directly under its own row instead, regardless of table order.
        """
        from explorer.context import Context
        from explorer.state import state as explorer_state

        harness.load_events("explorer_events.json")
        harness.play_sequence("honk_only", 0.02)

        assert Context.store is not None and Context.panel is not None
        assert explorer_state.cmdr_id is not None and explorer_state.system_id is not None

        body1_pk:int = Context.store.get_or_create_body(explorer_state.cmdr_id, explorer_state.system_id, 1, "QuietSpace A 1")
        body2_pk:int = Context.store.get_or_create_body(explorer_state.cmdr_id, explorer_state.system_id, 2, "QuietSpace A 2")
        Context.store.update_body(body1_pk, has_biological_signals=1, biological_signal_count=1)
        Context.store.update_body(body2_pk, has_biological_signals=1, biological_signal_count=1)
        Context.store.replace_genus_predictions(body2_pk, [("Bacterium", None, 0.8)]) # body 2's own flagged guess

        progress_id:int = Context.store.get_or_create_species_progress(body1_pk, "Tussock")
        Context.store.update_species_progress(progress_id, species="Tussock Ignis", samples_taken=1)

        explorer_state.body_id = 1
        explorer_state.body_name = "QuietSpace A 1"
        Context.panel.refresh()

        lines = _panel_lines()
        row1_index:int = next(i for i, line in enumerate(lines) if line.startswith("A 1 "))
        row2_index:int = next(i for i, line in enumerate(lines) if line.startswith("A 2 "))
        detail_index:int = next(i for i, line in enumerate(lines) if "Tussock Ignis" in line and "1/3" in line)

        assert row1_index < detail_index < row2_index, lines

    def test_confirmed_signal_drops_prefix(self, harness:TestHarness) -> None:
        """ The "?" marks a purely speculative guess; it shouldn't apply once a real signal is confirmed. """
        from explorer.context import Context
        from explorer.state import state as explorer_state

        harness.load_events("explorer_events.json")
        harness.play_sequence("honk_only", 0.02)

        assert Context.store is not None and Context.panel is not None
        assert explorer_state.cmdr_id is not None and explorer_state.system_id is not None
        body_pk:int = Context.store.get_or_create_body(explorer_state.cmdr_id, explorer_state.system_id, 1, "QuietSpace A 1")
        Context.store.replace_genus_predictions(body_pk, [("Anemone", None, 0.9)])

        unconfirmed:sqlite3.Row|None = Context.store.get_body(body_pk)
        assert unconfirmed is not None
        row = Context.panel._flagged_body_row("QuietSpace", unconfirmed)
        assert row is not None and row[4].startswith("?"), row

        Context.store.update_body(body_pk, has_biological_signals=1, biological_signal_count=1)
        confirmed:sqlite3.Row|None = Context.store.get_body(body_pk)
        assert confirmed is not None
        row = Context.panel._flagged_body_row("QuietSpace", confirmed)
        assert row is not None and not row[4].startswith("?"), row

    def test_supercruise_exit_shows_exobiology_before_landing(self, harness:TestHarness) -> None:
        """
        Dropping out of supercruise near a body should surface its predicted biology right
        away -- well before ApproachBody/Touchdown/on-foot -- so it's useful for deciding
        whether to land at all.
        """
        from explorer.context import Context
        harness.load_events("explorer_events.json")
        harness.play_sequence("supercruise_exit_shows_bio_before_landing", 0.02)

        assert Context.store is not None and Context.panel is not None
        lines = _panel_lines()
        # The on-body detail table (not just the flagged-list guess line) should be showing,
        # nested directly under the flagged row -- no separate header repeating the body name.
        flagged_index:int = next(i for i, line in enumerate(lines) if line.startswith("A 1 (Icy) "))
        assert lines[flagged_index + 1].startswith("?"), lines # the detail row right below it

class TestNoDuplicateWidgets:
    """
    Regression test for a real bug: th.Base widgets (Button, Checkbutton, ...) only dedupe
    their light/dark pair in the overridden .grid() -- .pack() falls through to the generic
    proxy, which calls pack() on BOTH widgets, rendering the "History" button twice.
    """

    def test_history_button_gridded(self, harness:TestHarness) -> None:
        from explorer.context import Context
        assert Context.store is not None and Context.panel is not None
        managers = {Context.panel.history_button.obj.winfo_manager(), Context.panel.history_button.alt.winfo_manager()}
        assert managers == {"grid", ""} # exactly one of the light/dark pair is actually placed

    def test_toggle_buttons_gridded(self, harness:TestHarness) -> None:
        from explorer.context import Context
        assert Context.store is not None and Context.panel is not None
        view = Context.panel.view
        for button in (Context.panel.hide_button, Context.panel.show_button, view.button("up"), view.button("down")):
            assert {button.obj.winfo_manager(), button.alt.winfo_manager()} == {"grid", ""}

class TestPanelHeaderToggle:
    """ The always-visible header (name + credit totals + History/toggle buttons) and the
    show/hide toggle for everything below it -- collection continues regardless of state. """

    def test_header_shows_name(self, harness:TestHarness) -> None:
        from explorer.context import Context

        assert Context.panel is not None
        assert Context.panel.title_label.cget("text") == PLUGIN_NAME
        assert Context.panel._title_font.actual("weight") == "bold"

    def test_header_credit_totals_show_zero(self, harness:TestHarness) -> None:
        """ _credits() shows "?" for 0 (unknown-vs-empty ambiguity elsewhere) -- but here 0
        pending is a real, known state, so the header should say "0 Cr", not "?". """
        from explorer.context import Context
        assert Context.panel is not None
        Context.panel.refresh()
        assert Context.panel.cart_value_label.cget("text") == "0 Cr"
        assert Context.panel.exo_value_label.cget("text") == "0 Cr"

    def test_system_header_is_bold(self, harness:TestHarness) -> None:
        """ "SystemName — N bodies —" stays normal weight; only the state word is bold. """
        from explorer.context import Context
        import tkinter.font as tkfont

        harness.load_events("explorer_events.json")
        harness.play_sequence("honk_only", 0.02)

        assert Context.panel is not None
        header_row = Context.panel.scroll.interior.winfo_children()[0]
        prefix_cell, state_cell = header_row.winfo_children()
        assert tkfont.Font(font=prefix_cell.cget("font")).actual("weight") == "normal"
        assert tkfont.Font(font=state_cell.cget("font")).actual("weight") == "bold"
        assert state_cell.cget("text") == "Done"

    def test_toggle_swaps_views(self, harness:TestHarness) -> None:
        from explorer.context import Context
        assert Context.panel is not None
        view = Context.panel.view
        assert (view.expanded.winfo_manager(), view.collapsed.winfo_manager()) == ("grid", "")

        view.toggle()
        assert (view.expanded.winfo_manager(), view.collapsed.winfo_manager()) == ("", "grid")

        view.toggle()
        assert (view.expanded.winfo_manager(), view.collapsed.winfo_manager()) == ("grid", "")

    def test_collapsed_view_shows_live_totals(self, harness:TestHarness) -> None:
        from explorer.context import Context
        assert Context.panel is not None
        Context.panel.refresh()
        assert Context.panel._cart_collapsed.cget("text") == Context.panel.cart_value_label.cget("text")
        assert Context.panel._exo_collapsed.cget("text") == Context.panel.exo_value_label.cget("text")

    def test_toggle_persists(self, harness:TestHarness) -> None:
        from explorer.context import Context

        assert Context.panel is not None
        Context.panel.view.toggle()
        try:
            assert harness.config.get_bool(CFG_PANEL_ENABLED) is False
        finally:
            Context.panel.view.toggle() # broad-impact flag -- must not leak to other tests

    def test_refresh(self, harness:TestHarness) -> None:
        from explorer.context import Context
        from explorer.state import state as explorer_state
        harness.load_events("explorer_events.json")
        harness.play_sequence("honk_only", 0.02)

        assert Context.store is not None and Context.panel is not None
        before:list[str] = _panel_lines()

        Context.panel.view.toggle() # hide
        assert explorer_state.system_id is not None
        Context.store.update_system(explorer_state.system_id, honk_hint="worth a full scan")
        Context.panel.refresh() # e.g. a journal-driven refresh() while hidden -- must not touch the UI
        assert _panel_lines() == before

        Context.panel.view.toggle() # show again -- must reflect the change made while hidden
        assert _panel_lines() != before

    def test_panel_starts_hidden(self, harness:TestHarness, tmp_path) -> None:
        """ With nothing saved by Collapsible yet, the existing CFG_PANEL_ENABLED decides the start state. """
        harness.config.data.pop(f"th_{Path(__file__).resolve().parents[1].name}_hidden".lower(), None)
        harness.config.set(CFG_PANEL_ENABLED, False)
        store = ExplorerStore(tmp_path / "explorer_standalone.sqlite")
        try:
            panel = ExplorerPanel(harness.parent, store, ExplorerState())
            assert panel.view.hidden is True
            assert (panel.view.expanded.winfo_manager(), panel.view.collapsed.winfo_manager()) == ("", "grid")
        finally:
            store.close()
            harness.config.set(CFG_PANEL_ENABLED, True)

class TestVisibleLinesConfig:

    def test_refresh_applies_configured_visible_lines(self, harness:TestHarness) -> None:
        """ CFG_VISIBLE_LINES drives the scrollable frame's height live -- no restart needed. """
        from explorer.context import Context

        assert Context.panel is not None
        harness.config.set("EDMCExplorerLite_VisibleLines", 8)
        Context.panel.refresh()
        assert Context.panel.scroll.cget('maxheight') == 8 * LINE_HEIGHT_PX

class TestPrefs:

    def test_build_and_save_roundtrip(self, harness:TestHarness) -> None:
        from explorer.ui import prefs as prefs_ui

        frame = prefs_ui.build_prefs(harness.parent, "Testy", False).winfo_children()[-1] # unwrap the padding frame
        assert frame is not None

        prefs_ui._pref_vars[CFG_SCAN_VALUE_THRESHOLD].set("123456")
        prefs_ui._pref_vars[CFG_OVERLAY_RADAR_ENABLED].set(False)
        prefs_ui._pref_vars[CFG_BODY_SORT].set("Value")
        prefs_ui.save_prefs("Testy", False)

        sort = harness.config.get_str(CFG_BODY_SORT)
        harness.config.set(CFG_BODY_SORT, DEFAULT_BODY_SORT) # shared config would leak into later tests
        assert sort == "Value"
        assert harness.config.get_int(CFG_SCAN_VALUE_THRESHOLD) == 123456
        assert harness.config.get_bool(CFG_OVERLAY_RADAR_ENABLED) is False

    def test_invalid_threshold_falls_back_to_default(self, harness:TestHarness) -> None:
        from explorer.ui import prefs as prefs_ui

        prefs_ui.build_prefs(harness.parent, "Testy", False)
        prefs_ui._pref_vars[CFG_EXOBIO_VALUE_THRESHOLD].set("not-a-number")
        prefs_ui.save_prefs("Testy", False)

        assert harness.config.get_int(CFG_EXOBIO_VALUE_THRESHOLD) == DEFAULT_EXOBIO_VALUE_THRESHOLD

    def test_header_shows_name_version_and_github_link(self, harness:TestHarness) -> None:
        from explorer.ui import prefs as prefs_ui

        frame = prefs_ui.build_prefs(harness.parent, "Testy", False, version="1.2.3").winfo_children()[-1] # unwrap the padding frame
        labels = {c.cget("text") for c in frame.winfo_children() if "text" in c.keys()}
        assert f"{PLUGIN_NAME} v1.2.3" in labels

        from ttkHyperlinkLabel import HyperlinkLabel # type: ignore
        links = [c for c in frame.winfo_children() if isinstance(c, HyperlinkLabel)]
        assert len(links) == 1 and links[0].cget("text") == "GitHub"
        assert cast(Any, links[0]).url == prefs_ui.GH_URL

    def test_all_sections_are_present(self, harness:TestHarness) -> None:
        from explorer.ui import prefs as prefs_ui

        frame = prefs_ui.build_prefs(harness.parent, "Testy", False).winfo_children()[-1] # unwrap the padding frame
        labels = {c.cget("text") for c in frame.winfo_children() if "text" in c.keys()}
        assert {"Thresholds", "Overlays", "Advanced", prefs_ui.DATA_SECTION_TITLE} <= labels

    def test_every_pref_still_has_a_live_widget(self, harness:TestHarness) -> None:
        """ Regression guard for the two-up layout: every Pref must still end up with a
        variable in _pref_vars, however it's split across the left/right columns. """
        from explorer.ui import prefs as prefs_ui

        prefs_ui.build_prefs(harness.parent, "Testy", False)
        assert set(prefs_ui._pref_vars.keys()) == {p.key for p in prefs_ui.PREFS}

    def test_overlays_section_disabled_without_an_overlay_backend(self, harness:TestHarness) -> None:
        from explorer.ui import prefs as prefs_ui

        frame = prefs_ui.build_prefs(harness.parent, "Testy", False, overlay_available=False).winfo_children()[-1] # unwrap the padding frame
        radar_cb = next(c for c in frame.winfo_children() if "text" in c.keys() and c.cget("text") == "Show radar overlay")
        assert str(radar_cb.cget("state")) == "disabled"

        threshold_entry = next(c for c in frame.winfo_children() if type(c).__name__ == "EntryMenu")
        assert str(threshold_entry.cget("state")) == "normal" # Thresholds section is unaffected

    def test_overlays_section_enabled_with_an_overlay_backend(self, harness:TestHarness) -> None:
        from explorer.ui import prefs as prefs_ui

        frame = prefs_ui.build_prefs(harness.parent, "Testy", False, overlay_available=True).winfo_children()[-1] # unwrap the padding frame
        radar_cb = next(c for c in frame.winfo_children() if "text" in c.keys() and c.cget("text") == "Show radar overlay")
        assert str(radar_cb.cget("state")) == "normal"

    def test_clear_unsold_data_button_is_present(self, harness:TestHarness) -> None:
        from explorer.ui import prefs as prefs_ui

        frame = prefs_ui.build_prefs(harness.parent, "Testy", False).winfo_children()[-1] # unwrap the padding frame
        btn = next(c for c in frame.winfo_children() if isinstance(c, (tk.Button, ttk.Button)) and c.cget("text") == "Delete")
        assert btn.cget("command")

    def test_clear_unsold_data_button_is_flagged_as_dangerous(self, harness:TestHarness) -> None:
        """ Irreversible -- red sets it apart from other prefs. """
        from explorer.ui import prefs as prefs_ui

        frame = prefs_ui.build_prefs(harness.parent, "Testy", False).winfo_children()[-1] # unwrap the padding frame
        btn = next(c for c in frame.winfo_children() if isinstance(c, (tk.Button, ttk.Button)) and c.cget("text") == "Delete")
        assert str(btn.cget("background")) == prefs_ui.DANGER_COLOR

    def test_clear_unsold_data_calls_through_only_after_confirming(self, harness:TestHarness, monkeypatch) -> None:
        from explorer.ui import prefs as prefs_ui

        calls:list[str] = []
        def _record(cmdr:str) -> str:
            calls.append(cmdr)
            return ""
        monkeypatch.setattr(prefs_ui.messagebox, "askyesno", lambda *a, **kw: False)
        monkeypatch.setattr(prefs_ui.messagebox, "showinfo", lambda *a, **kw: None)

        frame = prefs_ui.build_prefs(harness.parent, "Testy", False, clear_unsold_data=_record).winfo_children()[-1] # unwrap the padding frame
        btn = next(c for c in frame.winfo_children() if isinstance(c, (tk.Button, ttk.Button)) and c.cget("text") == "Delete")
        btn.invoke()

        assert calls == [] # declined the confirmation -- must not have run

        monkeypatch.setattr(prefs_ui.messagebox, "askyesno", lambda *a, **kw: True)
        btn.invoke()

        assert calls == ["Testy"]

    def test_clear_unsold_data_shows_the_callbacks_summary(self, harness:TestHarness, monkeypatch) -> None:
        from explorer.ui import prefs as prefs_ui

        shown:list[str] = []
        monkeypatch.setattr(prefs_ui.messagebox, "askyesno", lambda *a, **kw: True)
        monkeypatch.setattr(prefs_ui.messagebox, "showinfo", lambda title, message, **kw: shown.append(message))

        frame = prefs_ui.build_prefs(harness.parent, "Testy", False, clear_unsold_data=lambda cmdr: f"cleared for {cmdr}").winfo_children()[-1] # unwrap the padding frame
        btn = next(c for c in frame.winfo_children() if isinstance(c, (tk.Button, ttk.Button)) and c.cget("text") == "Delete")
        btn.invoke()

        assert shown == ["cleared for Testy"]

class TestClearUnsoldData:
    """ load._clear_unsold_data() -- wired into the prefs panel's button. """

    def test_marks_pending_data_lost_and_reports_it(self, harness:TestHarness) -> None:
        from explorer.context import Context
        import load
        assert Context.store is not None
        cmdr_id = Context.store.get_or_create_cmdr("Testy")
        system_id = Context.store.get_or_create_system(cmdr_id, 1, "Deltius")
        body_pk = Context.store.get_or_create_body(cmdr_id, system_id, 1, "Deltius 1")
        Context.store.update_body(body_pk, estimated_scan_value=1_000_000, was_discovered=1)

        message = load._clear_unsold_data("Testy")

        assert Context.store.get_pending_cartography_value(cmdr_id) == 0
        assert "cartography" in message and "exobiology" in message

    def test_refreshes_the_panel_header_immediately(self, harness:TestHarness) -> None:
        from explorer.context import Context
        from explorer.state import state as explorer_state
        import load
        assert Context.store is not None and Context.panel is not None
        cmdr_id = Context.store.get_or_create_cmdr("Testy")
        system_id = Context.store.get_or_create_system(cmdr_id, 1, "Deltius")
        body_pk = Context.store.get_or_create_body(cmdr_id, system_id, 1, "Deltius 1")
        Context.store.update_body(body_pk, estimated_scan_value=1_000_000, was_discovered=1)
        explorer_state.cmdr_id = cmdr_id
        Context.panel.refresh()
        assert Context.panel.cart_value_label.cget("text") != "0 Cr"

        load._clear_unsold_data("Testy")

        assert Context.panel.cart_value_label.cget("text") == "0 Cr"

class TestNoticeDisplay:
    """ Ties the real fetch/parse path (Notices, tested in
    EDMC-PluginLib) to this plugin's own show_notice()/
    dismiss_notice() UI code. """

    def test_a_fetched_notice_is_displayed_and_dismissible(self, harness:TestHarness) -> None:
        from explorer.context import Context
        assert Context.notices is not None and Context.panel is not None

        mock_requests.queue_response("get", mock_requests.MockResponse(
            status_code=200, content="## 9\nA freshly fetched notice."))
        Context.notices._check_notices()

        Context.panel.show_notice()

        assert Context.panel.notice is not None
        assert "A freshly fetched notice." in Context.panel.notice.get("1.0", tk.END)

        Context.panel.dismiss_notice()

        assert Context.panel.notice is None
        assert Context.notices.pending_notice is None

    def test_update_notice_cancels_install(self, harness:TestHarness) -> None:
        from explorer.context import Context
        from explorer.utils.updater import Version
        assert Context.updater is not None and Context.panel is not None
        u = Context.updater
        u.update_available, u.install_update, u.zip_downloaded, u.update_version = True, True, "x.zip", Version("9.9.9")

        Context.panel.show_update()
        assert Context.panel.update_label is not None
        assert "9.9.9 will be installed on exit" in Context.panel.update_label.cget("text")

        Context.panel.cancel_update()
        assert Context.panel.update_label is None and not u.install_update
        u.update_available, u.zip_downloaded = False, ""

if __name__ == '__main__':
    pytest.main([__file__, '-v', '--tb=short'])
