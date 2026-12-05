"""Tests for comment_only.py. Real git repositories, real subprocesses.

The TypeScript proof needs the TypeScript package. These tests use a small fake
package for that path, so they test the plumbing only. The real proof has its own
test: selftest_comment_only_ts.py, run with FOUNDRY_TYPESCRIPT set. The fake package
runs in node, so the tests that reach it skip on a host with no node on PATH.
"""
import contextlib
import io
import os
import pathlib
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

HERE = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import comment_only as co  # noqa: E402

FAKE_TS = r"""
module.exports = {
  ScriptKind: {TS: 3, TSX: 4, JS: 1}, ScriptTarget: {Latest: 99}, NewLineKind: {LineFeed: 1},
  createSourceFile: (name, text) => ({text, pos: 0, end: text.length, endOfFileToken: {pos: -1},
    getChildren: () => [], parseDiagnostics: text.includes("@@parse-error") ? [{messageText: "fake parse error"}] : []}),
  forEachLeadingCommentRange: (text, pos, cb) => {
    if (pos !== 0) return;
    for (const m of text.matchAll(/\/\/[^\n]*|\/\*[\s\S]*?\*\//g)) cb(m.index, m.index + m[0].length);
  },
  forEachTrailingCommentRange: () => undefined,
  forEachChild: () => undefined,
  flattenDiagnosticMessageText: (m) => m,
  isJsxElement: () => false, isJsxFragment: () => false, isJsxExpression: () => false, isJsxText: () => false,
  visitEachChild: (n) => n, visitNode: (n) => n,
  transform: (sf) => { if (sf.text.includes("@@crash")) throw new Error("boom"); return {transformed: [sf]}; },
  createPrinter: () => ({printFile: (sf) => sf.text.replace(/\/\*[\s\S]*?\*\//g, "").split("\n")
    .map((l) => l.replace(/\/\/.*$/, "").trimEnd()).filter((l) => l.trim()).join("\n")}),
};
"""


def run(cmd, cwd):
    subprocess.run(cmd, cwd=cwd, check=True, capture_output=True)


class Repo:
    def __init__(self):
        self.dir = tempfile.mkdtemp(prefix="co-test.")
        env = ["-c", "user.name=t", "-c", "user.email=t@t", "-c", "commit.gpgsign=false"]
        self.git = ["git", *env]
        run(["git", "init", "-q", "-b", "main"], self.dir)
        run(["git", "config", "core.autocrlf", "false"], self.dir)

    def write(self, path, text, mode="w"):
        p = os.path.join(self.dir, path)
        os.makedirs(os.path.dirname(p), exist_ok=True)
        with open(p, mode, **({} if "b" in mode else {"newline": ""})) as f:
            f.write(text)

    def commit(self, msg="c"):
        run([*self.git, "add", "-A"], self.dir)
        run([*self.git, "commit", "-q", "--allow-empty", "-m", msg], self.dir)
        return subprocess.run(["git", "rev-parse", "HEAD"], cwd=self.dir, capture_output=True,
                              text=True, check=True).stdout.strip()

    def rm(self, path):
        os.unlink(os.path.join(self.dir, path))

    def close(self):
        shutil.rmtree(self.dir, ignore_errors=True)


def call(*argv):
    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        code = co.main(list(argv))
    return code, out.getvalue()


class Base(unittest.TestCase):
    def setUp(self):
        self.r = Repo()
        self.addCleanup(self.r.close)
        self.ts = tempfile.mkdtemp(prefix="co-fake-ts.")
        self.addCleanup(shutil.rmtree, self.ts, True)
        with open(os.path.join(self.ts, "package.json"), "w") as f:
            f.write('{"name": "typescript", "main": "index.js"}')
        with open(os.path.join(self.ts, "index.js"), "w") as f:
            f.write(FAKE_TS)

    def check(self, base, head, *extra):
        return call("check", "--repo", self.r.dir, "--base", base, "--head", head,
                    "--typescript", self.ts, *extra)

    def added(self, base, head):
        return call("added", "--repo", self.r.dir, "--base", base, "--head", head)

    def edit(self, path, before, after):
        self.r.write(path, before)
        a = self.r.commit("before")
        self.r.write(path, after)
        b = self.r.commit("after")
        return a, b

    def assertReview(self, base, head, *extra):
        code, out = self.check(base, head, *extra)
        self.assertEqual(code, 3, out)
        self.assertNotIn("PASS", out)
        return out

    def assertFails(self, base, head, text, *extra):
        code, out = self.check(base, head, *extra)
        self.assertEqual(code, 1, out)
        self.assertIn(text, out)


