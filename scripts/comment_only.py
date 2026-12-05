#!/usr/bin/env python3
"""Comment scope and comment-cut check for /no-comments.

added  --repo R --base B --head H
    List the comment lines that H adds against merge-base(B, H). This is the
    scope for the comment cutter. Prints "path:line: text", one per line.
    A comment whose text the base version of the same file already had (moved,
    re-indented, or on a code line the branch edited) is not listed.
list   --repo R --rev H [--path P ...]
    List every comment line in the files at H under the paths (default: all).
    This is the scope for a sweep. Migrations, symlinks and binary files are skipped.
    added and list read TypeScript and JavaScript with the TypeScript package
    (--typescript, default <repo>/node_modules/typescript) and Python with
    Python's tokenizer. With no TypeScript package, or for a Python file the
    tokenizer rejects, they use the built-in scanner. A TypeScript package or
    node that fails, or a Python file that declares an encoding other than
    UTF-8, is BLOCKED. A #! first line is not a comment. A file with a NUL byte
    in its first 8000 bytes (also UTF-16) is skipped.
check  --repo R --base B --head H [--added-from M --added-to P] [--path P ...] [--typescript DIR]
    Look for known problems in a cut: H must differ from B only by removed
    comments. Exit 1 FAIL (each reason printed), 2 BLOCKED (the check could not
    run), 3 REVIEW. REVIEW means no known problem was found; it lists each
    removed comment, and a person must read the cut before it is pushed. The
    check never passes a cut on its own: review rounds found cuts that change
    what a tool reads and still meet every rule below.
    With --added-from and --added-to, every removed comment must also be a
    comment line that P adds against M, and its words must not be in a comment
    of the base version of a file P changed.

--repo may name a folder inside a work tree; paths are read from its top.
Git settings and .gitattributes files do not change any result.
Needs git 2.40 or later and Python 3.11 or later.
The check reads only TypeScript, JavaScript and Python files. A change to any
other file fails.
- Comments are located by TypeScript and by Python's tokenizer. Each new line
  must be an old line with some of its comments removed. On a line that lost a
  comment, spaces and tabs next to any of its comments may change; on other
  lines nothing may change. An old line left out holds only
  comments. A removed blank line must sit in a hunk that removes a comment.
- TypeScript and JavaScript: both versions are also printed and compiled by
  the repository's own TypeScript with comments removed; the outputs must be
  equal. A base version TypeScript cannot parse is BLOCKED.
- Python: the tokens without comments, and the source of each f-string, must
  be equal.
Fails: a change under a migrations folder; a removed comment that may be a
tool directive or a licence line; a removed comment line under a directive
that reaches the next line; a removed JSDoc block in a JavaScript file that
has tagged JSDoc; a script file that holds <!--, or --> at the start of a line
or after a block comment; a Python file with a carriage return that does not
end a line, a comment on a line that holds another line break than LF, a
source encoding other than UTF-8, or a changed coding or #! line; a removed
line of a Python script metadata block; a file that is not UTF-8; an added,
deleted or renamed file; a binary file, a submodule or a symlink; a mode change.
"""
import argparse
import json
import os
import posixpath
import re
import subprocess
import sys
import tempfile

PASS, FAIL, BLOCKED, REVIEW = 0, 1, 2, 3
TS_EXT = (".ts", ".tsx", ".mts", ".cts", ".js", ".jsx", ".mjs", ".cjs")
C_LIKE = (".swift", ".kt", ".kts", ".java", ".go", ".c", ".h", ".m", ".mm", ".scss",
          ".less", ".gradle", ".prisma", ".rs", ".dart")
CSS = (".css",)
RUBY_NAMES = ("podfile", "gemfile", "fastfile", "rakefile", "vagrantfile", "brewfile")
HASH = (".py", ".pyi", ".pyw", ".sh", ".bash", ".zsh", ".ksh", ".rake", ".gemspec", ".ru", ".yaml", ".yml", ".toml", ".rb", ".tf", ".hcl", ".env.example")
LINE_START_HASH = (".gitignore", ".gitattributes")  # # starts a comment only at column 0
HASH_KINDS = ("hash", "py", "toml", "linehash", "docker")
SQL = (".sql",)
C_KINDS = ("c", "swift", "rust", "jvm", "kotlin", "go")  # swift and rust are C-like and also have raw strings
DIRECTIVE = re.compile(
    r"eslint-|@ts-|tslint:|stylelint-|prettier-ignore|biome-ignore|istanbul|c8 ignore|"
    r"v8 ignore|^\s*/\*\+|@internal\b|[@#]__\w+__|^#\s*type\s*:|^\s*--\+(?!-)|swiftlint:|swiftformat:|swift-format-ignore|ktlint|noqa|nosec|"
    r"type:\s*ignore|pylint:|mypy:|fmt:\s*(on|off|skip)|rubocop:|shellcheck|nolint|"
    r"webpack\w*\s*:|vite-ignore|__PURE__|__NO_SIDE_EFFECTS__|@jsx|<reference|sourceMappingURL|sourceURL|"
    r"@(jest|vitest)-environment|@(type|typedef|template|satisfies|import|flow|format|"
    r"noformat|generated|license|preserve|refresh)\b|licen[cs]e|copyright|SPDX|"
    r"coding[:=]|^\s*(#|//)\s*(syntax|escape|check)\s*=|^\s*//\s*go:|^\s*//\s*\+build|^\s*/\*!|"
    r"yaml-language-server|frozen_string_literal|#\s*pragma|@pragma|\bpragma\s*:|#region|#endregion|"
    r"<amd-|swift-tools-version|^\s*//\s*(Unordered output|Output)\s*:|^\s*//!|^\s*/\*+!|@cc_on|"
    r"pyright|pyre-|pytype:|pyrefly:|\bty:\s*ignore|yapf:|isort:|cython:|nuitka|nosemgrep|nosonar|"
    r"noinspection|gitleaks|turbopack\w*\s*:|node:coverage|^#\s*///",
    re.I)
# A directive applies to the line after it, also across blank and comment lines for some tools.
NEXT_LINE = re.compile(r"next|ignore|fixme|expect-error|nosemgrep|nosonar|nolint|noinspection|nosec|noqa", re.I)
# Comment labels that are prose. Any other label in lower or camel case before a colon may be a tool's.
PROSE_LABELS = {"note", "nb", "todo", "fixme", "hack", "xxx", "why", "see", "warning", "warn", "important",
                "example", "eg", "ie", "bug", "perf", "safety", "caution", "tip", "info", "step", "http", "https"}
LABEL = re.compile(r"([A-Za-z_][\w.-]*)(\[[^\]]*\])?\s*:")
JS_EXT = (".js", ".jsx", ".mjs", ".cjs")
PEP723 = re.compile(r"^# /// [a-zA-Z0-9-]+[ \t]*$")
JSDOC_TYPES = re.compile(r"@(type|param|arg|argument|returns?|typedef|property|prop|enum|callback|template|"
                         r"satisfies|import|this|extends|augments|implements|overload|class|constructor)\b")
REGEX_KEYWORDS = ("return", "typeof", "instanceof", "in", "of", "new", "delete", "void",
                  "throw", "case", "do", "else", "yield", "await")
