"""FEATURE-MAP.md drift pin.

FEATURE-MAP.md exists so an agent handed a vague bug report can find the
feature from the map alone. That only works while every identifier the map
cites still names something real: a renamed function, a dropped route or a
removed CLI flag turns the map into a trap of the same silent-drift class
as the HISTORY.md anchor and the ci.yml/verify.sh gate pair. These tests
parse the map and pin its citations against the code — module functions,
bare helper names, DOM ids, HTTP routes (both directions), CLI command
paths (both directions), SHOIN_* env names, ALL-CAPS constants, repo
paths, the Studio kinds / export formats, and the version the map claims
to describe. Renaming or removing a cited entity fails here until the map
is updated in the same change.
"""

import ast
import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
MAP_TEXT = (ROOT / "FEATURE-MAP.md").read_text(encoding="utf-8")
TOKENS = re.findall(r"`([^`]+)`", MAP_TEXT)


def _module_names() -> dict[str, set[str]]:
    mods: dict[str, set[str]] = {}
    for py in (ROOT / "shoin").glob("*.py"):
        tree = ast.parse(py.read_text(encoding="utf-8"))
        mods[py.stem] = {
            n.name
            for n in ast.walk(tree)
            if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef))
        }
    return mods


def _route_set_from_code() -> set[str]:
    server = (ROOT / "shoin" / "server.py").read_text(encoding="utf-8")
    routes = set()
    for verb, pattern in re.findall(r'\("(GET|POST|DELETE|PATCH)",\s*r"\^(.+?)\$"', server):
        path = pattern.replace(r"(\d+)", "{id}").replace(r"\.", ".")
        routes.add(f"{verb} {path}")
    return routes


def _route_set_from_map() -> set[str]:
    routes = set()
    for verb, path in re.findall(r"\b(GET|POST|DELETE|PATCH) (/[^\s`]*)", MAP_TEXT):
        path = path.split("?")[0]
        path = re.sub(r"\{[^}]+\}", "{id}", path)
        routes.add(f"{verb} {path}")
    return routes


def _cli_paths() -> set[tuple[str, ...]]:
    import argparse

    from shoin.cli import _build_parser

    paths: set[tuple[str, ...]] = set()

    def walk(parser: argparse.ArgumentParser, prefix: tuple[str, ...]) -> None:
        for action in parser._actions:
            choices = getattr(action, "choices", None)
            if isinstance(choices, dict):
                for name, sub in choices.items():
                    path = (*prefix, name)
                    if any(isinstance(a, argparse._SubParsersAction) for a in sub._actions):
                        walk(sub, path)
                    else:
                        paths.add(path)

    walk(_build_parser(), ())
    return paths