class AddedTest(Base):
    def test_lists_only_comments_the_branch_adds(self):
        self.r.write("a.swift", "// old comment\nlet a = 1\n")
        self.r.write("b.yaml", "key: 1\n")
        self.r.write("README.md", "# title\n")
        base = self.r.commit()
        self.r.write("a.swift", "// old comment\nlet a = 1\n// new comment\nlet b = 2 // tail note\n"
                                "let c = \"http://x\"\n")
        self.r.write("b.yaml", "key: 1\n# yaml note\nother: 2\nurl: https://x.io/docs#part\n")
        self.r.write("c.sql", "-- sql note\nSELECT 1;\n")
        self.r.write("README.md", "# title\n# another heading\n")
        head = self.r.commit()
        code, out = self.added(base, head)
        self.assertEqual(code, 0)
        self.assertIn("a.swift:3: // new comment", out)
        self.assertIn("a.swift:4: let b = 2 // tail note", out)
        self.assertIn("b.yaml:2: # yaml note", out)
        self.assertIn("c.sql:1: -- sql note", out)
        self.assertNotIn("old comment", out)
        self.assertNotIn("http://x", out)
        self.assertNotIn("#part", out)
        self.assertNotIn("README.md", out)
        self.assertIn("4 added comment lines", out)

    def test_mid_line_hash_in_gitignore_is_not_listed(self):
        self.r.write(".gitignore", "a\n")
        base = self.r.commit()
        self.r.write(".gitignore", "a\nfoo #bar\n# note\n")
        head = self.r.commit()
        code, out = self.added(base, head)
        self.assertIn(".gitignore:3: # note", out)
        self.assertIn("1 added comment lines", out)

    def test_line_numbers_match_git_with_unicode_line_breaks(self):
        self.r.write("a.swift", b"let a = 1\n", "wb")
        base = self.r.commit()
        self.r.write("a.swift", 'let a = 1\nlet s = "x\x85+y"\n// new note\nlet t = "p\x0c+q"\n'.encode("utf-8"), "wb")
        head = self.r.commit()
        code, out = self.added(base, head)
        self.assertEqual(code, 0, out)
        self.assertIn("a.swift:3: // new note", out)
        self.assertIn("1 added comment lines", out)

    def test_crlf_text_has_no_carriage_return(self):
        self.r.write("a.swift", b"let a = 1\r\n", "wb")
        base = self.r.commit()
        self.r.write("a.swift", b"let a = 1\r\n// w\r\n", "wb")
        head = self.r.commit()
        code, out = call("added", "--repo", self.r.dir, "--base", base, "--head", head, "--json")
        self.assertEqual(code, 0, out)
        self.assertIn('"text": "// w"', out)

    def test_uses_the_merge_base(self):
        self.r.write("a.swift", "// old\nlet a = 1\n")
        self.r.commit()
        run([*self.r.git, "checkout", "-q", "-b", "topic"], self.r.dir)
        self.r.write("a.swift", "// old\nlet a = 1\n// topic note\n")
        head = self.r.commit()
        run([*self.r.git, "checkout", "-q", "main"], self.r.dir)
        self.r.write("a.swift", "let a = 1\n")
        main = self.r.commit()
        code, out = self.added(main, head)
        self.assertIn("a.swift:3: // topic note", out)
        self.assertNotIn("// old", out)

    def test_base_comments_that_moved_are_not_listed(self):
        self.r.write("a.ts", "f()\n// owner note\ng() // owner tail\n")
        self.r.write("old/m.swift", "// moved note\nlet a = 1\n")
        base = self.r.commit()
        self.r.write("a.ts", "if (x) {\n  f()\n  // owner note\n}\nh() // owner tail\n")
        self.r.rm("old/m.swift")
        self.r.write("new/m.swift", "// moved note\nlet a = 1\nlet b = 2\n")
        head = self.r.commit()
        code, out = self.added(base, head)
        self.assertEqual(code, 0, out)
        self.assertIn("0 added comment lines", out)

    def test_glob_characters_in_a_name(self):
        self.r.write("a*.swift", "let a = 1\n")
        self.r.write("ab.swift", "let b = 1\n")
        base = self.r.commit()
        self.r.write("a*.swift", "let a = 1\n// star note\n")
        self.r.write("ab.swift", "let b = 1\n// ab note\n")
        head = self.r.commit()
        code, out = self.added(base, head)
        self.assertIn("a*.swift:2: // star note", out)
        self.assertIn("ab.swift:2: // ab note", out)
        self.assertIn("2 added comment lines", out)

    def test_comment_markers_inside_a_multiline_string_are_not_listed(self):
        base = self.r.commit()
        self.r.write("a.py", 'def f():\n    """Doc.\n\n    # not a comment\n    """\n'
                             '    s = \'\'\'\n    # also text\n    \'\'\'  # py note\n')
        self.r.write("b.ts", "const t = `\n  // not a comment\n  ${x} /* text */\n`; // ts note\n")
        self.r.write("c.go", "var s = `\n// raw text\n`\n")
        self.r.write("d.kt", 'val s = """\n  // kt text\n"""\n')
        head = self.r.commit()
        code, out = self.added(base, head)
        self.assertEqual(code, 0, out)
        self.assertIn("a.py:8: '''  # py note", out)
        self.assertIn("b.ts:4: `; // ts note", out)
        self.assertIn("2 added comment lines", out)

    def test_block_comment_on_a_code_line_is_listed(self):
        base = self.r.commit()
        self.r.write("a.c", "x = 1; /* tail */\ny = 2; /* opens\n   closes */\n/* lead */ z = 3;\n"
                            "f(/* mid */ 1);\nw = 4;\n")
        self.r.write("b.css", "a { color: red } /* css note */\n")
        head = self.r.commit()
        code, out = self.added(base, head)
        self.assertEqual(code, 0, out)
        for line in ("a.c:1: x = 1; /* tail */", "a.c:2: y = 2; /* opens", "a.c:3: closes */",
                     "a.c:4: /* lead */ z = 3;", "a.c:5: f(/* mid */ 1);", "b.css:1: a { color: red }"):
            self.assertIn(line, out)
        self.assertNotIn("w = 4", out)
        self.assertIn("6 added comment lines", out)

    def test_regex_literal_is_not_a_comment(self):
        base = self.r.commit()
        self.r.write("a.ts", "const slash = /\\//g;\nconst cls = /a[/]b/.test(s);\n"
                             "if (ok) return /x\\/\\//.test(s); // regex note\n"
                             "const half = total / 2; // division note\n"
                             "const n = (a) / 2 / 3;\n")
        head = self.r.commit()
        code, out = self.added(base, head)
        self.assertEqual(code, 0, out)
        self.assertIn("a.ts:3:", out)
        self.assertIn("a.ts:4:", out)
        self.assertIn("2 added comment lines", out)

    def test_slash_after_a_jsx_tag_or_postfix_operator_is_not_a_regex(self):
        base = self.r.commit()
        self.r.write("a.tsx", "const el = <b>hi</b>; // jsx note\nconst y = x++ / 2; // inc note\n"
                              "const z = x-- / 2; // dec note\n")
        head = self.r.commit()
        code, out = self.added(base, head)
        self.assertEqual(code, 0, out)
        self.assertIn("3 added comment lines", out)

    def test_triple_quotes_only_where_the_language_has_them(self):
        base = self.r.commit()
        self.r.write("a.sh", 'x=""""\n# sh note\necho hi\n')
        self.r.write("b.c", 'char *s = """";\n// c note\n')
        self.r.write("c.rb", "x = ''''\n# rb note\n")
        self.r.write("d.toml", 'a = """\n# toml text\n"""\n')
        self.r.write("e.dart", "var s = '''\n// dart text\n''';\n")
        self.r.write("f.java", 'String s = """\n  // java text\n  """;\n')
        head = self.r.commit()
        code, out = self.added(base, head)
        self.assertEqual(code, 0, out)
        self.assertIn("a.sh:2:", out)
        self.assertIn("b.c:2:", out)
        self.assertIn("c.rb:2:", out)
        self.assertIn("3 added comment lines", out)

    def test_comments_after_raw_strings_jsx_tags_and_stray_backticks_are_listed(self):
        base = self.r.commit()
        self.r.write("a.go", "func f(p string) string { return strings.TrimSuffix(p, `\\`) }\n// go note\n")
        self.r.write("b.swift", 'let a = #"""\nx\n"""#\n// swift note\nlet b = 1\n')
        self.r.write("c.tsx", "export const A = () => <Foo a={x} /> // tsx note\n")
        self.r.write("d.tsx", "export const B = () => <p>press ` key</p>\n// jsx note\n")
        head = self.r.commit()
        code, out = self.added(base, head)
        self.assertEqual(code, 0, out)
        for line in ("a.go:2:", "b.swift:4:", "c.tsx:1:", "d.tsx:2:"):
            self.assertIn(line, out)
        self.assertIn("4 added comment lines", out)

    def test_moved_comment_with_code_after_it_is_not_listed(self):
        self.r.write("a.c", "f(/* mid */ 1);\ng();\n")
        base = self.r.commit()
        self.r.write("a.c", "g();\nf(/* mid */ 1);\n")
        head = self.r.commit()
        code, out = self.added(base, head)
        self.assertIn("0 added comment lines", out)

    def test_code_change_next_to_a_kept_comment_is_not_listed(self):
        self.r.write("a.ts", "export const a = /* keep me */ 1;\nf(/* x */ 1, /* y */ 2);\n")
        base = self.r.commit()
        self.r.write("a.ts", "export const a = /* keep me */ 2;\nf(/* x */ 3, /* y */ 4);\n")
        head = self.r.commit()
        code, out = self.added(base, head)
        self.assertEqual(code, 0, out)
        self.assertIn("0 added comment lines", out)

    def test_changed_comment_on_a_code_line_is_listed(self):
        self.r.write("a.ts", "export const a = /* keep me */ 1;\nf(/* x */ 1);\n")
        base = self.r.commit()
        self.r.write("a.ts", "export const a = /* new note */ 1;\nf(/* x */ 1, /* y */ 2);\n")
        head = self.r.commit()
        code, out = self.added(base, head)
        self.assertEqual(code, 0, out)
        self.assertIn("a.ts:1:", out)
        self.assertIn("a.ts:2:", out)
        self.assertIn("2 added comment lines", out)