JSX_COMMENT = re.compile(r"\s*\{\s*/\*.*\*/\s*\}\s*")
# Every character other than LF where str.splitlines breaks a line. Some tools read each one as a line break.
OTHER_BREAKS = re.compile("[\r\x0b\x0c\x1c\x1d\x1e\x85\u2028\u2029]")
RAW_OPEN = re.compile(r'(#+)"')
# Docker reads a heredoc only in RUN, COPY and ADD, from a word that starts with <<.
HEREDOC_WORD = re.compile(r"\d*<<(-?)(.*)")
HEREDOC_INSTRUCTIONS = ("RUN", "COPY", "ADD", "ONBUILD")
# The space characters of Go's unicode.IsSpace, which Docker uses. Python also counts \x1c to \x1f.
GO_SPACE = "\t\n\x0b\x0c\r \x85\xa0\u1680\u2000-\u200a\u2028\u2029\u202f\u205f\u3000"
GO_SPACE_CHARS = "\t\n\x0b\x0c\r \x85\xa0\u1680" + "".join(map(chr, range(0x2000, 0x200b))) + "\u2028\u2029\u202f\u205f\u3000"
# Docker reads directives from the top, only the names it knows, and stops at the first other line.
DOCKER_KNOWN = re.compile(r"\s*#\s*(syntax|escape|check)\s*=\s*(\S)", re.I)
TS_PROGRAM = r"""
const ts = require(process.argv[1]);
const fs = require("fs");
const jobs = JSON.parse(fs.readFileSync(process.argv[2], "utf8"));
function strip(path, name) {
  const text = fs.readFileSync(path, "utf8");
  const low = name.toLowerCase();
  const kind = /x$/.test(low) ? ts.ScriptKind.TSX : (/\.(m|c)?js$/.test(low) ? ts.ScriptKind.JS : ts.ScriptKind.TS);
  const sf = ts.createSourceFile(name, text, ts.ScriptTarget.Latest, true, kind);
  if (sf.parseDiagnostics && sf.parseDiagnostics.length) {
    throw new Error("PARSE-ERROR " + ts.flattenDiagnosticMessageText(sf.parseDiagnostics[0].messageText, " "));
  }
  const drop = (ctx) => (root) => {
    const visit = (node) => {
      if (ts.isJsxElement(node) || ts.isJsxFragment(node)) {
        // JSX ignores an empty expression and whitespace-only text with a line break.
        const kids = node.children.filter((c) => !(ts.isJsxExpression(c) && !c.expression) &&
          !(ts.isJsxText(c) && c.containsOnlyTriviaWhiteSpaces && /\n/.test(c.text)));
        node = ts.isJsxElement(node)
          ? ts.factory.updateJsxElement(node, node.openingElement, ts.factory.createNodeArray(kids), node.closingElement)
          : ts.factory.updateJsxFragment(node, node.openingFragment, ts.factory.createNodeArray(kids), node.closingFragment);
      }
      return ts.visitEachChild(node, visit, ctx);
    };
    return ts.visitNode(root, visit);
  };
  const out = ts.transform(sf, [drop]).transformed[0];
  const printed = ts.createPrinter({ removeComments: true, newLine: ts.NewLineKind.LineFeed }).printFile(out);
  if (typeof ts.transpileModule !== "function") return printed;
  // The printer keeps JSX text as written; the compiled output shows how JSX joins and trims it.
  const js = ts.transpileModule(text, { fileName: name, reportDiagnostics: false, compilerOptions: {
    jsx: ts.JsxEmit.React, removeComments: true, target: ts.ScriptTarget.ESNext, module: ts.ModuleKind.ESNext } }).outputText;
  return printed + "\n" + js;
}
const results = {};
for (const [name, oldPath, newPath] of jobs) {
  let a;
  try { a = strip(oldPath, name); } catch (e) {
    if (String(e.message).startsWith("PARSE-ERROR")) { results[name] = "OLD " + e.message; continue; }
    throw e;
  }
  try {
    const b = strip(newPath, name);
    if (a === b) { results[name] = "EQUAL"; continue; }
    const al = a.split("\n"), bl = b.split("\n");
    let i = 0; while (i < al.length && al[i] === bl[i]) i++;
    results[name] = "DIFFERENT at printed line " + (i + 1) + ": " + JSON.stringify(al[i] || "") + " -> " + JSON.stringify(bl[i] || "");
  } catch (e) {
    if (String(e.message).startsWith("PARSE-ERROR")) results[name] = e.message;
    else throw e;
  }
}
process.stdout.write(JSON.stringify(results));
"""
TS_SPANS_PROGRAM = r"""
const ts = require(process.argv[1]);
const fs = require("fs");
const jobs = JSON.parse(fs.readFileSync(process.argv[2], "utf8"));
const out = {};
if (typeof ts.forEachLeadingCommentRange !== "function" || typeof ts.createSourceFile !== "function") {
  process.stdout.write(JSON.stringify({unsupported: true}));
  process.exit(0);
}
for (const [key, name, file] of jobs) {
  const text = fs.readFileSync(file, "utf8");
  const low = name.toLowerCase();
  const kind = /\.(tsx|jsx)$/.test(low) ? ts.ScriptKind.TSX : /\.(js|mjs|cjs)$/.test(low) ? ts.ScriptKind.JS : ts.ScriptKind.TS;
  const sf = ts.createSourceFile(name, text, ts.ScriptTarget.Latest, true, kind);
  const ranges = new Map();
  const keep = (pos, end) => { ranges.set(pos, end); };
  const isDoc = (node) => node.kind >= ts.SyntaxKind.FirstJSDocNode && node.kind <= ts.SyntaxKind.LastJSDocNode;
  const todo = [sf];
  while (todo.length) {
    const node = todo.pop();
    ts.forEachLeadingCommentRange(text, node.pos, keep);
    ts.forEachTrailingCommentRange(text, node.end, keep);
    for (const child of node.getChildren(sf)) if (!isDoc(child)) todo.push(child);
  }
  ts.forEachLeadingCommentRange(text, sf.endOfFileToken.pos, keep);
  let reach = -1;
  for (const [pos, end] of [...ranges].sort((x, y) => x[0] - y[0])) {
    if (pos < reach) ranges.delete(pos);
    else reach = end;
  }
  const braces = [], jsxText = [];
  const nodes = [sf];
  while (nodes.length) {
    const node = nodes.pop();
    if (ts.isJsxExpression(node) && !node.expression) braces.push(node.getStart(sf), node.end - 1);
    if (ts.isJsxText(node)) jsxText.push([node.pos, node.end]);
    ts.forEachChild(node, (child) => { nodes.push(child); });
  }
  const starts = [0];
  for (let i = 0; i < text.length; i++) if (text.charCodeAt(i) === 10) starts.push(i + 1);
  const lineOf = (p) => { let lo = 0, hi = starts.length - 1; while (lo < hi) { const m = (lo + hi + 1) >> 1; if (starts[m] <= p) lo = m; else hi = m - 1; } return lo; };
  const col = (line, p) => [...text.slice(starts[line], p)].length;
  const spans = [], whole = [];
  for (const [pos, end] of ranges) {
    if (pos === 0 && text.startsWith("#!")) continue;
    if (jsxText.some(([a, b]) => pos >= a && pos < b)) continue;
    const a = lineOf(pos), b = lineOf(Math.max(pos, end - 1));
    whole.push(text.slice(pos, end));
    for (let l = a; l <= b; l++) {
      const ls = starts[l], le = l + 1 < starts.length ? starts[l + 1] - 1 : text.length;
      spans.push([l, col(l, Math.max(ls, pos)), col(l, Math.min(le, end)), whole.length - 1]);
    }
  }
  const jsx = braces.map((p) => { const l = lineOf(p); return [l, col(l, p), col(l, p) + 1]; });
  out[key] = {spans, jsx, whole, errors: (sf.parseDiagnostics || []).length};
}
process.stdout.write(JSON.stringify(out));
"""
# Where each comment sits, from the language's own tools: {cache key: [[(start, end), ...] per line] or None}.
SPANS = {}
JSX = {}  # the braces of each empty JSX expression {/* ... */}, per line, for TypeScript texts
WHOLE = {}  # {cache key: [{(start, end): the whole comment that span is part of}] per line}, for TypeScript texts
TYPESCRIPT = None  # folder of a TypeScript package, set by main. None: TypeScript files use the scanner below.
CODING = re.compile(r"^[ \t\f]*#.*?coding[:=][ \t]*([-\w.]+)")


class Blocked(Exception):
    pass


def is_directive(text, whole, path):
    """True when a comment may be read by a tool: a known directive, or a shape tools use."""
    if DIRECTIVE.search(text.strip()) or DIRECTIVE.search(whole.strip()):
        return True
    body = re.sub(r"^\s*(?:/\*+|//+|#+|\*+)[ \t]*", "", text)
    lead = body[:1]
    ts_doc = whole.lstrip().startswith("/**") and not path.lower().endswith(JS_EXT)
    if lead and (lead in "!<" or (lead == "@" and not ts_doc) or (lead in "#/" and kind_of(path) == "py")):
        return True
    m = LABEL.match(body)
    # A tool label holds a short value; prose after a label is a sentence.
    if m and len(re.sub(r"\*+/\s*$", "", body[m.end():]).split()) <= 3:
        label = m.group(1)
        prose = label.lower().replace(".", "") in PROSE_LABELS
        return bool(m.group(2)) or (label[0].islower() and not prose) or bool(re.search(r"[a-z][A-Z]", label))
    return False


