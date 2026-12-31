---
name: opa-playground
description: How this playground works, what was decided about it, and how to change and test it. Use when changing the page, the Compare page, the API, the server or the sample.
---

# OPA playground

Shows how policy, data and input changes affect the result, like play.openpolicyagent.org, on the files someone mounts.

| Path | What |
|---|---|
| `app/server.py` | Python standard library only. Runs the `opa` program for every request |
| `app/compare.py` | The comparison behind `/api/compare` |
| `app/index.html` | All pages, no build step |
| `app/login.html` | Token login. The session cookie lasts 8 hours |
| `app/vendor/` | CodeMirror with its licence. The version is in the folder name, because browsers keep these files |
| `sample/` | The made-up school district. Used by the demo and the tests, never copied into the image |
| `local/` | The demo's bundle server and OPA config |
| `tests/other_layout/` | Policies that look nothing like the sample |

## Decisions already made

- **The app knows nothing about any policy.** No package, field or file name of the sample or of a user may be in `app/`. What can be worked out from the files (default query, suggestions, what is a policy and what is data) is not a setting.
- **Edits are never saved.** Examples come only from `EXAMPLES_FILE`. Only the pane layout is remembered, in the browser.
- **Everything runs by itself** while typing. No Evaluate button.
- **Comparing two versions is a separate page.** Its *Group by* list is built from the fields found in the inputs and results.
- "Same as saved version" compares policy, data **and** the example's input with the files on disk.
- The API call tab never shows a real token.
- **In the sample, people come from SSO and rules live in the data.** No user, ID or name in a data file. Jobs, scopes, schools and classes are not named in the Rego.

## Things to keep working

- **Safety:** policies typed here run on the server.
  - `FORBIDDEN_BUILTINS` lists what could reach the network, the environment or files. A test fails when a new OPA version adds a builtin marked nondeterministic: decide whether it is harmless.
  - The two `json.*_schema` builtins open `{"$ref": "file:///..."}` even with an empty `allow_net`. Schemas in `# METADATA` comments do the same while compiling, so `schema_errors` checks them first.
  - Files cannot be written outside a temp folder. `opa` gets no environment except `PATH`.
- **The comparison exists twice:** in `compare.py` and in `index.html` (`pairUp`, `summary`). Change both; the browser check compares their results.
- **`MAX_BODY` is in both `server.py` and `index.html`.** Keep them equal.
- The Content-Security-Policy names the page's script and style by their hashes, worked out for every request. No `onclick=""` or `style=""` in the HTML; setting `element.style` from the script is fine.
- `request_queue_size = 128`: the default of 5 drops requests that arrive together. At most 4 `opa` processes run at once.
- The OPA version is only in the first line of the `Dockerfile`. The demo's OPA and the tests are built from it.
- In Rego, `not input.a < input.b` is undefined, not true, when a field is missing. The sample uses helper rules for this.

## Change and test

```sh
docker build --target test .                    # unit tests and Rego tests
docker compose up -d --build --wait             # the demo, with the changed app
.venv/bin/python tests/check_playground.py      # the browser check; the file says how to set it up
```

The demo reloads files of `sample/` by itself. Changes to `app/` need the second command again.
A new page feature should get an API call, a place on the API page, and a check. To add an example, add it to
`sample/examples.json` with `group`, `name`, `query`, `policy`, `data`, `input` and `expect`.