class CheckReviewTest(Base):
    def test_prose_labels_are_not_directives(self):
        for k, line in enumerate(("# Note: this retries", "# TODO: drop this", "# fallback", "# (see the docs)",
                                  "# - a bullet", "# MB-45: the ticket", "# https://example.com/a", "# note: base",
                                  "# refund: the venue settles it, and the app moves no money.",
                                  "# cuid-shaped: the crosswalk validates user ids as cuids.")):
            with self.subTest(line=line):
                a, b = self.edit(f"p{k}.py", f"{line}\nx = 1\n", "x = 1\n")
                self.assertReview(a, b)

    def test_whole_and_trailing_comments_in_several_languages(self):
        self.r.write("a.py", "#!/usr/bin/env python3\n# note\nx = 1  # tail\n# whole\ny = 2\n")
        self.r.write("b.ts", "/* block\n * more\n */\nconst a = 1 // tail\n")
        a = self.r.commit()
        self.r.write("a.py", "#!/usr/bin/env python3\nx = 1\ny = 2\n")
        self.r.write("b.ts", "const a = 1\n")
        b = self.r.commit()
        self.assertIn("REVIEW: 7 comment lines removed", self.assertReview(a, b))

    def test_blank_line_next_to_a_removed_comment(self):
        a, b = self.edit("a.py", "a = 1\n\n# section\n\nb = 2\n", "a = 1\n\nb = 2\n")
        self.assertReview(a, b)

    @unittest.skipUnless(shutil.which("node"), "needs node on PATH")
    def test_typescript_file_goes_through_the_printer(self):
        a, b = self.edit("x.ts", "const a = 1\n// note\nconst b = 2\n", "const a = 1\nconst b = 2\n")
        self.assertReview(a, b)