def span_key(kind, name, text):
    return (kind, os.path.splitext(name.lower())[1], text)


def ts_spans(items):
    """Fill SPANS for TypeScript texts [(name, text)] in one node process. BLOCKED when it cannot run."""
    todo = [(n, t) for n, t in items if span_key("ts", n, t) not in SPANS]
    if not todo or not TYPESCRIPT:
        return
    with tempfile.TemporaryDirectory(prefix="comment-only.") as d:
        jobs = []
        for k, (name, text) in enumerate(todo):
            path = os.path.join(d, f"{k}.src")
            with open(path, "w", encoding="utf-8", newline="") as f:
                f.write(text)
            jobs.append([str(k), name, path])
        job_file = os.path.join(d, "jobs.json")
        with open(job_file, "w") as f:
            json.dump(jobs, f)
        try:
            done = subprocess.run(["node", "-e", TS_SPANS_PROGRAM, TYPESCRIPT, job_file],
                                  capture_output=True, text=True, timeout=900)
        except (OSError, subprocess.SubprocessError) as e:
            raise Blocked(f"TypeScript could not locate comments: node could not run: {e}")
    if done.returncode != 0:
        raise Blocked(f"TypeScript could not locate comments: {(done.stderr or done.stdout).strip()[:300]}")
    try:
        result = json.loads(done.stdout)
    except ValueError:
        result = None
    if not isinstance(result, dict):
        raise Blocked("TypeScript could not locate comments: no readable result")
    if result.get("unsupported"):
        raise Blocked("TypeScript could not locate comments: this TypeScript version has no comment-range API")
    for k, (name, text) in enumerate(todo):
        got = result.get(str(k))
        if not isinstance(got, dict):
            raise Blocked(f"TypeScript could not locate the comments of {name}")
        lines = text.split("\n")
        per_line = [[] for _ in lines]
        whole = [{} for _ in lines]
        for line, start, end, gid in got["spans"]:
            if line < len(per_line) and end > start:
                per_line[line].append((start, end))
                whole[line][(start, end)] = got["whole"][gid]
        SPANS[span_key("ts", name, text)] = [sorted(s) for s in per_line]
        WHOLE[span_key("ts", name, text)] = whole
        braces = [[] for _ in lines]
        for line, start, end in got.get("jsx", []):
            if line < len(braces):
                braces[line].append((start, end))
        JSX[span_key("ts", name, text)] = braces


def py_spans(text):
    """[[(start, end)] per line] for the comments Python's own tokenizer sees, or None when it cannot read the file."""
    import io
    import tokenize
    bom = text.startswith("﻿")
    body = text[1:] if bom else text
    lines = text.split("\n")
    per_line = [[] for _ in lines]
    try:
        for tok in tokenize.generate_tokens(io.StringIO(body, newline="\n").readline):
            if tok.type == tokenize.COMMENT and not (tok.start == (1, 0) and tok.string.startswith("#!")):
                row, start = tok.start
                end = start + len(tok.string)
                if row == 1 and bom:
                    start, end = start + 1, end + 1
                if row - 1 < len(per_line):
                    per_line[row - 1].append((start, end))
    except (tokenize.TokenError, SyntaxError, IndentationError, ValueError):
        return None
    return per_line


def spans_for(kind, name, text):
    """The comment spans of a text from the language's own tools, or None when there are none to use."""
    key = span_key(kind, name, text)
    if key in SPANS:
        return SPANS[key]
    if kind == "ts":
        ts_spans([(name, text)])
        return SPANS.get(key)
    if kind == "py":
        why = py_encoding_problem(text.encode("utf-8", "surrogatepass"))
        if why:
            raise Blocked(f"{name} {why}. The scanner reads only UTF-8 Python files")
        SPANS[key] = py_spans(text)
        return SPANS[key]
    return None


def split_frags(said, kind):
    """The comments in the comment part of a line, one by one, as the built-in scanner reads them."""
    said = said.strip()
    line = {"sql": "--", "css": None}.get(kind, "//")
    if kind not in ("ts", "sql", "css") + C_KINDS:
        return (said,)
    parts, rest = [], said
    while rest:
        m = re.match(r"/\*.*?\*/", rest)
        if m:
            parts.append(m.group())
            rest = rest[m.end():].strip()
        elif line and rest.startswith(line):
            parts.append(rest)
            rest = ""
        else:
            return (said,)
    return tuple(parts) or (said,)


def line_info(lines, kind, name=""):
    """[(whole, tail, frags)] per line. frags is the tuple of comment texts on the line, the line's
    identity as a comment. Uses the language's own tools when they can read the file."""
    joined = "\n".join(lines)
    spans = spans_for(kind, name, joined) if kind in ("ts", "py") else None
    braces = JSX.get(span_key(kind, name, joined)) or [[] for _ in lines]
    if spans is None:
        mixed = []
        mask = comment_mask(lines, kind, mixed)
        out = []
        for text, (whole, tail), inner in zip(lines, mask, mixed):
            if whole:
                out.append((True, None, split_frags(text, kind)))
            elif tail is not None:
                out.append((False, tail, split_frags(text[tail:], kind)))
            elif inner:
                out.append((False, None, (inner,)))
            else:
                out.append((False, None, ()))
        return out
    out = []
    for text, line_spans in zip(lines, spans):
        if not line_spans:
            out.append((False, None, ()))
            continue
        frags = tuple(text[s:e].strip() for s, e in line_spans)
        cut = sorted(line_spans + braces[len(out)])
        rest, last = [], 0
        for s, e in cut:
            rest.append(text[last:s])
            last = e
        rest.append(text[last:])
        whole = not "".join(rest).strip()
        tail = None
        if not whole:
            k = len(cut)
            while k > 0 and not text[cut[k - 1][1]:(cut[k][0] if k < len(cut) else len(text))].strip():
                k -= 1
            if k < len(cut) and text[:cut[k][0]].strip():
                tail = cut[k][0]
        out.append((whole, tail, frags))
    return out


EMPTY_TREES = {}
GIT_SETTINGS = ("core.quotepath=off", "diff.relative=false", "diff.interHunkContext=0", "color.ui=false",
                "core.attributesFile=" + os.devnull)


def empty_tree(repo):
    """The empty tree of the repository's hash. Read as the attribute source, it turns off every
    .gitattributes file, so a branch cannot mark its own files binary or change how git diffs them."""
    if repo not in EMPTY_TREES:
        done = subprocess.run(["git", "-C", repo, "hash-object", "-t", "tree", os.devnull], capture_output=True)
        if done.returncode != 0:
            raise Blocked(f"git hash-object: {done.stderr.decode('utf-8', 'replace').strip()}")
        EMPTY_TREES[repo] = done.stdout.decode("ascii").strip()
    return EMPTY_TREES[repo]


def git(repo, *args, text=True):
    settings = [x for kv in GIT_SETTINGS for x in ("-c", kv)]
    cmd = ["git", "--literal-pathspecs", f"--attr-source={empty_tree(repo)}", *settings, "-C", repo, *args]
    done = subprocess.run(cmd, capture_output=True)
    if done.returncode != 0:
        said = " ".join(a.encode("utf-8", "replace").decode("utf-8") for a in args[:3])
        raise Blocked(f"git {said}: {done.stderr.decode('utf-8', 'replace').strip()}")
    if not text:
        return done.stdout
    try:
        return done.stdout.decode("utf-8")
    except UnicodeDecodeError:
        raise Blocked(f"git {args[0]} printed text that is not UTF-8")


def kind_of(path):
    low = path.lower()
    base = os.path.basename(low)
    if low.endswith(TS_EXT):
        return "ts"
    if low.endswith(CSS):
        return "css"
    if low.endswith(".swift"):
        return "swift"
    if low.endswith(".rs"):
        return "rust"
    if low.endswith((".kt", ".kts")):
        return "kotlin"
    if low.endswith((".java", ".dart", ".gradle")):
        return "jvm"
    if low.endswith(".go"):
        return "go"
    if low.endswith((".py", ".pyi", ".pyw")):
        return "py"
    if low.endswith(".toml"):
        return "toml"
    if low.endswith(C_LIKE):
        return "c"
    if low.endswith(SQL):
        return "sql"
    if (low.endswith((".dockerfile", ".containerfile")) or base in ("dockerfile", "containerfile")
            or base.startswith(("dockerfile.", "containerfile."))):
        return "docker"
    if low.endswith(LINE_START_HASH):
        return "linehash"
    if low.endswith(HASH) or base in RUBY_NAMES:
        return "hash"
    return None


