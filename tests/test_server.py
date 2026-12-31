"""The server: what it must refuse, how it reads files, and that it works with any policy layout.

    docker build --target test .        or, with opa installed:  python -m unittest discover -s tests
"""
import json
import os
import subprocess
import sys
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from pathlib import Path
from unittest import mock

HERE = Path(__file__).resolve().parent
sys.path.insert(0, os.environ.get("APP_DIR") or str(HERE.parent / "app"))
os.environ["PLAYGROUND_TOKEN"] = "test-token"
import compare  # noqa: E402
import server  # noqa: E402

LAYOUT = HERE / "other_layout"


def setUpModule():
    server.write_capabilities()


def evaluate(policy, query="data.t.x", data=None, value=None, name="t.rego"):
    return server.evaluate({"policies": {name: policy}, "data": data or {}, "input": value or {}, "query": query, "only_given_files": True})


class Folder(unittest.TestCase):
    """Runs with the files given in FILES as the mounted folder."""
    FILES = {}

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        for name, body in self.FILES.items():
            (self.root / name).parent.mkdir(parents=True, exist_ok=True)
            (self.root / name).write_text(body)
        for patch in (mock.patch.object(server, "POLICIES", self.root), mock.patch.object(server, "DATA", self.root)):
            patch.start()
            self.addCleanup(patch.stop)


class Sandbox(unittest.TestCase):
    def test_blocked_builtins(self):
        for call in ('http.send({"method": "GET", "url": "http://127.0.0.1"})', 'net.lookup_ip_addr("localhost")', "opa.runtime()",
                     'json.match_schema({}, {"$ref": "file:///etc/passwd"})', 'json.verify_schema({"$ref": "file:///etc/passwd"})'):
            name = call.split("(")[0]
            with self.subTest(name):
                self.assertIn(f"undefined function {name}", evaluate(f"package t\n\nx := {call}\n").get("error", ""))
                self.assertIn(f"undefined function {name}", evaluate("package t\n\ny := 1\n", call).get("error", ""))
                many = server.evaluate_many({"policies": {}, "data": {}, "input": [{}], "query": call, "only_given_files": True})
                self.assertIn(f"undefined function {name}", many.get("error", ""))

    def test_no_new_builtin_reaches_outside(self):
        """Fails when a new OPA version adds a builtin that somebody should look at first."""
        caps = json.loads(subprocess.run(["opa", "capabilities", "--current"], capture_output=True, check=True).stdout)
        seen = {b["name"] for b in caps["builtins"] if b.get("nondeterministic")}
        harmless = {"io.jwt.decode_verify", "io.jwt.encode_sign", "io.jwt.encode_sign_raw", "rand.intn", "time.now_ns", "uuid.rfc4122"}
        self.assertEqual(seen - harmless, server.FORBIDDEN_BUILTINS)

    def test_schema_comments_cannot_open_files(self):
        with tempfile.NamedTemporaryFile("w", suffix=".json") as secret:
            secret.write('{"type": "string"}')
            secret.flush()
            url = "file://" + secret.name
            for schema in ({"$ref": url}, {"$id": url, "$ref": "#"}, {"properties": {"a": {"$ref": url}}}, {"$schema": url}):
                for text in (json.dumps(schema), json.dumps(schema).replace("$", "\\x24")):
                    with self.subTest(text):
                        policy = f"# METADATA\n# schemas:\n#   - input: {text}\npackage t\n\nx := input.foo\n"
                        self.assertIn("a schema may only refer to itself", evaluate(policy).get("error", ""))

    def test_harmless_schema_comments_work(self):
        policy = '# METADATA\n# schemas:\n#   - input: {"properties": {"id": {"type": "string"}, "foo": {"$ref": "#/properties/id"}}}\npackage t\n\nx := input.foo\n'
        self.assertEqual(evaluate(policy, value={"foo": "a"}).get("result"), "a")

    def test_paths_stay_in_the_temp_folder(self):
        for name in ("../x.rego", "a/../../x.rego", "/tmp/x.rego"):
            with self.subTest(name), self.assertRaisesRegex(ValueError, "bad path"):
                evaluate("package t\n", name=name)
        with self.assertRaisesRegex(ValueError, "bad path"):
            evaluate("package t\n", data={"../x.json": "{}"})

    def test_only_policy_and_data_files(self):
        with self.assertRaisesRegex(ValueError, "bad file name"):
            evaluate("package t\n", data={"bundle.tar.gz": "x"})

    def test_time_limit(self):
        real = subprocess.run
        with mock.patch.object(server.subprocess, "run", lambda *a, **k: real(*a, **{**k, "timeout": 1})):
            with self.assertRaises(subprocess.TimeoutExpired):
                evaluate("package t\n\nx := count([1 | some a in numbers.range(1, 100000); some b in numbers.range(1, 100000); a == b + 200000])\n")

    def test_opa_gets_no_secrets(self):
        with mock.patch.object(server.subprocess, "run") as run:
            server.opa("version", cwd="/")
        self.assertEqual(set(run.call_args.kwargs["env"]), {"PATH"})

    def test_does_not_start_without_a_token(self):
        run = subprocess.run([sys.executable, server.__file__], env={"PATH": os.environ["PATH"]}, capture_output=True, text=True, timeout=10)
        self.assertNotEqual(run.returncode, 0)
        self.assertIn("PLAYGROUND_TOKEN is not set", run.stderr)


