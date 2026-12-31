"""OPA playground: evaluates edited policy + data + input with the real opa program.

Files are read from read-only mounts; edits are evaluated in a temp dir and thrown away.
Everything except the login page needs PLAYGROUND_TOKEN: the page logs in with it and gets a session,
other programs send it as a Bearer token.
"""
import base64
import hashlib
import hmac
import json
import os
import re
import signal
import subprocess
import sys
import tempfile
import threading
import time
from functools import lru_cache
from http.cookies import SimpleCookie
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from compare import compare

APP = Path(__file__).parent
# compose passes unset settings as empty strings, so empty means "use the default" everywhere.
POLICIES = Path(os.environ.get("POLICY_DIR") or "/policies")
DATA = Path(os.environ.get("DATA_DIR") or POLICIES)
EXAMPLES = Path(os.environ["EXAMPLES_FILE"]) if os.environ.get("EXAMPLES_FILE") else None
DEFAULT_QUERY = os.environ.get("DEFAULT_QUERY", "").strip()
CASE_ID_PATHS = [p.strip() for p in os.environ.get("CASE_ID_PATHS", "").split(",") if p.strip()]
OPA_URL = os.environ.get("OPA_URL", "").rstrip("/")
TOKEN = os.environ.get("PLAYGROUND_TOKEN", "")
LIVE_RELOAD = os.environ.get("LIVE_RELOAD") == "1"  # open pages follow the files on disk
PORT = int(os.environ.get("PORT") or 8080)
SESSION_SECONDS = 8 * 3600
COOKIE = "opa_playground"
MAX_BODY = 10 * 1024 * 1024  # same as in index.html
BATCH = 1000  # inputs per opa run
OPA_SLOTS = threading.BoundedSemaphore(4)  # opa processes at once
CAPABILITIES = Path(tempfile.gettempdir(), "capabilities.json")
DATA_TYPES = (".json", ".yaml", ".yml")
# Builtins that would let a policy reach the network, the environment or files of this server.
# The json.*_schema ones open {"$ref": "file:///..."}, which allow_net does not prevent.
FORBIDDEN_BUILTINS = {"http.send", "net.lookup_ip_addr", "opa.runtime", "json.match_schema", "json.verify_schema"}
VENDOR = {f"/{f.relative_to(APP).as_posix()}": f for f in (APP / "vendor").rglob("*") if f.suffix in (".js", ".css")}
HEADERS = {
    "Cache-Control": "no-store",
    "X-Content-Type-Options": "nosniff",
    "Referrer-Policy": "no-referrer",
}


def sign(expires: str) -> str:
    return hmac.new(TOKEN.encode(), expires.encode(), hashlib.sha256).hexdigest()


def new_session() -> str:
    """Signed expiry time: no server state, so it works with several replicas."""
    expires = str(int(time.time()) + SESSION_SECONDS)
    return f"{expires}.{sign(expires)}"


def valid_session(cookie_header: str) -> bool:
    morsel = SimpleCookie(cookie_header).get(COOKIE)
    expires, _, signature = (morsel.value if morsel else "").partition(".")
    return (hmac.compare_digest(signature.encode(), sign(expires).encode())
            and expires.isdigit() and int(expires) > time.time())


def content_security_policy(page: str) -> str:
    """Only the page's own script and style blocks may run, named by their hashes."""
    def hashes(tag: str) -> str:
        return " ".join(f"'sha256-{base64.b64encode(hashlib.sha256(body.encode()).digest()).decode()}'"
                        for body in re.findall(rf"<{tag}>(.*?)</{tag}>", page, re.S))
    return (f"default-src 'none'; script-src 'self' {hashes('script')}; style-src 'self' {hashes('style')}; "
            "connect-src 'self'; img-src 'self'; form-action 'self'; base-uri 'none'; frame-ancestors 'none'")


# ── Files ──

def write_capabilities() -> None:
    caps = json.loads(subprocess.run(["opa", "capabilities", "--current"], capture_output=True, check=True).stdout)
    caps["builtins"] = [b for b in caps["builtins"] if b["name"] not in FORBIDDEN_BUILTINS]
    caps["allow_net"] = []
    CAPABILITIES.write_text(json.dumps(caps))