def line_marker_at(line, i, kind):
    """True when a line comment starts at index i."""
    if kind == "ts" or kind in C_KINDS:
        return line.startswith("//", i) and (i == 0 or line[i - 1] not in ":(")
    if kind == "sql":
        return line.startswith("--", i)
    if kind == "linehash":
        return i == 0 and line[0] == "#"
    if kind == "docker":
        return line[i] == "#" and not line[:i].strip(GO_SPACE_CHARS)
    if kind in HASH_KINDS:
        if line[i] != "#":
            return False
        if i == 0:
            return True
        # A space escaped by an odd number of backslashes is part of a word, so a # after it is too.
        slashes = len(line[:i - 1]) - len(line[:i - 1].rstrip("\\"))
        return line[i - 1].isspace() and slashes % 2 == 0
    return False


def raw_string_end(line, i, hashes, kind):
    """Index after the Swift or Rust raw string whose body starts at i, or len(line).
    Swift only: a backslash and the same number of # escapes the next character, and
    an interpolation runs to the end of the line, so nothing after it is a comment."""
    close = '"' + hashes
    while i < len(line):
        if kind == "swift" and line.startswith("\\" + hashes, i):
            if line.startswith("(", i + len(hashes) + 1):
                return len(line)
            i += len(hashes) + 2
        elif line.startswith(close, i):
            return i + len(close)
        else:
            i += 1
    return len(line)


def docker_heredocs(instruction):
    """[(dash, word)] for the heredocs Docker reads from one whole instruction. The text is split
    at spaces, which gives every word Docker gives or a shorter one. word is None when the check
    cannot know the end word: the heredoc then runs to the end of the file. \\0 marks a joined line."""
    words = [w for w in re.split("[%s]+" % GO_SPACE, instruction) if w]
    if not words or words[0].replace("\0", "").upper() not in HEREDOC_INSTRUCTIONS:
        return []
    if exec_form(instruction):
        return []
    found = []
    for w in words[1:]:
        # Docker joins continuation lines with no space. Each joined piece can start a word,
        # and a piece that a later piece joins could have a longer end word.
        pieces = w.split("\0")
        for k, piece in enumerate(pieces):
            m = HEREDOC_WORD.fullmatch(piece)
            if m:
                found.append(heredoc_end(*m.groups(), joined=k < len(pieces) - 1))
    return found


def exec_form(instruction):
    """True when a RUN, COPY or ADD is in exec form (a JSON array of strings). Docker reads no
    heredoc there. Only plain --name or --name=value flags may come first."""
    text = instruction.replace("\0", "")
    m = re.match(r"[%s]*(RUN|COPY|ADD)((?:[%s]+--[A-Za-z][\w-]*(?:=[^%s\"'\\]*)?)*)[%s]*(\[.*)$"
                 % ((GO_SPACE,) * 4), text, re.I | re.S)
    if not m:
        return False
    try:
        value = json.loads(m.group(3))
    except ValueError:
        return False
    return isinstance(value, list) and all(isinstance(v, str) for v in value)


def heredoc_end(dash, word, joined):
    """(dash, end word), or (dash, None) when the check cannot know the end word."""
    if len(word) >= 2 and word[0] == word[-1] and word[0] in "\"'":
        word = word[1:-1]
    if joined or not re.fullmatch(r"[A-Za-z0-9_.:@+,%=/-]+", word):
        word = None
    return dash, word


def regex_end(line, i):
    """Index after the JavaScript regex literal that starts at i, or None when the line does not close it."""
    j, in_class = i + 1, False
    while j < len(line):
        ch = line[j]
        if ch == "\\":
            j += 2
            continue
        if in_class:
            in_class = ch != "]"
        elif ch == "[":
            in_class = True
        elif ch == "/":
            j += 1
            while j < len(line) and (line[j].isalnum() or line[j] in "_$"):
                j += 1
            return j
        j += 1
    return None


def regex_can_start(before):
    """True when a / after this code starts a regex literal, not a division."""
    before = before.rstrip()
    if before.endswith(("++", "--")):
        return False
    if not before or before[-1] in "(,=:[!&|?{;+-*%>~^":
        return True
    word = re.search(r"[\w$]+$", before)
    return bool(word) and word.group() in REGEX_KEYWORDS


def raw_quote(line, i, quote, kind):
    """True when the string that opens at i reads a backslash as text."""
    prefix = re.search(r"(?<![\w$])[A-Za-z]{1,2}$", line[:i])
    prefix = prefix.group() if prefix else ""
    return ((kind == "go" and quote == "`") or (kind == "kotlin" and quote == '"""')
            or (kind == "toml" and quote[0] == "'")
            or (kind == "jvm" and prefix == "r"))


def comment_mask(lines, kind, mixed=None):
    """For each line: (whole, tail). See scan_lines. A file that ends inside a
    multi-line string is read again with every string ending at its line."""
    out, inner, open_at_end = scan_lines(lines, kind, True)
    if open_at_end:
        out, inner, _ = scan_lines(lines, kind, False)
    if mixed is not None:
        mixed.extend(inner)
    return out