class CheckFailTest(Base):
    def test_round_three_python_directives(self):
        lines = ("# pyright: strict", "# pyright: ignore[reportAssignmentType]", "# pyre-strict", "# pyre-ignore[9]",
                 "# pytype: disable=annotation-type-mismatch", "# pyrefly: ignore", "# ty: ignore[invalid-assignment]",
                 "# basedpyright: ignore[reportAssignmentType]", "# cython: language_level=2",
                 "# nuitka-project: --mode=onefile", "# yapf: disable", "# isort: skip", "# nosemgrep",
                 "# gitleaks:allow", "# someTool: off", "# tool-x: on")
        for k, line in enumerate(lines):
            with self.subTest(line=line):
                a, b = self.edit(f"d{k}.py", f"{line}\nx = 1\n", "x = 1\n")
                self.assertFails(a, b, "a tool directive or licence line was removed")

    def test_script_metadata_block(self):
        meta = '# /// script\n# requires-python = "<3.13"\n# dependencies = []\n# ///\nimport sys\n'
        a, b = self.edit("tool.py", meta, "import sys\n")
        self.assertFails(a, b, "a tool directive")
        a, b = self.edit("tool2.py", meta, '# /// script\n# requires-python = "<3.13"\n# ///\nimport sys\n')
        self.assertFails(a, b, "a tool directive")

    def test_a_comment_line_under_a_next_line_directive(self):
        a, b = self.edit("p.py", '# pyre-fixme[9]\n# x is wrong until the migration lands\nx: int = "a"\n',
                         '# pyre-fixme[9]\nx: int = "a"\n')
        self.assertFails(a, b, "the cut changes which line the directive above it applies to")
        a, b = self.edit("q.py", "# pylint: disable-next=invalid-name\n# why\n\nx = 1\n",
                         "# pylint: disable-next=invalid-name\n\n\nx = 1\n")
        self.assertFails(a, b, "the cut changes which line the directive above it applies to")

    def test_spaces_next_to_a_kept_comment(self):
        a, b = self.edit("w.py", "x = 1  # keep\ny = 2\n", "x = 1\t# keep\ny = 2\n")
        self.assertFails(a, b, "not the old lines minus comments")

    def test_a_submodule_that_gitmodules_hides(self):
        self.r.write(".gitmodules", '[submodule "lib"]\n\tpath = lib\n\turl = ./lib\n\tignore = all\n')
        self.r.write("a.py", "x = 1  # note\n")
        self.r.commit()
        run([*self.r.git, "update-index", "--add", "--cacheinfo", "160000," + "1" * 40 + ",lib"], self.r.dir)
        run([*self.r.git, "commit", "-q", "-m", "sub"], self.r.dir)
        a = subprocess.run(["git", "rev-parse", "HEAD"], cwd=self.r.dir, capture_output=True, text=True).stdout.strip()
        self.r.write("a.py", "x = 1\n")
        run([*self.r.git, "add", "a.py"], self.r.dir)
        run([*self.r.git, "update-index", "--cacheinfo", "160000," + "2" * 40 + ",lib"], self.r.dir)
        run([*self.r.git, "commit", "-q", "-m", "cut"], self.r.dir)
        self.assertFails(a, "HEAD", "lib: not a regular file")

    def test_a_path_that_is_not_utf8(self):
        def put(text):
            sha = subprocess.run(["git", "hash-object", "-w", "--stdin"], cwd=self.r.dir, input=text.encode(),
                                 capture_output=True, check=True).stdout.decode().strip()
            subprocess.run([*self.r.git, "update-index", "--add", "--cacheinfo", b"100644," + sha.encode() + b",caf\xe9.py"],
                           cwd=self.r.dir, check=True)
            subprocess.run([*self.r.git, "commit", "-q", "-m", "c"], cwd=self.r.dir, check=True)
            return subprocess.run(["git", "rev-parse", "HEAD"], cwd=self.r.dir, capture_output=True, text=True).stdout.strip()
        a, b = put("x = 1  # note\n"), put("x = 1\n")
        code, out = self.check(a, b)
        self.assertEqual(code, 2, out)
        self.assertIn("not UTF-8", out)
        code, out = self.added(a, b)
        self.assertEqual(code, 2, out)

    def test_removed_code_line(self):
        a, b = self.edit("a.py", "a = 1\n# note\nb = 2\n", "a = 1\n")
        self.assertFails(a, b, "the lines are not the old lines minus comments")

    def test_changed_code(self):
        a, b = self.edit("a.py", "a = 1  # note\n", "a = 2\n")
        self.assertFails(a, b, "the lines are not the old lines minus comments")

    def test_added_or_replaced_line(self):
        a, b = self.edit("a.py", "# note\n", "a = 1\n")
        self.assertFails(a, b, "the lines are not the old lines minus comments")
        a, b = self.edit("b.py", "# note\n", "a = 1\nb = 2\n")
        self.assertFails(a, b, "lines were added")

    def test_code_after_a_block_comment_or_in_a_multiline_string(self):
        a, b = self.edit("b.py", 's = """\n# text\n"""\n', 's = """\n"""\n')
        self.assertFails(a, b, "the lines are not the old lines minus comments")

    def test_string_text_after_a_raw_string_that_ends_in_a_backslash(self):
        cases = {
            "e.py": ('s = "abc\\\ndef"""\nt = """  # x\ny"""\n', 's = "abc\\\ndef"""\nt = """\ny"""\n'),
        }
        for path, (before, after) in cases.items():
            with self.subTest(path=path):
                a, b = self.edit(path, before, after)
                self.assertFails(a, b, "not the old line")

    def test_python_raw_string_keeps_an_escaped_quote(self):
        a, b = self.edit("a.py", 's = r"a\\" # x"\n', 's = r"a\\"\n')
        self.assertFails(a, b, "tokenizer cannot read")

    def test_comment_after_a_closing_triple_quote_can_be_cut(self):
        a, b = self.edit("a.py", "s = '''\na\n'''  # note\nx = 1\n", "s = '''\na\n'''\nx = 1\n")
        self.assertReview(a, b)

    def test_blank_lines_alone(self):
        a, b = self.edit("a.py", "a = 1\n\nb = 2\n", "a = 1\nb = 2\n")
        self.assertFails(a, b, "blank lines removed with no comment next to them")
        a, b = self.edit("b.py", 'x = """a\n\nb"""\n', 'x = """a\nb"""\n')
        self.assertFails(a, b, "blank lines removed with no comment next to them")

    def test_text_that_is_not_utf8(self):
        self.r.write("f.c", b'x = "\xff" // c\n', "wb")
        a = self.r.commit()
        self.r.write("f.c", b'x = "\xfe"\n', "wb")
        b = self.r.commit()
        self.assertFails(a, b, "f.c: not UTF-8 text")

    def test_makefiles_are_never_cut(self):
        for path in ("Makefile", "sub/makefile", "GNUmakefile", "rules.mk", "x.MK"):
            with self.subTest(path=path):
                a, b = self.edit(path, "A = 1\n# note\nB = 2\n", "A = 1\nB = 2\n")
                self.assertFails(a, b, "no comment rule for this file type")
        self.r.write("Makefile", "A = 1\n")
        base = self.r.commit()
        self.r.write("Makefile", "A = 1\n# new note\n")
        code, out = self.added(base, self.r.commit())
        self.assertIn("0 added comment lines", out)

    def test_python_reads_what_the_tokenizer_module_does_not(self):
        cases = [
            (b"x = 1\r# \"\"\"\ns = '''A\"\"\"  # hidden\nB'''\nprint(repr(s))\n# '''\n",
             b"x = 1\r# \"\"\"\ns = '''A\"\"\"\nB'''\nprint(repr(s))\n# '''\n", "carriage return"),
            (b"\n# coding: utf-7\nx = 1  # note +AAo-x = 2\nprint(x)\n", b"\n# coding: utf-7\nx = 1\nprint(x)\n", "source encoding"),
            (b"x = 1 if y else 2\n", b"x = 1if y else 2\n", "not the old lines minus comments"),
            (b"x = 1 if y else 2  # n\n", b"x = 1if y else 2\n", "not the old lines minus comments"),
            (b"x = 1  # n\n", b"x = 1\xc2\xa0\n", "not the old lines minus comments"),
        ]
        for old, new, why in cases:
            with self.subTest(old=old):
                self.r.write("a.py", old, "wb")
                a = self.r.commit()
                self.r.write("a.py", new, "wb")
                self.assertFails(a, self.r.commit(), why)

    def test_scope_finds_the_copy_the_pull_request_added(self):
        self.r.write("old.py", "x = 1  # Keep: base\ny = 2\n")
        mb = self.r.commit("main")
        os.rename(os.path.join(self.r.dir, "old.py"), os.path.join(self.r.dir, "new.py"))
        self.r.write("new.py", "x = 1  # Keep: base\ny = 2\nz = 3  # Keep: base\n")
        pr = self.r.commit("pr")
        self.r.write("new.py", "x = 1\ny = 2\nz = 3  # Keep: base\n")
        self.assertFails(pr, self.r.commit(), "not one the pull request added", "--added-from", mb, "--added-to", pr)
        self.r.write("new.py", "x = 1  # Keep: base\ny = 2\nz = 3\n")
        self.assertFails(pr, self.r.commit(), "cannot tell the copies apart", "--added-from", mb, "--added-to", pr)

    def test_scope_when_the_pull_request_changed_the_code_on_a_base_comment_line(self):
        self.r.write("s.py", "a = 1  # retry twice\nb = 2\nc = 3\n")
        mb = self.r.commit("main")
        self.r.write("s.py", "a = 9  # retry twice\nb = 2\nc = 3\n# retry twice\n")
        pr = self.r.commit("pr")
        self.r.write("s.py", "a = 9\nb = 2\nc = 3\n# retry twice\n")
        self.assertFails(pr, self.r.commit(), "not one the pull request added", "--added-from", mb, "--added-to", pr)

    def test_scope_matches_places_on_a_check_base_with_the_same_tree(self):
        self.r.write("s.py", "# note: base\na = 1\n")
        mb = self.r.commit("main")
        self.r.write("s.py", "# note: base\na = 1\nb = 2\n\n# note: base\nc = 3\n")
        pr = self.r.commit("pr")
        pr2 = self.r.commit("empty")
        self.r.write("s.py", "a = 1\nb = 2\n\n# note: base\nc = 3\n")
        self.assertFails(pr2, self.r.commit(), "not one the pull request added", "--added-from", mb, "--added-to", pr)

    def test_other_languages_are_cut_by_hand(self):
        for path in ("a.swift", "b.sh", "c.sql", "d.yaml", "Dockerfile", "e.go", "f.rb", "g.css", "h.c", "i.toml", "j.tf"):
            with self.subTest(path=path):
                a, b = self.edit(path, "x\n# n\n// n\n-- n\n", "x\n")
                self.assertFails(a, b, "the check reads only TypeScript, JavaScript and Python files")

    def test_python_cut_that_changes_what_python_reads(self):
        cases = [
            ("# coding: utf-7\nx = 1  # note +AAo-x = 2\nprint(x)\n", "# coding: utf-7\nx = 1\nprint(x)\n", "source encoding"),
            ('x = 1\nprint(f"{x=}")  # show x\n', 'x = 1\nprint(f"{x = }")\n', "not the old lines minus comments"),
            ('x = 1\nprint(f"{x=}")\n', 'x = 1\nprint(f"{x = }")\n', "not the old lines minus comments"),
            ('x = 1\nprint(f"""{x  # debug value\n=}""")\n', 'x = 1\nprint(f"""{x\n=}""")\n', "code differs"),
        ]
        for old, new, why in cases:
            with self.subTest(old=old):
                a, b = self.edit("a.py", old, new)
                self.assertFails(a, b, why)
        a, b = self.edit("b.py", 'x = 1\nprint(f"{x = }")  # show x\n', 'x = 1\nprint(f"{x = }")\n')
        self.assertReview(a, b)

    def test_each_comment_on_a_line_is_its_own_for_the_built_in_lexer(self):
        self.r.write("a.go", "package a\n\nvar x = 1 /* a */ // b\n")
        c0 = self.r.commit()
        self.r.write("a.go", "package a\n\nvar x = 1 // b\n")
        c1 = self.r.commit()
        code, out = self.added(c0, c1)
        self.assertIn("0 added comment lines", out)

    def test_submodules_and_symlinks_are_not_source(self):
        base = self.r.commit()
        sha = base
        run([*self.r.git, "update-index", "--add", "--cacheinfo", f"160000,{sha},vendor.py"], self.r.dir)
        os.symlink("# not a comment", os.path.join(self.r.dir, "link.py"))
        head = self.r.commit()
        code, out = self.added(base, head)
        self.assertEqual(code, 0, out)
        self.assertIn("0 added comment lines", out)

    def test_a_symlink_target_change_is_not_a_comment_cut(self):
        os.symlink("x  # a", os.path.join(self.r.dir, "link.py"))
        a = self.r.commit()
        os.unlink(os.path.join(self.r.dir, "link.py"))
        os.symlink("x", os.path.join(self.r.dir, "link.py"))
        b = self.r.commit()
        code, out = self.check(a, b)
        self.assertEqual(code, 1, out)

    def test_more_python_shell_and_ruby_file_names(self):
        for path in ("a.pyi", "a.pyw", "a.ksh", "Rakefile", "a.rake", "a.gemspec", "config.ru", "Vagrantfile", "Brewfile"):
            with self.subTest(path=path):
                self.r.write(path, "x = 1\n")
                base = self.r.commit()
                self.r.write(path, "x = 1\n# note\n")
                code, out = self.added(base, self.r.commit())
                self.assertIn(f"{path}:2:", out)

    def test_indented_dockerfile_comment(self):
        for path in ("Dockerfile", "web.dockerfile", "Containerfile", "Dockerfile.prod", "api.containerfile"):
            with self.subTest(path=path):
                base = self.r.commit()
                self.r.write(path, "FROM a\n  # new note\nRUN b\n")
                code, out = self.added(base, self.r.commit())
                self.assertIn(f"{path}:2:", out)

    def test_migration_is_never_changed(self):
        a, b = self.edit("db/migrations/1/migration.sql", "-- note\nSELECT 1;\n", "SELECT 1;\n")
        self.assertFails(a, b, "migration files are never changed")

    def test_directives_and_licence_lines_are_never_removed(self):
        cases = (("h.py", "# fmt: off"), ("i.py", "# -*- coding: latin-1 -*-"), ("j.py", "# type: list[int]"),
                 ("k.py", "# pylint: disable=invalid-name"), ("n.py", "# noqa: E501"))
        for path, line in cases:
            a, b = self.edit(path, f"{line}\nconst a = 1\n", "const a = 1\n")
            self.assertFails(a, b, "a tool directive or licence line was removed")

    @unittest.skipUnless(shutil.which("node"), "needs node on PATH")
    def test_typescript_directives_and_licence_lines_are_never_removed(self):
        cases = (("x.ts", "// eslint-disable-next-line no-console"), ("y.ts", "// @ts-expect-error wrong type"),
                 ("z.ts", "/* webpackChunkName: 'a' */"), ("c.ts", "// SPDX-License-Identifier: MIT"),
                 ("d.ts", "// Licensed under the Apache License, Version 2.0"), ("e.ts", "/*! keep me */"),
                 ("f.ts", "/** @jest-environment jsdom */"), ("g.ts", "/* v8 ignore next */"),
                 ("l.ts", "//# sourceMappingURL=a.js.map"), ("m.ts", "// @vitest-environment jsdom"))
        for path, line in cases:
            a, b = self.edit(path, f"{line}\nconst a = 1\n", "const a = 1\n")
            self.assertFails(a, b, "a tool directive or licence line was removed")

    def test_file_type_without_a_rule(self):
        a, b = self.edit("doc.md", "<!-- note -->\ntext\n", "text\n")
        self.assertFails(a, b, "no comment rule for this file type")

    def test_binary_and_mode_changes(self):
        a, b = self.edit("a.swift", "// n\nlet a = 1\0\n", "// n\nlet a = 2\0\n")
        self.assertFails(a, b, "binary file")
        self.r.write(".gitattributes", "*.py -diff\n")
        self.r.write("b.py", "x = 1\n")
        a = self.r.commit()
        self.r.write("b.py", "x = 2\n")
        b = self.r.commit()
        self.assertFails(a, b, "b.py: the lines are not the old lines")
        self.r.write("c.sh", "echo hi\n")
        a = self.r.commit()
        os.chmod(os.path.join(self.r.dir, "c.sh"), 0o755)
        b = self.r.commit()
        self.assertFails(a, b, "mode changed")

    def test_deleted_and_added_files(self):
        self.r.write("a.swift", "// note\n")
        a = self.r.commit()
        self.r.rm("a.swift")
        self.r.write("b.swift", "// note\n")
        b = self.r.commit()
        code, out = self.check(a, b)
        self.assertEqual(code, 1, out)
        self.assertIn("a.swift: status D", out)
        self.assertIn("b.swift: status A", out)

    def test_no_change(self):
        self.r.write("a.swift", "let a = 1\n")
        a = self.r.commit()
        b = self.r.commit("empty")
        self.assertFails(a, b, "no change between base and head")

    def test_typescript_added_lines_fail_before_the_printer(self):
        a, b = self.edit("x.ts", "const a = 1\nconst b = 2 // n\n", "const a = 1\nconst b = 2 // n\nconst c = 3\n")
        self.assertFails(a, b, "lines were added")

    @unittest.skipUnless(shutil.which("node"), "needs node on PATH")
    def test_typescript_printer_difference(self):
        a, b = self.edit("y.ts", "const a = 1 // n\nf()\n", "const a = 1\ng()\n")
        self.assertFails(a, b, "not the old lines minus comments")

    @unittest.skipUnless(shutil.which("node"), "needs node on PATH")
    def test_typescript_base_parse_error_is_blocked(self):
        a, b = self.edit("x.ts", "const a = 1 // @@parse-error\n// note\n", "const a = 1 // @@parse-error\n")
        code, out = self.check(a, b)
        self.assertEqual(code, 2, out)
        self.assertIn("fake parse error", out)


