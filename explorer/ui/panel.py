"""
Compact panel: plugin_app's Tk frame. Fixed <=60 char width, vertical scrollbar past the
configured visible-line count (CFG_VISIBLE_LINES), collapses to a single muted line when idle.
"""
import tkinter as tk
import tkinter.font as tkfont
import json
import sqlite3
import re
from functools import partial
from pathlib import Path
from typing import Callable

from config import config # type: ignore

import explorer.utils.th as th
from explorer.utils.misc import hfplus, str_truncate
from explorer.utils.updater import Notices, Updater

from explorer.db.store import ExplorerStore
from explorer.state import ExplorerState
from explorer.util import format_pending_credits
from explorer.valuation import cartography, exobiology, exobiology_data, mining, signal_count_bias
from explorer.constants import CFG_VISIBLE_LINES, DEFAULT_VISIBLE_LINES, CFG_PANEL_ENABLED, CFG_BODY_SORT, DEFAULT_BODY_SORT, PLUGIN_NAME, CFG_MINING_ENABLED, CFG_MINING_MIN_COMMODITY, CFG_MINING_MIN_MATERIAL, CFG_MINING_COMMODITIES, CFG_MINING_MATERIALS

HISTORY_GLYPH:str = "\U0001F553" # clock face
ICON_PATH:Path = Path(__file__).resolve().parents[2] / "assets" / "icon_20.png"

WIDTH_CHARS:int = 60
LINE_HEIGHT_PX:int = 18
MAX_PREDICTED_SHOWN:int = 3

INDENT_PX:int = 14
MAX_SPECIES_LABEL_CHARS:int = 28
MAX_FULL_NAME_CHARS:int = 20
MAX_MERGED_TAG_CHARS:int = 32
MAX_MINING_CHARS:int = 36 # beyond this a mining line switches to short names
SAMPLES_REQUIRED:int = 3
GRAVITY_MS2_PER_G:float = 9.797759
GENUS_COLOR:str = "seagreen" # these three read well on both light and dark theme backgrounds
COMMODITY_COLOR:str = "steelblue"
MATERIAL_COLOR:str = "goldenrod"

def _visible_lines_px() -> int:
    return config.get_int(CFG_VISIBLE_LINES, default=DEFAULT_VISIBLE_LINES) * LINE_HEIGHT_PX

def _credits(value:int) -> str:
    return hfplus((value, 'num', '? Cr', ' Cr'))

_NUMERIC_PREFIX:re.Pattern = re.compile(r'^-?[\d,]+(?:\.\d+)?')

def _credits_range(min_val:int, max_val:int) -> str:
    """ Single value or range of credits """
    if min_val >= max_val:
        return _credits(max_val)
    min_str:str = _credits(min_val)
    max_str:str = _credits(max_val)
    min_match:re.Match|None = _NUMERIC_PREFIX.match(min_str)
    max_match:re.Match|None = _NUMERIC_PREFIX.match(max_str)
    if min_match and max_match and min_str[min_match.end():] == max_str[max_match.end():]:
        return f"{min_str[:min_match.end()]}-{max_str}"
    return f"{min_str}-{max_str}"


def _sampling_distance_str(genera:list[str]) -> str:
    """ Minimum walking distance between samples -- a range if a merged slot spans several genera. """
    distances:list[int] = [d for d in (exobiology_data.genus_min_distance(g) for g in genera) if d is not None]
    if not distances:
        return "?"

    return f"{min(distances)}m" if min(distances) == max(distances) else f"{min(distances)}-{max(distances)}m"

def _next_actions(store:ExplorerStore, system_id:int) -> tuple[bool, bool]:
    """ (needs_dss, needs_sample) for the system. """
    needs_dss:bool = False
    needs_sample:bool = False
    for body in store.get_flagged_bodies(system_id):
        if not body["mapped_at"]:
            needs_dss = True
            continue
        if any(not p["completed_at"] for p in store.get_species_progress(body["id"])):
            needs_sample = True
    return needs_dss, needs_sample

def system_status_text(store:ExplorerStore, system:sqlite3.Row) -> str:
    """ No system name -- shared as-is with the overlay. """
    if system["honk_body_count"] is None:
        return "Honk"

    if system["honk_hint"] != "worth a full scan":
        return "Done" # not worth a full scan -- nothing else to do here

    if not system["all_bodies_found"]:
        return "FSS"

    needs_dss, needs_sample = _next_actions(store, system["id"])
    if needs_dss and needs_sample:
        return "DSS + Sample"
    if needs_dss:
        return "DSS"
    if needs_sample:
        return "Sample"
    return "Done"