def scan_lines(lines, kind, persist):
    """The first list holds (whole, tail) for each line. whole is True when the line
    holds only a comment (or comment and space). tail is the index where a trailing
    line or block comment starts, or None. A block comment after code gets a tail
    only when it closes on the same line. Quoted strings are skipped. With persist, a
    triple-quoted string, a Swift raw string, a JavaScript template literal, a Go raw
    string and a string after a backslash line continuation go on to the next lines.
    A raw string reads a backslash as text. A JavaScript regex literal is code. A line with a line break other than
    LF (and CR LF) is never a comment. Dockerfile heredoc content is never a comment.
    The second list holds one value per line: the line's comment text when the line
    holds a comment with code after it, so no tail can cut the comment off, else "".
    The third value is True
    when the last line ends inside a string."""
    out, mixed = [], []
    in_block = False
    quote, raw, multiline = None, False, False
    recent_code = ""
    multi = ('"""', "'''") if kind in ("py", "toml", "swift", "jvm", "kotlin") else ()
    if kind in ("ts", "go"):
        multi += ("`",)
    blocks = kind in ("ts", "sql", "css") + C_KINDS
    heredocs, instruction = [], None
    escape = "\\"
    if kind == "docker":
        for k, line in enumerate(lines):
            m = DOCKER_KNOWN.match(line.lstrip("\ufeff") if k == 0 else line)
            if not m:
                break
            if m.group(1).lower() == "escape":
                escape = m.group(2)
                break
    for line in lines:
        if kind == "docker" and heredocs:
            dash, word = heredocs[0]
            body = line[:-1] if line.endswith("\r") else line
            if (body.lstrip("\t") if dash else body) == word:
                heredocs.pop(0)
            out.append((False, None))
            mixed.append("")
            continue
        i, n = 0, len(line)
        code = quote is not None
        commented = False
        tail = None
        trailing_block = None
        pieces, piece_start = [], 0 if in_block else None
        while i < n:
            ch = line[i]
            if in_block:
                commented = True
                if line.startswith("*/", i):
                    pieces.append(line[piece_start:i + 2])
                    in_block = False
                    recent_code += " "
                    i += 2
                    continue
                i += 1
                continue
            if quote:
                if ch == "\\" and not raw:
                    i += 2
                    continue
                if line.startswith(quote, i):
                    i += len(quote)
                    recent_code += quote[0]
                    quote = None
                    continue
                i += 1
                continue
            if blocks and line.startswith("/*", i):
                if code and trailing_block is None:
                    trailing_block = i
                in_block = True
                commented = True
                piece_start = i
                i += 2
                continue
            if line_marker_at(line, i, kind):
                if kind in HASH_KINDS and kind != "docker" and i == 0 and line.startswith("#!"):
                    code = True
                    break
                if code:
                    tail = i if trailing_block is None else trailing_block
                commented = True
                pieces.append(line[i:])
                break
            if not ch.isspace():
                trailing_block = None
            if kind == "ts" and ch == "/" and regex_can_start(recent_code):
                end = regex_end(line, i)
                if end is not None:
                    i, code, recent_code = end, True, "/"
                    continue
            opener = RAW_OPEN.match(line, i) if kind in ("swift", "rust") and ch == "#" else None
            if opener and kind == "swift" and line.startswith('""', opener.end()):
                quote, raw, multiline = '"""' + opener.group(1), True, True
                code, i = True, opener.end() + 2
                continue
            if opener:
                i = raw_string_end(line, opener.end(), opener.group(1), kind)
                code, recent_code = True, '"'
                continue
            if ch in "'\"" or (ch == "`" and kind in ("ts", "sql") + C_KINDS):
                quote = next((q for q in multi if line.startswith(q, i)), ch)
                raw = raw_quote(line, i, quote, kind)
                multiline = len(quote) == 3 or (quote == "`" and kind in ("ts", "go"))
                code = True
                i += len(quote)
                continue
            if not ch.isspace():
                code = True
            recent_code = (recent_code + ch)[-32:]
            i += 1
        body = line[:-1] if line.endswith("\r") else line
        continued = (quote and not raw and kind in ("py", "ts", "c")
                     and (len(body) - len(body.rstrip("\\"))) % 2 == 1)
        if not persist or not (multiline or continued):
            quote = None
        recent_code += "\n"
        if tail is None and trailing_block is not None and not in_block:
            tail = trailing_block
        whole = commented and not code
        if kind == "ts" and JSX_COMMENT.fullmatch(line):
            whole = True  # {/* ... */} renders nothing. The TypeScript proof checks it.
        broken = OTHER_BREAKS.search(line[:-1] if line.endswith("\r") else line)
        if broken:
            whole, tail = False, None  # a lone CR, FF, NEL or U+2028 is a line break to some tools
        if in_block:
            pieces.append(line[piece_start:])
        inner = commented and code and not whole and tail is None and not broken
        mixed.append(" ".join(p.strip() for p in pieces) if inner else "")
        rest = re.sub("^[%s]+" % GO_SPACE, "", line)
        if kind == "docker" and not whole and rest and not rest.startswith("#"):
            # Docker skips a comment line, also an indented one, also inside a continuation.
            # Docker reads a heredoc body only after the whole instruction, continuation lines included.
            # An escape continues the line only after another character, and with only spaces and tabs after it.
            body = line[:-1] if line.endswith("\r") else line
            cont = re.search(r"(^|[^%s])%s[ \t]*$" % (re.escape(escape), re.escape(escape)), body)
            go_on = cont is not None
            part = body[:cont.start() + len(cont.group(1))] if go_on else line
            instruction = part if instruction is None else instruction + "\0" + part
            if not go_on:
                heredocs, instruction = docker_heredocs(instruction), None
        out.append((whole, tail))
    return out, mixed, quote is not None


def diff_hunks(repo, base, head, path, old_path=None):
    """[(old_start, old_lines, new_start, new_lines)] for each hunk, zero context.
    Lines split on LF only, as git counts them. With old_path, the file was renamed from it."""
    paths = [path] if old_path in (None, path) else [old_path, path]
    raw = git(repo, "diff", "--no-color", "--no-ext-diff", "--no-textconv", "-M", "-U0", base, head, "--", *paths, text=False)
    hunks = []
    cur = None
    for line in raw.decode("utf-8", "replace").split("\n"):
        line = line[:-1] if line.endswith("\r") else line  # CR LF ends one line
        m = re.match(r"@@ -(\d+)(?:,(\d+))? \+(\d+)(?:,(\d+))? @@", line)
        if m:
            cur = [int(m.group(1)), [], int(m.group(3)), []]
            hunks.append(cur)
            continue
        if cur is None or line.startswith("\\"):
            continue  # file headers come before the first hunk
        if line.startswith("-"):
            cur[1].append(line[1:])
        elif line.startswith("+"):
            cur[3].append(line[1:])
    return hunks


def changed_files(repo, base, head, renames=False):
    """[(status, path, old_path, old_mode, new_mode, binary)]."""
    raw = git(repo, "diff", "--raw", "-z", "--no-abbrev", "--ignore-submodules=none",
              "-M" if renames else "--no-renames", base, head, text=False)
    try:
        raw = raw.decode("utf-8")
    except UnicodeDecodeError:
        raise Blocked("a changed path is not UTF-8. Rename it, then run the command again")
    parts = raw.split("\0")
    files = []
    i = 0
    while i < len(parts) and parts[i]:
        meta = parts[i].lstrip(":").split()
        status = meta[4][0]
        if status in "RC":
            old_path, path = parts[i + 1], parts[i + 2]
            i += 3
        else:
            old_path = path = parts[i + 1]
            i += 2
        files.append([status, path, old_path, meta[0], meta[1], False])
    num = git(repo, "diff", "--numstat", "-z", "--no-textconv", "--no-renames", "--ignore-submodules=none",
              base, head)
    binary = set()
    for rec in num.split("\0"):
        if rec.startswith("-\t-\t"):
            binary.add(rec[4:])
    for f in files:
        f[5] = f[1] in binary
    return [tuple(f) for f in files]


def blob(repo, rev, path):
    return git(repo, "show", f"{rev}:{path}", text=False)


def comment_lines(lines, kind, name=""):
    """[(line_no, said)] for every line that holds a comment, also one with code after it.
    said is the line's comment text alone, so a change to the code around it does not change it."""
    return [(no, " ".join(frags)) for no, (_, _, frags) in enumerate(line_info(lines, kind, name), 1) if frags]


def text_at(repo, rev, path):
    try:
        return blob(repo, rev, path).decode("utf-8", "replace")
    except Blocked:
        return None


def prefetch(repo, pairs):
    """Read every TypeScript file of [(rev, path)] in one node process."""
    items = []
    for rev, path in pairs:
        if kind_of(path) == "ts":
            text = text_at(repo, rev, path)
            if text is not None and "\0" not in text[:8000]:
                items.append((path, text))
    ts_spans(items)


def added_comments(repo, base, head, keys=False):
    """[(path, new_line_no, text)] for comment lines head adds against merge-base(base, head).
    A comment counts once for each copy: head lists a comment when it holds more copies of it than the
    base held. The copies listed are, first, those a diff hunk adds without removing the same comment;
    then other lines in the diff; then any other line whose text became a comment (a string or block
    comment that opens or closes elsewhere). With keys, each row also carries [(place, comment)] for the
    comments listed on that line."""
    mb = git(repo, "merge-base", base, head).strip()
    regular = ("100644", "100755")
    files = [f for f in changed_files(repo, mb, head, renames=True)
             if f[0] != "D" and kind_of(f[1]) is not None and not f[5] and f[4] in regular]
    prefetch(repo, [(head, f[1]) for f in files] + [(mb, f[2]) for f in files if f[0] != "A"])
    found = []
    for status, path, old_path, old_mode, _, _ in files:
        kind = kind_of(path)
        new_text = text_at(repo, head, path)
        if new_text is None:
            continue
        new_lines = new_text.split("\n")
        new_items = placed_items(new_lines, kind, path)
        same_type = kind_of(old_path) == kind
        old_text = text_at(repo, mb, old_path) if status != "A" and old_mode in regular and same_type else None
        old_items = placed_items(old_text.split("\n"), kind, old_path) if old_text is not None else []
        base_count = {}
        for items in old_items:
            for _, frag in items:
                base_count[frag] = base_count.get(frag, 0) + 1
        fresh, in_diff = set(), set()
        for old_start, old, new_start, new in diff_hunks(repo, mb, head, path, old_path if old_text is not None else None):
            in_diff.update(range(new_start, new_start + len(new)))
            gone = [it for k in range(len(old)) if 0 <= old_start - 1 + k < len(old_items) for it in old_items[old_start - 1 + k]]
            came = [(n, it) for n in range(new_start, new_start + len(new)) if n - 1 < len(new_items) for it in new_items[n - 1]]
            for exact in (True, False):
                for n, it in list(came):
                    match = next((g for g in gone if (g == it if exact else g[1] == it[1])), None)
                    if match is not None:
                        gone.remove(match)
                        came.remove((n, it))
            fresh.update((n, it) for n, it in came)
        copies = {}
        for n, items in enumerate(new_items, 1):
            for it in items:
                copies.setdefault(it[1], []).append((n, it))
        chosen = {}
        for frag, places in copies.items():
            extra = len(places) - base_count.get(frag, 0)
            if extra <= 0:
                continue
            ordered = ([p for p in places if p in fresh] + [p for p in places if p not in fresh and p[0] in in_diff]
                       + [p for p in places if p not in fresh and p[0] not in in_diff])
            for n, it in ordered[:extra]:
                chosen.setdefault(n, []).append(it)
        for no, items in sorted(chosen.items()):
            text = new_lines[no - 1][:-1] if new_lines[no - 1].endswith("\r") else new_lines[no - 1]
            found.append((path, no, text, items) if keys else (path, no, text))
    return found