class FeatureMapTests(unittest.TestCase):
    def test_map_describes_current_version(self) -> None:
        from shoin.config import VERSION

        self.assertIn(
            f"version {VERSION}",
            MAP_TEXT,
            "FEATURE-MAP.md does not claim the current VERSION — re-measure the map",
        )

    def test_cited_module_functions_exist(self) -> None:
        mods = _module_names()
        missing = []
        for token in TOKENS:
            found = re.findall(
                r"(?:shoin\.)?\b([a-z][a-z0-9_]*)\.([A-Za-z_]\w*)\(\)", token
            )
            for mod, fn in found:
                if mod in mods and fn not in mods[mod]:
                    missing.append(f"{mod}.{fn}()")
        self.assertEqual(sorted(set(missing)), [], "map cites functions that do not exist")

    def test_cited_bare_functions_exist(self) -> None:
        mods = _module_names()
        all_py = set().union(*mods.values()) if mods else set()
        js = (ROOT / "shoin" / "static" / "app.js").read_text(encoding="utf-8")
        missing = []
        pat = r"(?<![\w.])((?:_cmd_|_h_|_)[a-z_]+|[A-Za-z]+[A-Z]\w*)\(\)"
        for token in TOKENS:
            for fn in re.findall(pat, token):
                if fn not in all_py and fn not in js:
                    missing.append(f"{fn}()")
        self.assertEqual(sorted(set(missing)), [], "map cites helpers that do not exist")

    def test_cited_dom_ids_exist(self) -> None:
        html = (ROOT / "shoin" / "static" / "index.html").read_text(encoding="utf-8")
        js = (ROOT / "shoin" / "static" / "app.js").read_text(encoding="utf-8")
        known = set(re.findall(r'id="([^"]+)"', html))
        known |= set(re.findall(r'"#([A-Za-z0-9_-]+)"', js))
        missing = []
        for token in TOKENS:
            for mid in re.findall(r"#([A-Za-z][\w-]*)", token):
                if mid not in known and mid not in js:
                    missing.append(f"#{mid}")
        self.assertEqual(sorted(set(missing)), [], "map cites DOM ids that do not exist")

    def test_routes_match_both_directions(self) -> None:
        code = _route_set_from_code()
        cited = _route_set_from_map()
        self.assertEqual(
            sorted(code - cited),
            [],
            "routes exist in server.py _ROUTES but are missing from FEATURE-MAP.md",
        )
        self.assertEqual(
            sorted(cited - code),
            [],
            "FEATURE-MAP.md cites routes that do not exist in server.py _ROUTES",
        )

    def test_cli_commands_match_both_directions(self) -> None:
        real = _cli_paths()
        cited: set[tuple[str, ...]] = set()
        for line in MAP_TEXT.splitlines():
            m = re.match(r"\| `shoin ([^`]+)`", line)
            if not m:
                continue
            words = []
            for word in m.group(1).split():
                if re.fullmatch(r"[a-z][a-z0-9-]*", word):
                    words.append(word)
                else:
                    break
            if words:
                cited.add(tuple(words))
        self.assertEqual(
            sorted(cited - real),
            [],
            "FEATURE-MAP.md cites CLI commands the parser does not define",
        )
        self.assertEqual(
            sorted(real - cited),
            [],
            "CLI commands exist but are missing from FEATURE-MAP.md section 2",
        )

    def test_cited_env_vars_are_read_by_code(self) -> None:
        real: set[str] = set()
        for py in (ROOT / "shoin").glob("*.py"):
            real |= set(
                re.findall(r'(?:_get|getenv|environ\.get)\(\s*"(SHOIN_[A-Z_]+)"', py.read_text())
            )
        for sh in (ROOT / "scripts").glob("*.sh"):
            real |= set(re.findall(r"SHOIN_[A-Z_]+", sh.read_text()))
        cited = set(re.findall(r"\b(SHOIN_[A-Z_]+)\b", MAP_TEXT))
        self.assertEqual(
            sorted(cited - real),
            [],
            "FEATURE-MAP.md cites SHOIN_* names no code path reads (silent no-op knobs)",
        )

    def test_cited_constants_exist(self) -> None:
        source = "\n".join(
            py.read_text(encoding="utf-8") for py in (ROOT / "shoin").glob("*.py")
        )
        missing = []
        for token in TOKENS:
            if token.startswith("shoin "):
                continue  # CLI syntax line: its ALL-CAPS words are argument placeholders
            for name in re.findall(r"\b_?[A-Z][A-Z0-9]*_[A-Z0-9_]+\b", token):
                if name.startswith("SHOIN_"):
                    continue
                if name not in source:
                    missing.append(name)
        self.assertEqual(sorted(set(missing)), [], "map cites constants/codes that do not exist")

    def test_cited_repo_paths_exist(self) -> None:
        missing = []
        for token in TOKENS:
            for word in token.split():
                if re.match(r"(?:shoin|rust|scripts|ci|docs|tests)/", word) and (
                    word.endswith("/") or "." in word.rsplit("/", 1)[-1]
                ):
                    if not (ROOT / word.rstrip("/")).exists():
                        missing.append(word)
        self.assertEqual(sorted(set(missing)), [], "map cites repo paths that do not exist")

    def test_studio_kinds_and_export_formats_are_mapped(self) -> None:
        from shoin.export import FORMATS
        from shoin.studio import _INSTRUCTIONS

        for kind in _INSTRUCTIONS:
            self.assertIn(kind, MAP_TEXT, f"studio kind {kind!r} missing from FEATURE-MAP.md")
        for fmt in FORMATS:
            self.assertIn(fmt, MAP_TEXT, f"export format {fmt!r} missing from FEATURE-MAP.md")


if __name__ == "__main__":
    unittest.main()
