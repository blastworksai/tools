#!/usr/bin/env python3
"""Provider parity sweep (SKILLS-362 task 4.1).

Every table that names a provider must hold every provider SPAWN and USAGE support, or carry an
explicit, reasoned exception in EXCEPTIONS below. Each table is checked on its own. No silent skips:
  * a table whose parser finds zero keys fails (a broken parser must not pass as "nothing missing");
  * a provider missing from a table without an EXCEPTIONS entry fails;
  * an EXCEPTIONS entry for a provider the table now holds fails (a stale exception);
  * a key the table holds that is neither a provider nor a known alias fails.

Python 3, standard library only. Exit 0 when every table passes, 1 otherwise.
Usage: python3 provider_parity_test.py
"""
import ast
import re
import sys
from pathlib import Path

TERN = Path(__file__).resolve().parents[2]  # .../plugins/tern
SPAWN = TERN / "SPAWN"
USAGE = TERN / "USAGE"

# The provider set the tables agree on today. A new provider is added here on purpose, so a table that
# gains one without the others fails loudly instead of drifting.
PROVIDERS = ("claude", "codex", "kimi", "grok", "agy", "muse", "omp", "opencode")
# Names USAGE and the family table use for the same provider.
ALIASES = {"openai": "codex", "antigravity": "agy", "anthropic": "claude"}

OMP_USAGE = "OMP has no quota source; USAGE shows it only from the SPAWN roster"
OMP_FAMILY = "OMP's service family is read from its own config, never a fixed vendor"
NO_LISTER = {
    "claude": "claude lists models only inside a session; no headless listing command",
    "codex": "codex has no list subcommand",
    "kimi": "kimi has no model-list command (`provider list` shows counts only)",
    "muse": "muse has no model-list command (`model-profile` needs an id)",
}
NO_COMMAND = "USAGE reads this provider from a login file or an HTTP endpoint, not a CLI command"

# (table name, provider) -> one-line reason. Anything not listed here must be present.
EXCEPTIONS = {("spawn/selectors.luau LISTERS", p): r for p, r in NO_LISTER.items()}
EXCEPTIONS.update({
    ("spawn/config.luau PROVIDER_FAMILIES", "omp"): OMP_FAMILY,
    ("spawn/structuredquestions.sh pfam()", "omp"): OMP_FAMILY + " (falls through to the empty default)",
    ("spawn/structuredquestions.sh pname()", "omp"): "OMP is the function's fall-through default",
})
for _p in ("codex", "kimi", "grok", "agy"):
    EXCEPTIONS[("usage/provider_metadata.py COMMANDS", _p)] = NO_COMMAND
EXCEPTIONS[("usage/provider_metadata.py COMMANDS", "omp")] = OMP_USAGE
for _t in (
    "usage/provider_metadata.py KINDS",
    "usage/provider_metadata.py PROVIDERS",
    "usage/provider_metadata.py PROFILE_SELECTORS",
    "usage/metadata_runner.luau ALLOWED",
    "usage/host.luau PROVIDER_LABELS",
    "usage/window.luau PROVIDER_LABELS",
    "usage/presentation.luau PROVIDER_ORDER",
    "usage/usage_service/profiles.py KINDS",
):
    EXCEPTIONS[(_t, "omp")] = OMP_USAGE
# usage/presentation.luau icons and usage/usage_service/spawn_roster.py PROVIDERS hold omp; no exception.


# ---------------------------------------------------------------- parsing helpers
def read(path: Path) -> str:
    return path.read_text(encoding="utf-8")


def blank_luau(text: str) -> str:
    """Blank string contents and `--` comments (keeping length), so brace scanning is safe."""
    out, i, n = [], 0, len(text)
    while i < n:
        c = text[i]
        if c == "-" and text.startswith("--", i):
            j = text.find("\n", i)
            j = n if j < 0 else j
            out.append(" " * (j - i))
            i = j
        elif c in "\"'":
            j = i + 1
            while j < n and text[j] != c and text[j] != "\n":
                j += 2 if text[j] == "\\" else 1
            out.append(c + " " * max(j - i - 1, 0) + (c if j < n and text[j] == c else ""))
            i = j + 1
        else:
            out.append(c)
            i += 1
    return "".join(out)


def luau_table_keys(text: str, header: str) -> list:
    """Depth-1 `key =` names of the `{ ... }` table that follows the first match of `header`."""
    blanked = blank_luau(text)
    m = re.search(header + r"[^{=]*(?::[^=]*)?=\s*\{", blanked)
    if not m:
        return []
    depth, body = 0, []
    for ch in blanked[m.end() - 1:]:
        if ch in "{(":
            depth += 1
            if depth == 1:
                continue
        elif ch in "})":
            depth -= 1
            if depth == 0:
                break
        body.append(ch if depth == 1 else " ")
    return re.findall(r"(?<![\w.])([A-Za-z_]\w*)\s*=(?!=)", "".join(body))