def all_comments(repo, rev, paths):
    """[(path, line_no, text)] for every comment line in regular files at rev under paths."""
    for p in paths:
        try:
            git(repo, "cat-file", "-e", f"{rev}:{p.rstrip('/')}")
        except Blocked:
            raise Blocked(f"{p} does not exist at {rev}")
    listing = git(repo, "ls-tree", "-r", "-z", "--full-tree", rev, "--", *paths, text=False)
    found = []
    entries = [e.partition(b"\t") for e in listing.split(b"\0") if e]
    prefetch(repo, [(rev, raw.decode("utf-8", "surrogateescape")) for meta, _, raw in entries
                    if meta.split(b" ")[1:2] == [b"blob"] and meta.split(b" ")[0] in (b"100644", b"100755")])
    for meta, _, raw in sorted(entries, key=lambda e: e[2]):
        mode, kind_word = meta.split(b" ")[:2]
        path = raw.decode("utf-8", "surrogateescape")
        kind = kind_of(path)
        if kind_word != b"blob" or mode not in (b"100644", b"100755") or kind is None:
            continue
        if re.search(r"(^|/)migrations/", path):
            continue
        data = blob(repo, rev, path)
        if b"\0" in data[:8000]:
            continue
        lines = data.decode("utf-8", "replace").split("\n")
        found += [(path, no, lines[no - 1]) for no, _ in comment_lines(lines, kind, path)]
    return found


def ts_compare(repo, base, head, paths, typescript):
    """{path: None | reason} for TypeScript files, in one node process."""
    if not paths:
        return {}
    with tempfile.TemporaryDirectory(prefix="comment-only.") as d:
        jobs = []
        for k, path in enumerate(paths):
            a, b = os.path.join(d, f"{k}.a"), os.path.join(d, f"{k}.b")
            with open(a, "wb") as f:
                f.write(blob(repo, base, path))
            with open(b, "wb") as f:
                f.write(blob(repo, head, path))
            jobs.append([path, a, b])
        job_file = os.path.join(d, "jobs.json")
        with open(job_file, "w") as f:
            json.dump(jobs, f)
        try:
            done = subprocess.run(["node", "-e", TS_PROGRAM, typescript, job_file],
                                  capture_output=True, text=True, timeout=600)
        except (OSError, subprocess.SubprocessError) as e:
            raise Blocked(f"node could not run: {e}")
    if done.returncode != 0:
        raise Blocked(f"TypeScript check failed to run: {(done.stderr or done.stdout).strip()[:300]}")
    try:
        results = json.loads(done.stdout)
    except ValueError:
        raise Blocked(f"TypeScript check gave no result: {done.stdout[:200]}")
    missing = [p for p in paths if p not in results]
    if missing:
        raise Blocked(f"TypeScript check gave no result for {missing[0]}")
    unread = [p for p in paths if str(results[p]).startswith("OLD PARSE-ERROR")]
    if unread:
        raise Blocked(f"TypeScript cannot parse the base version of {unread[0]}: {results[unread[0]][16:]}")
    return {p: (None if results[p] == "EQUAL" else results[p]) for p in paths}


def strip_comments(text, line_spans, line_braces):
    cut = sorted(line_spans + line_braces)
    out, last = [], 0
    for s, e in cut:
        out.append(text[last:s])
        last = e
    out.append(text[last:])
    return re.sub(r"\s+", "", "".join(out))


def py_tokens(text):
    """Python's tokens without comments and blank-line ends, or None when the tokenizer cannot read the text.
    Each f-string or t-string also gives its exact source without comments, since an = field prints its
    own spaces."""
    import io
    import tokenize
    body = text[1:] if text.startswith("\ufeff") else text
    starts = [0]
    for line in body.split("\n"):
        starts.append(starts[-1] + len(line) + 1)
    at = lambda rc: starts[rc[0] - 1] + rc[1]
    opens = {getattr(tokenize, n) for n in ("FSTRING_START", "TSTRING_START") if hasattr(tokenize, n)}
    ends = {getattr(tokenize, n) for n in ("FSTRING_END", "TSTRING_END") if hasattr(tokenize, n)}
    out, depth, seg, cuts = [], 0, 0, []
    try:
        for t in tokenize.generate_tokens(io.StringIO(body, newline="\n").readline):
            if t.type in opens:
                if depth == 0:
                    seg, cuts = at(t.start), []
                depth += 1
            elif t.type == tokenize.COMMENT and depth:
                cuts.append((at(t.start), at(t.end)))
            elif t.type in ends and depth:
                depth -= 1
                if depth == 0:
                    src, last = [], seg
                    for a, b in cuts:
                        src.append(body[last:a])
                        last = b
                    src.append(body[last:at(t.end)])
                    out.append(("source", "".join(src)))
            if t.type not in (tokenize.COMMENT, tokenize.NL):
                out.append((t.type, t.string))
    except (tokenize.TokenError, SyntaxError, IndentationError, ValueError):
        return None
    return out


def py_encoding_problem(data):
    """Why Python would read these bytes other than as UTF-8 text, or None."""
    import codecs
    for line in data.split(b"\n")[:2]:
        m = CODING.match(line.decode("utf-8", "replace"))
        if m:
            try:
                name = codecs.lookup(m.group(1)).name
                same = data.decode(name) == data.decode("utf-8")
            except (LookupError, ValueError, UnicodeError):
                same = False
            return None if same else f"declares the source encoding {m.group(1)}, which Python reads other than as UTF-8"
        rest = line.lstrip(b"\xef\xbb\xbf \t\f\r")
        if rest and not rest.startswith(b"#"):
            break
    return None


def placed_comments(text, line_spans, line_braces):
    """[(code before it, comment)] for each comment on a line. Code is counted without spaces."""
    out, last, code = [], 0, 0
    for s, e in sorted(line_spans + line_braces):
        code += len(re.sub(r"\s+", "", text[last:s]))
        if (s, e) in line_spans:
            out.append((code, text[s:e].strip()))
        last = e
    return out


def cut_pattern(text, line_spans, line_braces):
    """A pattern for the line with any of its comments removed or kept, and only spaces or tabs next to
    them changed."""
    cuts = sorted(line_spans + line_braces)
    pieces, last = [], 0
    for s, e in cuts:
        pieces.append(text[last:s])
        last = e
    pieces.append(text[last:])
    rx = ""
    for k, piece in enumerate(pieces):
        core = piece.lstrip(" \t") if k else piece
        core = core.rstrip(" \t") if k < len(cuts) else core
        rx += ("[ \t]*+" if k else "") + re.escape(core)
        if k < len(cuts):
            rx += "[ \t]*+(" + re.escape(text[cuts[k][0]:cuts[k][1]]) + ")?"
    return re.compile(rx, re.S)


def kept_comments(match):
    """The comment texts a cut_pattern match kept, in order."""
    return [g.strip() for g in match.groups() if g is not None and g.strip() not in ("{", "}")]


def placed_items(lines, kind, name):
    """[[(code before it, comment)] per line]. Code is counted without spaces; it is None when the
    built-in scanner read the line."""
    joined = "\n".join(lines)
    spans = spans_for(kind, name, joined) if kind in ("ts", "py") else None
    if spans is None:
        return [[(None, f) for f in frags] for _, _, frags in line_info(lines, kind, name)]
    braces = JSX.get(span_key(kind, name, joined)) or [[] for _ in lines]
    return [placed_comments(t, spans[i], braces[i]) for i, t in enumerate(lines)]


