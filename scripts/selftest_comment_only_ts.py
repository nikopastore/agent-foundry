"""Self-test of the real TypeScript check in comment_only.py.

Not part of verify: it needs the TypeScript package, which this kit does not
ship. Run it with the folder of a TypeScript package:

    FOUNDRY_TYPESCRIPT=<repo>/node_modules/typescript python3 scripts/selftest_comment_only_ts.py

/no-comments runs it before the first check on a host. Exit 0 when every test passes, 1 otherwise.
Each failing case below passes the line check, so only the real TypeScript proof can catch it,
except the last two, which the line check catches first.
"""
import os
import pathlib
import sys
import unittest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import test_comment_only as t  # noqa: E402

TS = os.environ.get("FOUNDRY_TYPESCRIPT", "")


class RealTypeScriptTest(t.Base):
    def setUp(self):
        super().setUp()
        self.ts = TS

    def added(self, base, head):
        return t.call("added", "--repo", self.r.dir, "--base", base, "--head", head, "--typescript", self.ts)

    def ok(self, path, before, after):
        a, b = self.edit(path, before, after)
        self.assertReview(a, b)

    def bad(self, path, before, after):
        a, b = self.edit(path, before, after)
        self.assertFails(a, b, "code differs with comments removed")

    def test_line_block_and_doc_comments(self):
        self.ok("a.ts", "/** doc */\nexport const a = 1 // tail\n/* b\n * c\n */\nconst b = 2\n",
                "export const a = 1\nconst b = 2\n")

    def test_empty_jsx_expression(self):
        self.ok("a.tsx", "export const A = () => (\n  <div>\n    {/* note */}\n    <span />\n  </div>\n)\n",
                "export const A = () => (\n  <div>\n    <span />\n  </div>\n)\n")

    def test_block_ends_removed_makes_code_live(self):
        a, b = self.edit("a.ts", "const a = 1\n/*\nf()\n*/\n", "const a = 1\nf()\n")
        self.assertFails(a, b, "the lines are not the old lines minus comments")

    def test_template_literal_line_is_code(self):
        a, b = self.edit("a.ts", "const s = `a\n// not a comment\nb`\n", "const s = `a\nb`\n")
        self.assertFails(a, b, "the lines are not the old lines minus comments")

    def test_regex_slashes_are_code(self):
        a, b = self.edit("a.ts", "const r = /a\\//\n", "const r = /a\\\n")
        self.assertFails(a, b, "the lines are not the old lines minus comments")

    def fails(self, path, before, after, why=""):
        a, b = self.edit(path, before, after)
        code, out = self.check(a, b)
        self.assertEqual(code, 1, out)
        self.assertIn(why, out)

    def test_jsx_comment_between_two_texts_changes_the_text(self):
        self.fails("a.jsx", "export const A = () => (\n  <p>\n    Hello{/* name goes here */}\n    world\n  </p>\n)\n",
                   "export const A = () => (\n  <p>\n    Hello\n    world\n  </p>\n)\n")
        self.fails("b.tsx", "export const A = () => <p>Fish &amp;{/* chips */}amp; chips</p>\n",
                   "export const A = () => <p>Fish &amp;amp; chips</p>\n")
        self.fails("c.jsx", "export const A = () => (\n  <p>\n    Hello{}\n    world\n  </p>\n)\n",
                   "export const A = () => (\n  <p>\n    Hello\n    world\n  </p>\n)\n")

    def test_a_cut_that_makes_an_html_comment_in_a_script(self):
        self.fails("a.cjs", "let b = 5\nconst ok = 1 </* keep b */!--b;\n", "let b = 5\nconst ok = 1 <!--b;\n")

    def test_jsdoc_tags_tsc_reads_in_javascript(self):
        self.fails("a.js", "// @ts-check\nclass A {\n  /** @readonly */\n  id = 1\n  /** @private */\n  secret = 2\n}\n",
                   "// @ts-check\nclass A {\n  id = 1\n  secret = 2\n}\n", "JSDoc")

    def test_source_url_is_read_by_the_engine(self):
        self.fails("a.cjs", "console.log(new Error().stack)\n//# sourceURL=renamed.js\n",
                   "console.log(new Error().stack)\n", "directive")

    def test_a_moved_comment_is_not_a_cut(self):
        self.fails("a.ts", '// @ts-ignore\nconst a: number = "x";\nconst b: number = 2;\n',
                   'const a: number = "x";\n// @ts-ignore\nconst b: number = 2;\n')
        self.fails("b.ts", '/// <reference path="./g.d.ts" />\nconst a = 1;\n',
                   'const a = 1;\n/// <reference path="./g.d.ts" />\n')
        self.fails("c.ts", "/* a */ const x = 1;\n", "const x = 1; /* a */\n")

    def test_jsx_text_that_looks_like_a_comment_is_text(self):
        base = self.r.commit()
        self.r.write("a.tsx", "export const A = () => (\n  <p>\n    // Step 1: open the app\n    <b>go</b> /* not a comment either */\n  </p>\n)\n")
        code, out = t.call("added", "--repo", self.r.dir, "--base", base, "--head", self.r.commit(), "--typescript", self.ts)
        self.assertIn("0 added comment lines", out)

    def test_scope_holds_only_the_comments_the_pull_request_added(self):
        self.r.write("a.ts", "const x = 1; /* old */\n")
        c0 = self.r.commit()
        self.r.write("a.ts", "/* new */ const x = 1; /* old */\n")
        c1 = self.r.commit()
        self.r.write("a.ts", "const x = 1;\n")
        c2 = self.r.commit()
        self.assertFails(c1, c2, "not one the pull request added: /* old */", "--added-from", c0, "--added-to", c1)

    def test_comment_at_the_end_of_jsx_text_before_an_element(self):
        self.ok("d.tsx", "export const A = () => (\n  <div>\n    <span />\n    {/* note */}\n  </div>\n)\n",
                "export const A = () => (\n  <div>\n    <span />\n  </div>\n)\n")

    def test_round_two_typescript_cases(self):
        cases = [
            ("src/App.js", "export const A = () => (\n  <p>\n    Hello{/* name goes here */}\n    world\n  </p>\n)\n",
                   "export const A = () => (\n  <p>\n    Hello\n    world\n  </p>\n)\n"),
            ("run.cts", "let n = 3\nconst r = 1 < /* why */ !--n;\n", "let n = 3\nconst r = 1 <!--n;\n"),
            ("run2.ts", "let n = 3\nconst r = 1 < /* why */ !--n;\n", "let n = 3\nconst r = 1 <!--n;\n"),
            ("acc.js", "// @ts-check\nclass A {\n  constructor() {\n    /**\n     * @readonly\n     */\n    this.id = 1;\n  }\n}\n",
                   "// @ts-check\nclass A {\n  constructor() {\n    this.id = 1;\n  }\n}\n", "JSDoc"),
            ("t.js", "/**\n * @type {{\n *   a: number,\n *   b: string\n * }}\n */\nexport const x = {a: 1, b: \"\"};\n",
                   "/**\n * @type {{\n *   a: number,\n * }}\n */\nexport const x = {a: 1, b: \"\"};\n"),
            ("total.ts", '// @ts-ignore\n/* the API still sends a string here */\nconst n: number = "12";\n',
                   '// @ts-ignore\nconst n: number = "12";\n', "directive above"),
            ("i.ts", "/** @internal */\nexport const x = 1;\n", "export const x = 1;\n", "directive"),
            ("m.ts", "export const f = () => /*@__NOINLINE__*/ g();\n", "export const f = () => g();\n", "directive"),
            ("w.ts", "const a = 1 // c\n", "const a = 1 \n"),
        ]
        for case in cases:
            with self.subTest(path=case[0]):
                self.fails(*case)

    def test_scope_with_two_equal_comments_on_a_line(self):
        self.r.write("a.ts", "/* the base note */ f(a);\n")
        c0 = self.r.commit()
        self.r.write("a.ts", "/* the base note */ f(a); /* the base note */\n")
        c1 = self.r.commit()
        self.r.write("a.ts", "f(a); /* the base note */\n")
        c2 = self.r.commit()
        self.assertFails(c1, c2, "not one the pull request added", "--added-from", c0, "--added-to", c1)
        self.r.write("a.ts", "/* the base note */ f(a);\n")
        self.assertFails(c1, self.r.commit(), "cannot tell the copies apart", "--added-from", c0, "--added-to", c1)


    def test_round_three_typescript_cases(self):
        cases = [
            ("total.ts", '// @ts-ignore\n/* the API still sends a string here */\nconst n: number = "12";\nexport {};\n',
             '// @ts-ignore\n\nconst n: number = "12";\nexport {};\n', "directive above"),
            ("total2.ts", '// @ts-ignore\n// the API still sends a string\n/* see ticket */\nconst n: number = "12";\n',
             '// @ts-ignore\n// the API still sends a string\nconst n: number = "12";\n', "directive above"),
            ("run.js", 'let a = 1, z = 2, x, y;\nx = a <!-- /*\ny = "*/ z /* hi */ //";\nconsole.log(y);\n',
             'let a = 1, z = 2, x, y;\nx = a <!-- /*\ny = "*/ z //";\nconsole.log(y);\n', "<!--"),
            ("shout.js", "// @ts-check\n/** @param {number} x */\n/** Shouts the input. */\nexport function shout(x) { return x; }\n",
             "// @ts-check\n/** @param {number} x */\nexport function shout(x) { return x; }\n", "JSDoc"),
            ("lib.js", "//! Acme widget v1, MIT\nexport const add = (a, b) => a + b;\n",
             "export const add = (a, b) => a + b;\n", "directive"),
            ("lib2.ts", "/**! Acme widget v1 */\nexport const add = (a, b) => a + b;\n",
             "export const add = (a, b) => a + b;\n", "directive"),
            ("lib3.js", "/*@cc_on @*/\nexport const sub = (a, b) => a - b;\n", "export const sub = (a, b) => a - b;\n", "directive"),
            ("lib4.js", "join(/* turbopackIgnore: true */ dir, f);\n", "join(dir, f);\n", "directive"),
            ("lib5.cjs", "function f() {\n  /* node:coverage ignore next */\n  return 2;\n}\n",
             "function f() {\n  return 2;\n}\n", "directive"),
        ]
        for case in cases:
            with self.subTest(path=case[0]):
                self.fails(*case)

    def test_untagged_jsdoc_in_javascript_with_no_tags_is_cut(self):
        self.ok("q.mjs", "/** The objects a script would drop,\n *  in list order. */\nexport const a = 1;\n",
                "export const a = 1;\n")

    def test_prose_in_typescript_is_cut(self):
        self.ok("p.ts", "// NOTE: retries twice\n// MB-45: the ticket\n// back: the booking stays open and the guest is sent on.\n/** @param x the id */\n// https://example.com/a\n"
                "export const f = (x: string) => x;\n", "export const f = (x: string) => x;\n")

    def test_round_three_typescript_scope(self):
        self.r.write("s.ts", "const a = 1; // retry twice\nconst b = 2;\n")
        c0 = self.r.commit()
        self.r.write("s.ts", "const c = 1; // retry twice\nconst a = 9; // retry twice\nconst b = 2;\n")
        c1 = self.r.commit()
        self.r.write("s.ts", "const c = 1; // retry twice\nconst a = 9;\nconst b = 2;\n")
        self.assertFails(c1, self.r.commit(), "not one the pull request added", "--added-from", c0, "--added-to", c1)
        self.r.write("w.ts", "/* Do not call twice:\n   the queue is not idempotent. */\nexport const a = 1;\n")
        d0 = self.r.commit()
        self.r.write("w.ts", "/* Do not call twice:\n   the queue is not idempotent.\n */\nexport const a = 1;\n")
        d1 = self.r.commit()
        self.r.write("w.ts", "/* Do not call twice:\n */\nexport const a = 1;\n")
        self.assertFails(d1, self.r.commit(), "not one the pull request added", "--added-from", d0, "--added-to", d1)

    def test_text_inside_jsdoc_is_never_a_comment_of_its_own(self):
        self.r.write("a.ts", "/**\n * @param x // see docs\n */\nexport function f(x: number) {\n  return x;\n}\n")
        self.r.write("b.ts", "/** @param x /*/\nexport function f(x: number) {\n  const y = x * 2;\n  return y;\n}\n/* end */\n")
        self.r.write("c.ts", "/** @type {number} // retries */ export let n = 3;\n")
        a = self.r.commit()
        self.r.write("a.ts", "export const z = 1; /**\n * @param x // see docs\n */\nexport function f(x: number) {\n  // see docs\n  return x;\n}\n")
        self.r.write("b.ts", "/** @param x /*/\nexport function f(x: number) {\n  const y = x * 3;\n  return y + 1;\n}\n/* end */\n")
        self.r.write("c.ts", "/** @type {number} // retries */ export let n = 5;\n")
        code, out = self.added(a, self.r.commit())
        self.assertEqual(code, 0, out)
        self.assertIn("a.ts:5: // see docs", out)
        self.assertNotIn("b.ts", out)
        self.assertNotIn("c.ts", out)
        code, out = t.call("list", "--repo", self.r.dir, "--rev", a, "--typescript", self.ts)
        self.assertEqual(sorted(l.split(":")[1] for l in out.splitlines() if l.startswith("b.ts:")), ["1", "6"], out)

    def test_a_deep_expression_is_read_by_typescript(self):
        self.r.write("a.ts", "export const total = " + " + ".join(["1"] * 10000) + ";\ndeclare const f: (x?: number) => void;\nf(\n);\n")
        a = self.r.commit()
        self.r.write("a.ts", "export const total = " + " + ".join(["1"] * 10000) + ";\ndeclare const f: (x?: number) => void;\nf(// the one we need\n);\n")
        code, out = self.added(a, self.r.commit())
        self.assertEqual(code, 0, out)
        self.assertIn("a.ts:3: f(// the one we need", out)

    def test_many_block_comments_on_one_line_do_not_hang(self):
        a, b = self.edit("a.ts", "f(" + "".join(f" /*c{k}*/ " for k in range(30)) + "1);\n", "f(" + " " * 60 + "2);\n")
        self.assertFails(a, b, "1 problems")

    def test_a_broken_typescript_package_is_blocked(self):
        a, b = self.edit("a.ts", "export const a = 1;\n", "// new\nexport const a = 1;\n")
        broken = os.path.join(self.r.dir, "..", os.path.basename(self.r.dir) + "-broken-ts")
        os.makedirs(broken)
        self.addCleanup(t.shutil.rmtree, broken, True)
        with open(os.path.join(broken, "package.json"), "w") as f:
            f.write('{"name": "typescript", "main": "index.js"}')
        with open(os.path.join(broken, "index.js"), "w") as f:
            f.write('process.stdout.write("[1]"); process.exit(0);\n')
        for mode in (["added", "--base", a, "--head", b], ["list", "--rev", b]):
            code, out = t.call(mode[0], "--repo", self.r.dir, *mode[1:], "--typescript", broken)
            self.assertEqual(code, 2, out)
            self.assertIn("BLOCKED: TypeScript could not locate", out)


if __name__ == "__main__":
    if not os.path.isfile(os.path.join(TS, "package.json")):
        print("BLOCKED: set FOUNDRY_TYPESCRIPT to the folder of a TypeScript package")
        sys.exit(2)
    result = unittest.main(exit=False, argv=[sys.argv[0]]).result
    sys.exit(0 if result.wasSuccessful() and not result.skipped else 1)