class Http(Folder):
    FILES = {"a.rego": "package a\n\nx := 1\n"}

    def setUp(self):
        super().setUp()
        self.httpd = server.Server(("127.0.0.1", 0), server.Handler)
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()
        self.addCleanup(self.httpd.server_close)
        self.addCleanup(self.httpd.shutdown)

    def call(self, path, body=None, **headers):
        """(status, headers, body)"""
        headers = {k.replace("_", "-"): v for k, v in headers.items()}
        data = None if body is None else body if isinstance(body, bytes) else json.dumps(body).encode()
        if data is not None:
            headers.setdefault("Content-Type", "application/json")
        request = urllib.request.Request(f"http://127.0.0.1:{self.httpd.server_port}{path}", data=data, headers=headers)
        try:
            with urllib.request.urlopen(request, timeout=20) as r:
                return r.status, r.headers, r.read()
        except urllib.error.HTTPError as e:
            with e:
                return e.code, e.headers, e.read()

    def test_wrong_or_missing_token(self):
        for headers in ({}, {"Authorization": "Bearer wrong"}, {"Authorization": "Basic test-token"}, {"Cookie": "opa_playground=9999999999.bad"}):
            for path, body in (("/api/files", None), ("/api/eval", {"input": {}}), ("/api/uses", {"policy": "package a"})):
                with self.subTest(path, headers=headers):
                    self.assertEqual(self.call(path, body, **headers)[0], 401)
        self.assertEqual(self.call("/api/login", {"token": "wrong"})[0], 401)

    def test_session(self):
        status, headers, _ = self.call("/api/login", {"token": "test-token"})
        cookie = headers["Set-Cookie"]
        self.assertEqual(status, 200)
        self.assertIn("HttpOnly; SameSite=Strict", cookie)
        self.assertNotIn("Secure", cookie)
        self.assertIn("Secure", self.call("/api/login", {"token": "test-token"}, X_Forwarded_Proto="https")[1]["Set-Cookie"])
        self.assertEqual(self.call("/api/files", Cookie=cookie.split(";")[0])[0], 200)
        old = f"{server.COOKIE}=1.{server.sign('1')}"
        self.assertEqual(self.call("/api/files", Cookie=old)[0], 401, "an expired session")

    def test_only_json_and_size(self):
        auth = {"Authorization": "Bearer test-token"}
        self.assertEqual(self.call("/api/eval", b"{}", Content_Type="text/plain", **auth)[0], 415)
        self.assertEqual(self.call("/api/eval", b"[" * 100_000, **auth)[0], 400)
        self.assertEqual(self.call("/api/login", {"token": "x" * 5000})[0], 413)
        with mock.patch.object(server, "MAX_BODY", 100):
            self.assertEqual(self.call("/api/eval", {"input": "x" * 200}, **auth)[0], 413)

    def test_headers_and_pages(self):
        status, headers, body = self.call("/")
        self.assertEqual(status, 200)
        self.assertIn(b"Access token", body)
        policy = headers["Content-Security-Policy"]
        self.assertNotIn("unsafe", policy)
        self.assertNotIn("http", policy)
        self.assertIn("frame-ancestors 'none'", policy)
        self.assertEqual(headers["X-Content-Type-Options"], "nosniff")
        self.assertEqual(self.call("/healthz")[0], 200)
        self.assertEqual(self.call("/server.py")[0], 404)
        self.assertEqual(self.call("/vendor/../server.py")[0], 404)
        page = (server.APP / "index.html").read_text()
        self.assertNotIn("https://", page, "nothing may come from another server")
        for path in server.re.findall(r'(?:src|href)="(/[^"]+)"', page):
            self.assertEqual(self.call(path)[0], 200, path)

    def test_evaluate_and_errors(self):
        auth = {"Authorization": "Bearer test-token"}
        status, _, body = self.call("/api/eval", {"input": {}}, **auth)
        self.assertEqual((status, json.loads(body)["result"]), (200, {"x": 1}))
        status, _, body = self.call("/api/eval", {"input": {}, "policies": {"../a.rego": ""}}, **auth)
        self.assertEqual(status, 400)
        self.assertIn("bad path", json.loads(body)["error"])

    def test_live_reload_is_off_by_default(self):
        self.assertEqual(self.call("/api/version", Authorization="Bearer test-token")[0], 404)