def find_files(root: Path, suffixes: tuple) -> list:
    """Hidden files are skipped: Kubernetes mounts keep a second copy of everything in one."""
    return [f for f in sorted(root.rglob("*"))
            if f.suffix in suffixes and f.is_file() and f != EXAMPLES
            and not any(part.startswith(".") for part in f.relative_to(root).parts)]


def policy_files() -> list:
    return [f for f in find_files(POLICIES, (".rego",)) if not f.name.endswith("_test.rego")]


def read_policies() -> dict:
    return {f.relative_to(POLICIES).as_posix(): f.read_text() for f in policy_files()}


def read_data() -> dict:
    return {f.relative_to(DATA).as_posix(): f.read_text() for f in find_files(DATA, DATA_TYPES)}


def read_examples() -> list:
    if not EXAMPLES:
        return []
    items = items_of(json.loads(EXAMPLES.read_text()))
    wrapped = [i if isinstance(i, dict) and "input" in i else {"input": i} for i in items]
    return [{**e, "group": str(e.get("group") or "Examples"), "name": str(e.get("name") or f"Input {n}")}
            for n, e in enumerate(wrapped, 1)]


def write_tree(root: Path, files: dict, suffixes: tuple) -> None:
    root.mkdir()
    for name, body in files.items():
        path = (root / name).resolve()
        if not path.is_relative_to(root.resolve()):
            raise ValueError(f"bad path: {name}")
        if path.suffix not in suffixes:
            raise ValueError(f"bad file name: {name}. It must end in {' or '.join(suffixes)}")
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(body)


# ── Running opa ──

def opa(*args: str, cwd: str) -> subprocess.CompletedProcess:
    with OPA_SLOTS:  # the rest wait their turn
        return subprocess.run(["opa", *args], cwd=cwd, capture_output=True, text=True, timeout=10,
                              env={"PATH": os.environ["PATH"]})


def parse_errors(text: str) -> list | None:
    """The errors opa prints as JSON, or None if it printed something else."""
    try:
        return json.loads(text)["errors"]
    except (ValueError, KeyError, TypeError):
        return None


def with_hint(text: str) -> str:
    """Policies from before OPA 1.0 fail with messages that do not say why."""
    if re.search(r"`(if|contains)` keyword is required|import future\.keywords", text):
        text += "\n\nThis looks like Rego from before OPA 1.0. `opa fmt --v0-v1 --write <folder>` updates it."
    return text


def errors_of(text: str) -> str:
    """Keep 'file:line: message' of each error."""
    errors = parse_errors(text)
    if errors is None:
        return with_hint(text.strip())
    lines = []
    for e in errors:
        loc = e.get("location") or {}
        where = f"{loc['file']}:{loc.get('row')}: " if loc.get("file") else ""
        lines.append(where + e.get("message", ""))
    return with_hint("\n".join(lines))


def marks_of(text: str) -> list:
    """Where to mark errors in the editors."""
    marks = []
    for e in parse_errors(text) or []:
        loc, message = e.get("location") or {}, e.get("message", "")
        if loc.get("file"):
            marks.append({"file": loc["file"], "row": loc.get("row", 1), "message": message})
        elif found := re.match(r"(data/.+?\.ya?ml): (.*)", message, re.S):  # YAML errors carry no location
            line = re.search(r"line (\d+)", found[2])
            marks.append({"file": found[1], "row": int(line[1]) if line else 1, "message": found[2]})
    return marks


def failure(text: str) -> dict:
    return {"error": errors_of(text), "marks": marks_of(text)}


def prepare(req: dict, extra: frozenset = frozenset()) -> dict:
    """Fill in what the caller left out. Given policies and data replace the saved files of the same name.

    The page always sends every file and says so with only_given_files.
    """
    if unknown := set(req) - {"query", "input", "policies", "data", "only_given_files"} - extra:
        raise ValueError(f"unknown field: {', '.join(sorted(unknown))}")
    if "input" not in req and not extra:
        raise ValueError("input is missing")
    text = lambda v: v if isinstance(v, str) else json.dumps(v)
    given = {k: {name: text(v) for name, v in (req.get(k) or {}).items()} for k in ("policies", "data")}
    if not req.get("only_given_files"):
        given = {"policies": {**read_policies(), **given["policies"]}, "data": {**read_data(), **given["data"]}}
    return {**given, "input": text(req.get("input")),
            "query": str(req.get("query") or DEFAULT_QUERY or first_query(given["policies"]))}