class PythonAddedTest(Base):
    def test_a_python_file_in_another_encoding_is_blocked(self):
        self.r.write("a.py", "# -*- coding: utf-7 -*-\nx = 1\n")
        a = self.r.commit()
        self.r.write("a.py", "# -*- coding: utf-7 -*-\nx = 1\ny = '+ACM- hidden'\n")
        code, out = self.added(a, self.r.commit())
        self.assertEqual(code, 2, out)
        self.assertIn("only UTF-8 Python files", out)

    def test_a_rename_from_another_file_type(self):
        body = "# Setup\n" + "".join(f"x{n} = {n}\n" for n in range(12))
        self.r.write("notes.md", body)
        a = self.r.commit()
        self.r.rm("notes.md")
        self.r.write("setup.py", body)
        code, out = self.added(a, self.r.commit())
        self.assertEqual(code, 0, out)
        self.assertIn("setup.py:1: # Setup", out)


class ListTest(Base):
    def test_an_empty_path_is_blocked(self):
        self.r.write("in/a.py", "# one\na = 1\n")
        self.r.write("out/b.py", "# two\nb = 1\n")
        base = self.r.commit()
        code, out = call("list", "--repo", self.r.dir, "--rev", base, "--path", "")
        self.assertEqual(code, 2, out)
        self.r.write("out/b.py", "b = 1\n")
        head = self.r.commit()
        code, out = self.check(base, head, "--path", "")
        self.assertEqual(code, 2, out)
        self.assertIn("empty --path", out)
        for bad in ("", "/etc", "../outside"):
            code, out = self.check(base, head, "--path", ".", "--path", bad)
            self.assertEqual(code, 2, f"{bad!r}: {out}")
            code, out = call("list", "--repo", self.r.dir, "--rev", base, "--path", ".", "--path", bad)
            self.assertEqual(code, 2, f"{bad!r}: {out}")

    def test_lists_every_comment_under_the_paths(self):
        self.r.write("src/a.swift", "// one\nlet a = 1 // two\n")
        self.r.write("src/b.yaml", "# three\nkey: 1\n")
        self.r.write("other/c.swift", "// elsewhere\n")
        self.r.write("src/README.md", "# heading\n")
        self.r.write("src/migrations/1.sql", "-- migration note\nSELECT 1;\n")
        head = self.r.commit()
        code, out = call("list", "--repo", self.r.dir, "--rev", head, "--path", "src")
        self.assertEqual(code, 0, out)
        self.assertIn("src/a.swift:1: // one", out)
        self.assertIn("src/a.swift:2: let a = 1 // two", out)
        self.assertIn("src/b.yaml:1: # three", out)
        self.assertNotIn("elsewhere", out)
        self.assertNotIn("README", out)
        self.assertNotIn("migration note", out)
        self.assertIn("3 comment lines", out)

    def test_no_path_means_the_whole_tree_and_symlinks_are_skipped(self):
        self.r.write("a.swift", "// one\n")
        os.symlink("a.swift", os.path.join(self.r.dir, "link.swift"))
        head = self.r.commit()
        code, out = call("list", "--repo", self.r.dir, "--rev", head)
        self.assertEqual(code, 0, out)
        self.assertIn("a.swift:1: // one", out)
        self.assertNotIn("link.swift", out)
        self.assertIn("1 comment lines", out)

    def test_output_is_sorted_by_path_and_skips_binary_files(self):
        self.r.write("z.swift", "// zed\n")
        self.r.write("m y/a.swift", "// spaced\n")
        self.r.write("b.swift", b"// bin\x00\n", "wb")
        self.r.write("run.sh", "#!/bin/sh\n# tool\n")
        os.chmod(os.path.join(self.r.dir, "run.sh"), 0o755)
        head = self.r.commit()
        code, out = call("list", "--repo", self.r.dir, "--rev", head, "--json")
        self.assertEqual(code, 0, out)
        paths = [row["path"] for row in __import__("json").loads(out)]
        self.assertEqual(paths, sorted(paths))
        self.assertIn("m y/a.swift", paths)
        self.assertIn("run.sh", paths)
        self.assertNotIn("b.swift", paths)

    def test_a_path_that_matches_nothing_is_blocked(self):
        self.r.write("a.swift", "// one\n")
        head = self.r.commit()
        code, out = call("list", "--repo", self.r.dir, "--rev", head, "--path", "nope")
        self.assertEqual(code, 2, out)
        self.assertIn("BLOCKED", out)

    def test_check_with_paths_fails_a_cut_outside_them(self):
        self.r.write("in/a.py", "# one\na = 1\n")
        self.r.write("out/b.py", "# two\nb = 1\n")
        base = self.r.commit()
        self.r.write("in/a.py", "a = 1\n")
        ok = self.r.commit()
        self.assertReview(base, ok, "--path", "in")
        self.r.write("out/b.py", "b = 1\n")
        bad = self.r.commit()
        self.assertFails(base, bad, "out/b.py: outside the paths given", "--path", "in")

    def test_dot_and_slash_paths_match_the_plain_path(self):
        self.r.write("in/a.py", "# one\na = 1\n")
        self.r.write("out/b.py", "# two\nb = 1\n")
        base = self.r.commit()
        for spelling in ("./in", "in/", "./in/"):
            code, out = call("list", "--repo", self.r.dir, "--rev", base, "--path", spelling)
            self.assertEqual(code, 0, out)
            self.assertIn("in/a.py:1: # one", out)
            self.assertNotIn("two", out)
        code, out = call("list", "--repo", self.r.dir, "--rev", base, "--path", ".")
        self.assertIn("2 comment lines", out)
        self.r.write("in/a.py", "a = 1\n")
        ok = self.r.commit()
        self.assertReview(base, ok, "--path", "./in")
        self.assertReview(base, ok, "--path", ".")

    def test_a_path_outside_the_repository_is_blocked(self):
        self.r.write("a.swift", "// one\n")
        head = self.r.commit()
        for spelling in ("..", "../x", "/etc"):
            code, out = call("list", "--repo", self.r.dir, "--rev", head, "--path", spelling)
            self.assertEqual(code, 2, out)

    def test_a_submodule_is_skipped(self):
        self.r.write("a.swift", "// one\n")
        self.r.commit()
        run([*self.r.git, "update-index", "--add", "--cacheinfo", "160000," + "1" * 40 + ",sub.swift"], self.r.dir)
        run([*self.r.git, "commit", "-q", "-m", "sub"], self.r.dir)
        code, out = call("list", "--repo", self.r.dir, "--rev", "HEAD")
        self.assertEqual(code, 0, out)
        self.assertNotIn("sub.swift", out)
        self.assertIn("1 comment lines", out)

    def test_a_missing_revision_is_blocked(self):
        self.r.write("a.swift", "// one\n")
        self.r.commit()
        code, out = call("list", "--repo", self.r.dir, "--rev", "0" * 40)
        self.assertEqual(code, 2, out)
        self.assertIn("BLOCKED", out)