def py_assign(path: Path, name: str):
    tree = ast.parse(read(path))
    for node in ast.walk(tree):
        if isinstance(node, ast.Assign) and any(isinstance(t, ast.Name) and t.id == name for t in node.targets):
            return node.value
    return None


def py_strings(node) -> list:
    return [n.value for n in ast.walk(node) if isinstance(n, ast.Constant) and isinstance(n.value, str)]


def py_dict_keys(path: Path, name: str) -> list:
    node = py_assign(path, name)
    if isinstance(node, ast.Dict):
        return [k.value for k in node.keys if isinstance(k, ast.Constant)]
    return []


def py_set_items(path: Path, name: str) -> list:
    node = py_assign(path, name)
    return py_strings(node) if node is not None else []


def py_command_heads(path: Path, name: str) -> list:
    node = py_assign(path, name)
    heads = []
    if node is not None:
        for t in ast.walk(node):
            if isinstance(t, ast.Tuple) and t.elts and isinstance(t.elts[0], ast.Constant):
                heads.append(t.elts[0].value)
    return heads


def sh_function_body(text: str, header: str) -> str:
    m = re.search(header, text)
    if not m:
        return ""
    end = text.find("\n}", m.end())
    return text[m.end(): end if end > 0 else len(text)]


def awk_if_names(body: str) -> list:
    return re.findall(r'p == "(\w+)"', body)


def split_alt(text: str) -> list:
    return [x for x in re.split(r"[|\s,]+", text) if x]


# ---------------------------------------------------------------- the tables
def tables() -> list:
    sel = read(SPAWN / "selectors.luau")
    win = read(SPAWN / "window.luau")
    ico = read(SPAWN / "provider_icons.luau")
    cfg = read(SPAWN / "config.luau")
    sh = read(SPAWN / "structuredquestions.sh")
    ps = read(SPAWN / "structuredquestions.ps1")
    mr = read(USAGE / "metadata_runner.luau")
    uh = read(USAGE / "host.luau")
    uw = read(USAGE / "window.luau")
    up = read(USAGE / "presentation.luau")
    pm = USAGE / "provider_metadata.py"

    def first(rx, text, group=1):
        m = re.search(rx, text, re.S)
        return m.group(group) if m else ""

    t = []
    add = lambda name, found: t.append((name, list(found)))
    # SPAWN
    add("spawn/selectors.luau CLIS", luau_table_keys(sel, r"local CLIS"))
    add("spawn/selectors.luau HELP", luau_table_keys(sel, r"local HELP"))
    add("spawn/selectors.luau LISTERS", luau_table_keys(sel, r"local LISTERS"))
    add("spawn/window.luau COLORS", luau_table_keys(win, r"local COLORS"))
    add("spawn/provider_icons.luau ICONS", luau_table_keys(ico, r"M\.ICONS"))
    add("spawn/config.luau PROVIDER_FAMILIES", luau_table_keys(cfg, r"local PROVIDER_FAMILIES"))
    add("spawn/config.luau ADD_PROVIDERS", luau_table_keys(cfg, r"Config\.ADD_PROVIDERS"))
    add("spawn/structuredquestions.sh providers=", split_alt(first(r'(?m)^providers="([^"]*)"', sh)))
    add("spawn/structuredquestions.sh ARGV[1] check", split_alt(first(r"ARGV\[1\] !~ /\^\(([^)]*)\)\$/", sh)))
    add("spawn/structuredquestions.sh cli check", split_alt(first(r"\(cli !~ /\^\(([^)]*)\)\$/", sh)))
    add("spawn/structuredquestions.sh case $c", split_alt(first(r"case \$c in ([\w|]+)\) ;;", sh)))
    add("spawn/structuredquestions.sh plist split", split_alt(first(r'np = split\("([^"]+)", plist', sh)))
    add("spawn/structuredquestions.sh yolo_flag()", [x for a in re.findall(r"(?m)^\t([\w|]+)\) echo ", sh_function_body(sh, r"yolo_flag\(\) \{")) for x in a.split("|")])
    add("spawn/structuredquestions.sh awk yolo[]", re.findall(r'yolo\[\\"(\w+)\\"\]\s*=', sh))
    add("spawn/structuredquestions.sh awk ydesc[]", re.findall(r'ydesc\[\\"(\w+)\\"\]\s*=', sh))
    add("spawn/structuredquestions.sh pname()", awk_if_names(sh_function_body(sh, r"function pname\(p\) \{")))
    add("spawn/structuredquestions.sh pfam()", awk_if_names(sh_function_body(sh, r"function pfam\(p\) \{")))
    add("spawn/structuredquestions.ps1 $clis", re.findall(r"'(\w+)'", first(r"\$clis = @\(([^)]*)\)", ps)))
    add("spawn/structuredquestions.ps1 $pname", re.findall(r"(\w+) = '", first(r"\$pname = @\{(.*?)\}", ps)))
    add("spawn/structuredquestions.ps1 $pfam", re.findall(r"(\w+) = '", first(r"\$pfam = @\{(.*?)\}", ps)))
    add("spawn/structuredquestions.ps1 $yolo", re.findall(r"(?m)^  (\w+) = @\(", first(r"\$yolo = @\{(.*?)\n\}", ps)))
    rx = re.findall(r"-cnotmatch '\^\(([^)]*)\)\$'", ps)
    add("spawn/structuredquestions.ps1 $Rest[1] check", split_alt(rx[0]) if len(rx) > 0 else [])
    add("spawn/structuredquestions.ps1 $cli check", split_alt(rx[1]) if len(rx) > 1 else [])
    # USAGE
    add("usage/provider_metadata.py KINDS", py_set_items(pm, "KINDS"))
    add("usage/provider_metadata.py PROVIDERS", py_set_items(pm, "PROVIDERS"))
    add("usage/provider_metadata.py COMMANDS", py_command_heads(pm, "COMMANDS"))
    add("usage/provider_metadata.py PROFILE_SELECTORS", py_dict_keys(pm, "PROFILE_SELECTORS"))
    add("usage/metadata_runner.luau ALLOWED", luau_table_keys(mr, r"local ALLOWED"))
    add("usage/host.luau PROVIDER_LABELS", luau_table_keys(uh, r"local PROVIDER_LABELS"))
    add("usage/window.luau PROVIDER_LABELS", luau_table_keys(uw, r"local PROVIDER_LABELS"))
    add("usage/presentation.luau PROVIDER_ORDER", luau_table_keys(up, r"local PROVIDER_ORDER"))
    add("usage/presentation.luau icons", luau_table_keys(up, r"presentation\.icons"))
    add("usage/usage_service/profiles.py KINDS", py_dict_keys(USAGE / "usage_service" / "profiles.py", "KINDS"))
    add("usage/usage_service/spawn_roster.py PROVIDERS", py_dict_keys(USAGE / "usage_service" / "spawn_roster.py", "PROVIDERS"))
    return t


