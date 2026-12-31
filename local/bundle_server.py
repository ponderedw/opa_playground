"""For the demo only: hands the policies and data of the sample to OPA as one bundle.

OPA asks for it every second, so every saved file is live at once. OPA's own --watch misses files in
folders created after the start. On any error OPA keeps its last good bundle.
In a bundle OPA only reads data files named data.json or data.yaml.
"""
import gzip
import hashlib
import io
import os
import tarfile
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path


def bundle() -> bytes:
    tar_buffer = io.BytesIO()
    with tarfile.open(fileobj=tar_buffer, mode="w") as tar:
        for root, names in ((os.environ["POLICY_DIR"], ("*.rego",)), (os.environ["DATA_DIR"], ("data.json", "data.yaml"))):
            for file in sorted(f for name in names for f in Path(root).rglob(name) if not f.name.endswith("_test.rego")):
                body = file.read_bytes()
                info = tarfile.TarInfo(file.relative_to(root).as_posix())
                info.size = len(body)
                tar.addfile(info, io.BytesIO(body))
    return gzip.compress(tar_buffer.getvalue(), mtime=0)  # fixed mtime => stable ETag


class Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        if self.path != "/bundle.tar.gz":
            return self.send_error(404)
        try:
            body = bundle()
        except OSError as e:
            print(f"{self.path}: {e}", flush=True)
            return self.send_error(503)
        etag = f'"{hashlib.sha256(body).hexdigest()}"'
        unchanged = self.headers.get("If-None-Match") == etag
        self.send_response(304 if unchanged else 200)
        self.send_header("ETag", etag)
        if not unchanged:
            self.send_header("Content-Type", "application/gzip")
            self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        if not unchanged:
            self.wfile.write(body)

    def log_message(self, *args):
        pass


if __name__ == "__main__":
    ThreadingHTTPServer(("0.0.0.0", 8080), Handler).serve_forever()
