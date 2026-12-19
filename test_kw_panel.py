#!/usr/bin/env python3
"""Regression check for duplicate account expanders across panel renders."""
import ast
import contextlib
import hashlib
import pathlib


class FakeStreamlit:
    def __init__(self):
        self.expander_keys = set()

    def expander(self, _label, **kwargs):
        key = kwargs["key"]
        if key in self.expander_keys:
            raise AssertionError(f"duplicate expander key: {key}")
        self.expander_keys.add(key)
        return contextlib.nullcontext()

    def code(self, *_args, **_kwargs):
        pass

    def caption(self, *_args, **_kwargs):
        pass

    def markdown(self, *_args, **_kwargs):
        pass


def main():
    source = pathlib.Path("app.py").read_text(encoding="utf-8")
    tree = ast.parse(source)
    helper = next(
        node for node in tree.body
        if isinstance(node, ast.FunctionDef)
        and node.name == "_kw_render_account_groups"
    )
    streamlit = FakeStreamlit()
    namespace = {
        "str_lit": streamlit,
        "hashlib": hashlib,
        "_kw_hit_html": lambda *_args, **_kwargs: "",
    }
    exec(
        compile(ast.Module(body=[helper], type_ignores=[]), "app.py", "exec"),
        namespace,
    )
    rows = [{
        "email": "reader@example.test",
        "counts": {"invoice": 2},
    }]
    render_groups = namespace["_kw_render_account_groups"]
    render_groups(rows, compact=True, render_id=1)
    render_groups(rows, compact=True, render_id=2)
    assert len(streamlit.expander_keys) == 2
    print("PASS: repeated panel renders use distinct account expander keys")


if __name__ == "__main__":
    main()
