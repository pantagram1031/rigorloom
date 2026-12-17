"""CI hygiene guard: reject module-level HWP_MASTER_WS skip guards under engine/tests/.

Prevents silent suite-wide skipping of synthetic and corpus-backed regression
tests when CI runs without a private operator workspace. Any remaining test
that genuinely requires private operator files under HWP_MASTER_WS must:
  1. Use a per-test skip guard (never module-level ``pytestmark``).
  2. Carry the registered ``@pytest.mark.local_workspace`` marker.
  3. Provide a non-empty skip ``reason`` naming the required local file(s).
"""
import ast
from pathlib import Path

ENGINE_TESTS_DIR = Path(__file__).resolve().parent
REPO_ROOT = ENGINE_TESTS_DIR.parents[1]
PYPROJECT_PATH = REPO_ROOT / "pyproject.toml"


def _names_in_node(node):
    return {n.id for n in ast.walk(node) if isinstance(n, ast.Name)}


def _has_string_literal(node, target):
    return any(
        isinstance(n, ast.Constant) and n.value == target
        for n in ast.walk(node)
    )


def _tainted_workspace_symbols(tree):
    """Collect module-level variable/function names derived from HWP_MASTER_WS."""
    tainted = set()
    changed = True
    while changed:
        changed = False
        for stmt in tree.body:
            if isinstance(stmt, ast.Assign):
                if (
                    _has_string_literal(stmt.value, "HWP_MASTER_WS")
                    or (_names_in_node(stmt.value) & tainted)
                ):
                    for tgt in stmt.targets:
                        if isinstance(tgt, ast.Name) and tgt.id not in tainted:
                            tainted.add(tgt.id)
                            changed = True
            elif isinstance(stmt, ast.FunctionDef):
                if (
                    _has_string_literal(stmt, "HWP_MASTER_WS")
                    or (_names_in_node(stmt) & tainted)
                ):
                    if stmt.name not in tainted:
                        tainted.add(stmt.name)
                        changed = True
    return tainted


def _is_skipif_decorator(dec):
    if not isinstance(dec, ast.Call):
        return False
    func = dec.func
    return isinstance(func, ast.Attribute) and func.attr == "skipif"


def _is_local_workspace_decorator(dec):
    if isinstance(dec, ast.Attribute) and dec.attr == "local_workspace":
        return True
    if (
        isinstance(dec, ast.Call)
        and isinstance(dec.func, ast.Attribute)
        and dec.func.attr == "local_workspace"
    ):
        return True
    return False


def _skipif_reason(dec):
    for kw in dec.keywords:
        if kw.arg == "reason" and isinstance(kw.value, ast.Constant) and isinstance(kw.value.value, str):
            return kw.value.value.strip()
    return ""


def test_local_workspace_marker_registered_in_pyproject():
    text = PYPROJECT_PATH.read_text(encoding="utf-8")
    assert '"local_workspace:' in text or "'local_workspace:" in text, (
        "pyproject.toml [tool.pytest.ini_options].markers must register 'local_workspace'"
    )


def test_no_module_level_hwp_master_ws_pytestmark_guards():
    offenders = []
    for path in sorted(ENGINE_TESTS_DIR.glob("test_*.py")):
        if path.name == Path(__file__).name:
            continue
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        tainted = _tainted_workspace_symbols(tree)
        for stmt in tree.body:
            if not isinstance(stmt, ast.Assign):
                continue
            target_names = {t.id for t in stmt.targets if isinstance(t, ast.Name)}
            if "pytestmark" not in target_names:
                continue
            if (
                _has_string_literal(stmt.value, "HWP_MASTER_WS")
                or (_names_in_node(stmt.value) & tainted)
            ):
                offenders.append(f"{path.name}:L{stmt.lineno}")
    assert not offenders, (
        "Module-level pytestmark gated on HWP_MASTER_WS is forbidden "
        f"(silently skips synthetic/corpus tests in CI): {offenders}"
    )


def test_per_test_hwp_master_ws_skips_use_local_workspace_marker_and_reason():
    offenders = []
    for path in sorted(ENGINE_TESTS_DIR.glob("test_*.py")):
        if path.name == Path(__file__).name:
            continue
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        tainted = _tainted_workspace_symbols(tree)
        if not tainted:
            continue
        for node in ast.walk(tree):
            if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                continue
            if not node.name.startswith(("test_", "Test")):
                continue
            ws_skip_decs = [
                dec for dec in node.decorator_list
                if (
                    (_is_skipif_decorator(dec) and (
                        _has_string_literal(dec, "HWP_MASTER_WS")
                        or (_names_in_node(dec) & tainted)
                    ))
                    or (isinstance(dec, ast.Name) and dec.id in tainted)
                )
            ]
            if not ws_skip_decs:
                continue
            has_marker = any(_is_local_workspace_decorator(d) for d in node.decorator_list)
            if not has_marker:
                offenders.append(f"{path.name}:{node.name} missing @pytest.mark.local_workspace")
            for dec in ws_skip_decs:
                if _is_skipif_decorator(dec) and not _skipif_reason(dec):
                    offenders.append(f"{path.name}:{node.name} skipif missing explicit reason")
    assert not offenders, (
        "Per-test HWP_MASTER_WS skip guards must carry @pytest.mark.local_workspace "
        f"and an explicit reason: {offenders}"
    )
