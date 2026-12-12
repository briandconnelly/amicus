# Review Fidelity and Delegation Recoverability Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development to implement this plan task-by-task.
> Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Resolve the five issues of GitHub milestone 8, "Review fidelity and delegation recoverability" (#682–#686), all found at `71fa2aa`.

**Architecture:** One draft pull request (`AGENTS.md` rule 7) from `feat/review-fidelity`, worked in `~/projects/amicus-wt-review-fidelity`, in two groups of commits.
Group R changes review gathering (`orchestration/gitdiff.py`, `orchestration/review.py`): R1 #685, R2 #682, R3 #684, in that order, because R2's root-commit path uses R1's empty-tree helper.
Group D changes delegate capture (`orchestration/worktree.py`, `isolation`, `run.py`, `finalize.py`): D1 #683, then D2 #686, because D2's bounded capture must carry D1's binary-omission facts.

**Tech Stack:** Python, `uv`, pytest, ruff, ty, import-linter, git ≥ 2.29 (SHA-256 repositories).

**Spec:** The "Design" section of this document.
The host drafted it and Codex critiqued it (amicus job `d8022545e45e4240b6e115bb5a095a2a`); the maintainer chose the binary policy and the nested-workspace boundary; "Decisions" records both and what changed.

## Issues addressed

| Issue | Finding | Task | Acceptance evidence |
|---|---|---|---|
| #685 | `_EMPTY_TREE` is the SHA-1 id, so untracked gathering fails in a SHA-256 repository. | R1 | Gather tests parametrized over `sha1`/`sha256`; untracked include and root-commit review pass in both. |
| #682 | A commit-scope review of a clean merge sends an empty diff while the summary reports changes. | R2 | Clean merge, conflict-resolution merge, merge identical to its first parent, root commit, shallow boundary; a pre-spend refusal when the summary and patch disagree. |
| #684 | A nested workspace mixes a repository-wide tracked diff with subdirectory-relative untracked enumeration. | R3 | Gathering from the root and from `sub/` yields identical headers, counts and coverage under every `untracked` policy. |
| #683 | A delegate's binary change comes back as a `Binary files differ` stub that does not apply, undisclosed. | D1 | Binary paths reported as omitted and the result marked incomplete; the text part of a mixed change applies; no binary payload in the result, the job record or an export. |
| #686 | Delegate capture buffers the whole diff before `AMICUS_MAX_DELEGATE_DIFF_BYTES` applies. | D2 | Peak traced memory stays under a stated bound for a 64 MiB generated change with a 1 MiB limit, on both the success and stopped-run paths. |

## Global Constraints

- Use `uv` for everything; a task is done only when the gate in `AGENTS.md` rule 2 passes in the worktree.
- Rule 25 was checked on 2026-12-11: no open pull request references #682–#686.
- Never commit to `main`, never merge, never approve your own pull request (rule 8); open it as a draft.
- Commit messages follow rule 12 with scopes from `scripts/check_commit_message.py`; this plan uses `orchestration`, `schemas` and `docs`.
- `FINGERPRINT` moves once, from `amicus/0.1/schema-87` to `schema-88`, with regenerated pins, in a commit of its own at the end (rule 10, Task F1); if a task's change moves `tests/test_manifest.py` earlier, record it and fold it into F1.
- `RESULT_FORMAT` moves from 11 to 12 in D1's commit, because D1 adds a stored `Meta` field (rule 11).
- No diff text, prompt input or binary payload reaches a log, an argv or an exception message (rule 18).
- Do not touch `.github/**`, `AGENTS.md`, `CLAUDE.md`, the version literals or `.claude-plugin/marketplace.json`.
- Every task adds to `## [Unreleased]` in `CHANGELOG.md`.
- Never run `-m integration` tests.
- Every new test must be seen to fail before its fix, except one listed as a regression guard.
- The pull request body uses `Closes #N` for each of the five issues only once all of that issue's acceptance evidence above is in the branch (rule 26).

## Design

### R1 (#685): the empty tree in the repository's own object format

`_EMPTY_TREE` is removed.
`_empty_tree(cwd, timeout, env=None)` runs `git hash-object -t tree --stdin` with empty stdin and without `-w`, under the same hardened environment as other gather calls, and returns the stripped id.
It is called once per gather and its result passed to each consumer, rather than cached across calls, because one process can serve repositories of both formats.
The consumers are the untracked new-file diff (`gitdiff.py` near the old constant's use) and R2's root-commit path.

Tests: a `repo_format` fixture parametrized over `sha1` and `sha256` (`git init --object-format=...`), used by the untracked-include gather test, the root-commit test and a `count_untracked` test, each asserting `--numstat` agreement and that the repository's real index is unchanged.
The SHA-256 case is not skipped in the gate environment: CI's git is at least 2.29, and a skip there fails the test instead.

### R2 (#682): commit scope is the first-parent diff

Semantics: `scope="commit"` reviews what the commit introduced relative to its first parent, which for a merge is what landed on the branch it was merged into; a root commit is reviewed against the empty tree.
The commit id is already pinned by `_resolve_commit`.
Its parents are read from the commit object itself (`git cat-file commit <sha>`, the `parent` header lines), not from `rev-list`, because a shallow boundary hides parents from history walks while the object still names them.
If the object names a first parent that is not present locally, the gather fails pre-spend as `git_unavailable` with a message saying the parent is missing (a shallow clone), and never falls back to the empty tree.
With no `parent` header the commit is a root, and the base is `_empty_tree(...)`.
`_diff_args` returns `["diff", "--no-ext-diff", "--no-textconv", "--end-of-options", <base>, <sha>]`, so the summary's `--numstat` and the patch share one argument list.

The pre-spend guard in `review.py` distinguishes three states when `summary.files_changed > 0`:

1. the patch is non-empty: proceed;
2. the patch is empty and the gather reports a known cause (truncated before the first record, or every file omitted by policy): return the existing no-spend `not_run` result, whose coverage and hint name that cause;
3. the patch is empty with no known cause: refuse pre-spend as `git_unavailable`, with a message saying the summary reported changes that the patch did not contain.

A merge whose tree equals its first parent's has `files_changed == 0` and an empty patch, and stays `not_run` as today.

Tests: an ordinary commit, a clean merge, a conflict-resolution merge, a merge identical to its first parent, a root commit in both formats, a shallow clone whose boundary commit is reviewed (refused, not reviewed as a whole tree), and the three guard states driven with a stubbed gather.

### R3 (#684): one repository root and one boundary

The review boundary is the whole repository, as the maintainer chose.
`gather_diff` resolves `git rev-parse --show-toplevel` once and runs every gather git call with that as `cwd`: the summary, the tracked diff, the state token, `count_untracked`, the untracked `ls-files` and the throwaway index build.
`paths` are validated and passed as root-relative pathspecs, as `params.py` already documents.
Consequence, recorded in the changelog: from a nested workspace, `untracked="include"` now also gathers untracked files outside the workspace subdirectory, and `explicit_only` counts them as omitted.
The tool descriptions and `amicus://params` text for `untracked` and `paths` are checked for any wording that implies a workspace-relative scope and corrected if found; a change there is covered by F1's fingerprint bump.
The delegate preview's call to `gitdiff.count_untracked` (`worktree.py:752`) is audited: it passes the repository it was given, so its count is unchanged if that is already the top level, and otherwise follows the same rule.

Tests: the issue's layout (modified tracked `a`, new `sub/b`, new `other`) gathered from the root and from `sub/` under `include`, `explicit_only` and `exclude`, with explicit `paths` too, asserting identical diff headers, summary, untracked counts and coverage.

### D1 (#683): binary changes are omitted and disclosed

As the maintainer chose, a delegate's binary payload is never returned, because a git binary patch is base85 that redaction cannot scan without either leaking a secret or corrupting the patch.
Capture keeps `git diff --cached` without `--binary`; it also runs `git diff --cached --numstat -z` on the same index and pathspec, where a binary file reports `-\t-`, and collects those paths.
Each binary file's `Binary files ... differ` section is removed from the returned patch, so what remains is the text part and applies cleanly.
`Meta` gains `omitted_paths: list[str]` (default empty), the sanitized repo-relative paths of changes the patch does not carry; a non-empty list sets `meta.truncated = True` with a `truncation_hint` saying the patch is incomplete, names how many binary paths were omitted, and says the files must be recreated by hand.
A delegate result whose only changes are binary is not reported as "made no changes": the "no changes" wording in `finalize.py` keys on the capture's file count, not on the returned text.
The same applies to `partial` work on a stopped run and to `amicus_job_export_diff`, which writes only the returned text.
`RESULT_FORMAT` moves to 12 in this commit because `omitted_paths` is stored.

Tests: a binary add, modify and delete, alone and mixed with a text change; the returned patch `git apply --check`s against the baseline and, applied, yields the delegate's tree except for the omitted paths; the binary bytes appear nowhere in the envelope, the stored record or an exported file; a binary-only change is not reported as no changes.

### D2 (#686): bounded delegate capture

`worktree.capture` stops capturing stdout whole.
It returns a `Capture` carrying the full summary (from a streamed `--numstat -z` over the same index, tree and pathspec), the binary paths (D1), and the retained, redacted, bounded patch text.
The patch is streamed through the bounded runner in `orchestration/gitproc.py`, decoded strictly as UTF-8 as today, with line terminators preserved byte for byte.
Each complete logical record is fed to a `DiffRedactor` from `amicus.sdk.core.redaction` first, and only redacted output is counted against `AMICUS_MAX_DELEGATE_DIFF_BYTES`, so a secret cannot be split by the cap.
A raw record over the per-record ceiling is not truncated mid-line: its whole file section is withheld, its path is added to `omitted_paths`, and the result is marked truncated.
Once the cap is reached, the rest of the stream is drained and discarded under the existing deadline, and the child is reaped on every exit path.
`isolation`, `run.py` (both the success path and stopped-run recovery) and `finalize.present_diff` take the `Capture` rather than a string; `_bound_diff` and the whole-string redaction in `present_diff` go, so no path re-materializes the full patch.
The no-changes test uses the summary's file count, so an empty retained prefix of a real change is reported truncated, not unchanged.

Policy: a truncated patch is still returned, flagged `meta.truncated`, with the existing hint; it is never described as apply-ready.

Tests: a generated 64 MiB single-file text change with a 1 MiB limit keeps `tracemalloc` peak under 8 MiB on the success path and the stopped-run path; a synthetic credential that straddles the cap and one that straddles the per-record ceiling are both redacted or withheld, never partially sent; a multi-line private key; CRLF files and a file without a final newline round-trip byte for byte under the cap.

### F1: published surface

After R and D, regenerate the pins (`tests/test_manifest.py` and fixtures under `tests/fixtures/`) and move `FINGERPRINT` to `amicus/0.1/schema-88` in its own commit.

## Decisions

- Binary changes (#683): omitted and disclosed, chosen by the maintainer over emitting `--binary` patches, which would send unredacted payloads.
- Nested workspace (#684): whole-repository boundary, chosen by the maintainer over narrowing untracked enumeration or the whole review to the subdirectory; the wider `include` egress is disclosed in the changelog.
- One pull request rather than two: rule 7, raised by Codex.
- From Codex's critique, adopted: first parent read from the commit object with a shallow-boundary refusal; the three-state guard reusing `git_unavailable` instead of a new error code; redact before the cap and withhold overlong records; a `Capture` threaded through both completion paths; end-to-end SHA-256 tests; the `count_untracked` audit.

## Tasks

- [ ] R1: object-format-aware empty tree (#685); commit `fix(orchestration): derive the empty tree from the repository's object format`.
- [ ] R2: first-parent commit scope and the three-state guard (#682); commit `fix(orchestration): review a merge commit against its first parent`.
- [ ] R3: gather from the repository root (#684); commit `fix(orchestration): gather a nested workspace from the repository root`.
- [ ] D1: omit and disclose binary changes (#683), `RESULT_FORMAT` 12; commit `fix(orchestration): disclose binary changes a delegate patch cannot carry`.
- [ ] D2: bounded, redact-first delegate capture (#686); commit `perf(orchestration): bound delegate diff capture memory`.
- [ ] F1: `FINGERPRINT` schema-88 and pins; commit `chore(schemas): bump the fingerprint for milestone 8`.
- [ ] Open the draft pull request; request a Codex review of the branch with `amicus_review_changes` (`scope="branch"`, `base=origin/main`).