class Files(Folder):
    FILES = {
        "orders/policy.rego": "package orders\n\nimport data.common\n\nlimit := data.orders_rules.limit\n\nallow if input.amount <= limit\n\nallow if common.open\n\nallow if data.crews[input.team].vip\n\nsizes := data.nested.deep.sizes\n\nok if sizes\n",
        "orders/policy_test.rego": "package orders_test\n",
        "orders_rules/limits.yaml": "limit: 10\n",
        "common.json": '{"common": {"open": false}}',
        "crews/data.json": '{"red": {"vip": true}}',
        "nested/x.yml": "deep:\n  sizes: [small, large]\n",
        ".hidden/copy.json": '{"common": 1}',
        "..data/copy.rego": "package copy\n",
        "notes.txt": "x",
    }

    def test_every_kind_of_data_file(self):
        self.assertEqual(list(server.read_policies()), ["orders/policy.rego"])
        self.assertEqual(list(server.read_data()), ["common.json", "crews/data.json", "nested/x.yml", "orders_rules/limits.yaml"])
        result = server.evaluate({"input": {"amount": 5}, "query": "[data.orders.allow, data.nested.deep.sizes]"})
        self.assertEqual(result["result"], [True, ["small", "large"]])

    def test_uses(self):
        refs = {(r["root"], *r["path"]): r for r in server.uses({"policy": self.FILES["orders/policy.rego"]})["refs"]}
        self.assertIn(("input", "amount"), refs)
        limit = refs["data", "orders_rules", "limit"]
        self.assertEqual((limit["files"], limit["key"], limit["value"]), (["orders_rules/limits.yaml"], ["limit"], "10"))
        self.assertEqual(refs["data", "common", "open"]["files"], ["common.json"])
        self.assertEqual(refs["data", "crews", None, "vip"]["files"], ["crews/data.json"])
        self.assertEqual(refs["data", "nested", "deep", "sizes"]["value"], '["small", "large"]')

    def test_uses_tells_policies_from_data(self):
        policy = 'package main\n\nimport data.orders\n\na if orders.allow\n\nb := data.orders[input.rule]\n\nc := data.missing.x\n\nd := data.crews\n'
        refs = {(r["root"], *r["path"]): r for r in server.uses({"policy": policy})["refs"]}
        self.assertIn(("policy", "orders", "allow"), refs)
        self.assertIn(("policy", "orders", None), refs)
        self.assertEqual(refs["data", "missing", "x"]["files"], [])
        self.assertEqual(refs["data", "crews"]["files"], ["crews/data.json"])

    def test_uses_understands_object_get(self):
        policy = 'package main\n\na := object.get(input, ["user", "job"], "")\n\nb := object.get(input.user, "id", input.other)\n\nc := object.get(input, input.key, "")\n'
        paths = {tuple(r["path"]) for r in server.uses({"policy": policy})["refs"]}
        self.assertEqual(paths, {("user", "job"), ("user", "id"), ("other",), ("key",)})

    def test_errors_are_marked(self):
        json_error = evaluate("package t\n\nx := 1\n", data={"a.json": '{\n"a": \n}'})
        self.assertEqual((json_error["marks"][0]["file"], json_error["marks"][0]["row"]), ("data/a.json", 3))
        yaml_error = evaluate("package t\n\nx := 1\n", data={"a.yaml": "a: 1\nb: [2\nc: 3\n"})
        self.assertEqual(yaml_error["marks"][0]["file"], "data/a.yaml")
        policy_error = evaluate("package t\n\nx := \n\ny := 2\n")
        self.assertEqual(policy_error["marks"][0]["file"], "policies/t.rego")

    def test_missing_folders_and_examples(self):
        empty = self.root / "empty"
        with mock.patch.object(server, "POLICIES", empty), mock.patch.object(server, "DATA", empty):
            found = server.files()
        self.assertEqual((found["policies"], found["data"], len(found["notes"]), found["default_query"]), ({}, {}, 3, "data"))
        with mock.patch.object(server, "EXAMPLES", self.root / "missing.json"):
            self.assertIn("Cannot read EXAMPLES_FILE", server.files()["notes"][0])
        with mock.patch.object(server, "EXAMPLES", self.root / "crews/data.json"):
            self.assertEqual(server.read_examples(), [{"input": {"red": {"vip": True}}, "group": "Examples", "name": "Input 1"}])
            self.assertNotIn("crews/data.json", server.read_data())


