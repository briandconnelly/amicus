# Releasing amicus

This is the procedure for shipping a tagged version of amicus to PyPI.

## Who may do this

Only the maintainer runs this procedure to completion.
An agent may prepare the release PR described below, but an agent never merges it, never pushes a tag, and never dispatches the publish workflow.
`gh workflow run` returns 403 for the App token that agents in this repository use.
That is a boundary, not an obstacle to route around.

## Preconditions

Check every precondition below before starting the release sequence.
Each one names the command that checks it and the output that means yes.

The first two have a script; run it under your own account, not an agent's:

```sh
uv run python scripts/release.py policy
```

It reads back every tag ruleset, including any broader than `refs/tags/v*`, and the `pypi` environment, checks what the two sections below ask for, and exits 0 only when all of it holds.
Under the agent App token it always exits 1 with the bypass list reported `UNKNOWN`, because that token's response omits `bypass_actors`; for an agent that is the expected answer, not a finding about the ruleset.
It does not say whether you can push the tag: the `current_user_can_bypass` it prints describes the token that ran it, and check two below says what to look for.
The two sections are what it checks and how to read the same thing back by hand.

### The `v*` tag ruleset exists

AGENTS.md rule 21 requires a repository ruleset that restricts creation, update, and deletion of `v*` tags, with no agent identity permitted to bypass it.
Read it back:

```sh
gh api repos/briandconnelly/amicus/rulesets
```

Confirm a ruleset targeting `refs/tags/v*` whose rules restrict `creation` as well as `update` and `deletion`.

The next two checks look alike and are not.
One is about the ruleset; the other is about whoever ran the command.
Read them in that order, and note which identity `gh` is authenticated as before you start — `gh auth status` names it.

**Check one, rule 21 itself — identity-independent, but an agent cannot run it.**
The bypass list must contain no agent identity: no entry whose `actor_type` is `Integration`.
An App token's response omits the `bypass_actors` key **entirely** rather than returning it, so an agent reading this endpoint cannot see the list at all.
An absent key is not an empty list, and an agent must not report rule 21 as satisfied from one.
This check is the maintainer's to run, under their own account.

**Check two, whether you can push the tag — identity-dependent.**
Read the ruleset itself, `gh api repos/briandconnelly/amicus/rulesets/<id>`, and confirm `current_user_can_bypass` is not `never`.
That field describes the identity whose token made the request, not the repository.
Under the App token that agents use it reads `never`, which is the correct and required state for an agent: rule 21 demands exactly that.
An agent that reads `never` here has learned nothing about the maintainer, and must not report the release blocked — nor "fix" it by adding a bypass actor for the identity it is running as, which would be the `Integration` entry rule 21 forbids.
Only the maintainer, under their own account, gets a meaningful answer.
As of 2026-09-09 that answer is `always`, because the bypass list holds `RepositoryRole` 5 (repository admin).

A ruleset with an empty `bypass_actors` list satisfies rule 21 perfectly and blocks the release, because the restriction applies to the repository owner too — this happened on 2026-09-08 and was caught only by reading the ruleset back.
The fix is to add the repository admin role to the bypass list, never to weaken a rule: rule 21 forbids agent identities from bypassing, not you.
Creation is the load-bearing rule.
`.github/workflows/publish.yml` triggers on `push: tags: ["v*"]`, so any identity that can create a `v*` tag can start a publish run.
Since ADR 0014 the `verify` job stands between that run and the upload, and refuses a tag that does not carry a conforming rule-20 record — but `verify` reads a record the tag's own author wrote, so the ruleset remains the control that decides who may author one.
A settings page that looks right is not evidence; the M6 environment check found exactly that failure mode by reading the API back instead of trusting the UI.

### The `pypi` environment requires a reviewer and is scoped to `v*` tags

```sh
gh api repos/briandconnelly/amicus/environments/pypi
gh api repos/briandconnelly/amicus/environments/pypi/deployment-branch-policies
```

The first command must show a `required_reviewers` protection rule.
The second must show a branch policy entry with `"type": "tag"` and `"name": "v*"`.
The policy must be typed `tag`, not `branch`.
A branch policy blocks every release, because a release is never made from a branch, and the environment endpoint alone does not distinguish a tag policy from a branch policy.

### A PyPI trusted publisher is registered

A trusted publisher must be registered on pypi.org for `briandconnelly/amicus`, workflow `publish.yml`, environment `pypi`.
This is configured on PyPI's own project settings page and has no read-only API this runbook can probe; confirm it by looking at the PyPI project's "Publishing" settings directly.

### Trademark clearance for the name `amicus`

Trademark clearance for the name `amicus` is resolved, or the maintainer has decided to proceed without it.
This was decided on 2026-09-08: `docs/adr/0013-proceed-without-trademark-clearance.md` records the decision to publish without clearance, the consequences accepted, and what would reopen it.
Read that ADR rather than relying on anyone's recollection, and confirm nothing listed under "What would reopen this" has since happened.
TestPyPI has the name claimed under this project, and pypi.org has carried a release since 0.1.0 was published on 2026-09-09.
The name is therefore established on both indexes; this precondition is about clearance, not about claiming the name.

### The README describes the released tool

`README.md` reads as a user-facing document: what amicus does, how to install it, and a high-level overview of how to use it.
The maintainer requires this before any release, so it is a precondition rather than a nicety.
Check two things by reading the file.
First, its install section must not still carry the pre-release note saying amicus is unpublished and that the instructions work from the first tagged release onward — once you are releasing, that sentence is false and must be removed in the release PR.
Second, its "Status and known limits" section must not claim anything the release contradicts, in particular the line stating amicus has never been published to PyPI.

### The Python dependencies are current and checked

Users do not get `uv.lock`: `uvx` installs amicus from its tag and resolves the ranges in `pyproject.toml`, while the gate and the live gates run on the lock.
So a stale lock means the release was tested on older versions than a new user installs, and only a floor in `pyproject.toml` keeps an install off a version with a known vulnerability.
Finish this before opening the release PR; every change it leads to is its own `chore(deps):` PR, never part of the release PR.

First, look for open Dependabot PRs, and merge each one or say in the release PR why it waits.

```sh
gh pr list --state open --author app/dependabot
```

An empty list does not mean the lock is current, because Dependabot runs weekly and can leave transitive packages behind, so ask uv as well.

```sh
uv lock --upgrade --dry-run
```