def main() -> int:
    failures, union = [], set()
    all_tables = tables()
    for name, raw in all_tables:
        if not raw:
            failures.append(f"{name}: parser found zero keys (table moved, renamed or parser broken)")
            print(f"FAIL {name}: found none")
            continue
        found, unknown = set(), []
        for key in raw:
            norm = ALIASES.get(key, key)
            if norm in PROVIDERS:
                found.add(norm)
            else:
                unknown.append(key)
        union |= found
        missing = [p for p in PROVIDERS if p not in found]
        excused = [p for p in missing if (name, p) in EXCEPTIONS]
        bad = [p for p in missing if (name, p) not in EXCEPTIONS]
        stale = [p for p in PROVIDERS if p in found and (name, p) in EXCEPTIONS]
        line = f"{'FAIL' if bad or unknown or stale else 'ok  '} {name}: found {','.join(p for p in PROVIDERS if p in found)}"
        line += f" | missing {','.join(bad) or '-'}"
        if excused:
            line += f" | excepted {','.join(excused)}"
        print(line)
        failures += [f"{name}: provider '{p}' is missing" for p in bad]
        failures += [f"{name}: key '{k}' is not a known provider or alias" for k in unknown]
        failures += [f"{name}: stale exception for '{p}' (the table now holds it)" for p in stale]
    names = {n for n, _ in all_tables}
    for table, _prov in sorted(EXCEPTIONS):
        if table not in names:
            failures.append(f"exception names no table: {table}")
    if union != set(PROVIDERS):
        failures.append(f"provider union {sorted(union)} differs from PROVIDERS {sorted(PROVIDERS)}")
    print()
    for (table, prov), reason in sorted(EXCEPTIONS.items()):
        print(f"exception: {table} / {prov}: {reason}")
    if failures:
        print("\nPROVIDER PARITY FAILED")
        for f in failures:
            print(" -", f)
        return 1
    print("\nPROVIDER PARITY OK")
    return 0


if __name__ == "__main__":
    sys.exit(main())