def json_errors(req: dict) -> list:
    """OPA does not say on which line JSON is broken, so check it here."""
    found = []
    json_data = {f"data/{k}": v for k, v in req["data"].items() if k.endswith(".json")}
    for name, body in {"input": req["input"], **json_data}.items():
        try:
            json.loads(body)
        except ValueError as e:
            found.append({"file": name, "row": getattr(e, "lineno", 1), "message": f"invalid JSON: {getattr(e, 'msg', e)}"})
    return found


def outside_refs(schema) -> bool:
    """True if a JSON schema points to anything but itself."""
    if isinstance(schema, dict):
        for key, value in schema.items():
            if key in ("$ref", "$id", "id") and isinstance(value, str) and not value.startswith("#"):
                return True
            if key == "$schema" and not re.match(r"https?://json-schema\.org/", str(value)):
                return True
        schema = list(schema.values())
    return isinstance(schema, list) and any(outside_refs(s) for s in schema)


def schema_errors(policies: dict, cwd: str) -> dict | None:
    """Schemas in METADATA comments are opened while compiling, files of this server included.

    `opa inspect` reads the comments the way OPA does, without opening anything.
    """
    if not any("METADATA" in text for text in policies.values()):
        return None
    run = opa("inspect", "--annotations", "--format=json", "policies", cwd=cwd)
    if run.returncode:
        return failure(run.stdout or run.stderr)
    marks = [{"file": a["location"]["file"], "row": a["location"]["row"], "message": "a schema may only refer to itself (#/...)"}
             for a in json.loads(run.stdout).get("annotations") or [] if outside_refs(a["annotations"].get("schemas"))]
    return {"error": "\n".join(f"{m['file']}:{m['row']}: {m['message']}" for m in marks), "marks": marks} if marks else None


def write_request(tmp: str, req: dict) -> dict | None:
    """Puts the files of a request into the temp dir. Returns the errors that can be told before evaluating."""
    write_tree(Path(tmp, "policies"), req["policies"], (".rego",))
    write_tree(Path(tmp, "data"), req["data"], DATA_TYPES)
    if broken := json_errors(req):
        return {"error": "\n".join(f"{b['file']}:{b['row']}: {b['message']}" for b in broken), "marks": broken}
    return schema_errors(req["policies"], tmp)


def evaluate(req: dict) -> dict:
    req = prepare(req)
    with tempfile.TemporaryDirectory() as tmp:
        if failed := write_request(tmp, req):
            return failed
        Path(tmp, "input.json").write_text(req["input"])
        run = opa("eval", f"--capabilities={CAPABILITIES}", "--format=json", "--coverage", "-d", "policies", "-d", "data",
                  "-i", "input.json", "--", req["query"], cwd=tmp)
        if run.returncode != 0:
            return failure(run.stdout or run.stderr)
        out = json.loads(run.stdout)
        lint = opa("check", f"--capabilities={CAPABILITIES}", "--strict", "--format=json", "policies", cwd=tmp)
        lint_text = (lint.stdout or lint.stderr) if lint.returncode else ""
        return {
            "defined": bool(out.get("result")),
            "result": out["result"][0]["expressions"][0]["value"] if out.get("result") else None,
            "coverage": {k.removeprefix("policies/"): v for k, v in out["coverage"]["files"].items()},
            "lint": errors_of(lint_text),
            "marks": marks_of(lint_text),
        }


def items_of(value) -> list:
    """One input, a list of inputs, or {"calls": [...]} / {"inputs": [...]}."""
    if isinstance(value, dict):
        return next((value[k] for k in ("calls", "inputs") if isinstance(value.get(k), list)), [value])
    return value if isinstance(value, list) else [value]


def cases_of(text: str) -> list:
    """Each input may be wrapped in {"input": ..., "name": ...}."""
    return [{"input": i["input"], "name": i.get("name")} if isinstance(i, dict) and "input" in i else {"input": i, "name": None}
            for i in items_of(json.loads(text))]