def kept_in(new, old):
    """True when the comments of a new line are some of the old line's, in the same places and order."""
    k = 0
    for item in new:
        while k < len(old) and old[k] != item:
            k += 1
        if k == len(old):
            return False
        k += 1
    return True


def check_file_spans(repo, base, head, path, kind, reasons, removed_comments, old_text, new_text):
    """Proof for a file whose comments the language's own tools located: the file may only lose comments,
    the spaces around them and blank lines next to them. The token-level proof runs after this."""
    old_lines, new_lines = old_text.split("\n"), new_text.split("\n")
    old_spans, new_spans = spans_for(kind, path, old_text), spans_for(kind, path, new_text)
    none = [[] for _ in old_lines + new_lines]
    old_braces = JSX.get(span_key(kind, path, old_text)) or none
    new_braces = JSX.get(span_key(kind, path, new_text)) or none
    if len(new_lines) > len(old_lines):
        reasons.append(f"{path}: lines were added")
        return
    if kind == "py":
        for i, text in enumerate(old_lines):
            body = text[:-1] if text.endswith("\r") else text
            if old_spans[i] and OTHER_BREAKS.search(body):
                reasons.append(f"{path}:{i + 1}: a comment on a line that holds a line break other than LF")
    old_res = [strip_comments(t, old_spans[i], old_braces[i]) for i, t in enumerate(old_lines)]
    old_items = [placed_comments(t, old_spans[i], old_braces[i]) for i, t in enumerate(old_lines)]
    new_items = [placed_comments(t, new_spans[i], new_braces[i]) for i, t in enumerate(new_lines)]
    patterns = [cut_pattern(t, old_spans[i], old_braces[i]) for i, t in enumerate(old_lines)]
    whole = WHOLE.get(span_key(kind, path, old_text)) or [{} for _ in old_lines]
    def same(i, j):
        if new_lines[j] == old_lines[i]:
            return new_items[j] == old_items[i]
        m = patterns[i].fullmatch(new_lines[j])
        # A line that keeps all its comments must keep its spaces too.
        return (bool(m) and len(new_items[j]) < len(old_items[i]) and kept_comments(m) == [f for _, f in new_items[j]]
                and kept_in(new_items[j], old_items[i]))
    # Each new line is an old line minus comments, in order; an old line left out holds only comments.
    pairs, i = [], 0
    for j in range(len(new_lines)):
        while i < len(old_lines) and not same(i, j) and not old_res[i]:
            i += 1
        if i >= len(old_lines) or not same(i, j):
            reasons.append(f"{path}: the lines are not the old lines minus comments, or a comment moved")
            return
        pairs.append((i, j))
        i += 1
    if any(old_res[k] for k in range(i, len(old_lines))):
        reasons.append(f"{path}: the lines are not the old lines minus comments")
        return
    kept = dict(pairs)
    metadata, inside = set(), None
    for k, text in enumerate(old_lines):
        if kind == "py" and inside is None and PEP723.match(text):
            inside = k
        elif inside is not None and re.match(r"^# ///[ \t]*$", text):
            metadata.update(range(inside, k + 1))
            inside = None
    def full(m, s, e, item):
        return whole[m].get((s, e), item[1])
    for k in range(len(old_lines)):
        left = list(new_items[kept[k]]) if k in kept else []
        gone = False
        for (s, e), item in zip(old_spans[k], old_items[k]):
            if item in left:
                left.remove(item)
            else:
                gone = True
                removed_comments.append((path, item[1], k + 1, full(k, s, e, item), item[0]))
                if k in metadata:
                    reasons.append(f"{path}:{k + 1}: a tool directive or licence line was removed: {item[1][:80]}")
        if not gone or old_res[k] or (k in kept and new_items[kept[k]]):
            continue
        # A comment line that goes changes which line a directive above it reaches.
        m = k - 1
        while m >= 0 and not old_res[m]:
            if any(is_directive(item[1], full(m, s, e, item), path) and NEXT_LINE.search(full(m, s, e, item))
                   for (s, e), item in zip(old_spans[m], old_items[m])):
                reasons.append(f"{path}:{k + 1}: the cut changes which line the directive above it applies to")
                break
            m -= 1
    for old_start, old, _, new in diff_hunks(repo, base, head, path):
        if old and not any(old_spans[old_start - 1 + k] for k in range(len(old))):
            if all(not t.strip() for t in old):
                reasons.append(f"{path}:{old_start}: blank lines removed with no comment next to them")
    if kind == "py":
        if [l for l in old_lines[:2] if CODING.match(l)] != [l for l in new_lines[:2] if CODING.match(l)]:
            reasons.append(f"{path}: the cut changes which line declares the source encoding")
        if old_lines[:1] and old_lines[0].startswith("#!") and new_lines[:1] != old_lines[:1]:
            reasons.append(f"{path}: the cut removes or moves the #! line")
        ta, tb = py_tokens(old_text), py_tokens(new_text)
        if ta is None or tb is None:
            reasons.append(f"{path}: Python's tokenizer cannot read the file")
        elif ta != tb:
            reasons.append(f"{path}: code differs with comments removed")


def check_file(repo, base, head, path, kind, reasons, removed_comments):
    old_text, new_text = (blob(repo, rev, path).decode("utf-8", "replace") for rev in (base, head))
    if kind == "py":
        for rev in (base, head):
            why = py_encoding_problem(blob(repo, rev, path))
            if why:
                reasons.append(f"{path}: {why}")
                return
    if kind == "py" and any(re.search(r"\r(?!\n)", t) for t in (old_text, new_text)):
        reasons.append(f"{path}: a carriage return that does not end a line; Python reads it as a line break")
        return
    if kind not in ("ts", "py"):
        reasons.append(f"{path}: the check reads only TypeScript, JavaScript and Python files. Cut this file by hand")
        return
    if spans_for(kind, path, old_text) is None or spans_for(kind, path, new_text) is None:
        if kind == "ts":
            raise Blocked(f"TypeScript could not locate the comments of {path}: no TypeScript package")
        reasons.append(f"{path}: Python's tokenizer cannot read the file, so the check cannot read the cut")
        return
    check_file_spans(repo, base, head, path, kind, reasons, removed_comments, old_text, new_text)


def clean_paths(paths):
    """Repository-relative folders, so ./src, src/ and src match. "." means the whole tree."""
    out = []
    for p in paths:
        if not p.strip():
            raise Blocked("an empty --path. Name a folder, or . for the whole tree")
        n = posixpath.normpath(p.replace(os.sep, "/"))
        if posixpath.isabs(n) or n == ".." or n.startswith("../"):
            raise Blocked(f"{p} is not a path inside the repository")
        out.append(n)
    return [] if "." in out else out


def under(path, roots):
    return any(path == r.rstrip("/") or path.startswith(r.rstrip("/") + "/") for r in roots)


def words(text):
    """The words and signs of comment text, without comment markers or spaces, as one searchable string."""
    return "\0" + "\0".join(re.findall(r"\w+|[^\w\s/*#]", text)) + "\0"


def found_in(text, hay):
    w = words(text)
    return w != "\0\0" and any(w in h for h in hay)


def base_comment_words(repo, added_from, added_to):
    """words() of all comments, per file, in the base version of each file the pull request changed.
    A comment the pull request moved, re-wrapped or re-spaced keeps its words."""
    mb = git(repo, "merge-base", added_from, added_to).strip()
    files = [f for f in changed_files(repo, mb, added_to, renames=True)
             if f[0] != "A" and f[3] in ("100644", "100755") and kind_of(f[2]) is not None]
    prefetch(repo, [(mb, f[2]) for f in files])
    hay = []
    for _, _, old_path, _, _, _ in files:
        text = text_at(repo, mb, old_path)
        if text is None or "\0" in text[:8000]:
            continue
        items = placed_items(text.split("\n"), kind_of(old_path), old_path)
        hay.append(words(" ".join(frag for line in items for _, frag in line)))
    return hay