class ScopeTest(Base):
    def test_a_reformatted_base_comment_stays(self):
        self.r.write("s.py", "#Do not call twice: the queue is not idempotent\ndef f():\n    pass\n")
        main = self.r.commit("main")
        self.r.write("s.py", "# Do not call twice: the queue is not idempotent\ndef f():\n    pass\n")
        pr = self.r.commit("pr")
        self.r.write("s.py", "def f():\n    pass\n")
        self.assertFails(pr, self.r.commit(), "not one the pull request added", "--added-from", main, "--added-to", pr)

    def test_a_comment_moved_to_another_file_stays(self):
        self.r.write("a.py", "# Keep the lock order: a then b, or the workers deadlock\ndef f(a, b):\n    pass\n")
        main = self.r.commit("main")
        self.r.write("a.py", "from b import f\n")
        self.r.write("b.py", "# Keep the lock order: a then b, or the workers deadlock\ndef f(a, b):\n    pass\n")
        pr = self.r.commit("pr")
        self.r.write("b.py", "def f(a, b):\n    pass\n")
        self.assertFails(pr, self.r.commit(), "not one the pull request added", "--added-from", main, "--added-to", pr)

    def test_the_base_copy_on_a_later_check_base(self):
        self.r.write("s.py", "# Note: base\na = 1\n")
        main = self.r.commit("main")
        self.r.write("s.py", "# Note: base\na = 1\nb = 2\n\n# Note: base\nc = 3\n")
        pr = self.r.commit("pr")
        self.r.write("t.py", "t = 1\n")
        later = self.r.commit("later")
        self.r.write("s.py", "a = 1\nb = 2\n\n# Note: base\nc = 3\n")
        self.assertFails(later, self.r.commit(), "not one the pull request added", "--added-from", main, "--added-to", pr)

    def test_netting_cannot_free_a_base_comment(self):
        self.r.write("s.py", "a = 1  # retry twice\nb = 2\n")
        main = self.r.commit("main")
        self.r.write("s.py", "aa = 9  # retry twice\nx = 1  # retry twice\nb = 2\n")
        pr = self.r.commit("pr")
        self.r.write("s.py", "aa = 9\nx = 1  # retry twice\nb = 2\n")
        self.assertFails(pr, self.r.commit(), "not one the pull request added", "--added-from", main, "--added-to", pr)

    def test_a_new_comment_with_new_words_may_go(self):
        self.r.write("s.py", "# Retry twice\na = 1\n")
        main = self.r.commit("main")
        self.r.write("s.py", "# Retry twice\na = 1\n# Cache the token for an hour\nb = 2\n")
        pr = self.r.commit("pr")
        self.r.write("s.py", "# Retry twice\na = 1\nb = 2\n")
        self.assertReview(pr, self.r.commit(), "--added-from", main, "--added-to", pr)

    def test_only_comments_the_pull_request_added_may_go(self):
        self.r.write("a.py", "# owner note\na = 1\n")
        main = self.r.commit("main")
        self.r.write("a.py", "# owner note\na = 1\n# pr note\nb = 2  # pr tail\n")
        pr = self.r.commit("pr")
        self.r.write("a.py", "# owner note\na = 1\nb = 2\n")
        ok = self.r.commit("cut pr comments")
        self.assertReview(pr, ok, "--added-from", main, "--added-to", pr)
        self.r.write("a.py", "a = 1\nb = 2\n")
        bad = self.r.commit("cut owner comment too")
        self.assertFails(pr, bad, "removed comment is not one the pull request added: # owner note",
                         "--added-from", main, "--added-to", pr)

    @unittest.skipUnless(shutil.which("node"), "needs node on PATH")
    def test_a_reindented_base_comment_is_out_of_scope(self):
        self.r.write("a.ts", "f()\n// owner note\n")
        main = self.r.commit("main")
        self.r.write("a.ts", "if (x) {\n  f()\n  // owner note\n}\n")
        pr = self.r.commit("pr")
        self.r.write("a.ts", "if (x) {\n  f()\n}\n")
        cut = self.r.commit("cut")
        self.assertFails(pr, cut, "removed comment is not one the pull request added",
                         "--added-from", main, "--added-to", pr)

    def test_a_new_doc_block_is_in_scope_although_the_base_has_delimiters(self):
        self.r.write("a.ts", "/**\n * owner doc\n */\nconst a = 1\n")
        main = self.r.commit("main")
        self.r.write("a.ts", "/**\n * owner doc\n */\nconst a = 1\n/**\n * pr doc\n */\nconst b = 2\n")
        pr = self.r.commit("pr")
        self.r.write("a.ts", "/**\n * owner doc\n */\nconst a = 1\nconst b = 2\n")
        cut = self.r.commit("cut")
        self.assertReview(pr, cut, "--added-from", main, "--added-to", pr)

    def test_scope_needs_both_ends(self):
        self.r.write("a.swift", "// n\n")
        a = self.r.commit()
        code, out = self.check(a, a, "--added-from", a)
        self.assertEqual(code, 2, out)