def evaluate_many(req: dict) -> dict:
    """The query's answer for every input."""
    req = prepare(req)
    query = f"[r | some c in input; v := [x | x := {req['query']}\nwith input as c]; r := {{\"value\": v}}]"
    with tempfile.TemporaryDirectory() as tmp:
        if failed := write_request(tmp, req):
            return failed
        cases, results = cases_of(req["input"]), []
        for i in range(0, len(cases), BATCH):
            Path(tmp, "input.json").write_text(json.dumps([c["input"] for c in cases[i:i + BATCH]]))
            run = opa("eval", f"--capabilities={CAPABILITIES}", "--format=json", "-d", "policies", "-d", "data",
                      "-i", "input.json", "--", query, cwd=tmp)
            if run.returncode != 0:
                return failure(run.stdout or run.stderr)
            results += json.loads(run.stdout)["result"][0]["expressions"][0]["value"]
    return {"cases": [{**c, "defined": bool(r["value"]), "result": r["value"][0] if r["value"] else None}
                      for c, r in zip(cases, results, strict=True)]}


def compare_versions(req: dict) -> dict:
    """Two versions, a and b. What both share (query, input, policies, data) may be given once, next to them."""
    options = {"a", "b", "group_by", "only_different", "limit"}
    shared = {k: v for k, v in req.items() if k not in options}
    sides = {}
    for side in ("a", "b"):
        own = req.get(side) or {}
        both = {k: {**(shared.get(k) or {}), **(own.get(k) or {})} for k in ("policies", "data")}
        sides[side] = evaluate_many({**shared, **own, **both})
    if failed := {s: r for s, r in sides.items() if "error" in r}:
        return {"error": "\n".join(f"{s}: {r['error']}" for s, r in failed.items())}
    return compare(sides["a"]["cases"], sides["b"]["cases"], CASE_ID_PATHS, req.get("group_by"),
                   req.get("only_different", True), int(req.get("limit", 100)))


def fmt(req: dict) -> dict:
    with tempfile.TemporaryDirectory() as tmp:
        Path(tmp, "policy.rego").write_text(req["policy"])
        run = opa("fmt", "policy.rego", cwd=tmp)
        return {"error": errors_of(run.stderr)} if run.returncode else {"policy": run.stdout}


# ── What a policy defines and uses ──

@lru_cache(maxsize=2000)
def outline(text: str) -> tuple:
    """(package path, rule names, function names), read from the text: running opa for every file would be slow."""
    text = re.sub(r"`[^`]*`", '""', text)
    package = re.search(r"^\s*package[ \t]+([^\s#;]+)", text, re.M)
    path = tuple(a or b for a, b in re.findall(r'(\w+)|\["([^"]+)"\]', package[1])) if package else ()
    rules, functions = {}, {}
    for name, bracket in re.findall(r"^(?:default[ \t]+)?([A-Za-z_]\w*)(?:\.\w+)*(\()?", text, re.M):
        if name not in ("package", "import", "else", "default"):
            (functions if bracket else rules)[name] = True
    return path, tuple(rules), tuple(functions)


def query_text(path: tuple) -> str:
    return "data" + "".join(f".{p}" if re.fullmatch(r"[A-Za-z_]\w*", p) else f"[{json.dumps(p)}]" for p in path)


def queries_of(policies: dict) -> list:
    """Queries worth suggesting: every package and every rule, from the top of the tree down."""
    found = {}
    for path, rules, _ in map(outline, policies.values()):
        if path and rules:
            found.setdefault(path, {}).update(dict.fromkeys(rules))
    return [query_text(q) for path in sorted(found, key=lambda p: (len(p), p)) for q in (path, *((*path, r) for r in found[path]))]


def first_query(policies: dict) -> str:
    return next(iter(queries_of(policies)), "data")


