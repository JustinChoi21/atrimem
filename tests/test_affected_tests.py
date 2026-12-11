"""변경 영향 선택 실행의 판정은 안전 쪽으로 떨어진다 — 모호하면 전량(None)."""

from ops import affected_tests


def test_global_paths_force_a_full_run() -> None:
    assert affected_tests.select(["tests/conftest.py"]) is None
    assert affected_tests.select(["pyproject.toml", "atrium/core/x.py"]) is None


def test_empty_change_list_forces_a_full_run() -> None:
    assert affected_tests.select([]) is None


def test_non_python_change_outside_rules_forces_a_full_run() -> None:
    assert affected_tests.select(["docs/official/PRD.md"]) is None


def test_reverse_closure_follows_package_imports() -> None:
    reverse = {"core.storage": {"tests.test_store"}, "tests.test_store": set()}
    assert affected_tests.affected_modules({"core.storage.jsonl"}, reverse) == {
        "core.storage.jsonl",
        "tests.test_store",
    }


def test_changing_the_selector_itself_selects_its_own_test() -> None:
    selected = affected_tests.select(["ops/affected_tests.py"])
    assert selected == ["tests/test_affected_tests.py"]
