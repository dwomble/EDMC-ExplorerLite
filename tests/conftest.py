# Sections marked PLUGIN need editing to reuse this file for another plugin; the rest is generic.
import shutil
import threading
import time
from pathlib import Path
from time import monotonic, sleep as real_sleep
from typing import Callable, Generator

import pytest
from harness import TestHarness, reset_plugin_modules
import tests.edmc.requests as requests_mock
from explorer.db.store import ExplorerStore
from explorer import session_persist

JOIN_S:float = 2

# PLUGIN: markers that make a test use live requests, and the overlay mode when a test has no overlay marker
LIVE_MARKS:tuple = ('live_requests',)
OVERLAY:str = 'All'

# GENERIC: set at teardown to end every worker thread sleeping via _sleep
stop:threading.Event = threading.Event()

# GENERIC: must run in a fixture, as the pool workers are joined before atexit handlers run
@pytest.fixture(scope="session", autouse=True)
def _stop_lookups() -> Generator[None, None, None]:
    """Cancel queued autocompleter lookups at session end so they can't hold up interpreter exit."""
    yield
    TestHarness.stop_lookups()

# GENERIC: keep as is; test files override it
@pytest.fixture
def pre_start():
    """Per-file setup run before the plugin starts; override to return a function taking (request, harness)."""
    return lambda request, harness: None


# GENERIC: for tests of library code that need Tk and the EDMC mocks but not the plugin
@pytest.fixture
def base_harness(request) -> Generator:
    """Fresh harness with all plugin modules unloaded and no plugin started."""
    live:bool = any(request.node.get_closest_marker(m) for m in LIVE_MARKS)
    mark = request.node.get_closest_marker('overlay')
    overlay:bool|str = mark.args[0] if mark else OVERLAY

    TestHarness.reset_instance()
    reset_plugin_modules()
    test_harness:TestHarness = TestHarness(live_requests=live, overlay=overlay)

    yield test_harness
    # GENERIC: no reset here; the next test resets first, and stop_workers needs the harness's thread hook until it ends
    test_harness.assert_no_unhandled_exceptions()

# GENERIC: requests made outside a harness (plain unit tests) stay mocked, and queued responses never leak between tests
@pytest.fixture(autouse=True)
def mock_requests() -> Generator:
    """Mock mode with an empty response queue for every test."""
    previous:bool = requests_mock.live_requests()
    requests_mock.live_requests(False)
    yield
    requests_mock.live_requests(previous)

# PLUGIN: wires TestHarness to your plugin; edit the marked steps, keep the yield
@pytest.fixture
def harness(base_harness, request, pre_start, tmp_path, monkeypatch) -> Generator:
    """Fresh harness with the plugin started and journal events loaded."""
    test_harness:TestHarness = base_harness

    # PLUGIN: delete any data files your plugin saves so no test reads an earlier one's
    import explorer.db.store
    import explorer.session_persist
    monkeypatch.setattr(explorer.db.store, "resolve_db_path", lambda: tmp_path / "explorer.sqlite")
    monkeypatch.setattr(explorer.session_persist, "resolve_session_path", lambda: tmp_path / "session_state.json")

    pre_start(request, test_harness)

    # PLUGIN: import and start your plugin through its load.py entry points
    from load import plugin_start3, plugin_app, plugin_stop, journal_entry, dashboard_entry
    from explorer.context import Context
    plugin_start3(str(test_harness.plugin_dir))
    plugin_app(test_harness.parent)
    test_harness.plugin = Context

    # PLUGIN: your journal events file, and the commander and system to simulate
    test_harness.register_journal_handler(journal_entry, 'Testy', 'Deltius', False)
    test_harness.register_dashboard_handler(dashboard_entry)

    yield test_harness
    plugin_stop()

def _sleep(secs:float) -> None:
    """Sleep, but end a worker thread as soon as stop is set."""
    if threading.current_thread() is threading.main_thread(): return real_sleep(secs)
    if stop.wait(secs): raise SystemExit

# Installed once at import so any later "from time import sleep" binds this; per-test patching would miss them
time.sleep = _sleep

@pytest.fixture(autouse=True)
def stop_workers():
    """Stop and join the workers started during each test."""
    stop.clear()
    before:set = set(threading.enumerate())

    yield

    stop.set()
    # PLUGIN: wake any worker blocked on a queue (e.g. queue.put(None)) so it sees stop

    deadline:float = monotonic() + JOIN_S
    # PLUGIN: your worker threads' name prefix
    for t in set(threading.enumerate()) - before:
        if t.name.startswith('ExplorerLite'): t.join(max(0, deadline - monotonic()))

# PLUGIN: ExplorerLite-only fixtures
@pytest.fixture(scope="session", autouse=True)
def _no_real_session_persist(tmp_path_factory) -> Generator[None, None, None]:
    """ Some tests call journal handlers directly, without the harness fixture -- this
    must apply regardless, or session_persist.save() writes into the repo tree. """
    session_file:Path = tmp_path_factory.mktemp("session_persist") / "session_state.json"
    patcher:pytest.MonkeyPatch = pytest.MonkeyPatch()
    patcher.setattr(session_persist, "resolve_session_path", lambda: session_file)
    yield
    patcher.undo()

DB_DIR:Path = Path(__file__).parent / "db"

@pytest.fixture
def store_from_snapshot(tmp_path) -> Generator[Callable[[str], ExplorerStore], None, None]:
    """ store_from_snapshot("name") copies tests/db/name.sqlite (a checked-in, known-starting
    database -- empty, an old schema version, or pre-populated, whatever a test needs) to a
    private per-test working copy and opens an ExplorerStore on the copy. The checked-in
    snapshot itself is only ever read, never opened for writing, so a test can never corrupt
    it or leak state into another test. """
    opened:list[ExplorerStore] = []

    def _make(name:str) -> ExplorerStore:
        src:Path = DB_DIR / f"{name}.sqlite"
        dst:Path = tmp_path / f"{name}.sqlite"
        shutil.copy(src, dst)
        store:ExplorerStore = ExplorerStore(dst)
        opened.append(store)
        return store

    yield _make
    for store in opened:
        store.close()