def parse_data(files: dict) -> dict:
    """The contents of data files by name. Files that cannot be read are left out."""
    values, yaml = {}, {}
    for name, text in files.items():
        if not name.endswith(".json"):
            yaml[name] = text
            continue
        try:
            values[name] = json.loads(text)
        except ValueError:
            pass
    if yaml:  # Python has no YAML reader, OPA does
        with tempfile.TemporaryDirectory() as tmp:
            Path(tmp, "input.json").write_text(json.dumps(yaml))
            run = opa("eval", "--format=json", "-i", "input.json", "--",
                      "{name: value | some name, text in input; value := yaml.unmarshal(text)}", cwd=tmp)
        if run.returncode == 0:
            values.update(json.loads(run.stdout)["result"][0]["expressions"][0]["value"])
    return values


def object_get(node) -> dict | None:
    """object.get(input, ["user", "job"], "") reads input.user.job: the reference it stands for."""
    if not (isinstance(node, list) and len(node) == 4 and all(isinstance(n, dict) for n in node)):
        return None
    name, value, path = node[:3]
    keys = path.get("value") if path.get("type") == "array" else [path]
    if (name.get("type") == value.get("type") == "ref" and [p["value"] for p in name["value"]] == ["object", "get"]
            and all(k.get("type") == "string" for k in keys)):
        return {**value, "value": value["value"] + keys}
    return None


def find_refs(node):
    """All references in an AST, including references nested inside other references."""
    if longer := object_get(node):
        yield longer
        node = [longer["value"], node[3]]
    if isinstance(node, dict):
        if node.get("type") == "ref":
            yield node
        node = list(node.values())
    if isinstance(node, list):
        for child in node:
            yield from find_refs(child)


def overlaps(a, b) -> bool:
    """One path contains the other. None stands for a part that is decided at runtime."""
    return all(x is None or y is None or x == y for x, y in zip(a, b))


def policy_ref(path: tuple, packages: dict) -> tuple | None:
    """The part of a data path that names a rule or package, or None if the path is not about a policy."""
    for package, rules in sorted(packages.items(), key=lambda p: -len(p[0])):
        if not overlaps(path, package):
            continue
        if len(path) <= len(package):
            return path
        if path[len(package)] is None or path[len(package)] in rules:
            return path[:len(package) + 1]
    return None


def lookup(value, path: tuple):
    for key in path:
        value = value.get(key) if isinstance(value, dict) else None
    return value


def data_source(path: tuple, values: dict) -> dict:
    """Which data files a path is read from, and what is there now."""
    sources = []
    for name, value in values.items():
        folder = Path(name).parent.parts
        rest = path[len(folder):]
        if overlaps(path, folder) and (not rest or rest[0] is None or (isinstance(value, dict) and rest[0] in value)):
            sources.append((name, value, rest))
    if None in path or len(sources) != 1:
        return {"files": [s[0] for s in sources], "key": list(sources[0][2] if len(sources) == 1 else path)}
    name, value, rest = sources[0]
    value = lookup(value, rest)
    text = json.dumps(value, ensure_ascii=False)
    if len(text) > 60 and isinstance(value, (dict, list)):
        text = f"{len(value)} {'keys' if isinstance(value, dict) else 'items'}"
    return {"files": [name], "key": list(rest), **({} if value is None else {"value": text[:200]})}


