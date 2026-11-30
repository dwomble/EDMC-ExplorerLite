"""
Unit test for load.py's VERSION: resolved from a "version" file (the same
file CI's release.yml stamps and Updater.install() writes) rather than a
hardcoded string, and exposed as load.VERSION for plugin-browser tooling.

Run with:
    .venv/bin/python -m pytest tests/test_load.py -v --tb=short
"""
import pytest

from harness import TestHarness

def test_plugin_start3_resolves_version_from_the_version_file(harness:TestHarness, tmp_path) -> None:
    import load
    (tmp_path / "version").write_text("9.9.9")
    load.plugin_start3(str(tmp_path))

    assert load.VERSION == "9.9.9"

if __name__ == '__main__':
    pytest.main([__file__, '-v', '--tb=short'])