def system_body_count_text(system:sqlite3.Row) -> str:
    """ "N bodies" once honked, not the FSS progress. """
    hbc:int|None = system["honk_body_count"]
    if hbc is None:
        return ""
    return f"{hbc} bod{'ies' if hbc != 1 else 'y'}"

def system_header_prefix(system:sqlite3.Row) -> str:
    """ Header line, minus the state itself. """
    body_count:str = system_body_count_text(system)
    return f"{system['name']} — {body_count} —" if body_count else f"{system['name']} —"

def system_header_line(store:ExplorerStore, system:sqlite3.Row) -> str:
    """ Plain-text header; the panel bolds the state. """
    return f"{system_header_prefix(system)} {system_status_text(store, system)}"

def _bold_font() -> tkfont.Font:
    default:tkfont.Font = tkfont.nametofont("TkDefaultFont")
    return tkfont.Font(family=default.actual("family"), size=default.actual("size"), weight="bold")

def _body_designator(system_name:str, body_name:str) -> str:
    """ The short local part of a body's name, e.g. "Deltius B 6 c" -> "B 6 c". """
    prefix:str = system_name + " "
    if body_name.startswith(prefix):
        designator:str = body_name[len(prefix):]
        return designator or body_name

    return body_name

class ExplorerPanel:
    """ Owns the plugin_app frame and everything in it. Call refresh() after any DB change. """

    def __init__(self, parent:tk.Widget, store:ExplorerStore, state:ExplorerState, notices:Notices|None = None,
                 updater:Updater|None = None) -> None:
        self.store:ExplorerStore = store
        self.state:ExplorerState = state
        self.notices:Notices|None = notices
        self.notice:th.RichText|None = None
        self.updater:Updater|None = updater
        self.update_label:th.Label|None = None
        self.on_history_open:Callable[[], None]|None = None # wired up externally by load.py

        self.frame:th.Frame = th.Frame(parent)
        self.frame.columnconfigure(0, weight=1)

        # CFG_PANEL_ENABLED seeds Collapsible's own saved state and stays in step for the overlays that read it
        self.view:th.Collapsible = th.Collapsible(self.frame, hidden=not config.get_bool(CFG_PANEL_ENABLED, default=True),
                                                  movable=True, on_toggle=self._on_toggle)
        self.view.expanded.columnconfigure(0, weight=1)
        self.view.collapsed.columnconfigure(0, weight=1)

        self._title_font:tkfont.Font = _bold_font()
        self._icon:tk.PhotoImage|None = None
        try: self._icon = tk.PhotoImage(master=parent, file=ICON_PATH)
        except tk.TclError: pass # missing/unreadable icon just leaves the plain title
        self.title_label, self.cart_value_label, self.exo_value_label, self.history_button, top = \
            self._build_header(self.view.expanded)
        _, self._cart_collapsed, self._exo_collapsed, _, bottom = self._build_header(self.view.collapsed)
        self.hide_button:th.Button = self.view.button("hide", in_=top, row=0, column=4, sticky=tk.E)
        self.view.button("up", in_=bottom, row=0, column=4, sticky=tk.E)
        self.view.button("down", in_=bottom, row=0, column=5, sticky=tk.E)
        self.show_button:th.Button = self.view.button("show", in_=bottom, row=0, column=6, sticky=tk.E)

        self.scroll:th.ScrollableFrame = th.ScrollableFrame(self.view.expanded, maxheight=_visible_lines_px())
        self.scroll.grid(row=2, column=0, sticky=tk.EW) # row 1 is the notice bar, shown/hidden lazily
        self.scroll.interior.columnconfigure(0, weight=1) # each row below is gridded, not packed -- see refresh()

        self._pending:list[tuple] = [] # lines/tables queued by _line()/_render_table() during the current refresh()
        self._last_rendered:list[tuple] = [] # what's actually on screen right now, one entry per row widget
        self._row_widgets:list[tk.Widget] = [] # the live widget for each _last_rendered row, same order

        self.refresh()
        parent.after(15000, self.show_notice) # give check_for_notices()'s thread time to land
        parent.after(30000, self.show_update)

    def show_update(self, tries:int = 0) -> None:
        """ Show that a downloaded update will install on exit """
        u:Updater|None = self.updater
        ready:bool = bool(u and u.update_available and u.install_update and u.zip_downloaded)

        # The check and download run in the background, so keep looking for a couple of minutes
        if not ready and tries < 12: self.frame.after(10000, self.show_update, tries + 1)
        if not ready or u is None or self.update_label is not None: return

        self.update_label = th.Label(self.view.expanded, text=f"Version {u.update_version} will be installed on exit. Click to cancel.",
                                     anchor=tk.W, justify=tk.LEFT, cursor="hand2")
        if u.releasenotes: th.Tooltip(self.update_label, markdown=f"Release notes:\n{u.releasenotes}")
        self.update_label.bind("<Button-1>", partial(self.cancel_update))
        self.update_label.grid(row=3, column=0, sticky=tk.EW, padx=5, pady=5)

    def cancel_update(self, tkEvent=None) -> None:
        """ Skip installing the update on exit """
        if not self.updater or self.update_label is None: return
        self.updater.install_update = False
        self.update_label.destroy()
        self.update_label = None

    def show_notice(self) -> None:
        """ Display the pending NOTICES.md entry, if any """
        if not self.notices or not self.notices.pending_notice or self.notice is not None:
            return
        notice:str = self.notices.pending_notice
        width:int = min(60, max(len(line) for line in notice.split("\n")))
        self.notice = th.RichText(self.view.expanded, width=width, markdown=notice)
        self.notice.bind("<Button-1>", partial(self.dismiss_notice))
        self.notice.grid(row=1, column=0, sticky=tk.EW)

    def dismiss_notice(self, tkEvent=None) -> None:
        """ Hide the notice and never show it again """
        if not self.notices or self.notice is None:
            return
        self.notices.dismiss_notice()
        self.notice.destroy()
        self.notice = None

    def _open_history(self) -> None:
        if self.on_history_open:
            self.on_history_open()

    def _build_header(self, master:th.Frame) -> tuple[th.Label, th.Label, th.Label, th.Button, th.Frame]:
        """ One header row; grid, not pack -- th.Base's pack() renders light/dark widget pairs twice """
        header:th.Frame = th.Frame(master)
        header.grid(row=0, column=0, sticky=tk.EW)
        header.columnconfigure(0, weight=1) # title/cart/exo share slack, spreading them out
        header.columnconfigure(1, weight=1)
        header.columnconfigure(2, weight=1)

        brand:th.Frame = th.Frame(header)
        brand.grid(row=0, column=0, sticky=tk.W)
        if self._icon: th.Label(brand, image=self._icon).grid(row=0, column=0, padx=(0, 5))
        title:th.Label = th.Label(brand, text=PLUGIN_NAME, font=self._title_font, anchor="w")
        title.grid(row=0, column=1, sticky=tk.W)

        cart:th.Label = th.Label(header, text=format_pending_credits(0), anchor="w", width=10)
        cart.grid(row=0, column=1, sticky=tk.W)
        th.Tooltip(cart, "Pending cartography value")

        exo:th.Label = th.Label(header, text=format_pending_credits(0), anchor="w", width=10)
        exo.grid(row=0, column=2, sticky=tk.W)
        th.Tooltip(exo, "Pending exobiology value")

        history:th.Button = th.Button(header, text=HISTORY_GLYPH, width=3, command=self._open_history)
        history.grid(row=0, column=3, sticky=tk.E)
        th.Tooltip(history, "Open history")

        return title, cart, exo, history, header

    def _on_toggle(self, hidden:bool) -> None:
        """ Persist the state; catch up on whatever changed while hidden """
        config.set(CFG_PANEL_ENABLED, not hidden)
        if not hidden: self.refresh()

    def _update_header_totals(self) -> None:
        cmdr_id:int|None = self.state.cmdr_id
        cart:int = self.store.get_pending_cartography_value(cmdr_id) if cmdr_id is not None else 0
        exo:int = self.store.get_pending_exobiology_value(cmdr_id) if cmdr_id is not None else 0
        self.cart_value_label.configure(text=format_pending_credits(cart))
        self.exo_value_label.configure(text=format_pending_credits(exo))
        self._cart_collapsed.configure(text=format_pending_credits(cart))
        self._exo_collapsed.configure(text=format_pending_credits(exo))

    def _line(self, text:str) -> None:
        self._pending.append(("line", str_truncate(text, WIDTH_CHARS)))

    def _header_line(self, prefix:str, state:str) -> None:
        self._pending.append(("header", str_truncate(prefix, WIDTH_CHARS), state))

    def _render_table(self, rows:list[tuple[str, ...]], anchors:tuple[str, ...], indent:int = 0,
                       cell_kwargs:list[dict[int, dict]]|None = None) -> None:
        """ cell_kwargs: per-row {column: extra th.Label kwargs}. """
        if rows:
            self._pending.append(("table", tuple(rows), anchors, indent, cell_kwargs))

    def _materialize_row(self, command:tuple, row:int) -> tk.Widget:
        """ Grid (not pack) so a single row can be replaced in place without re-sequencing others. """
        if command[0] == "line":
            widget:tk.Widget = th.Label(self.scroll.interior, text=command[1], anchor="w", justify="left", pady=0)
            widget.grid(row=row, column=0, sticky=tk.EW)
            return widget

        if command[0] == "header":
            _, prefix, state = command
            header:th.Frame = th.Frame(self.scroll.interior)
            th.Label(header, text=prefix, anchor="w", pady=0).grid(row=0, column=0, sticky=tk.W)
            th.Label(header, text=state, anchor="w", pady=0, font=self._title_font).grid(row=0, column=1, sticky=tk.W, padx=(4, 0))
            header.grid(row=row, column=0, sticky=tk.EW)
            return header

        _, rows, anchors, indent, cell_kwargs = command
        table:th.Frame = th.Frame(self.scroll.interior)
        for r, table_row in enumerate(rows):
            last:int = len(table_row) - 1
            row_kwargs:dict[int, dict] = cell_kwargs[r] if cell_kwargs else {}
            for c, (text, anchor) in enumerate(zip(table_row, anchors)):
                sticky:str = tk.W if anchor == "w" else tk.E
                pad:tuple[int, int] = (0, 0) if c == last else (0, 8)
                th.Label(table, text=text, anchor=anchor, pady=0, **row_kwargs.get(c, {})).grid(
                    row=r, column=c, sticky=sticky, padx=pad)
        table.grid(row=row, column=0, sticky=tk.EW, padx=(indent, 0))
        return table

    def refresh(self) -> None:
        """ Diffs _pending against _last_rendered row by row -- only rebuilds rows that changed. """
        self._update_header_totals() # header stays live even while the rest is hidden

        if self.view.hidden:
            return # hidden -- _on_toggle() rebuilds fully once shown again

        self.scroll.configure(maxheight=_visible_lines_px()) # live prefs change -- no restart needed

        self._pending = []
        system:sqlite3.Row|None = self.store.get_system(self.state.system_id) if self.state.system_id is not None else None
        if system is None:
            self._line("Explorer — idle")
        else:
            self._render_system_summary(system)

        for i, command in enumerate(self._pending):
            if i < len(self._last_rendered) and command == self._last_rendered[i]:
                continue # unchanged -- leave the existing widget exactly as it is
            if i < len(self._row_widgets):
                self._row_widgets[i].destroy()
                self._row_widgets[i] = self._materialize_row(command, i)
            else:
                self._row_widgets.append(self._materialize_row(command, i))

        while len(self._row_widgets) > len(self._pending): # fewer rows than last time -- drop the leftovers
            self._row_widgets.pop().destroy()

        self._last_rendered = self._pending

    def _render_system_summary(self, system:sqlite3.Row) -> None:
        self._header_line(system_header_prefix(system), system_status_text(self.store, system))
        if system["honk_body_count"] is None:
            return

        name:str = system["name"]
        # Current body's exobiology detail nests under its own row, not after the whole table
        anchors:tuple = ("w", "e", "e", "e", "w")
        flagged:list[sqlite3.Row] = self.sorted_flagged(system["id"])
        flagged_ids:set[int] = {b["id"] for b in flagged}
        mining_only:list[sqlite3.Row] = [b for b in self.store.get_bodies(system["id"]) if b["id"] not in flagged_ids and self._mining_row(b)]
        focus_id:int|None = self.state.exobio_focus_body_id
        pending_rows:list = []
        current_row_shown:bool = False
        for body in flagged + mining_only:
            mining_row:tuple[str, str]|None = self._mining_row(body)
            row:tuple[str, str, str, str, str]|None = self._flagged_body_row(name, body, force=mining_row is not None)
            if row is None:
                continue
            is_focus:bool = focus_id is not None and body["body_id"] == focus_id
            if not is_focus and not mining_row:
                pending_rows.append(row)
                continue

            if pending_rows:
                self._render_table(pending_rows, anchors=anchors)
                pending_rows = []
            self._render_table([row], anchors=anchors)
            if is_focus:
                self._render_exobio()
                current_row_shown = True
            if mining_row:
                self._render_table([("-", *mining_row)], anchors=("w", "w", "w"), indent=INDENT_PX,
                                   cell_kwargs=[{0: {"foreground": COMMODITY_COLOR}, 1: {"foreground": COMMODITY_COLOR},
                                                 2: {"foreground": MATERIAL_COLOR}}])
        if pending_rows:
            self._render_table(pending_rows, anchors=anchors)

        # Focus body may not be in the flagged list (e.g. on-foot)
        if not current_row_shown and focus_id is not None and self.state.cmdr_id is not None:
            self._render_exobio()

    def _mining_row(self, body:sqlite3.Row) -> tuple[str, str]|None:
        """ (commodity odds, exact materials) for a landable body's watch-list hits over their thresholds, or None. """
        if not body["landable"] or self.state.has_rhino is False or not config.get_bool(CFG_MINING_ENABLED, default=True): return None

        wanted:set[str] = mining.parse_watch(config.get_str(CFG_MINING_COMMODITIES, default=""))
        wanted_mats:set[str] = mining.parse_watch(config.get_str(CFG_MINING_MATERIALS, default=""))
        min_comm:int = config.get_int(CFG_MINING_MIN_COMMODITY, default=0)
        try: min_mat:float = float(config.get_str(CFG_MINING_MIN_MATERIAL, default="0"))
        except ValueError: min_mat = 0.0
        rates:list[tuple[str, float]] = [r for r in mining.watched_rates(body["planet_class"], body["volcanism"], wanted) if r[1] >= min_comm]
        mats:dict = json.loads(body["materials"] or "{}")
        found:list[tuple[str, float]] = sorted(((n.capitalize(), p) for n, p in mats.items() if mining.norm(n) in wanted_mats and p >= min_mat),
                                               key=lambda m: -m[1])
        if not rates and not found: return None

        def line(short:bool) -> tuple[str, str]:
            name = mining.short if short else str
            comm:str = ", ".join(f"{name(n)} ~{p:.0f}%" for n, p in rates)
            mat:str = ", ".join(f"{name(n)} {p:.1f}%" for n, p in found)
            return (comm + "," if comm and mat else comm, mat)

        full:tuple[str, str] = line(False)
        return full if len(" ".join(full)) <= MAX_MINING_CHARS else line(True)

    def sorted_flagged(self, system_id:int) -> list[sqlite3.Row]:
        """ Flagged bodies in the CFG_BODY_SORT order; ties keep body_id order. """
        bodies:list[sqlite3.Row] = self.store.get_flagged_bodies(system_id)
        mode:str = config.get_str(CFG_BODY_SORT, default=DEFAULT_BODY_SORT)
        if mode == "Value": return sorted(bodies, key=lambda b: tuple(-v for v in self._flagged_body_value(b)))
        if mode == "Distance": return sorted(bodies, key=lambda b: b["distance_ls"] if b["distance_ls"] is not None else float("inf"))

        return sorted(bodies, key=lambda b: [int(c) if c.isdigit() else c.lower() for c in re.split(r"(\d+)", b["body_name"])])

    def _flagged_body_value(self, body:sqlite3.Row) -> tuple[int, int]:
        """ (value_max, value_min) of a flagged body, as shown in its row. """
        value_min, value_max, _ = self._flagged_body_data(body)
        return value_max, value_min

    def _flagged_body_data(self, body:sqlite3.Row) -> tuple[int, int, str]:
        """ (value_min, value_max, species_desc) of a flagged body; shown value is Full, not base. """
        species_desc:str = ""
        value_min:int = 0
        value_max:int = 0
        was_footfalled:bool = bool(body["was_footfalled"])

        if body["flagged_value"] and not body["mapped_at"]:
            scan_full:int = cartography.scan_value_with_bonus(body["estimated_scan_value"] or 0, bool(body["was_discovered"]))
            mapping_full:int = cartography.mapping_value_for_eligibility(body["estimated_mapping_value"] or 0, bool(body["was_mapped"]))
            cart_value:int = max(scan_full, mapping_full)
            value_min += cart_value
            value_max += cart_value

        all_progress:list[sqlite3.Row] = self.store.get_species_progress(body["id"])
        active:list[sqlite3.Row] = [r for r in all_progress if not r["completed_at"]]
        fully_sampled:bool = bool(all_progress) and not active
        if active:
            # Compact count, not a full name list (see _exobio_progress_row for names, on-body)
            species_desc = f"{len(all_progress) - len(active)} of {len(all_progress)} scanned"
            for r in active:
                r_min, r_max = self._exobio_row_range(r)
                value_min += exobiology.with_first_logged_bonus(r_min, was_footfalled)
                value_max += exobiology.with_first_logged_bonus(r_max, was_footfalled)

        predictions:list[dict] = self._best_predictions(body["id"]) if not active and not body["flagged_exobio"] else []

        if predictions:
            # "?" only for a purely speculative guess -- a confirmed signal means a genus IS here
            prefix:str = "" if body["has_biological_signals"] else "?"
            signal_count:int|None = body["biological_signal_count"] # ground truth count, vs. the guessed kinds below
            collapsed:str = self._collapse_prediction_names(predictions, joiner="+")
            if len(collapsed) > MAX_FULL_NAME_CHARS: # a run of genus codes reads as "all present"; a bare count doesn't
                genera:int = len({g for p in predictions for g in p["genera"]})
                collapsed = f"{genera} possibilities"
            sep:str = "of" if collapsed.endswith("possibilities") else "–" # "N of M possibilities" reads clearer than "N – M"
            count_prefix:str = f"{signal_count} {sep} " if signal_count else ""
            species_desc = f"{count_prefix}{prefix}{collapsed}"
            value_min += exobiology.with_first_logged_bonus(sum(p["value_min"] for p in predictions), was_footfalled)
            value_max += exobiology.with_first_logged_bonus(sum(p["value_max"] for p in predictions), was_footfalled)

        if not active and not predictions and body["has_biological_signals"] and not fully_sampled:
            # FSSBodySignals already confirmed biology is present here -- worth surfacing
            # even before a Scan gives us anything to guess a genus (and thus a value) from.
            count:int = body["biological_signal_count"] or 1
            species_desc = f"{count} biological signal" + ("" if count == 1 else "s")

        return value_min, value_max, species_desc

    def _flagged_body_row(self, system_name:str, body:sqlite3.Row, force:bool = False) -> tuple[str, str, str, str, str]|None:
        """ A body drops off this list once nothing is left to do. """
        value_min, value_max, species_desc = self._flagged_body_data(body)
        if not value_max and not species_desc and not force:
            return None # nothing left to do here -- drop it

        designator:str = _body_designator(system_name, body["body_name"])
        if body["type_label"]:
            designator = f"{designator} ({body['type_label']})"

        dist:str = hfplus((body["distance_ls"], 'num', '? ls', ' ls'))
        gravity:str = "?g" if body["surface_gravity"] is None else f"{body['surface_gravity'] / GRAVITY_MS2_PER_G:.2f}g"
        return (designator, dist, gravity, _credits_range(value_min, value_max), species_desc)

    def _render_exobio(self) -> None:
        focus_id:int|None = self.state.exobio_focus_body_id
        assert self.state.cmdr_id is not None and self.state.system_id is not None and focus_id is not None
        body_pk:int = self.store.get_or_create_body(self.state.cmdr_id, self.state.system_id, focus_id, self.state.exobio_focus_body_name)

        all_progress:list[sqlite3.Row] = self.store.get_species_progress(body_pk)
        active:list[sqlite3.Row] = [row for row in all_progress if not row["completed_at"]]
        predictions:list[dict] = [] if (active or all_progress) else self._best_predictions(body_pk)

        if not active and all_progress:
            return # every genus here is fully sampled -- nothing left to do, drop the section

        if not active and not predictions and not self.state.on_foot:
            return

        body:sqlite3.Row|None = self.store.get_body(body_pk)
        was_footfalled:bool = bool(body and body["was_footfalled"])

        if active:
            styles:list[dict[int, dict]] = []
            for row in active:
                style:dict[int, dict] = {c: {"foreground": GENUS_COLOR} for c in range(4)}
                if row["samples_taken"]:
                    style[0]["font"] = self._title_font
                styles.append(style)
            self._render_table([self._exobio_progress_row(row, was_footfalled) for row in active], anchors=("w", "w", "e", "e"),
                               indent=INDENT_PX, cell_kwargs=styles)
            return

        if predictions:
            confirmed_signal:bool = bool(body and body["has_biological_signals"])
            self._render_table([self._predicted_genus_row(slot, confirmed_signal, was_footfalled) for slot in predictions],
                               anchors=("w", "e", "e"), indent=INDENT_PX,
                               cell_kwargs=[{c: {"foreground": GENUS_COLOR} for c in range(3)} for _ in predictions])
            return


    def _best_predictions(self, body_pk:int) -> list[dict]:
        all_predictions:list[sqlite3.Row] = self.store.get_genus_predictions(body_pk)
        if not all_predictions:
            return []

        body:sqlite3.Row|None = self.store.get_body(body_pk)
        if body and body["has_biological_signals"] == 0:
            return [] # confirmed zero signals beats a stale pre-Scan guess

        signal_count:int|None = body["biological_signal_count"] if body else None
        atmosphere_type:str = (body["atmosphere_type"] if body else None) or ""

        by_genus:dict[str, list[sqlite3.Row]] = {}
        for row in all_predictions:
            by_genus.setdefault(row["genus"], []).append(row)

        genus_slots:dict[str, dict] = {}
        for genus, rows in by_genus.items():
            preferred_species:list[str] = signal_count_bias.preferred_species_for_tier(genus, signal_count)
            best_confidence:float = max(r["confidence"] for r in rows)
            tied:list[sqlite3.Row] = [r for r in rows if r["confidence"] == best_confidence]
            representative:sqlite3.Row = next((r for r in tied if r["species"] in preferred_species), tied[0])
            ordered:list[sqlite3.Row] = [representative] + [r for r in tied if r is not representative]
            species_names:list[str] = [r["species"] for r in ordered if r["species"]]
            ranges:list[tuple[int, int]] = [self._predicted_row_range(r) for r in tied]
            genus_slots[genus] = {
                "genera": [genus],
                "name": self._join_species_names(genus, species_names) if species_names else genus,
                "confidence": best_confidence,
                "value_min": min(r[0] for r in ranges),
                "value_max": max(r[1] for r in ranges),
            }

        # Consolidate each chain tier's candidates into one unit; the rest stay on their own
        claimed:set[str] = set()
        units:list[dict] = []
        chain_applies:bool = bool(signal_count) and atmosphere_type not in signal_count_bias.CHAIN_EXCEPTION_ATMOSPHERES
        if chain_applies:
            assert signal_count is not None
            for tier in range(1, min(signal_count, signal_count_bias.MAX_CHAIN_SIGNAL_COUNT) + 1):
                tier_genera:list[str] = [g for g in signal_count_bias.SIGNAL_COUNT_TIER_GENERA.get(tier, []) if g in genus_slots]
                if not tier_genera:
                    continue # this tier's genus/genera don't match this body's conditions at all -- can't force it
                unit:dict = self._merge_prediction_group([genus_slots[g] for g in tier_genera])
                unit["chain_tier"] = tier
                units.append(unit)
                claimed.update(tier_genera)

        for genus, slot in genus_slots.items():
            if genus not in claimed:
                units.append(slot | {"chain_tier": None})

        by_confidence:list[dict] = sorted(units, key=lambda u: -u["confidence"])
        groups:list[list[dict]] = []
        for unit in by_confidence:
            if groups and groups[-1][0]["confidence"] == unit["confidence"]:
                groups[-1].append(unit)
            else:
                groups.append([unit])

        for group in groups:
            group.sort(key=lambda u: u["chain_tier"] if u["chain_tier"] is not None else 999)

        def group_key(group:list[dict]) -> tuple:
            any_chain:bool = any(u["chain_tier"] is not None for u in group)
            return (not any_chain, -group[0]["confidence"])

        groups.sort(key=group_key)

        limit:int = signal_count or MAX_PREDICTED_SHOWN
        slots:list[dict] = []
        remaining:int = limit
        for group in groups:
            if remaining <= 0: break
            if len(group) <= remaining:
                slots.extend(self._merge_prediction_group([unit]) for unit in group)
                remaining -= len(group)
                continue

            if remaining == 1:
                slots.append(self._merge_prediction_group(group))
                remaining = 0
                continue

            slots.extend(self._merge_prediction_group([unit]) for unit in group[:remaining - 1])
            slots.append(self._merge_prediction_group(group[remaining - 1:]))
            remaining = 0

        return slots

    def _collapse_prediction_names(self, items:list[dict], joiner:str = "/") -> str:
        """ Full, abbreviated, genus codes, or bare genus count """
        if len(items) <= 2:
            full:str = ", ".join(item["name"] for item in items)
            if len(full) <= MAX_FULL_NAME_CHARS:
                return full

        abbreviated:str = joiner.join(self._abbreviated_name(item) for item in items)
        if len(abbreviated) <= MAX_FULL_NAME_CHARS:
            return abbreviated

        genera:list[str] = list(dict.fromkeys(genus for item in items for genus in item["genera"]))
        codes:str = joiner.join(exobiology_data.genus_code(g).capitalize() + "." for g in genera)
        if len(codes) <= MAX_MERGED_TAG_CHARS:
            return codes

        return f"{len(genera)} possibilities" # distinct genera, not slots

    def _abbreviated_name(self, item:dict) -> str:
        """ Abbreviates via the radar's own genus code. """
        genus:str = item["genera"][0]
        if len(item["genera"]) != 1 or not item["name"].startswith(genus):
            return item["name"] # a merged multi-genus item -- nothing single to abbreviate
        code:str = exobiology_data.genus_code(genus).capitalize() + "."
        return f"{code}{item['name'][len(genus):]}"

    def _merge_prediction_group(self, group:list[dict]) -> dict:
        return {
            "name": self._collapse_prediction_names(group),
            "confidence": max(slot["confidence"] for slot in group),
            "value_min": min(slot["value_min"] for slot in group),
            "value_max": max(slot["value_max"] for slot in group),
            "genera": [genus for slot in group for genus in slot["genera"]],
        }

    def _predicted_row_range(self, row:sqlite3.Row) -> tuple[int, int]:
        if row["species"]:
            value:int = exobiology.estimate_confirmed_value(row["genus"], row["species"]) or 0
            return (value, value)
        value_range:tuple[int, int]|None = exobiology.estimate_genus_range(row["genus"])
        return value_range or (0, 0)

    def _predicted_genus_row(self, slot:dict, confirmed_signal:bool, was_footfalled:bool) -> tuple[str, str, str]:
        """ Full (bonus-included) value. """
        prefix:str = "" if confirmed_signal else "?"
        value_min:int = exobiology.with_first_logged_bonus(slot["value_min"], was_footfalled)
        value_max:int = exobiology.with_first_logged_bonus(slot["value_max"], was_footfalled)
        value_str:str = _credits_range(value_min, value_max)
        return (f"{prefix}{slot['name']}", _sampling_distance_str(slot["genera"]), value_str)

    def _exobio_row_range(self, row:sqlite3.Row) -> tuple[int, int]:
        if row["species"]:
            value:int = row["confirmed_value"] or 0
            return (value, value)

        genus:str = row["genus"] or ""
        candidates:list[sqlite3.Row] = [
            p for p in self.store.get_genus_predictions(row["body_id"]) if p["genus"] == genus and p["species"]
        ]

        if candidates:
            values:list[int] = [exobiology.estimate_confirmed_value(genus, c["species"]) or 0 for c in candidates]
            return (min(values), max(values))
        value_range:tuple[int, int]|None = exobiology.estimate_genus_range(genus)

        return value_range or (0, 0)

    def _join_species_names(self, genus:str, names:list[str]) -> str:
        """ first name kept in full, genus prefix stripped from the rest, then joined with slashes. """
        prefix:str = f"{genus} "
        joined:list[str] = [names[0]] + [n.removeprefix(prefix) for n in names[1:]]

        return str_truncate("/".join(joined), MAX_SPECIES_LABEL_CHARS)

    def _possible_species_label(self, body_pk:int, genus:str) -> str:
        """ Still-plausible species from the Scan-time prediction, confidence-sorted, or "genus sp." if none. """
        candidates:list[sqlite3.Row] = sorted(
            (p for p in self.store.get_genus_predictions(body_pk) if p["genus"] == genus and p["species"]),
            key=lambda p: -p["confidence"],
        )
        if not candidates:
            return f"{genus} sp."

        return self._join_species_names(genus, [c["species"] for c in candidates])

    def _exobio_progress_row(self, row:sqlite3.Row, was_footfalled:bool) -> tuple[str, str, str, str]:
        """ Genus placeholder becomes the species name once sampled. """
        genus:str = row["genus"] or "biological"
        name:str = row["species"] or self._possible_species_label(row["body_id"], genus)
        progress:str = f"{row['samples_taken']}/{SAMPLES_REQUIRED}" if row["samples_taken"] else "-"
        value_min, value_max = self._exobio_row_range(row)
        value_min = exobiology.with_first_logged_bonus(value_min, was_footfalled)
        value_max = exobiology.with_first_logged_bonus(value_max, was_footfalled)
        distance:str = _sampling_distance_str([genus])
        value_str:str = _credits_range(value_min, value_max)

        return (progress, name, distance, value_str)