def uses(req: dict) -> dict:
    """Which input fields, data files and other policies one policy file refers to."""
    policy = req["policy"]
    given = prepare({k: v for k, v in req.items() if k != "policy"}, frozenset({"policy"}))
    with tempfile.TemporaryDirectory() as tmp:
        Path(tmp, "policy.rego").write_text(policy)
        run = opa("parse", "--format=json", "--json-include=locations", "policy.rego", cwd=tmp)
    if run.returncode:
        return {"error": errors_of(run.stderr)}
    module = json.loads(run.stdout)

    packages = {}
    for path, rules, functions in map(outline, [*given["policies"].values(), policy]):
        packages.setdefault(path, set()).update(rules, functions)
    packages.pop((), None)

    # Shortcuts such as `rules := data.orders.rules` or `import data.common as c`.
    aliases, definitions = {}, {}
    for imp in module.get("imports") or []:
        path = imp["path"]["value"]
        aliases[imp.get("alias") or path[-1]["value"]] = path
    for rule in module.get("rules") or []:
        head = rule["head"]
        value = head.get("value") or {}
        if value.get("type") == "ref" and len(head.get("ref", [])) == 1 and not head.get("args"):
            aliases[head["ref"][0]["value"]] = value["value"]
            definitions[id(value)] = head["ref"][0]["value"]

    refs = list(find_refs(module.get("rules") or []))
    extended = {ref["value"][0].get("value") for ref in refs if ref["value"][0]["type"] == "var"}
    found = {}
    for ref in refs:
        parts = ref["value"]
        for _ in range(10):  # a shortcut may point to another shortcut
            if not isinstance(parts[0].get("value"), str) or parts[0]["value"] not in aliases:
                break
            parts = aliases[parts[0]["value"]] + parts[1:]
        root = parts[0].get("value")
        if root not in ("input", "data") or (root == "data" and definitions.get(id(ref)) in extended):
            continue  # a shortcut used as `rules.limit` is counted there, any other where it is defined
        path = tuple(p["value"] if p["type"] == "string" else None for p in parts[1:])  # None = decided at runtime
        if root == "data" and (rule := policy_ref(path, packages)) is not None:
            root, path = "policy", rule
        found.setdefault((root, *path), set()).add(ref["location"]["row"])
    # Drop a path when a longer one covers the same line: input.user vs input.user.role.
    kept = {path: rows for path, rows in found.items()
            if not any(other[:len(path)] == path and other != path and rows <= more for other, more in found.items())}
    values = parse_data(given["data"]) if any(path[0] == "data" for path in kept) else {}
    refs = [{"root": path[0], "path": path[1:], "lines": sorted(rows),
             **(data_source(path[1:], values) if path[0] == "data" else {})} for path, rows in kept.items()]
    return {"refs": sorted(refs, key=lambda r: [str(p) for p in r["path"]])}


# ── What is on disk ──

def disk_version() -> str:
    """Changes when a policy, data or example file changes on disk."""
    paths = [*policy_files(), *find_files(DATA, DATA_TYPES), *([EXAMPLES] if EXAMPLES and EXAMPLES.exists() else [])]
    stats = [(str(p), s.st_mtime_ns, s.st_size) for p in paths if (s := p.stat())]
    return hashlib.sha256(repr(stats).encode()).hexdigest()[:16]


def files() -> dict:
    """Everything the page starts with. What is missing is said in `notes`, and the page still works."""
    policies, data, examples, notes = read_policies(), read_data(), [], []
    if not policies:
        notes.append(f"No .rego files found in {POLICIES}. Mount your policy folder there.")
    if not data:
        notes.append(f"No data files (.json, .yaml) found in {DATA}. Policies that read data get undefined.")
    try:
        examples = read_examples()
        if not examples:
            notes.append("EXAMPLES_FILE holds no inputs." if EXAMPLES else "No examples: EXAMPLES_FILE is not set. Type an input, or load a file on the Compare page.")
    except (OSError, ValueError) as e:
        notes.append(f"Cannot read EXAMPLES_FILE: {e}")
    return {"policies": policies, "data": data, "examples": examples, "notes": notes, "queries": queries_of(policies),
            "default_query": DEFAULT_QUERY or first_query(policies), "case_id_paths": CASE_ID_PATHS, "opa_url": OPA_URL}


# ── HTTP ──

class Server(ThreadingHTTPServer):
    daemon_threads = True
    request_queue_size = 128  # the default of 5 drops connections when several requests arrive together


ACTIONS = {"/api/eval": evaluate, "/api/eval-many": evaluate_many, "/api/compare": compare_versions,
           "/api/fmt": fmt, "/api/uses": uses, "/api/login": None, "/api/logout": None}


