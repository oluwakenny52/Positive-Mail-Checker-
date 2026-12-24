#!/usr/bin/env python3
"""Regression check for duplicate account expanders across panel renders."""
import ast
import contextlib
import hashlib
import html
import pathlib


class FakeStreamlit:
    def __init__(self):
        self.expanders = {}

    def expander(self, _label, **kwargs):
        key = kwargs["key"]
        if key in self.expanders:
            raise AssertionError(f"duplicate expander key: {key}")
        self.expanders[key] = kwargs["expanded"]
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
    notice_helpers = [
        node for node in tree.body
        if isinstance(node, ast.FunctionDef)
        and node.name in {
            "_kw_unscanned_display_identity",
            "_kw_unscanned_notice_html",
        }
    ]
    streamlit = FakeStreamlit()
    namespace = {
        "str_lit": streamlit,
        "hashlib": hashlib,
        "html": html,
        "_kw_hit_html": lambda *_args, **_kwargs: "",
    }
    exec(
        compile(ast.Module(body=[helper, *notice_helpers], type_ignores=[]),
                "app.py", "exec"),
        namespace,
    )
    rows = [{
        "email": "reader@example.test",
        "counts": {"invoice": 2},
    }]
    render_groups = namespace["_kw_render_account_groups"]
    render_groups(rows, compact=True, render_id=1)
    render_groups(rows, compact=True, render_id=2)
    render_groups(rows, compact=False, render_id=2)
    assert len(streamlit.expanders) == 3
    assert sorted(streamlit.expanders.values()) == [False, False, True]
    print("PASS: renders and compact-mode changes use distinct expander keys")

    notice = namespace["_kw_unscanned_notice_html"]
    rendered = notice(["reader@example.test:do-not-display-this"])
    assert "reader@example.test" in rendered
    assert "do-not-display-this" not in rendered
    assert "NOT zero hits" in rendered
    assert "current scan settings and available network routes" in rendered
    assert "does not guarantee" in rendered
    assert "&lt;reader@example.test&gt;" in notice(["<reader@example.test>:secret"])
    assert notice([]) == ""
    print("PASS: unscanned notice redacts passwords and avoids promising a route")


if __name__ == "__main__":
    main()