class OtherLayout(unittest.TestCase):
    """Policies that look nothing like the sample: no data, no examples."""

    def setUp(self):
        for name in ("POLICIES", "DATA"):
            patch = mock.patch.object(server, name, LAYOUT)
            patch.start()
            self.addCleanup(patch.stop)

    def test_queries_come_from_the_policies(self):
        found = server.files()
        self.assertEqual(found["default_query"], "data.httpapi.authz")
        self.assertEqual(found["queries"], ["data.httpapi.authz", "data.httpapi.authz.allow", "data.kubernetes.admission", "data.kubernetes.admission.deny"])

    def test_old_and_new_syntax_together(self):
        result = server.evaluate({"input": {"token": {"role": "admin"}}, "query": "[data.httpapi.authz.allow, data.kubernetes.admission.deny]"})
        self.assertEqual((result["result"], result["lint"]), ([True, []], ""))

    def test_syntax_from_before_the_import_gets_a_hint(self):
        self.assertIn("opa fmt --v0-v1", evaluate("package t\n\nx { input.a == 1 }\n")["error"])
        self.assertIn("opa fmt --v0-v1", server.fmt({"policy": "package t\n\nx { input.a == 1 }\n"})["error"])

    def test_compare(self):
        policy = (LAYOUT / "http/authz.rego").read_text()
        answer = server.compare_versions({"query": "data.httpapi.authz.allow", "group_by": "input.method",
                                          "input": [{"method": "GET", "path": ["public"]}, {"method": "PUT", "path": ["public"]}],
                                          "b": {"policies": {"http/authz.rego": policy.replace('input.method == "GET"', 'input.method == "PUT"')}}})
        self.assertEqual((answer["different"], len(answer["groups"])), (2, 2))


class Outline(unittest.TestCase):
    def test_names(self):
        text = '# package no\npackage a["b-c"].d\n\nimport data.x\n\ndefault allow := false\n\nallow if {\n\tinput.x\n} else := 1\n\ndeny contains m if m := `\nfake := 1\n`\n\nf(x) := x\n\nq.r.s := 1\n'
        self.assertEqual(server.outline(text), (("a", "b-c", "d"), ("allow", "deny", "q"), ("f",)))
        self.assertEqual(server.queries_of({"a": text})[:2], ['data.a["b-c"].d', 'data.a["b-c"].d.allow'])


class Matching(unittest.TestCase):
    PATHS = ["input.user.id", "input.app"]

    def case(self, user, app="x", name=None):
        return {"input": {"user": {"id": user}, "app": app}, "name": name, "defined": True, "result": user}

    def test_name_then_paths_then_position(self):
        a, b = [self.case(1, name="one"), self.case(2, name="two")], [self.case(2, name="two"), self.case(1, name="one")]
        self.assertEqual([p[0] for p in compare.pair_up(a, b, self.PATHS)], ["one", "two"])
        a, b = [self.case("u1"), self.case("u1", "y")], [self.case("u1", "y"), self.case("u1")]
        pairs = compare.pair_up(a, b, self.PATHS)
        self.assertEqual([p[0] for p in pairs], ["u1 · x", "u1 · y"])
        self.assertTrue(all(x["input"] == y["input"] for _, x, y in pairs))
        self.assertEqual([p[0] for p in compare.pair_up(a, b, [])], ["Input 1", "Input 2"])


if __name__ == "__main__":
    unittest.main()