class Handler(BaseHTTPRequestHandler):
    timeout = 30

    def reply(self, body: bytes, kind: str, status: int = 200, extra: dict | None = None):
        self.send_response(status)
        for name, value in {**HEADERS, "Content-Security-Policy": "default-src 'none'; frame-ancestors 'none'", **(extra or {})}.items():
            self.send_header(name, value)
        self.send_header("Content-Type", kind)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def json(self, value, status: int = 200, extra: dict | None = None):
        self.reply(json.dumps(value).encode(), "application/json", status, extra)

    def page(self, name: str):
        body = (APP / name).read_text()
        self.reply(body.encode(), "text/html; charset=utf-8", extra={"Content-Security-Policy": content_security_policy(body)})

    def logged_in(self) -> bool:
        return valid_session(self.headers.get("Cookie", ""))

    def has_token(self) -> bool:
        """Programs send the token itself instead of logging in."""
        scheme, _, token = self.headers.get("Authorization", "").partition(" ")
        if scheme.lower() != "bearer":
            return False
        if hmac.compare_digest(token.strip().encode(), TOKEN.encode()):
            return True
        time.sleep(1)
        return False

    def login(self, req: dict):
        if not hmac.compare_digest(str(req.get("token", "")).encode(), TOKEN.encode()):
            time.sleep(1)
            return self.json({"error": "Wrong token"}, 401)
        cookie = f"{COOKIE}={new_session()}; Max-Age={SESSION_SECONDS}; Path=/; HttpOnly; SameSite=Strict"
        if self.headers.get("X-Forwarded-Proto") == "https":   # set by an HTTPS proxy
            cookie += "; Secure"
        self.json({}, extra={"Set-Cookie": cookie})

    def do_GET(self):
        if self.path == "/":
            self.page("index.html" if self.logged_in() else "login.html")
        elif self.path == "/healthz":
            self.json({"ok": True})
        elif self.path in VENDOR:   # the version is in the path, so browsers may keep these
            kind = "text/css" if self.path.endswith(".css") else "text/javascript"
            self.reply(VENDOR[self.path].read_bytes(), f"{kind}; charset=utf-8", extra={"Cache-Control": "public, max-age=31536000, immutable"})
        elif self.path == "/api/files" and not (self.logged_in() or self.has_token()):
            self.json({"error": "Session expired, or a wrong or missing token"}, 401)
        elif self.path == "/api/files":
            try:
                # The version is read first: a change in between is then noticed on the next check.
                version = {"version": disk_version()} if LIVE_RELOAD else {}
                self.json({**files(), **version})
            except (OSError, ValueError) as e:
                self.json({"error": f"Cannot read policies or data: {e}"}, 503)
        elif self.path == "/api/version" and LIVE_RELOAD:
            try:
                self.json({"version": disk_version()} if self.logged_in() or self.has_token() else {})
            except OSError:   # a file was replaced at this moment
                self.json({})
        else:
            self.send_error(404)

    def do_POST(self):
        if self.path not in ACTIONS:
            return self.send_error(404)
        action = ACTIONS[self.path]
        # Requiring JSON makes browsers block cross-site calls from other pages.
        if self.headers.get("Content-Type", "").split(";")[0].strip() != "application/json":
            return self.json({"error": "Send the header Content-Type: application/json"}, 415)
        if self.path == "/api/logout":
            return self.json({}, extra={"Set-Cookie": f"{COOKIE}=; Max-Age=0; Path=/; HttpOnly; SameSite=Strict"})
        program = self.has_token()
        if action and not program and not self.logged_in():
            return self.json({"error": "Session expired, or a wrong or missing token"}, 401)
        try:
            length = int(self.headers.get("Content-Length", 0))
            if not 0 <= length <= (MAX_BODY if action else 4096):
                return self.json({"error": "Request too large"}, 413)
            req = json.loads(self.rfile.read(length))
            if not isinstance(req, dict):
                raise ValueError("expected a JSON object")
            if not action:
                return self.login(req)
            result = action(req)
        except subprocess.TimeoutExpired:
            result = {"error": "Evaluation took longer than 10 s"}
        except (KeyError, TypeError, ValueError, AttributeError, RecursionError, OSError) as e:
            result = {"error": f"Bad request: {e}"}
        self.json(result, 400 if program and "error" in result else 200)  # the page shows errors itself

    def log_message(self, *args):
        pass


if __name__ == "__main__":
    if not TOKEN:
        raise SystemExit("PLAYGROUND_TOKEN is not set")
    write_capabilities()
    print(f"OPA playground is listening on port {PORT}", flush=True)
    signal.signal(signal.SIGTERM, lambda *_: sys.exit(0))  # otherwise docker waits 10 s to stop us
    Server(("0.0.0.0", PORT), Handler).serve_forever()
