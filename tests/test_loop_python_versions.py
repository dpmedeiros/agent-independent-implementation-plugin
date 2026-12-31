"""Every annotation in loop/ can be evaluated where it is written, as Python before 3.14 does on import.

3.14 evaluates annotations late, so importing there proves nothing. Each module is run with every annotation repeated
as a plain expression at the place it is written, which any interpreter evaluates at once.
"""

import __future__
import ast
import importlib.util
from pathlib import Path
import sys
import unittest
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
MODULES = sorted((ROOT / "loop").glob("*.py"))
sys.path.insert(0, str(ROOT))


class EvaluateAnnotations(ast.NodeTransformer):
    def visit_AnnAssign(self, node):
        # The value is assigned before the annotation is evaluated, so a field can shadow the name it is annotated with.
        return [node, ast.copy_location(ast.Expr(node.annotation), node)]

    def visit_FunctionDef(self, node):
        self.generic_visit(node)
        args = node.args
        every = [*args.posonlyargs, *args.args, args.vararg, *args.kwonlyargs, args.kwarg]
        written = [arg.annotation for arg in every if arg] + [node.returns]
        return [ast.copy_location(ast.Expr(each), each) for each in written if each] + [node]

    visit_AsyncFunctionDef = visit_FunctionDef


def run_evaluating_annotations(source, path):
    """Run `source` as a throwaway module of loop/; raise where an annotation can't be evaluated."""
    spec = importlib.util.spec_from_file_location(f"loop._annotations_of_{Path(path).stem}", path)
    module = importlib.util.module_from_spec(spec)
    code = compile(source, path, "exec")
    # A module with `from __future__ import annotations` never evaluates them.
    if not code.co_flags & __future__.annotations.compiler_flag:
        code = compile(EvaluateAnnotations().visit(ast.parse(source, path)), path, "exec")
    with mock.patch.dict(sys.modules, {spec.name: module}):
        exec(code, module.__dict__)


class LoopAnnotationTest(unittest.TestCase):
    def test_the_check_rejects_what_late_annotations_hide(self):
        shadowed = "import ast\nclass A:\n    ast: ast.AST = 1\n"
        for source in (shadowed, "def f(a: Later): pass\nLater = 1\n", "class A:\n    def f(self) -> A: pass\n"):
            with self.subTest(source=source), self.assertRaises((AttributeError, NameError)):
                run_evaluating_annotations(source, "sample.py")

    def test_every_loop_module_evaluates_its_annotations(self):
        self.assertTrue(MODULES)
        for path in MODULES:
            with self.subTest(module=path.name):
                run_evaluating_annotations(path.read_text(encoding="utf-8"), str(path))


if __name__ == "__main__":
    unittest.main()
