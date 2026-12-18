#!/usr/bin/env python3
"""Check the exit lifecycle table against the executable and the fixture suite.

`docs/ARCHITECTURE.md` lists every gate in `execute_exit` in execution order,
with its error, whether an asset has moved before it, and which host test covers
it. This check fails when the code, the document or the claimed coverage drift
apart: gate order and error names come from `guard/src/lib.rs`, error names must
exist in `guard/src/types.rs`, and a claimed test must exist and actually assert
what the table says it asserts.
"""
from pathlib import Path
import re
import sys

ROOT = Path(__file__).resolve().parents[1]
LIB = ROOT / "guard/src/lib.rs"
TYPES = ROOT / "guard/src/types.rs"
TESTS = ROOT / "fixtures/src/tests.rs"
DOC = ROOT / "docs/ARCHITECTURE.md"
COVERAGE = {"exact error", "rejection only", "success path", "no dedicated host test"}


def check(condition, message):
    if not condition:
        raise ValueError(message)


def execute_body(source):
    start = source.index("pub fn execute_exit")
    opening = source.index("{", start)
    depth = 0
    for index in range(opening, len(source)):
        if source[index] == "{":
            depth += 1
        elif source[index] == "}":
            depth -= 1
            if depth == 0:
                return source[opening:index]
    raise ValueError("Unbalanced execute_exit body")


def gate_errors(body):
    """Error variant of every `ensure(...)` call in the body, in order."""
    errors = []
    for match in re.finditer(r"ensure\(", body):
        depth, position, start = 1, match.end(), match.end()
        while depth:
            if body[position] == "(":
                depth += 1
            elif body[position] == ")":
                depth -= 1
            position += 1
        names = re.findall(r"Error::(\w+)", body[start:position])
        check(names, f"ensure call without an Error near offset {start}")
        errors.append(names[-1])
    return errors


def error_codes(types_source):
    match = re.search(r"enum Error \{(.*?)\n\}", types_source, re.S)
    check(match, "Error enum not found")
    return set(re.findall(r"(\w+)\s*=\s*\d+", match.group(1)))


def table_rows(doc):
    rows = []
    for line in doc.splitlines():
        cells = [cell.strip() for cell in line.strip().strip("|").split("|")]
        if len(cells) == 7 and re.fullmatch(r"\d+", cells[0]):
            number, phase, gate, error, moved, coverage, test = cells
            rows.append(
                {
                    "number": int(number),
                    "phase": int(phase),
                    "gate": gate,
                    "error": re.fullmatch(r"`(\w+)`", error).group(1) if re.fullmatch(r"`(\w+)`", error) else error,
                    "moved": moved.split(",")[0].strip(),
                    "coverage": coverage,
                    "test": test.strip("`"),
                }
            )
    check(rows, "No lifecycle rows found in docs/ARCHITECTURE.md")
    return rows


def test_bodies(source):
    bodies = {}
    for match in re.finditer(r"fn (\w+)\(", source):
        opening = source.index("{", match.end())
        depth = 0
        for index in range(opening, len(source)):
            if source[index] == "{":
                depth += 1
            elif source[index] == "}":
                depth -= 1
                if depth == 0:
                    bodies[match.group(1)] = source[opening:index]
                    break
    return bodies


def check_coverage(rows, bodies):
    for row in rows:
        check(row["coverage"] in COVERAGE, f"row {row['number']}: unknown coverage {row['coverage']!r}")
        if row["coverage"] == "no dedicated host test":
            check(row["test"] == "none", f"row {row['number']}: coverage says no test but names {row['test']}")
            continue
        check(row["test"] in bodies, f"row {row['number']}: test {row['test']} does not exist")
        body = bodies[row["test"]]
        asserts_error = bool(re.search(rf"Error::{row['error']}\s+as\s+u32", body))
        rejects = "is_err()" in body
        succeeds = ".execute_exit(" in body.replace("try_execute_exit(", "")
        if row["coverage"] == "exact error":
            check(asserts_error, f"row {row['number']}: {row['test']} does not assert {row['error']}")
        elif row["coverage"] == "rejection only":
            check(rejects and not asserts_error, f"row {row['number']}: {row['test']} is not a bare rejection of {row['error']}")
        else:
            check(succeeds, f"row {row['number']}: {row['test']} has no successful execution")