class BlockedTest(Base):
    def test_bad_ref(self):
        code, out = self.check("nope", "HEAD")
        self.assertEqual(code, 2, out)
        self.assertIn("BLOCKED", out)

    def test_missing_typescript(self):
        a, b = self.edit("x.ts", "// n\nconst a = 1\n", "const a = 1\n")
        code, out = call("check", "--repo", self.r.dir, "--base", a, "--head", b,
                         "--typescript", os.path.join(self.ts, "missing"))
        self.assertEqual(code, 2, out)
        self.assertIn("TypeScript not found", out)

    def test_missing_node_is_blocked(self):
        a, b = self.edit("x.ts", "// n\nconst a = 1\n", "const a = 1\n")
        bare = tempfile.mkdtemp(prefix="co-path.")
        self.addCleanup(shutil.rmtree, bare, True)
        os.symlink(shutil.which("git"), os.path.join(bare, "git"))
        with mock.patch.dict(os.environ, {"PATH": bare}):
            code, out = self.check(a, b)
        self.assertEqual(code, 2, out)
        self.assertIn("node could not run", out)

    @unittest.skipUnless(shutil.which("node"), "needs node on PATH")
    def test_typescript_crash(self):
        a, b = self.edit("x.ts", "// @@crash\nconst a = 1\n", "const a = 1\n")
        code, out = self.check(a, b)
        self.assertEqual(code, 2, out)
        self.assertIn("TypeScript check failed to run", out)


