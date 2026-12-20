import pytest

from icd.workloads import Registry, Workload


def test_plugins_require_explicit_installed_allowlist(monkeypatch):
    import importlib.metadata

    calls = []

    class Entry:
        name = "example.sum"

        def load(self):
            calls.append(self.name)
            return lambda: Workload(
                {"count": 3}, {"count": 100}, lambda p: {"sum": sum(range(p["count"]))}
            )

    monkeypatch.setattr(importlib.metadata, "entry_points", lambda **kwargs: [Entry()])
    registry = Registry()
    assert calls == []
    with pytest.raises(ValueError):
        registry.load_trusted(("unknown",))
    registry.load_trusted(("example.sum",))
    assert calls == ["example.sum"]
    assert registry.run("example.sum", {"count": 4}) == {"sum": 6}
