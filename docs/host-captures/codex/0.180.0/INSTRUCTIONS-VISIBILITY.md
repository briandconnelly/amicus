# Codex CLI 0.180.0 — how much of the server instructions the model is shown

Measured on 2027-01-02 against amicus `8239c827` and FastMCP 4.2.11 with `scripts/probe_codex_instructions_visibility.py`, spending no model quota (#837).
The script replaces the model with a loopback Responses endpoint and reads what `codex exec` sends it.
Its MCP server is registered as `amicus` through a plain `[mcp_servers.amicus]` entry and serves text whose characters spell their own offset, so a cut's position reads off what survives.
It keeps numbers and booleans only, never a request.

```sh
uv run python scripts/probe_codex_instructions_visibility.py --amicus-bin "$PWD/.venv/bin/amicus-mcp"
```

## What the capture shows

Two models from the bundled catalog were used: `gpt-6.3-astra`, whose `tool_mode` is `code_mode_only`, and `gpt-5.5`, which has no `tool_mode` and is offered the `tool_search` tool.

### The first request

- Every tool of the server is deferred on both models, and the server's instructions appear once, as the description on its line of a "Deferred tool namespaces" list.
- That description is the instructions up to their first newline: text after a newline at offset 100 was not shown at all.
- A first line longer than 250 characters is shown as its first 247 characters followed by `...`; one of 247 or 250 characters is shown whole, and one of 251 is cut.
- The limit counts characters, not bytes: with 100 two-byte characters first, the line shown was still 250 characters, in 350 bytes.
- No whole copy of the instructions and no copy of their last line is anywhere in the first request.

### After the model looks the tools up

| What the model is given | `gpt-6.3-astra` (`ALL_TOOLS` in `exec`) | `gpt-5.5` (`tool_search`) |
| --- | --- | --- |
| The whole instructions | yes, appended to each tool's description | yes, once, as the namespace's description |
| The tool's whole description | yes | yes |
| A parameter's whole description | yes | yes |
| An output-schema field's description | yes | no |

Nothing was cut at this stage: 4,427 characters of instructions, an 1,808-character tool description and a 609-character parameter description all arrived whole.
Each text was looked for in the whole request, not only in Codex's answer to the lookup, so a "no" means it was nowhere in the request.

On `gpt-6.3-astra` an `ALL_TOOLS` entry has two fields, `name` and `description`.
The parameter description is inside `description` and in no other field, and the instructions come before it there.

### A call with no lookup

On `gpt-6.3-astra` a tool named from the first request's prefix can be called without looking it up.
The call ran and its result reached the model, and the instructions were nowhere in the request that carried it.

### The real amicus server

- The description on the namespace line was exactly the first 247 characters of `CAPABILITY_SUMMARY` followed by `...`, as #837 reported.
- On `gpt-6.3-astra`, all 21 tool descriptions in `ALL_TOOLS` held the whole 4,217-character instructions.
  The 21 descriptions total 188,203 characters, of which 88,557 are the 21 copies of the instructions, and the longest is 15,433.
- Printing all 21 descriptions in one `exec` call came back as 40,235 characters carrying Codex's own `Warning: truncated output` note.

## What this settles

- #837's observation holds, and is not specific to a plugin install: a plain `mcp_servers` entry shows the same cut.
- The rules in the instructions are not lost on this host.
  They are delivered whole, with the end marker, when the model looks an amicus tool up, in the only text that carries a paid tool's parameters: the tool's description on a code-mode model, and the same `tool_search` result on the other.
- The first 247 characters of the first line are what a Codex model has when it decides whether to look at amicus at all.
- On a code-mode model every character of the instructions is carried once per tool.

## What it does not settle

- The model was scripted.
  This is what Codex sends, not what a model chooses to print from `ALL_TOOLS`: a script that prints names only, or a slice of a description, would not show it the instructions.
- A call with no lookup is not prevented: a model that guesses a tool's arguments from the first request can call it having been shown no rule.
- Only `codex exec` was measured, not the TUI or the desktop app.
- The plugin install path was not re-run here.
- `tool_search` was measured on one query that returned the whole namespace; whether a result with some of a namespace's tools still carries the instructions was not.