def check_dependency_order(lib, body):
    """Require the pre- and post-execution dependency checks at their ordered points."""
    for name in ("pre_execution_dependencies", "post_execution_dependencies"):
        check(
            re.search(
                rf"fn {name}\(env: &Env, p: &RouteProfile\) \{{\s*check_dependencies\(env, p\);\s*\}}",
                lib,
            ),
            f"{name} must call check_dependencies",
        )
    pre = [m.start() for m in re.finditer(r"\bpre_execution_dependencies\(", body)]
    post = [m.start() for m in re.finditer(r"\bpost_execution_dependencies\(", body)]
    check(len(pre) == 1 and len(post) == 1, "execute_exit must call each dependency check once")
    require_auth = body.find("intent.owner.require_auth();")
    marker = body.find("env.storage().temporary().set(&key, &true);")
    share_transfer = body.find("shares.transfer(&intent.owner, &me, &intent.shares);")
    settlement_transfer = body.find(
        "token::Client::new(&env, &p.settlement).transfer(&me, &intent.owner, &received);"
    )
    receipt = body.find("let receipt = ExitReceipt")
    check(
        -1 not in (require_auth, marker, share_transfer, settlement_transfer, receipt),
        "execute_exit dependency ordering anchors not found",
    )
    check(
        require_auth < pre[0] < marker < share_transfer,
        "pre_execution_dependencies must run after auth and before the marker or share transfer",
    )
    check(
        settlement_transfer < post[0] < receipt,
        "post_execution_dependencies must run after the settlement transfer and before the receipt",
    )


def main():
    lib = LIB.read_text()
    body = execute_body(lib)
    codes = error_codes(TYPES.read_text())
    rows = table_rows(DOC.read_text())
    errors = gate_errors(body)
    check(
        [row["error"] for row in rows] == errors,
        "documented gates differ from execute_exit order:\n  doc:  "
        + ", ".join(row["error"] for row in rows)
        + "\n  code: "
        + ", ".join(errors),
    )
    check([row["number"] for row in rows] == list(range(1, len(rows) + 1)), "gate numbering is not 1..n")
    phases = [row["phase"] for row in rows]
    check(phases == sorted(phases) and set(phases) <= {1, 2, 3, 4}, "phases are not non-decreasing within 1..4")
    for row in rows:
        check(row["error"] in codes, f"row {row['number']}: unknown error {row['error']}")
        check(row["moved"] in {"yes", "no"}, f"row {row['number']}: asset column must be yes or no")
        check((row["moved"] == "no") == (row["phase"] <= 2), f"row {row['number']}: assets move in phase 3 and 4 only")
    diagram = DOC.read_text().split("```mermaid", 1)[1].split("```", 1)[0]
    for name in set(row["error"] for row in rows):
        check(name in diagram, f"diagram does not mention {name}")
    check_dependency_order(lib, body)
    check_coverage(rows, test_bodies(TESTS.read_text()))
    uncovered = sum(1 for row in rows if row["coverage"] == "no dedicated host test")
    print(
        f"PASS: {len(rows)} gates match execute_exit order, {len(set(row['error'] for row in rows))} errors exist, "
        f"{len(rows) - uncovered} gates name a test that asserts what the table claims, {uncovered} declared uncovered, "
        "pre- and post-execution dependency checks are ordered"
    )


if __name__ == "__main__":
    try:
        main()
    except ValueError as error:
        sys.exit(f"FAIL: {error}")
