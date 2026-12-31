# OPA playground

A private playground for your own [OPA](https://www.openpolicyagent.org) policies: change a policy, its data or the input, and see at once what the answer becomes.

- **Playground**: policy, data, input and result side by side, evaluated while you type. Errors are marked on their line. It shows coverage, warnings from OPA's strict check, and whether the result still equals the saved version.
- **Used data**: which input fields, data files and other policies a policy reads, with their current values.
- **API call**: the curl command and Python code that ask your real OPA the same question.
- **Compare**: two versions of a policy or its data over many inputs. It counts what changes, groups it by any field, and lists each difference.
- **API**: everything above from a script, for example to see on a pull request whose access changes.

Edits are never saved: your files stay as they are.

<!-- Screenshot: the Playground page with the first example -->

## Try it locally

Needs only Docker.

```sh
docker compose up -d --build --wait
```

Open <http://localhost:4180> and log in with `local-only-token`. This starts the playground with a made-up school district, and a real OPA on port 4181 that answers from the same files.

If a port is taken, set `PLAYGROUND_PORT` or `OPA_PORT` in `.env`. `docker compose down` stops it.

### The sample

Maple Valley is a school district with 3 schools and 12 classes. OPA decides who sees what in two apps, a gradebook and a lesson library. The idea to take from it: **people come from SSO, rules live here.**

```
person signs in  -->  app gets their attributes  -->  app asks OPA  -->  OPA answers
      (SSO)             job, school, classes           as `input`        from the rules
```

So the data files hold no people: no users, IDs or names. They say what a *job* may do, and OPA applies that to whoever the app describes.

| File | What |
| --- | --- |
| [maple/main.rego](sample/policies/maple/main.rego) | The one address the apps ask: `data.maple.decision` |
| [maple/gradebook/policy.rego](sample/policies/maple/gradebook/policy.rego) | Which classes a person sees grades for |
| [maple/lessons/policy.rego](sample/policies/maple/lessons/policy.rego) | What a person can do with a lesson plan |
| [gradebook/data.json](sample/data/gradebook/data.json), [lessons/data.json](sample/data/lessons/data.json) | The rules: which job gets which scope or actions |
| [district/data.json](sample/data/district/data.json) | Schools and classes |
| [examples.json](sample/examples.json) | 17 inputs as an app sends them, with the expected answers |

An answer is a comment for people and a result for the app. A refusal has the result `null`:

```json
{"comment": "Teacher: sees own classes", "result": {"scope": "own_classes", "classes": ["math-7a", "math-7b"], "hide": []}}
{"comment": "Refused: the contract ended on 2025-12-31", "result": null}
```

This is one good pattern, not something the playground requires.

### Five-minute tour

1. **Read an answer.** The page opens with "Teacher: sees own classes". The input is at the top right, the answer at the bottom right. Under **INPUT**, choose "Refused: contract ended" and read the reason in the comment.
2. **Break the policy.** Type `oops` in front of `scope :=` on line 9. The line turns red and says what is wrong. Click **Reset all edits**.
3. **Change a rule.** Choose "Teacher: sees own classes". Under **DATA**, in `gradebook/data.json`, change the teacher's scope from `own_classes` to `school`. The answer becomes a refusal, because this input does not say which school. Change it to `all`: now the teacher sees all 12 classes. The result pane shows what changed, line by line. Click **Reset all edits**.
4. **See what a policy reads.** Click **Used data**. It lists the input fields an app has to send, such as `input.user.job`, and the data files behind the answer. A line number takes you to the code.
5. **Find a mistake before it goes live.** Open ☰ → **Compare two versions**.
   - Under **INPUT**, click **Load file** in A and choose `sample/examples.json`. In B, click **Copy from A**.
   - Under **POLICY** in B, click **Load file** and choose `sample/compare/gradebook_policy_v2.rego`. It lets substitute teachers see the classes they cover.
   - In **Summary**, set **Group by** to `user.job`. Only substitute teachers change: 2 of 3 inputs. Click that row, then each of the two.
   - One is the intended change. The other is "contract is over": the new version forgot to check the contract.
6. **Ask the real OPA.** Back in ☰ → **Playground**, click **API call** and copy the curl command into a terminal. OPA gives the answer shown under Response. The sample's OPA ignores the token.

<!-- Screenshot: the Compare page grouped by user.job, with 2 of 17 results different -->

To see a change made only in the rules, click **Reset both** and load the examples again. In B, select `gradebook/data.json` in the **POLICY** list and load `sample/compare/gradebook_data_v2.json`. Only the counselor changes, from one grade level to the whole school.

The demo follows the files on disk: edit something in `sample/` and the open page and OPA have it about two seconds later.

## Use it with your own policies

```sh
cp .env.example .env    # set PLAYGROUND_TOKEN (openssl rand -hex 32) and POLICY_PATH
docker compose -f docker-compose.prod.yml up -d --wait
```

Or without compose:

```sh
docker run --rm -p 127.0.0.1:4180:8080 -e PLAYGROUND_TOKEN="$(openssl rand -hex 32 | tee /dev/stderr)" \
  -v "$PWD/policies:/policies:ro" pondered/opa-playground
```

Any layout works. A token and a policy folder are enough; the page says what else is missing.

- **Policies**: every `.rego` file in the folder, except `_test.rego`. Policies with `import rego.v1` and policies without it work side by side. Syntax from before OPA 1.0 without that import does not: `opa fmt --v0-v1 --write policies` updates it.
- **Data**: every `.json`, `.yaml` and `.yml` file. As in OPA, the folder is the path: `rules/orders/limits.json` is at `data.rules.orders`. They may be next to the policies, or in a folder of their own. Hidden files and `.tar.gz` bundles are not read.
- **Examples**: a JSON list, set with `EXAMPLES_FILE`. Only `input` is required:

  ```json
  [{"name": "Admin reads a report", "group": "Reports", "input": {"role": "admin"},
    "query": "data.reports.allow", "policy": "reports/policy.rego", "data": "reports/data.json"}]
  ```

  `policy` and `data` say which files to open with the example. The Compare page loads the same file as its list of inputs, and also plain lists of inputs.

## Settings

| Variable | Default | What |
| --- | --- | --- |
| `PLAYGROUND_TOKEN` | | Everyone logs in with it. Required |
| `POLICY_DIR` | `/policies` | Folder with policies |
| `DATA_DIR` | same as `POLICY_DIR` | Folder with data files |
| `EXAMPLES_FILE` | | Inputs to choose from |
| `DEFAULT_QUERY` | the first package found | Which rule to ask for at first |
| `CASE_ID_PATHS` | | Input paths that together identify a case, such as `input.user.id,input.resource.id` |
| `OPA_URL` | port 8181 on the same host | Your OPA, for the commands in "API call" |
| `LIVE_RELOAD` | off | `1`: open pages follow the files on disk |
| `PORT` | `8080` | |

`docker-compose.prod.yml` sets the folders and the port itself. [.env.example](.env.example) lists what it reads instead: `POLICY_PATH`, `DATA_PATH` and `PLAYGROUND_LISTEN`.

The Compare page matches the inputs of A and B by name, then by `CASE_ID_PATHS`, then by position.

## API

Send the token as `Authorization: Bearer <token>`. The API page (☰ → **API**) has a command for each call that you can copy, with your own files in it.

| Call | Does |
| --- | --- |
| `POST /api/eval` | Answers one input. Also returns coverage and strict-check warnings |
| `POST /api/eval-many` | Answers a list of inputs |
| `POST /api/compare` | Compares versions `a` and `b`: counts, changed fields, groups, and the answers that differ |
| `GET /api/files` | The saved policies, data and examples |
| `POST /api/fmt` | Formats a policy |
| `POST /api/uses` | Lists what a policy reads |

Send only the files you changed, by name; the saved ones are used for the rest. A mistake in the request, policy or data gives status 400 with an `error`.

### Whose access changes in a pull request

With a playground that has the policies of `main`, a CI job can send the changed files and print which answers change. This assumes the folders `policies/` and `data/`, an `examples.json`, and `jq`:

```sh
changed() {   # {"path in the folder": "content"} for the files that differ from main
  git diff --name-only --diff-filter=d origin/main -- "$1/*.$2" ':!*_test.rego' | while read -r file; do
    jq -n --arg name "${file#"$1"/}" --rawfile text "$file" '{($name): $text}'
  done | jq -s 'add // {}'
}

jq -n --argjson policies "$(changed policies rego)" --argjson data "$(changed data json)" --slurpfile examples examples.json \
  '{query: "data.maple.decision", input: $examples[0], b: {policies: $policies, data: $data}}' |
curl -s --fail-with-body "$PLAYGROUND_URL/api/compare" \
  -H "Authorization: Bearer $PLAYGROUND_TOKEN" -H "Content-Type: application/json" --data-binary @- |
jq -r '"\(.different) of \(.inputs) answers change", (.results[] | "- \(.name)")'
```

```
2 of 17 answers change
- Substitute teacher: contract is valid
- Substitute teacher: contract is over
```

Files deleted in the pull request still count as saved. Up to 100 differences are listed; `"limit"` changes that.

## Deploy

The image is [`pondered/opa-playground`](https://hub.docker.com/r/pondered/opa-playground), for amd64 and arm64. It holds no policies and nothing of the sample. Put `docker-compose.prod.yml`, `.env` and your policy folder on the server and run:

```sh
docker compose -f docker-compose.prod.yml up -d --wait
```

Run it again to update to the latest image, or set `PLAYGROUND_VERSION=0.1.0` to stay on one version.

It listens on `127.0.0.1:4180` for an HTTPS proxy on the same machine. Set `PLAYGROUND_LISTEN=0.0.0.0:4180` for one elsewhere. Have the proxy send `X-Forwarded-Proto: https`, which makes the session cookie secure. The page loads nothing from other servers, so it works on a network without internet access.

### What protects the server

People type policies, and the server runs them. So:

- Builtins that reach the network, the environment or files are blocked: `http.send`, `net.lookup_ip_addr`, `opa.runtime`, `json.match_schema` and `json.verify_schema`. Policies that use them show an error. Schemas in `# METADATA` comments may only refer to themselves.
- An evaluation may take 10 seconds, a request 10 MB, and at most 4 evaluations run at once.
- The container runs as a normal user, read-only and without capabilities.

### Publishing the image

A push to `main` that changes the app runs all tests, then publishes `latest` and the version in [VERSION](VERSION). Raise that version for each release, or its tag is overwritten. The repository needs the secrets `DOCKERHUB_USERNAME` and `DOCKERHUB_TOKEN`.

## How it differs from play.openpolicyagent.org

[The Rego Playground](https://play.openpolicyagent.org) is the quickest way to try or share a snippet. This one is for the policies you run: it stays on your network, starts with your real files and folders, runs many inputs at once, and compares two versions.

## Limits

- It is for testing. Applications should ask OPA itself.
- Everyone shares one token, so there are no separate users and no record of who did what.
- Whoever logs in can read all mounted policies and data. Mount only what they may see.
- Edits are gone when the page is reloaded. Copy what you want to keep.
- For an error in a YAML file, the marked line can be off by one: it is the line OPA's YAML reader reports.

## Development

```sh
docker build --target test .    # unit tests and Rego tests
```

[tests/check_playground.py](tests/check_playground.py) checks the running demo in Chrome, and says how to start it. The app is Python's standard library and one HTML file, without a build step.