class CommandTest(Base):
    def run_cli(self, *args):
        return subprocess.run([sys.executable, str(HERE / "comment_only.py"), *args],
                              capture_output=True, text=True)

    def test_exit_codes_of_the_real_command(self):
        a, b = self.edit("a.py", "# n\na = 1\n", "a = 1\n")
        common = ["check", "--repo", self.r.dir, "--typescript", self.ts]
        self.assertEqual(self.run_cli(*common, "--base", a, "--head", b).returncode, 3)
        c, d = self.edit("b.py", "a = 1\n", "a = 2\n")
        self.assertEqual(self.run_cli(*common, "--base", c, "--head", d).returncode, 1)
        self.assertEqual(self.run_cli(*common, "--base", "nope", "--head", d).returncode, 2)

    def test_a_clean_check_lists_the_cut_for_review(self):
        a, b = self.edit("a.py", "x = 1\n# the cut note\ny = 2  # tail note\n", "x = 1\ny = 2\n")
        out = self.assertReview(a, b)
        self.assertIn("REVIEW: a.py:2 (base line): # the cut note", out)
        self.assertIn("REVIEW: a.py:3 (base line): # tail note", out)
        self.assertIn("A person must read the cut", out)

    def test_a_revision_that_is_not_utf8_is_blocked(self):
        a, b = self.edit("a.py", "# n\na = 1\n", "a = 1\n")
        bad = os.fsdecode(b"\xff")
        for args in (["check", "--repo", self.r.dir, "--typescript", self.ts, "--base", a, "--head", b,
                      "--added-from", bad, "--added-to", a],
                     ["added", "--repo", self.r.dir, "--base", bad, "--head", b],
                     ["list", "--repo", self.r.dir, "--rev", bad]):
            done = self.run_cli(*args)
            self.assertEqual(done.returncode, 2, done.stdout + done.stderr)
            self.assertIn("BLOCKED", done.stdout)
            self.assertNotIn("Traceback", done.stderr)

    def test_git_settings_and_attributes_do_not_change_the_result(self):
        self.r.write("a.py", "x = 1\n# keep\n\ny = 2\n# cut me\nz = 3\n")
        self.r.write("b.py", "# x\nq = 1\nr = 1\n")
        a = self.r.commit()
        self.r.write("a.py", "x = 1\n# keep\ny = 2\nz = 3\n")
        self.r.write("b.py", "# x\nq = 2\nr = 1\n# x\n")
        self.r.write(".gitattributes", "*.py -diff\n*.ts binary\n")
        self.r.write("c.ts", "// hidden from git diff\nexport const c = 1;\n")
        b = self.r.commit()
        for kv in ("diff.interHunkContext 5", "color.ui always", "diff.noprefix true", "diff.mnemonicPrefix true"):
            run(["git", "config", *kv.split()], self.r.dir)
        code, out = self.check(a, b)
        self.assertEqual(code, 1, out)
        self.assertIn("a.py:3: blank lines removed", out)
        code, out = self.added(a, b)
        self.assertEqual(code, 0, out)
        self.assertIn("b.py:4: # x", out)
        self.assertNotIn("b.py:1:", out)
        self.assertIn("c.ts:1: // hidden from git diff", out)

    def test_option_like_revisions_and_odd_repo_paths(self):
        a, b = self.edit("a.py", "# n\na = 1\n", "a = 1\n")
        for args in (["check", "--repo", self.r.dir, "--typescript", self.ts, "--base=--stat", "--head", b],
                     ["check", "--repo", self.r.dir, "--typescript", self.ts, "--base", a, "--head", " "],
                     ["added", "--repo", self.r.dir, "--base=--output=x", "--head", b],
                     ["list", "--repo", self.r.dir, "--rev=--all"],
                     ["added", "--repo", os.path.join(self.r.dir, "missing"), "--base", a, "--head", b]):
            done = self.run_cli(*args)
            self.assertEqual(done.returncode, 2, args)
            self.assertIn("BLOCKED", done.stdout)
            self.assertNotIn("Traceback", done.stderr)
        self.assertFalse(os.path.exists(os.path.join(self.r.dir, "x")))
        spaced = self.r.dir + " "
        os.rename(self.r.dir, spaced)
        self.r.dir = spaced
        done = self.run_cli("added", "--repo", spaced, "--base", a, "--head", b)
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)

    def test_a_closed_output_is_not_a_traceback(self):
        a, b = self.edit("a.py", "".join(f"x{n} = 1  # note {n} {'.' * 60}\n" for n in range(40000)), "x = 1\n")
        p = subprocess.Popen([sys.executable, str(HERE / "comment_only.py"), "list", "--repo", self.r.dir, "--rev", a],
                             stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        p.stdout.read(10)
        p.stdout.close()
        err = p.stderr.read().decode()
        self.assertEqual(p.wait(), 2, err)
        self.assertNotIn("Traceback", err)

    def test_a_repo_folder_inside_the_work_tree(self):
        self.r.write("pkg/a.py", "x = 1  # note\n\n\ny = 2\n")
        self.r.write("lib/settings.py", "DEBUG = False\n# lib note\n")
        self.r.write("a.py", "z = 1\n")
        a = self.r.commit()
        self.r.write("pkg/a.py", "x = 2\ny = 2\n")
        self.r.write("lib/settings.py", "DEBUG = True\n# lib note\n# new lib note\n")
        b = self.r.commit()
        run(["git", "config", "diff.relative", "true"], self.r.dir)
        sub = os.path.join(self.r.dir, "pkg")
        code, out = call("check", "--repo", sub, "--base", a, "--head", b, "--typescript", self.ts)
        self.assertEqual(code, 1, out)
        self.assertIn("lib/settings.py", out)
        self.assertIn("pkg/a.py", out)
        code, out = call("added", "--repo", sub, "--base", a, "--head", b)
        self.assertEqual(code, 0, out)
        self.assertIn("lib/settings.py:3: # new lib note", out)


class MaskTest(unittest.TestCase):
    def test_comment_mask(self):
        m = co.comment_mask(["// a", "x = 1 // b", "s = '//'", "/* c", " * d", " */", "y /* e */ = 2",
                             "u = http://x"], "ts")
        self.assertEqual([w for w, _ in m], [True, False, False, True, True, True, False, False])
        self.assertEqual(m[1][1], 6)
        self.assertIsNone(m[2][1])
        self.assertIsNone(m[7][1])
        h = co.comment_mask(["#!/bin/sh", "# a", "x=1 # b", "s='#'", "n=$#"], "hash")
        self.assertEqual([w for w, _ in h], [False, True, False, False, False])
        self.assertEqual(h[2][1], 4)
        self.assertIsNone(h[4][1])
        e = co.comment_mask(["echo a \\ # c", "echo a \\\\ # c", "echo a \\\\\\ # c"], "hash")
        self.assertEqual([t for _, t in e], [None, 10, None])

    def test_swift_raw_strings(self):
        m = co.comment_mask(['let s = #"a " // b"#', 'let s = ##"a"# // b"##', 'let s = #"a\\#" // b"#',
                             'let s = #"a"# // c', 'let s = #"""', 'x = "#" // d', 'let s = #"\\#(#"q"#) // x"#'],
                            "swift")
        self.assertEqual([t for _, t in m], [None, None, None, 14, None, 8, None])
        self.assertEqual([t for _, t in co.comment_mask(['let s = r#"a\\#"# // c'], "rust")], [17])
        self.assertEqual([t for _, t in co.comment_mask(['#define M #"a\\"# // b"'], "c")], [None])


if __name__ == "__main__":
    unittest.main()