Yes is `No lockfile changes detected`; read the output, because the exit status is 0 either way.
Otherwise run `uv lock --upgrade`, and merge the result once the gate passes on it.
A `fastmcp` or `mcp` minor past its cap does not appear here, and is not part of this check; `docs/WATCHING.md` covers it.

Then check the locked versions and the floors against known advisories.
The floors are audited on a copy, because `uv audit --resolution` rewrites the project's `uv.lock`.

```sh
uv audit --locked
floors=$(mktemp -d) && cp pyproject.toml "$floors" && uv audit --project "$floors" --resolution lowest-direct --no-dev
```

Yes is exit status 0 from both.
`uv audit` is experimental and reads the OSV database, which can lag a project's own advisories: on 2026-12-28 it reported nothing for `fastmcp` 4.2.10, six days after advisories affecting that version were published.
So read the direct dependencies' own advisories too, adding a repository here whenever `[project].dependencies` gains a package.

```sh
for repo in PrefectHQ/fastmcp modelcontextprotocol/python-sdk agronholm/anyio pydantic/pydantic; do
  echo "== $repo"
  gh api --paginate "repos/$repo/security-advisories?per_page=100" --jq '.[] | .published_at[:10] as $date | .ghsa_id as $id | .severity as $severity | .vulnerabilities[] | select(.package.ecosystem == "pip") | [$date, $id, $severity, .package.name, .vulnerable_version_range, .patched_versions] | @tsv'
done
```

Each row gives the affected range and then the version that fixes it; an error from `gh` is a failed check, not an empty list.
Yes is no row whose affected range includes the locked version or the floor `pyproject.toml` declares.
For any advisory either check reports, raise the floor to the fixed version, or say in the release PR why amicus does not reach the vulnerable code; the second is the only choice when no version fixes it.

A fix release, as "Bug-fix and security releases" below defines it, may skip the Dependabot and `uv lock --upgrade` steps, so that an unrelated update cannot hold it up, but not the advisory checks.

### The backend CLIs are current and checked

A release vouches for the `codex`, `claude` and `pi` that are installed when its rule-20 evidence is recorded, and those CLIs release far more often than amicus does.
Do this last among the preconditions, immediately before the evidence run in the release sequence, because a check done a week earlier describes CLIs that have since moved.

First bring each CLI to its latest release on the machine that will record the evidence.
`uv run python scripts/check_backend_compat.py print-updates` prints the three install commands for npm's current `latest`, Claude Code's with `DISABLE_AUTOUPDATER=1`, and runs none of them.
`uv run python scripts/release.py session`, in step 3 below, shows the same commands and runs them on your yes.
The paragraphs below say what those commands do and why.
`codex` is an npm package, so `npm view @openai/codex version` names its latest and `npm install -g @openai/codex@<version>` installs it.
`claude` is Claude Code, whose native installer does not follow npm: `npm view @anthropic-ai/claude-code version` still names its latest, and `claude install <version>` installs it, as below.
`pi` is an npm package, so `npm view @earendil-works/pi-coding-agent version` names its latest and `npm install -g @earendil-works/pi-coding-agent@<version>` installs it.
"Latest" means npm's `latest` dist-tag, never another tag such as `next`.
Claude Code's native installer updates itself between runs and can land on a `next` build ahead of `latest` (#323), and an npm upgrade does not move a native install.
Installing one version does not stop that: a Claude Code session checks for updates while it runs, so one left open elsewhere on the machine can move the install again mid-procedure.
So for the evidence window, close every Claude Code session on the machine, including any that is coordinating the release, or restart it with `DISABLE_AUTOUPDATER=1`, then run `claude install <version>`, naming the version `latest` reports, immediately before the evidence run.
Confirm `claude --version` reports that version, and record the version the evidence run saw.

Then run the mechanical half, which spends nothing: it runs `--version`, `--help` and each backend's free login probe, and sends no prompt.

```sh
uv run python scripts/check_backend_compat.py
```

Yes is exit status 0, with each backend reported as installed and authenticated, no `FAIL` line, and `same flags` against its newest committed capture.
A `FAIL` line names what is wrong: a CLI that is not installed or not authenticated, a `--help` that could not be read, an installed version outside the supported versions of the contract amicus ships (read from the contract itself, so a `AMICUS_*_SUPPORTED_*` override in the environment cannot vouch for it), any warning `amicus_backends` would raise, a flag amicus always sends that `--help` no longer declares as an option, an installed prerelease or development build (`0.155.1-beta.1`, `0.155.1+local`), which is not the published release even where its numbers match, an installed version behind or ahead of npm's `latest` dist-tag, or an npm lookup that failed.
It fails closed: help that cannot be read, or a latest release that cannot be looked up, is a failure rather than a pass, and `--offline` exists to say out loud that the lookup was skipped, which is not good enough for a release.
A flag counts only where `--help` declares it as an option, never where another option's description happens to name it.
`FLAGS DIFFER` is not by itself a failure, since upstream adds flags constantly, but every removed flag must be looked up in that backend's `contract.py` before going on.
`latest unknown` fails the check for every backend, because all three are on npm and it means the lookup failed rather than that the version matched.
A deprecated backend that is behind `latest` on a version the contract supports is not a failure: the script prints a `frozen:` line for it instead, because no newer release of it will be validated; ahead of `latest`, a prerelease, or a version outside the contract still fails for it.
A version `FAIL` says which way the installed version is off and how to install the version `latest` names: behind means upgrade to it, and ahead means a build from another dist-tag, so pin back to it or wait for `latest` to advance.

That script cannot see whether pi still answers the request amicus reads model prices from, because `--help` does not describe it (ADR 0051), so run the check that can; it spends nothing.

```sh
uv run python scripts/check_pi_pricing.py
```

Yes is exit status 0 and one `OK` line.
The script gives pi a scratch agent directory holding one model with a known price and one with none, reads the catalog through amicus, and compares the result with what it wrote, so it does not depend on which models your own catalog prices.
A `FAIL` line names what differed: a price that came back empty means amicus can no longer read pi's `get_available_models` reply, and `amicus_models` would then list models without prices, so fix that before releasing rather than discover it afterwards.

When a CLI's version has no capture of its own, commit one with the change that adds support for it, so the next release has something to compare against.

```sh
uv run python scripts/check_backend_compat.py --write
```

Adding a minor to a backend's `SUPPORTED_VERSIONS` is its own PR, made the way #112 and #194 were: a zero-spend comparison against the previous minor, recorded in the PR.
For codex, `docs/UPGRADING-CODEX.md` is that procedure.
`tests/test_codex_contract.py`, `tests/test_pi_contract.py` and `tests/test_claude_contract.py` then hold every committed capture to the flags the contract sends.

