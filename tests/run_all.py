"""Dependency-free test runner. `python -m tests.run_all` (or use pytest)."""
import importlib
import pkgutil
import traceback

import tests

MODULES = [m.name for m in pkgutil.iter_modules(tests.__path__)
           if m.name.startswith("test_")]


def main():
    total = passed = 0
    failures = []
    for modname in MODULES:
        mod = importlib.import_module(f"tests.{modname}")
        for name in dir(mod):
            if not name.startswith("test_"):
                continue
            fn = getattr(mod, name)
            if not callable(fn):
                continue
            total += 1
            try:
                fn()
                passed += 1
            except Exception as exc:
                failures.append((modname, name, exc, traceback.format_exc()))
    print(f"\n{passed}/{total} tests passed")
    for modname, name, exc, tb in failures:
        print(f"\nFAIL {modname}.{name}: {exc}\n{tb}")
    return 0 if not failures else 1


if __name__ == "__main__":
    raise SystemExit(main())