def check(repo, base, head, typescript, scope, paths=(), scope_rev=None, base_words=None):
    reasons = []
    removed_comments = []
    files = changed_files(repo, base, head)
    if not files:
        return ["no change between base and head"], []
    ts_paths = []
    prefetch(repo, [(rev, f[1]) for f in files if f[0] == "M" for rev in (base, head)])
    for status, path, _, old_mode, new_mode, binary in files:
        if paths and not under(path, paths):
            reasons.append(f"{path}: outside the paths given")
            continue
        if status != "M":
            reasons.append(f"{path}: status {status}. Only changed files are allowed")
            continue
        if old_mode != new_mode:
            reasons.append(f"{path}: mode changed from {old_mode} to {new_mode}")
            continue
        if new_mode not in ("100644", "100755"):
            reasons.append(f"{path}: not a regular file (mode {new_mode})")
            continue
        if binary:
            reasons.append(f"{path}: binary file or a file git does not diff as text")
            continue
        if re.search(r"(^|/)migrations/", path):
            reasons.append(f"{path}: migration files are never changed")
            continue
        kind = kind_of(path)
        if kind is None:
            reasons.append(f"{path}: no comment rule for this file type")
            continue
        try:
            for rev in (base, head):
                blob(repo, rev, path).decode("utf-8")
        except UnicodeDecodeError:
            reasons.append(f"{path}: not UTF-8 text. The check cannot compare it")
            continue
        if kind == "ts":
            # A script reads <!-- and a --> that starts a line or follows a block comment as a line comment,
            # which TypeScript does not. Then TypeScript and the engine disagree on where comments are.
            for rev in (base, head):
                text = blob(repo, rev, path).decode("utf-8")
                if "<!--" in text or re.search(r"(?m)^[ \t]*(/\*.*?\*/[ \t]*)*-->|\*/[ \t]*-->", text):
                    reasons.append(f"{path}: the file holds <!-- or -->, which a script reads as a comment. Cut it by hand")
                    break
            if any(r.startswith(path + ":") for r in reasons):
                continue
        check_file(repo, base, head, path, kind, reasons, removed_comments)
        if kind == "ts" and not any(r.startswith(path + ":") for r in reasons):
            ts_paths.append(path)
    for path, why in ts_compare(repo, base, head, ts_paths, typescript).items():
        if why:
            reasons.append(f"{path}: code differs with comments removed: {why}")
    for path, text, _, full, _ in removed_comments:
        if path.lower().endswith(JS_EXT) and full.strip().startswith("/**") and (
                re.search(r"@\w", full) or re.search(r"/\*\*(?:(?!\*/).)*@\w", blob(repo, base, path).decode("utf-8"), re.S)):
            # In JavaScript the type checker reads the tags of the last JSDoc block before a declaration.
            reasons.append(f"{path}: a JSDoc comment was removed from a JavaScript file: {text.strip()[:80]}")
        elif is_directive(text, full, path):
            reasons.append(f"{path}: a tool directive or licence line was removed: {text.strip()[:80]}")
    if scope is not None:
        same_tree = scope_rev is not None and git(repo, "rev-parse", f"{base}^{{tree}}").strip() == scope_rev
        allowed = {}
        for path, no, _, items in scope:
            allowed.setdefault(path, []).extend((no, off, frag) for off, frag in items)
        for path, text, no, _, off in removed_comments:
            pool = allowed.get(path, [])
            piece = text.strip()
            if found_in(piece, base_words or []):
                reasons.append(f"{path}:{no}: removed comment is not one the pull request added: {piece[:80]} "
                               "(a base comment has these words, so the check cannot tell the copies apart. Keep it)")
                continue
            hit = next((x for x in pool if x[2] == piece and (not same_tree or (
                x[0] == no and (x[1] is None or off is None or x[1] == off)))), None)
            if hit is None:
                reasons.append(f"{path}:{no}: removed comment is not one the pull request added: {piece[:80]}")
            else:
                pool.remove(hit)
    return reasons, removed_comments


def main(argv=None):
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="mode", required=True)
    a = sub.add_parser("added")
    a.add_argument("--repo", required=True)
    a.add_argument("--base", required=True)
    a.add_argument("--head", required=True)
    a.add_argument("--json", action="store_true")
    a.add_argument("--typescript", help="folder of the typescript package; default: <repo>/node_modules/typescript")
    s = sub.add_parser("list")
    s.add_argument("--repo", required=True)
    s.add_argument("--rev", required=True)
    s.add_argument("--path", action="append", default=[])
    s.add_argument("--json", action="store_true")
    s.add_argument("--typescript", help="folder of the typescript package; default: <repo>/node_modules/typescript")
    c = sub.add_parser("check")
    c.add_argument("--repo", required=True)
    c.add_argument("--base", required=True)
    c.add_argument("--head", required=True)
    c.add_argument("--added-from")
    c.add_argument("--added-to")
    c.add_argument("--path", action="append", default=[], help="fail any changed file outside these paths")
    c.add_argument("--typescript", help="folder of the typescript package; default: <repo>/node_modules/typescript")
    args = ap.parse_args(argv)
    try:
        return run(args)
    except Blocked as e:
        print(f"BLOCKED: {e}")
    except BrokenPipeError:
        raise
    except Exception as e:
        print(f"BLOCKED: {type(e).__name__}: {e}")
    return BLOCKED


def run(args):
    global TYPESCRIPT
    # Paths are read from the top of the work tree, also when --repo names a folder inside it.
    for name in ("base", "head", "rev", "added_from", "added_to"):
        value = getattr(args, name, None)
        if value is not None and (not value.strip() or value.startswith("-")):
            raise Blocked(f"--{name.replace('_', '-')} {value!r} is not a revision")
    found = subprocess.run(["git", "-C", args.repo, "rev-parse", "--show-toplevel"], capture_output=True)
    if found.returncode != 0:
        raise Blocked(f"{args.repo} is not inside a git work tree: {found.stderr.decode('utf-8', 'replace').strip()}")
    args.repo = os.fsdecode(found.stdout[:-1] if found.stdout.endswith(b"\n") else found.stdout)
    ts_dir = os.path.abspath(args.typescript or os.path.join(args.repo, "node_modules", "typescript"))
    TYPESCRIPT = ts_dir if os.path.isfile(os.path.join(ts_dir, "package.json")) else None
    SPANS.clear()
    if TYPESCRIPT is None and args.mode in ("added", "list"):
        print("note: no TypeScript package found; TypeScript files are read by the built-in scanner", file=sys.stderr)
    if args.mode in ("added", "list"):
        if args.mode == "added":
            rows = added_comments(args.repo, args.base, args.head)
        else:
            rows = all_comments(args.repo, args.rev, clean_paths(args.path))
        if args.json:
            print(json.dumps([{"path": p, "line": n, "text": t} for p, n, t in rows], indent=1))
        else:
            for p, n, t in rows:
                print(f"{p}:{n}: {t.strip()}")
            print(f"{len(rows)} {'added ' if args.mode == 'added' else ''}comment lines")
        return PASS
    if bool(args.added_from) != bool(args.added_to):
        raise Blocked("give both --added-from and --added-to, or neither")
    scope = added_comments(args.repo, args.added_from, args.added_to, keys=True) if args.added_from else None
    needs_ts = any(kind_of(f[1]) == "ts" for f in changed_files(args.repo, args.base, args.head))
    if needs_ts and not os.path.isfile(os.path.join(ts_dir, "package.json")):
        raise Blocked(f"TypeScript not found at {ts_dir}. Pass --typescript")
    scope_rev = git(args.repo, "rev-parse", f"{args.added_to}^{{tree}}").strip() if args.added_from else None
    hay = base_comment_words(args.repo, args.added_from, args.added_to) if args.added_from else None
    reasons, removed = check(args.repo, args.base, args.head, ts_dir, scope, clean_paths(args.path), scope_rev, hay)
    if reasons:
        for r in reasons:
            print(f"FAIL: {r}")
        print(f"FAIL: {len(reasons)} problems")
        return FAIL
    # The rules above do not cover every way a cut can change what a tool reads, so a clean run is no proof.
    for path, text, no, _, _ in removed:
        print(f"REVIEW: {path}:{no} (base line): {text.strip()}")
    print(f"REVIEW: {len(removed)} comment lines removed and no known problem found. "
          "The check cannot prove the cut. A person must read the cut diff before it is pushed")
    return REVIEW


if __name__ == "__main__":
    try:
        code = main()
        sys.stdout.flush()
    except BrokenPipeError:
        os.dup2(os.open(os.devnull, os.O_WRONLY), sys.stdout.fileno())
        code = BLOCKED
    sys.exit(code)