The script cannot do the other half, which AGENTS.md rule 18 requires before every release: the carrier re-check.
Rule 18 exempts a backend's native prompt carrier only where no documented or observed way to avoid it has been found on the CLI release being validated.
For each of the three versions the script printed, read that CLI's `--help` and its release notes since the previous amicus release for a codex channel for developer instructions other than `-c` on argv.
If one has appeared, the exemption no longer holds for that carrier, and using the new mechanism is a change to make before this release rather than after it.
If none has, say so in the release PR, naming the three versions, so the next reader can see the looking was done and on what.
`uv run python scripts/check_backend_compat.py release-brief` drafts that paragraph for the release PR with the versions npm's `latest` names, and leaves only codex's verdict to write.
pi holds no exemption, because its prompt rides stdin and `--no-session` wrote no session file on 1.5.0, so the re-check has no pi carrier to look for.
What the pi capture did and did not test is `docs/pi-help/1.5.0/FINDINGS.md`.
A new `docs/pi-help/<version>/FINDINGS.md` states whether `models.json` was present when its captures and live suite ran and, if so, which override keys and values applied to the model it used, recording only override keys and values and never a credential, a header value or a `!command` value.
It says `unknown` where no presence check was made at the time of the run.

### Bug-fix and security releases

An ordinary release records its evidence on each backend's npm `latest`, and the shipped contract must support that version.
That keeps every release current, at the cost of a release waiting for the support PR whenever a backend ships a CLI the contract does not support yet.
A release that ships an important bug or security fix need not wait: the maintainer marks it with `--fix`.
There is no limit on how far a held backend may trail `latest`, and fix releases may follow one another, because the next ordinary release must support every `latest` anyway.

A fix release's dated `CHANGELOG.md` section has at least one entry, and every entry is under `### Fixed` or `### Security`; the lead paragraph before the first category is allowed.
`preflight --fix` checks that and refuses otherwise.
When other changes must ship with the fix, `--override-fix-changelog`, which applies only with `--fix`, turns that refusal into a warning, and the release PR says why those changes ship with it.
The check reads only the headings: whether an entry under `### Fixed` is a fix is still the maintainer's reading, and `--fix` is the maintainer's statement that it is.

In a fix release, a backend whose `latest` the shipped contract supports is still brought to `latest`.
A backend whose `latest` it does not support is held at the newest stable release npm lists below `latest` that the contract does support, and the carrier re-check and the evidence run on exactly that version.
The release PR names each held backend, the version it is held at and the `latest` it skipped.
Nothing else is waived: a CLI ahead of or behind the version held, a prerelease, a version outside the contract, an unauthenticated backend and a failed lookup still fail.
When `latest` is not a stable release, when npm lists no supported stable release below it, or when its list cannot be read, even a fix release has no version of that backend to record evidence on, and the check fails.

Pass `--fix` to every command that picks or checks the CLIs:

```sh
uv run python scripts/check_backend_compat.py print-updates --fix
uv run python scripts/check_backend_compat.py --fix
uv run python scripts/check_backend_compat.py release-brief --fix
uv run python scripts/release.py preflight --pr <N> --version X.Y.Z --fix
uv run python scripts/release.py session --pr <N> --version X.Y.Z --fix
```

`print-updates --fix` prints the install command for the version it holds a backend at, and says which `latest` it held it below; run that command before the check, as with any other install `print-updates` prints.
The check prints a `held:` line for that backend instead of a `FAIL`.
The brief drafts the carrier re-check for the version held, which is the one the evidence runs on, and says in the paragraph for the release PR which backend is held and below what.
`session --fix` stops before the evidence when the `latest` a backend is held below moves after you confirmed the re-check, even if the version held stays the same.

