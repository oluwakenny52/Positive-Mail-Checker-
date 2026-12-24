#!/usr/bin/env python3
"""Regression checks for live execution stream persistence across reloads."""
import ast
from collections import deque
import pathlib
import tempfile


def main():
    source = pathlib.Path("app.py").read_text(encoding="utf-8")
    tree = ast.parse(source)

    tail_helper = next(
        node for node in tree.body
        if isinstance(node, ast.FunctionDef) and node.name == "_live_stream_tail"
    )
    namespace = {"deque": deque, "_LIVE_STREAM_KEEP": 1500}
    exec(compile(ast.Module(body=[tail_helper], type_ignores=[]), "app.py", "exec"),
         namespace)
    with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", delete=False) as stream:
        stream.write("first\n\nsecond\nthird\n")
        path = stream.name
    try:
        assert namespace["_live_stream_tail"](path, 2) == ["second", "third"]
        assert namespace["_live_stream_tail"](path, 10) == ["first", "second", "third"]
    finally:
        pathlib.Path(path).unlink()

    module_positions = {
        node.name: index for index, node in enumerate(tree.body)
        if isinstance(node, ast.FunctionDef)
    }
    rehydrate_call = next(
        index for index, node in enumerate(tree.body)
        if isinstance(node, ast.If)
        and any(isinstance(child, ast.Call)
                and isinstance(child.func, ast.Name)
                and child.func.id == "_rehydrate_last_run"
                for child in ast.walk(node))
    )
    assert module_positions["_live_stream_tail"] < module_positions["_rehydrate_last_run"]
    assert module_positions["_rehydrate_last_run"] < rehydrate_call
    print("PASS: persisted live stream restores its bounded, non-empty tail before rehydration")


if __name__ == "__main__":
    main()
