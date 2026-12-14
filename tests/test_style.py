"""The code style this repository keeps to, checked so that it stays true.

Every Python file: lines of at most 100 characters, one statement per line, a description
(docstring) on every module, class and function, and type hints on everything a function takes
and gives back. Test methods are named for what they check and need neither.

This checks that the type hints are there. Whether they are right is checked by mypy, which is
not in the standard library and so runs on GitHub only (.github/workflows/tests.yml).

    python3 -m unittest discover -s tests -v
"""
from __future__ import annotations

import ast
import pathlib
import tokenize
import unittest

ROOT = pathlib.Path(__file__).resolve().parent.parent
FILES = sorted(path for path in ROOT.rglob("*.py") if ".git" not in path.parts)
WIDTH = 100
# Names that unittest calls by itself.
TEST_HOOKS = ("setUp", "tearDown", "setUpClass", "tearDownClass")
FUNCTIONS = (ast.FunctionDef, ast.AsyncFunctionDef)


def untyped(function: ast.AST) -> list:
    """The parts of a function definition that have no type hint: parameter names, "result"."""
    assert isinstance(function, FUNCTIONS)
    spec = function.args
    parameters = list(getattr(spec, "posonlyargs", [])) + spec.args + spec.kwonlyargs
    parameters += [extra for extra in (spec.vararg, spec.kwarg) if extra is not None]
    missing = [
        parameter.arg for parameter in parameters
        if parameter.annotation is None and parameter.arg not in ("self", "cls")
    ]
    if function.returns is None:
        missing.append("result")
    return missing


class Style(unittest.TestCase):
    """One test per rule, each over every Python file."""

    def test_there_are_files_to_check(self):
        self.assertGreater(len(FILES), 5)

    def test_lines_are_at_most_100_characters(self):
        for path in FILES:
            for number, line in enumerate(path.read_text().splitlines(), 1):
                with self.subTest(file=path.name, line=number):
                    self.assertLessEqual(len(line), WIDTH)

    def test_one_statement_per_line(self):
        for path in FILES:
            with path.open("rb") as source:
                for token in tokenize.tokenize(source.readline):
                    with self.subTest(file=path.name, line=token.start[0]):
                        self.assertFalse(token.type == tokenize.OP and token.string == ";")

    def test_everything_is_described(self):
        kinds = (ast.Module, ast.ClassDef) + FUNCTIONS
        for path in FILES:
            for node in ast.walk(ast.parse(path.read_text())):
                if not isinstance(node, kinds):
                    continue
                name = getattr(node, "name", "the module")
                if name.startswith("test_") or name in TEST_HOOKS:
                    continue
                with self.subTest(file=path.name, name=name):
                    self.assertTrue(ast.get_docstring(node), "no description")

    def test_every_function_has_type_hints(self):
        for path in FILES:
            for node in ast.walk(ast.parse(path.read_text())):
                if not isinstance(node, FUNCTIONS):
                    continue
                if node.name.startswith("test_") or node.name in TEST_HOOKS:
                    continue
                with self.subTest(file=path.name, name=node.name):
                    self.assertEqual(untyped(node), [], "no type hint")


if __name__ == "__main__":
    unittest.main()