The evidence record says all of this too, so the tag carries it to the publish workflow rather than leaving it only in the release PR (issue #582).
The evidence script takes `--fix` and `--override-fix-changelog` as the preflight was given them, and the command the preflight prints passes them on.
Before any gate runs, it reads the plan `print-updates --json` makes, with `--fix` when given, and the `--version` of each installed CLI, and it refuses, spending nothing, when the plan cannot be made or an installed CLI is not the version planned; only a deprecated backend may be behind its planned version, on a stable release.
Each gate runs with the environment its install was planned with, so Claude Code's autoupdater stays held, and a CLI whose version changed during the run fails the record.
The record's `release` block names the mode, whether the override was used, when npm was read, and for each backend the `latest` npm named and the version the evidence is on.
The `verify` job checks that block against the tagged tree: every version the evidence is on must be one the tagged contract supports, a backend may be below its `latest` only when it is deprecated there or when a fix release holds it below a `latest` the tagged contract does not support, and a fix release without the override must have a changelog section of fixes only.
Its summary lists the mode, the override and each backend's version, with any `latest` it is held below, for the pypi reviewer.
`latest` there is the maintainer's observation of npm when the evidence ran, which `verify` cannot read again, so like the rest of the record it is the maintainer's assertion, checked for shape and against the tree.

## The release sequence

Rules 19 and 20 together shape this sequence, and a future maintainer should not "simplify" it back.
Rule 20 requires the live-gate evidence to cover the exact commit being tagged.
Rule 19 requires the tag push to be the only work that follows the PR C merge, so that `main`'s version literals and the published tag agree without a gap.
Since ADR 0031, `.mcp.json` and `mcp.json` pin the release being made, and Claude Code and Codex marketplace users install the tag the marketplace pointer names rather than `main`, so promptness no longer protects marketplace installs.
It still matters for three readers of `main`: someone copying README's "Any other MCP client" command, whose pin names a tag that does not exist until it is pushed, an Agent Plugins client pointed at `main`, whose root `mcp.json` pins that same tag, and, for the 0.4.0 transition only, every plugin user, because until step 7 merges `main` is still the install source.
The tag does not have to point at `main`'s head; it has to point at the commit the evidence covers.
An ordinary merge commit keeps the PR C branch tip in `main`'s history as one of the merge commit's two parents, so tagging that branch tip is legitimate, and it is exactly the commit the evidence names — no fast-forward or branch-protection change is required to satisfy both rules.
The tag therefore deliberately points at a commit that is in `main`'s history but is not `main`'s head, and the checks in step 5 below prove the two commits' trees are identical.

1. Merge PR B (the milestone work, version literals untouched).
2. Open PR C, the `chore(release):` PR described by AGENTS.md rule 19, and do not merge it yet.
   On a fresh branch off `main`, with a clean tree, run:

   ```sh
   uv run python scripts/release.py prepare X.Y.Z --check
   uv run python scripts/release.py prepare X.Y.Z
   ```

   The first prints the planned edits and writes nothing; the second makes them, runs `uv lock`, and then runs every release-state check `scripts/check_release_state.py` runs on the tree except one: that the tag `.mcp.json` pins exists, which it cannot until step 3 creates the tag.
   It refuses a version that is not strictly greater than the one `pyproject.toml` declares, a dirty tree, the `main` branch, and an empty `## [Unreleased]` section.
   It never commits, tags, pushes or merges.
   What it does, and why each part is there:
   - It rolls `## [Unreleased]` in `CHANGELOG.md` into a dated `## [X.Y.Z] - YYYY-MM-DD` section, and leaves a fresh empty `## [Unreleased]` above it.
   - It moves the footer's link definitions with it: `[Unreleased]` compares `vX.Y.Z...HEAD`, and a new `[X.Y.Z]` definition compares the previous release's tag with `vX.Y.Z`.
     `scripts/check_release_state.py` rejects a footer that did not follow the roll, which 0.5.0's release PR first shipped with (#211).
   - That date is **UTC**, what `date -u +%F` prints, not the local date of whoever prepares the PR.
     The two disagree for part of every day in this maintainer's timezone, and the tag, the publish run and the PyPI record are all stamped in UTC, so a local date makes the changelog disagree with every other artifact of the same release.
     0.1.0 predates this convention and is dated `2026-09-08`, its local date; it was tagged on 2026-09-09 UTC, and that section is left as it shipped rather than rewritten.
   - It moves the version literals: `pyproject.toml`, `src/amicus/__init__.py` and all three `plugin.json` files (`.claude-plugin/plugin.json`, `.codex-plugin/plugin.json` and `plugin.json`).
     It moves `.mcp.json`'s and `mcp.json`'s pins to `vX.Y.Z` with them: per ADR 0031 they name the release being made, so a host installing this tag runs this release's server.
     It moves README's "Any other MCP client" example to the same pin; `tests/test_packaging.py::test_readme_example_mirrors_the_mcp_json_pin` fails if the two differ.
   - It does **not** touch `.claude-plugin/marketplace.json`, and fails if that file is not byte-identical afterwards: its pointer names the previous release until step 7 advances it.
   - It regenerates `uv.lock` with `uv lock`, per AGENTS.md rule 19: `uv.lock` mirrors the version rather than declaring it, and `prek.toml`'s `uv-lock-check` hook runs `uv lock --check` whenever `pyproject.toml` changes, so a release PR that skips this fails its own hook.
     It warns when `uv lock` changes anything in `uv.lock` beyond amicus's own version line, which a different `uv` release can do: uv 0.13 rewrote the revision-3 lock as revision 5 when 0.11.1 was prepared, and that release PR kept only the version line.

   Then do by hand what the script leaves to you, and commit the result as PR C.
   Paste what this prints into PR C's description; it spends nothing:

   ```sh
   uv run python scripts/check_backend_compat.py release-brief
   ```

   It reads the CLI versions in the previous release's evidence record, from the newest `vX.Y.Z` tag on `origin` unless `--since` names one, and compares each with npm's `latest`.
   It lists the stable releases published in between, whether the shipped contract supports `latest`, the long flags `--help` gained or lost between the committed captures, and any `FINDINGS.md` committed since.
   It drafts the rule-18 carrier re-check described under the backend-CLI precondition, with the versions the evidence will be recorded on and codex's verdict left `_to write_`, because that verdict takes a reader.
   It exits 1 when a lookup failed, or when a backend's `latest` is outside the shipped contract, which the preflight in step 3 refuses: the release then waits for the PR that supports that version, unless it ships only bug or security fixes, as "Bug-fix and security releases" above describes.
   Write the release section's lead paragraph and review its entries.
   Update README's "Status and known limits" prose naming the current release, and review the release's upgrade section in `docs/UPGRADING.md`; the script reminds you of both and edits neither.
   That section, `## Upgrading from <previous version>`, is written during the cycle rather than here: `tests/test_migration_doc.py` fails any PR that moves the fingerprint without naming the new one in the newest upgrade section, so by release time it should only need reading.
   Change no version literal unless the version itself is changing.

3. Run every command from here through step 6 in the PR C worktree, never in the main checkout.
   Every command below is relative to the directory it runs in.
   The evidence was recorded in the main checkout for 0.3.0, 0.6.0 and 0.7.0; each time a later check caught it, but only after the quota on all three backends was spent (#241).
   `uv run python scripts/release.py session --pr <N> --version X.Y.Z` runs this whole step in order, started from the main checkout at a terminal, and asks before it installs or spends anything.
   It refuses without a terminal on stdin and stdout, when `CI` is set, and when the pi model is unknown.
   It takes the pi model from `AMICUS_PI_MODEL`, else from `git config --local amicus.releasePiModel`, which you set once per clone (`git config amicus.releasePiModel <provider/id>`) and which linked worktrees share; it prints which one it used, refuses a value that is not a `provider/id`, and passes it on as `AMICUS_PI_MODEL` to everything it runs.
   It creates the worktree beside the main checkout as `amicus-wt-release-X-Y-Z`, detached at PR C's head as GitHub reports it, or reuses a clean worktree there and moves it to that head; `--worktree` names another path.
   In that worktree it shows the installs `print-updates` names and runs them on your yes, and asks whether the carrier re-check is in PR C.
   `check_backend_compat.py release-brief --probe-installed` drafts that re-check: it compares the installed codex's `exec --help` with the committed capture of the version the brief names, and when they match and the help declares no flag naming another channel (developer, instruction, system, prompt, append or role) and adds no flag since the previous release, it drafts the codex verdict as text for you to confirm against the release notes, still leaving the verdict `_to write_`.
   If PR C is a draft, it offers to run `gh pr ready <number>` and reads the PR back; declining stops it with nothing spent.
   Then it runs `release.py policy`, the preflight below with `--wait-ci 1800` and `scripts/check_pi_pricing.py`, stopping at the first failure.
   With `--fix` it plans and checks the CLIs for a fix release, as "Bug-fix and security releases" above describes.
   It prints the `models.json` note described below, with values only for keys that cannot carry a secret.
   Only then does it ask you to type `spend X.Y.Z`, and typing that is your authorization for the evidence run in this session; any other answer stops it with nothing spent.
   After a passing run it prints the record's CLI versions and the `models.json` note for PR C, and the rest of the release as the preflight prints it.
   It never tags, merges or pushes.
   The rest of this step is what it runs, for doing the step by hand.
   First do what no script can: bring the backend CLIs to npm's `latest` with Claude Code's autoupdater held, as the backend-CLI precondition above describes, and do the rule-18 carrier re-check, because the evidence vouches for exactly the CLI versions installed at this moment.
   Then move to the worktree and run the preflight, with PR C's number:

   ```sh
   cd ~/projects/amicus-wt-release-X-Y-Z
   uv run python scripts/release.py preflight --pr <N> --version X.Y.Z
   ```

   It spends nothing, and each of its checks is there for a reason:
   - The checkout must be a linked worktree, not the main checkout: their git directories differ, and the main checkout is where the evidence went wrong three times.
   - `HEAD` must be PR C's head commit as GitHub reports it (`gh pr view`), and PR C must be open against `main`: the evidence must cover the commit step 4 merges, not a local branch with unpushed commits or one behind a review's push.
   - The tree must be clean, untracked files included whatever `status.showUntrackedFiles` says, because the evidence names a commit, and a tree that differs from it is not what gets tagged.
   - `pyproject.toml` must declare the version being released.
   - Every release-state check `prepare` ran in step 2 must still hold on this commit, all but the pinned tag's existence, which step 3 creates later: a problem found only after the evidence would mean fixing it on a new commit and spending the quota again.
   - No tag `vX.Y.Z` may exist on `origin`, and a failed lookup is a failure rather than an absent tag; nor may one exist locally, which the evidence script refuses.
   - `uv run python scripts/check_backend_compat.py` must pass, as in the precondition above, because a CLI that is behind, ahead, unauthenticated or outside the contract would make the evidence describe the wrong thing.
     `preflight --fix` runs it with `--fix`, and first refuses a release whose `CHANGELOG.md` section is not a fix release's, unless `--override-fix-changelog` is also given, as "Bug-fix and security releases" above describes.
   - Every job of the AGENTS.md rule-2 gate that CI runs must have passed on this commit, as `release.py ci` below checks, because a gate that fails after the evidence would mean a new commit and spending the quota again.
     With `--wait-ci SECONDS` it waits up to that long for a gate job that has not run or is still running, reading the check runs every 30 seconds; a job that failed or was cancelled still fails it at once, and waiting changes only when the answer is read, never what passes.

   On success it prints the release commit and the exact evidence command, and it never runs that command.
   It then prints the rest of steps 3 to 6 with this PR's number and this release commit filled in, to copy once the evidence passes: `release.py stage-tag`, the merge, `post-merge` and the push, joined with `&&` so the first failure stops everything after it, then `post-publish` for after the pypi approval.
   It runs none of them either.
   Record the release commit's SHA, and note it well: it is the commit that gets tagged, and it will not be `main`'s head after the next step.
   If the PR C branch gains any commit after this point — an "Update branch" click, or a review pushing a change — this step must be redone from the new tip: the evidence would otherwise cover a commit that is no longer what step 4 actually merges.
   Redoing it after the local tag below exists starts with `git tag -d vX.Y.Z`, because the evidence script refuses to run while that tag exists; delete it only if it was never pushed.
   The evidence run below spends real quota on all three backends; a maintainer who has to redo this step must not reuse the earlier record, even though re-spending that quota is tempting.
   Run the command the preflight printed, which is `uv run python scripts/record_live_gate_evidence.py --version X.Y.Z` in the worktree, with `--fix` and `--override-fix-changelog` when the preflight had them.
   The script itself forces `AMICUS_REQUIRE_LIVE=1` into each backend's subprocess environment, so prefixing the command with it is optional; its own usage string documents `AMICUS_REQUIRE_LIVE=1 uv run python scripts/record_live_gate_evidence.py --version X.Y.Z`, and either form runs the same live gates.
   The pi gate also needs `AMICUS_PI_MODEL` exported as an exact `provider/id` whose provider is ready, or it fails rather than skips.
   That gate's spend-cap test fails when the run finishes under the 0.01 USD cap, so a model whose provider reports its cost and prices a twenty-call task far below a cent cannot serve as `AMICUS_PI_MODEL` for it.
   A model whose provider reports no cost passes at any price, because the cap stops such a run after its first model call.
   Credentials saved by pi's `/login` need nothing more; a provider API key must be exported in the shell that runs the script.
   This spends real quota on all three backends and requires the maintainer's authorization in the session where it runs; a passing preflight is not that authorization.
   Before any gate runs, it refuses when the checkout declares a version other than `--version`, which is what the main checkout does between releases, and when a local tag `vX.Y.Z` already exists.
   That tag check reads local tags only: it stops a collision with an earlier attempt, and it is no evidence that `vX.Y.Z` was never published, which the preflight's `origin` lookup is for.
   Neither check establishes that `HEAD` is the PR C branch tip, which is what the preflight is for.
   pi loads `models.json` from `$PI_CODING_AGENT_DIR` when that is set and `~/.pi/agent` otherwise, and its per-model overrides, such as a `maxTokens` cap, change what the pi gate exercises.
   Note in the release PR whether that file was present, or `unknown` if it was not checked, and, if so, which override keys and values apply to `AMICUS_PI_MODEL`'s provider and model, such as `baseUrl`, `api` or `maxTokens`; never record a credential, a header value or a `!command` value.
   That note is the maintainer's statement, like the record itself, and rule 23 applies to it.
   Once the evidence passes, `uv run python scripts/release.py stage-tag --pr <N> --version X.Y.Z --sha <release-sha>`, in the worktree, runs the rest of this step in order and stops at the first failure.
   It checks that `HEAD` is the release commit on a clean tree and that `vX.Y.Z` is not on `origin`, runs `ci --pr` waiting up to 30 minutes by default (`--wait`), checks the record names the release commit, runs the freshness check, creates the annotated tag locally from the record's absolute path, runs the release-state check and rehearses the install with nothing cached.
   A local tag an earlier run made is kept only when it is annotated, points at the release commit and carries the record byte for byte; any other is left as it is for you to delete, so a failed run can simply be run again.
   The local tag is the only thing it creates: it never pushes, merges or tags on `origin`.
   The rest of this step is what it runs, for doing the step by hand.
   Confirm that CI ran the gate defined by AGENTS.md rule 2 on the release commit, and that it passed:

   ```sh
   uv run python scripts/release.py ci --sha <release-sha> --pr <number>
   ```

   CI runs the static checks once and pytest on every supported Python version and is authoritative for the gate, so it is not run again by hand here, where it would cover one Python.
   `ci` reads the release commit's check runs from GitHub, read-only, and passes only when every gate job finished with success.
   It also fetches `main` and requires it to be in the release commit's history, because CI on a pull request tests the head merged with `main`, and only then is that merge the release commit's own tree.
   If `main` has moved past the release branch, bring the branch up to date, which makes a new release commit and so needs new evidence; `post-merge` would refuse the merge anyway.
   A gate job that is still running, failed, was cancelled or never ran fails it; wait for CI, or fix the failure, and run it again.
   The preflight already ran it before the evidence, and the block the preflight prints runs it again first, so a gate that has not passed stops that block before anything is tagged.
   With `--pr`, it also stops the block if GitHub cannot confirm the PR is ready and still points to the release commit.
   If the PR is a draft, run `gh pr ready <number>` and rerun the block.
   Only check runs that GitHub Actions created count, so another app's check with the same name cannot stand in for the gate.
   Confirm the new record names the release commit before going on:

   ```sh
   grep '"commit"' .release-evidence/live-gates.json
   ```

   Run `AMICUS_RELEASE_CHECK=1 uv run pytest tests/test_release_evidence.py -v --no-cov` and confirm the freshness assertion passes.
   Create the annotated tag **locally**, exactly as it will be pushed, so the checker can verify the pin and the tag before anything leaves this machine:

   ```sh
   git tag -a vX.Y.Z --cleanup=verbatim \
     -F ~/projects/amicus-wt-release-X-Y-Z/.release-evidence/live-gates.json \
     <release-sha>
   ```

   The record's path is absolute so that the tag carries the release worktree's record whatever directory the command runs in, rather than whatever record the current directory holds, which is how 0.3.0 was first tagged with 0.2.0's record.

   Run `uv run python scripts/check_release_state.py --tag vX.Y.Z --commit <release-sha>` and confirm it prints `release predicate holds for vX.Y.Z`.
   It needs the local tag: `.mcp.json` pins `vX.Y.Z`, and the checker requires that tag to exist, with no pre-tag exception.
   That is the same tree check the `verify` job will run after the tag is pushed, so a failure here is a failure you would otherwise discover with an immutable tag already in place.
   Rehearse the real install path against the release commit, which is the check that used to be impossible before the tag existed:

   ```sh
   printf '%s\n' '{"jsonrpc":"2.0","id":1,"method":"initialize","params":{"protocolVersion":"2025-06-18","capabilities":{},"clientInfo":{"name":"rehearsal","version":"0"}}}' \
     | UV_CACHE_DIR="$(mktemp -d)" uvx --from "git+https://github.com/briandconnelly/amicus.git@<release-sha>" amicus-mcp
   ```

   Substitute the release commit's SHA for the tag and change nothing else: a commit SHA resolves over the same git transport a tag does, and it exists before the tag does.
   A clean `UV_CACHE_DIR` is what makes this mean anything — `uvx` reuses a cached tool environment without contacting any index, so a warm cache can answer from a build you already had.
   Confirm the server answers `initialize` with `serverInfo.name == "amicus"` and the version being released.
   This proves git transport, a clean-machine build, the console script and the wire handshake before anything irreversible happens.
   What it does not prove is that the string `vX.Y.Z` resolves, which is the trivial remainder and is covered by the post-tag checks.
   The 24-hour freshness window this evidence carries (`validate`'s `max_age_hours`) is checked only here, at step 3, and deliberately not by CI afterward: a tag is immutable, so a window applied after tagging could let queue time or a slow deployment approval turn a legitimate tag into one that can never be published.
   The window is therefore yours to honor: merge PR C, the next step, before the day is out — otherwise this step must be repeated.
4. Merge PR C with an ordinary merge commit: `gh pr merge <number> --merge --match-head-commit <release-sha>`, which GitHub refuses if the PR's head has moved off the release commit.
   This is the strategy this repository already uses for its PRs, including #7 through #10.
   Squash and rebase are forbidden here, not merely discouraged: both create a new commit and drop the release commit from `main`'s history entirely, which would destroy the subject the evidence names, leaving no commit in `main`'s history for the tag to legitimately point at.
   Do not re-run `AMICUS_RELEASE_CHECK=1 uv run pytest tests/test_release_evidence.py` after this merge "just to be sure": it compares the record with the `HEAD` of whichever checkout runs it, so it tells you nothing new.
   In the PR C worktree it still passes, because that worktree's `HEAD` is still the release commit.
   In a main checkout updated past the merge it fails by design, because the release commit is no longer `main`'s head; that failure is not a stop signal, and a cautious re-check will read as one anyway if you are not expecting it.
5. In the PR C worktree, run the post-merge check with the release commit recorded in step 3:

   ```sh
   uv run python scripts/release.py post-merge --release-sha <release-sha> --version X.Y.Z
   ```

   It changes nothing but this checkout's `origin/main` remote-tracking ref, and it never tags, pushes or merges.
   Each of its checks is there for a reason:
   - It fetches `main` from `origin` first, and stops if the fetch fails.
     `gh pr merge --merge` updates GitHub, not the local `origin/main` remote-tracking ref, so any check below run against a stale local ref can pass while meaning nothing — a check run against a stale ref is worse than no check, because it looks like evidence.
   - `origin/main`'s tip must be an ordinary merge commit whose second parent is the release commit, or, on the fast-forward alternative described below this sequence, the release commit itself; the output names which.
     A tip with one parent that is neither the release commit nor a later commit on top of it means the merge was squashed or rebased despite the prohibition in step 4, and the release must stop.
     A tip that is a later commit on top of the release commit means `main` was fast-forwarded past it, or work landed after it; the evidence does not cover that tip, and the release must stop, though not for a squash or rebase.
     A tip that merges some other commit is an ordinary merge commit, but either of a branch tip the recorded evidence does not cover — the PR C branch gained a commit after step 3 was run — or of other work merged after the release merge; the release must stop for that reason instead, and the check does not diagnose either case as a squash or rebase.
   - `origin/main`'s tree must equal the release commit's tree, which is what proves the tree the tag will point at and the tree `main` now holds are identical; a difference means something else merged in between, and the release must stop.
   - The release commit must be in `origin/main`'s history.
   - `HEAD` must be the release commit on a clean tree, because the release-state check below reads this checkout's files.
   - The local tag `vX.Y.Z` must be annotated (`git cat-file -t` reports `tag`, not `commit`, which would mean a lightweight tag), must point at the release commit, and its message must be this worktree's `.release-evidence/live-gates.json` byte for byte, which is what `--cleanup=verbatim` and the record's absolute path in step 3 produce.
     A record that differs is the 0.3.0 failure, a tag carrying another release's record.
   - Then it runs `uv run python scripts/check_release_state.py --tag vX.Y.Z --commit <release-sha>`, the same predicate the `verify` job runs after the push.

   A pass says the tag carries the record the maintainer wrote, well formed and naming the release commit; it is not proof that the live gates ran (AGENTS.md rule 23).
6. Push the annotated tag step 3 created, which points at the release commit rather than `main`'s head and whose message is the evidence record verbatim.
   Do not create it again: `git tag -a` on a name that already exists fails with `fatal: tag 'vX.Y.Z' already exists`.
   If anything has happened since step 5, rerun it immediately before pushing:

   ```sh
   uv run python scripts/release.py post-merge --release-sha <release-sha> --version X.Y.Z
   git push origin vX.Y.Z
   ```

   AGENTS.md rule 20 requires this form, and the `verify` job refuses a lightweight tag: `.release-evidence/` is gitignored, so the tag message is the only carrier that reaches CI.
   `--cleanup=verbatim` keeps the JSON byte-for-byte; the default cleanup would also parse in CI, but step 5 compares the message with the record exactly, so the tag must be made that way.
   Nothing but step 5's checks happens between step 4 and step 6.
7. Once the publish has completed and the post-tag checks below have passed, open a small `chore(release):` PR that advances `.claude-plugin/marketplace.json`'s pointer to the new tag.
   A release is not complete until this PR merges: tagging and publishing expose it to no plugin user, because hosts install the tag the pointer names.
   On a fresh branch off `main`, with a clean tree, make the edit with:

   ```sh
   uv run python scripts/release.py pointer --version X.Y.Z
   ```

   It never commits, tags, pushes, merges or opens the PR; committing the edit as `chore(release): point the marketplace at vX.Y.Z` and opening the PR stay yours.
   Each of its steps is there for a reason:
   - It runs every post-tag check below first, in the same invocation, and refuses unless they all pass: rule 24 lets the pointer name only a published release, and this step points at a tag whose install has just been run, not one that passed at some earlier moment.
   - It fetches exactly `refs/tags/vX.Y.Z` from `origin`, without `+`, so a local tag of that name that differs from `origin`'s makes it refuse rather than be overwritten; inspect such a tag before deleting it.
     The fetched tag must be annotated, and both its tag object and the commit it peels to must be what `origin` reported, which the post-tag checks have already required to be the canonical repository's.
   - It sets `ref` to `vX.Y.Z` and `sha` to the peeled commit, `git rev-parse vX.Y.Z^{commit}`, not the tag object: a host serves `sha` over a disagreeing `ref` without complaint, so `sha` is what decides what users install.
     Every other byte of the file is left as it was.
   - It fetches `main` from `origin`, then runs the check CI runs on the PR, `scripts/check_release_state.py --base` against that fresh `origin/main`, and prints `marketplace pointer check holds against origin/main` when it passes.
     That check requires the tag to exist, be annotated and peel to `sha`, requires the tag's own `plugin.json` files and `.mcp.json` and `mcp.json` pins to name its version (with root `plugin.json` and `mcp.json` required for tags after `v0.22.0`), refuses a pointer newer than the version the tree declares, and refuses a pointer that moves backwards from `main`'s.
     If it fails, the script puts `marketplace.json` back as it was and reports why.

   Replayed on the base of the 0.11.1 pointer PR (#364), it produced that PR's diff byte for byte.
   It is not a release under rule 19 and needs no live-gate evidence: it moves a pointer to a tag that is already published.
   Unlike ADR 0015's pin-move it replaces, it reaches installed plugins, because the version at the new tag differs from the one they hold.

   **The 0.4.0 transition.**
   Until this step first merges for 0.4.0, the entry's `source` is `"./"` and plugin users install `main` directly.
   For that release only, this PR replaces `"./"` with the pointer, and nothing else merges to `main` between PR C and this PR: an install from `main` in that interval is keyed `0.4.0`, and the pointer PR, also `0.4.0`, will not replace it.

A maintainer who instead wants the tag to be `main`'s own head has a permitted alternative: a direct fast-forward push of the PR C branch to `main` (`git checkout main && git merge --ff-only <pr-branch> && git push origin main`) achieves that, if this repository's branch protection allows a direct push to `main`.
This runbook cannot say whether it does: `gh api repos/briandconnelly/amicus/branches/main/protection` returned `403 Resource not accessible by integration` to the token available while writing it, so that setting is unverified here, and this document does not assert it either way.
Treat the ordinary-merge-commit path above as the default; use the fast-forward alternative only if a maintainer confirms it is actually available.
Step 5's `scripts/release.py post-merge` covers that path too: it accepts a freshly fetched `origin/main` whose tip is the release commit itself, says so (`fast-forward: main's tip is the release commit`), and runs every tag and release-state check exactly as it does after an ordinary merge.

## What happens next

Pushing the tag starts `.github/workflows/publish.yml`.
The `build` job runs first, then `verify`, and only then does the `pypi` job wait for the `pypi` environment's required reviewer.
`verify` runs `scripts/check_release_state.py` against the tagged commit and writes its result to the run summary, so read that summary before approving — it is there for exactly this moment, and it is why the check does not live in the `pypi` job, whose every step would run only after your approval.
Read what the summary claims precisely.
Release-state coherence is proven: the version literals, the dated changelog section and `uv.lock` really do agree on the tagged tree.
The live-gate line is not proof the three suites ran; it reports that the record you wrote is well formed and names this commit.
You are the only evidence that the runs happened, which is what AGENTS.md rule 23 is about.
Approve that deployment deliberately once you have confirmed the build artifacts look right.
The upload is irreversible: PyPI does not allow re-uploading a version, even a broken one.
A pause here is the workflow waiting on you, not a hang.
While a run is in progress, `gh run view --log` prints nothing; read a job's log as it runs with `gh api --allow-escape-sequences repos/briandconnelly/amicus/actions/jobs/<job-id>/logs`, taking the job id from `gh run view <run-id> --json jobs`.
The tagged `pypi` job has run: its condition is `github.event_name == 'push' && startsWith(github.ref, 'refs/tags/v')`, and it succeeded on every release tag from `v0.1.0` (run `34311419893`) through `v0.5.0` (run `35487405992`); `gh run view <run-id> --json jobs` shows each job's own conclusion, which `gh run list` does not, because a run can succeed with `pypi` skipped.
A previous success does not make this approval a formality, because the check that matters is whether this build's artifacts are the right ones, not whether the job works.

## Post-tag completion checks

Run these once the tag is pushed and the publish workflow has completed.
They confirm the release actually landed; they are not a pre-tag gate.
One command runs all of them, reading PyPI and GitHub and installing into temporary directories; it spends nothing and changes nothing in the checkout:

```sh
uv run python scripts/release.py post-publish --version X.Y.Z
```

Step 7's `pointer` runs the same checks itself, so a maintainer moving the pointer straight away may skip this and run that.
Each check is there for a reason:

1. PyPI must list files for exactly `X.Y.Z` in the `urls` of `https://pypi.org/pypi/amicus/X.Y.Z/json`, the version-specific document, because the project-level JSON can lag an upload on PyPI's CDN.
   A 200 from that URL shows only that PyPI knows the version; a 404 means it has none, and an empty `urls` list means the upload did not land.
2. The canonical repository, `https://github.com/briandconnelly/amicus.git`, must have the tag `vX.Y.Z` and its peeled `^{}` entry (`git ls-remote`): a missing tag, or a lightweight one with no peeled entry, fails, and so does a lookup that could not run.
   `origin` must report the same tag object and peeled commit exactly.
   The install and the marketplace pointer both name the canonical repository, while step 7 fetches the tag from `origin`, which may be a fork or a mirror; a tag there that differs would put a `sha` in the pointer that users do not install.
3. It installs the public tag exactly as a user would, `uvx --from "git+https://github.com/briandconnelly/amicus.git@vX.Y.Z" amicus-mcp`, sends one MCP `initialize` over stdin, and requires `serverInfo.name == "amicus"` and `serverInfo.version == "X.Y.Z"` in the reply.
   Every install runs with its own fresh, empty `UV_CACHE_DIR` and `UV_TOOL_DIR`, in an empty directory: `uvx` reuses a cached tool environment without resolving anything, so a warm cache can pass while proving nothing.
   Its `PATH` holds only links to `uvx`, `uv` and `git` plus `/usr/bin` and `/bin`, checked to hold no `amicus-mcp`: when a package lacks its console script, uv runs whatever `amicus-mcp` its `PATH` finds instead, and under `uv run` that is the checkout's own `.venv/bin/amicus-mcp`, which reports the checkout's version.
   Its environment is an allowlist too, not an inherited one: locale, TLS trust and proxy variables, the real `HOME` (uv keeps its managed Pythons under it), a fresh `TMPDIR`, and git told to read no global or system config, whose `url.<base>.insteadOf` could fetch the tag from elsewhere.
   Nothing Python-, venv- or uv-related passes through: an inherited `PYTHONPATH` naming a checkout's `src` would be searched before the installed package, so a broken tag could import the checkout's `amicus` and pass, and `PYTHONHOME`, `VIRTUAL_ENV`, `UV_PROJECT*` or an index override could steer the install the same way.
   Step 3's rehearsal already proved transport, build and handshake against the release commit's SHA, so what this adds is narrow but real — that the tag *ref* resolves, which is all that separated the rehearsal from the thing itself.
   This is what step 7's pointer PR is waiting on: do not point the marketplace at a tag whose install you have not just run.
4. A negative control: the same install, with fresh caches of its own, against a tag that cannot exist (`v0.0.0-amicus-negative-control`, which no release carries and the `v*` ruleset stops anyone creating) must fail with git's `couldn't find remote ref` for that ref.
   Without it, a warm cache or a silently-substituted binary would make check 3 pass no matter what.
   A success, a timeout or a failure for any other reason is not a control and fails the check: each would look the same whether or not resolution works.
   uv's own wrapper, `failed to fetch branch or tag`, is not enough: it reads the same for a DNS, authentication or TLS failure, so only git's diagnostic shows the remote was reached and lacks the ref.

`--timeout` sets the seconds each install-and-initialize may take (default 300).
`uv run pytest -m network --no-cov tests/test_release_post_publish.py` runs the same checks for real, against the release the committed pointer names and against a version that was never published; the `network` marker keeps them out of the gate.

## Rollback

A published PyPI version cannot be withdrawn, only yanked.
A pushed tag can be deleted, but the protection ruleset in the preconditions above deliberately prevents that, and deleting a tag that users may already have installed from is itself a break.
The remedy for a bad release is a new patch release, not a rewrite of history.

## Release design rationale

Users add this repository as a plugin marketplace, and a host copies the plugin into a directory keyed by `plugin.json`'s version, re-reading it only when that version changes (ADR 0031, superseding ADR 0015).
Under ADR 0015 the pin trailed the release, so an install taken mid-cycle kept running an older server than its own skills (issue #117).
Since 0.4.0, `.mcp.json` and `mcp.json` name their own release, and `.claude-plugin/marketplace.json` pins a published tag by `ref` and `sha` so hosts install a self-consistent tag snapshot rather than `main`.
`sha` is required because a host serves `sha` over a disagreeing `ref` without complaint, and the `v*` ruleset's admin bypass means a tag can be moved.
`uvx` reuses a cached tool environment without querying any index, so the version in `.mcp.json`'s requirement string is what makes an existing install pick up a new server.

AGENTS.md rule 20 is a local pre-tag gate rather than a CI job because hosted runners have no authenticated backend CLI, so the evidence is recorded on the maintainer's machine against the exact commit to be tagged.
That record is an honest-mistake guard rather than an attestation, because its author writes it locally.
Rules 20, 22 and 23 reflect what CI can and cannot establish (ADR 0014, issue #25): `scripts/check_release_state.py`'s release-state coherence half proves the tagged tree's version literals, changelog section and `uv.lock` agree, while its live-gate half checks only that the tag's record is well formed, names this commit and agrees with the tagged tree's contracts and changelog.
Everything else rule 19 requires—two PRs, an ordinary merge commit by default (or the permitted fast-forward alternative above, never a squash or rebase), the maintainer merging, and pushing the tag promptly—is held by the `release tags` ruleset, the `pypi` environment's required reviewer and the person running this runbook.
