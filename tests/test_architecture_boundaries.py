"""Architecture, packaging, and i18n boundary verification for Presence Engine v1.0."""

from __future__ import annotations

import ast
import json
from pathlib import Path
import unittest

ROOT = Path(__file__).resolve().parent.parent
PKG = ROOT / "custom_components" / "presence_engine"


def _imported_modules(py_file: Path) -> set[str]:
    tree = ast.parse(py_file.read_text(encoding="utf-8"), filename=str(py_file))
    found: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                found.add(alias.name)
        elif isinstance(node, ast.ImportFrom):
            prefix = "." * node.level
            mod = f"{prefix}{node.module or ''}"
            found.add(mod)
    return found


def _collect_keys(data: dict, prefix: str = "") -> set[str]:
    keys: set[str] = set()
    for k, v in data.items():
        path = f"{prefix}.{k}" if prefix else k
        if isinstance(v, dict):
            keys.update(_collect_keys(v, path))
        else:
            keys.add(path)
    return keys


class ArchitectureBoundaryTests(unittest.TestCase):
    """Enforce Clean Architecture Dependency Rule and bilingual package integrity."""

    def test_domain_layer_has_zero_outer_dependencies(self) -> None:
        forbidden = ("homeassistant", "voluptuous", "..adapters", "..infrastructure", "..application")
        for py_file in (PKG / "domain").rglob("*.py"):
            imports = _imported_modules(py_file)
            for mod in imports:
                for bad in forbidden:
                    self.assertFalse(
                        mod.startswith(bad),
                        f"Domain file {py_file.name} illegally imports {mod}",
                    )

    def test_application_layer_depends_only_on_domain_and_stdlib(self) -> None:
        forbidden = ("homeassistant", "voluptuous", "..adapters", "..infrastructure", "...adapters", "...infrastructure")
        for py_file in (PKG / "application").rglob("*.py"):
            imports = _imported_modules(py_file)
            for mod in imports:
                for bad in forbidden:
                    self.assertFalse(
                        mod.startswith(bad),
                        f"Application file {py_file.name} illegally imports {mod}",
                    )

    def test_adapters_layer_has_zero_homeassistant_or_infrastructure_imports(self) -> None:
        forbidden = ("homeassistant", "voluptuous", "..infrastructure")
        for py_file in (PKG / "adapters").rglob("*.py"):
            imports = _imported_modules(py_file)
            for mod in imports:
                for bad in forbidden:
                    self.assertFalse(
                        mod.startswith(bad),
                        f"Adapter file {py_file.name} illegally imports {mod}",
                    )

    def test_manifest_and_version_consistency(self) -> None:
        from presence_engine.const import CONTRACT_VERSION, DEFAULT_COMPARISON_MODE, INTEGRATION_VERSION

        manifest = json.loads((PKG / "manifest.json").read_text(encoding="utf-8"))
        self.assertEqual(manifest["domain"], "presence_engine")
        self.assertEqual(manifest["version"], INTEGRATION_VERSION)
        self.assertEqual(INTEGRATION_VERSION, "1.0.0")
        self.assertEqual(CONTRACT_VERSION, 2)
        self.assertFalse(DEFAULT_COMPARISON_MODE)
        self.assertNotIn("persistent_notification", manifest.get("after_dependencies", []))

    def test_bilingual_translation_key_parity(self) -> None:
        strings = json.loads((PKG / "strings.json").read_text(encoding="utf-8"))
        en = json.loads((PKG / "translations" / "en.json").read_text(encoding="utf-8"))
        es = json.loads((PKG / "translations" / "es.json").read_text(encoding="utf-8"))

        self.assertEqual(_collect_keys(strings), _collect_keys(en))
        self.assertEqual(_collect_keys(en), _collect_keys(es))


if __name__ == "__main__":
    unittest.main()
