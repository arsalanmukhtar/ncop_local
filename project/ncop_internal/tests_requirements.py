"""requirements.txt against the code that has to run on it.

A requirements file is only ever wrong in production, which is the one place nobody can
afford to find out. These tests ask the three questions that have actually gone wrong here:

  1. Can pip even read it? The file is UTF-16 LE with a BOM (not UTF-8), which pip does
     handle - but only because of its BOM sniffing. A well-meant re-save as UTF-16 without
     the BOM, or as UTF-32, would turn every line into garbage at install time.
  2. Is every third-party module the app imports actually named in it? An import that
     resolves on this machine because something else dragged the package in is a dependency
     nobody declared, and it disappears the moment that other package drops it.
  3. Does any pin CONTRADICT another installed package's own requirement? This is the one
     that bit: click was pinned at 8.1.7 while huggingface_hub (via transformers, for the
     Urdu narration) requires click>=8.4.2, so a clean install either failed to resolve or
     quietly downgraded click and broke the hub client.

They read the installed environment, so they test the environment the app is running in -
which is the only environment whose answer matters.
"""

import ast
import os
import re
import unittest

from django.test import SimpleTestCase

_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
_REQ = os.path.join(_ROOT, "requirements.txt")
_APP = os.path.dirname(os.path.abspath(__file__))

# Modules that are this project's own, or Django's settings package: not dependencies.
_LOCAL = {"ncop_internal", "ncop_project", "settings", "project"}
# The installer itself. Present in every environment that could install anything at all,
# so it is not a dependency to declare - these tests use it to parse the file.
_TOOLING = {"pip", "setuptools", "wheel", "pkg_resources"}


def _read_requirements():
    """The file is UTF-16; decode it the way pip's own BOM sniffing does."""
    raw = open(_REQ, "rb").read()
    for bom, enc in ((b"\xff\xfe\x00\x00", "utf-32"), (b"\x00\x00\xfe\xff", "utf-32"),
                     (b"\xef\xbb\xbf", "utf-8-sig"), (b"\xff\xfe", "utf-16"), (b"\xfe\xff", "utf-16")):
        if raw.startswith(bom):
            return raw.decode(enc)
    return raw.decode("utf-8")


def _declared():
    out = {}
    for line in _read_requirements().splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        m = re.match(r"^([A-Za-z0-9_.\-]+)\s*(?:==\s*([^\s;]+))?", line)
        if m:
            out[m.group(1).lower().replace("_", "-")] = m.group(2)
    return out


class TheFileCanBeInstalledFrom(SimpleTestCase):
    def test_pip_can_read_it(self):
        text = _read_requirements()
        self.assertIn("Django==", text, "the file did not decode to requirement lines")
        # pip's own parser, not a regex of ours.
        try:
            from pip._internal.network.session import PipSession
            from pip._internal.req.req_file import parse_requirements
        except Exception:                                   # pragma: no cover - pip internals moved
            self.skipTest("pip internals not importable in this environment")
        reqs = [r.requirement for r in parse_requirements(_REQ, PipSession())]
        self.assertGreater(len(reqs), 40, "pip read the file but found almost nothing in it")

    def test_every_pin_is_a_single_version(self):
        """Ranges belong in a library, not in a deployment's lock file: the whole point of
        this file is that staging and production install the same thing twice."""
        loose = [name for name, pin in _declared().items()
                 if pin is None and name not in {"gdal"}]       # GDAL is a local wheel URL
        self.assertFalse(loose, f"declared without a version: {loose}")


class EveryImportIsDeclared(SimpleTestCase):
    def test_no_undeclared_third_party_import(self):
        import importlib.metadata as md
        import sys

        declared = _declared()
        std = set(sys.stdlib_module_names)
        owners = md.packages_distributions()
        missing = {}
        for dirpath, _dirs, files in os.walk(_APP):
            if "__pycache__" in dirpath:
                continue
            for f in files:
                if not f.endswith(".py"):
                    continue
                path = os.path.join(dirpath, f)
                try:
                    tree = ast.parse(open(path, encoding="utf-8").read())
                except (SyntaxError, UnicodeDecodeError):      # pragma: no cover
                    continue
                for node in ast.walk(tree):
                    if isinstance(node, ast.Import):
                        mods = [a.name.split(".")[0] for a in node.names]
                    elif isinstance(node, ast.ImportFrom) and not node.level and node.module:
                        mods = [node.module.split(".")[0]]
                    else:
                        continue
                    for mod in mods:
                        if mod in std or mod in _LOCAL or mod in _TOOLING or mod.startswith("_"):
                            continue
                        for dist in owners.get(mod, []):
                            if dist.lower().replace("_", "-") not in declared:
                                missing.setdefault(dist, set()).add(os.path.relpath(path, _ROOT))
        self.assertFalse(missing, "imported but not in requirements.txt: " + repr(
            {k: sorted(v)[:3] for k, v in missing.items()}))


class NoPinFightsAnotherPackage(SimpleTestCase):
    """The click==8.1.7 / huggingface_hub>=8.4.2 class of bug, caught by arithmetic rather
    than by a failed deployment."""

    def test_no_installed_package_rejects_one_of_our_pins(self):
        import importlib.metadata as md
        try:
            from packaging.requirements import Requirement
            from packaging.version import Version
        except Exception:                                   # pragma: no cover
            self.skipTest("packaging not importable")

        pins = {k: v for k, v in _declared().items() if v}
        clashes = []
        for dist in md.distributions():
            name = dist.metadata["Name"]
            if not name:
                continue
            for raw in (md.requires(name) or []):
                if "extra ==" in raw:
                    continue
                try:
                    req = Requirement(raw)
                except Exception:
                    continue
                key = req.name.lower().replace("_", "-")
                pin = pins.get(key)
                if not pin or not req.specifier:
                    continue
                try:
                    ok = req.specifier.contains(Version(pin.split("+")[0]), prereleases=True)
                except Exception:
                    continue
                if not ok:
                    clashes.append(f"{name} requires {req.name}{req.specifier}, requirements.txt pins {pin}")
        self.assertFalse(clashes, "; ".join(clashes))

    def test_the_embedding_runtime_is_named(self):
        """The assistant's knowledge base is embedded by Chroma's bundled ONNX model, so
        onnxruntime is a direct dependency however it got installed."""
        self.assertIn("onnxruntime", _declared())


if __name__ == "__main__":                                  # pragma: no cover
    unittest.main()
