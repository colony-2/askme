"""Run the Ask candidate checks inside the pre-merge hook's scratch checkout."""

import argparse
import functools
import json
import os
import shutil
import ssl
import subprocess
import sys
import threading
from contextlib import ExitStack, contextmanager
from http.server import ThreadingHTTPServer
from pathlib import Path
from xml.sax.saxutils import escape

import yaml

from stub import Handler


def run(*argv, **kwargs):
    print("+", *argv, flush=True)
    subprocess.run(argv, check=True, **kwargs)


@contextmanager
def serve_stub(tls, failure=None):
    with ThreadingHTTPServer(("127.0.0.1", 0), Handler) as server:
        server.failure = failure
        server.socket = tls.wrap_socket(server.socket, server_side=True)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            yield f"https://localhost:{server.server_port}/v1"
        finally:
            server.shutdown()
            thread.join()


def run_c2j(scratch):
    key, cert = scratch / "key.pem", scratch / "cert.pem"
    run("openssl", "req", "-x509", "-newkey", "rsa:2048", "-noenc", "-keyout", key, "-out", cert,
        "-days", "1", "-subj", "/CN=localhost", "-addext", "subjectAltName=DNS:localhost",
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    tls = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    tls.load_cert_chain(cert, key)
    suite = Path("tests/integration/ask-op-local.test.yaml")
    cases = yaml.safe_load(suite.read_text())
    generated = suite.with_name("ask-op-verify-generated.test.json")
    reports = scratch / "results"
    with ExitStack() as stubs:
        primary = stubs.enter_context(serve_stub(tls))
        failure = stubs.enter_context(serve_stub(tls, "expand:frequency=daily"))
        for case in cases["cases"]:
            config = case["runtime"]["config"]
            config["ask_api_base_url"] = failure if case["id"] == "ordinary-provider-failure-retains-usage" else primary
        generated.write_text(json.dumps(cases))
        os.environ["ASK_STUB_API_KEY"] = "synthetic-key"
        run("c2j", "test", "run", "--file", generated, "--include-live", "--out-dir", reports,
            env={**os.environ, "SSL_CERT_FILE": str(cert)}, timeout=120)
    return reports / "cases"


def check_reports(cases, public):
    for case, name in (
        ("stored-documents-and-audit", "audited"),
        ("stored-documents-and-budget-stop", "budget"),
        ("ordinary-provider-failure-retains-usage", None),
    ):
        report = (cases / case / "result.json").read_text()
        for sentinel in ("SYNTHETIC_DOCUMENT_SENTINEL", "UPSTREAM_ERROR_SENTINEL", "synthetic-key", "artifact-files-"):
            if sentinel in report:
                raise ValueError(f"Unsafe data in {case} report")
        result = json.loads(report)["run"]
        calls = [call for call in result["runtime"]["calls"] if call["node_path"].endswith("/prepare_interview")]
        if len(calls) != 1:
            raise ValueError(f"Expected a single packet operation in {case}")
        inputs = calls[0]["inputs"]["inputs"]
        ref = inputs["documents_file"]
        if (set(ref) != {"kind", "name", "stored"} or ref["kind"] != "stored" or ref["name"] != "documents.json"
                or "documents" in inputs or inputs["api_key"] != {"$c2j_secret": "ask_api_key"}):
            raise ValueError(f"Expected only stored-document and secret references in {case}")
        if name:
            (public / f"{name}.json").write_text(json.dumps(result["outputs"]["packet"]))
    print("Stored-document staging and report privacy passed.", flush=True)


def run_card(scratch, cases):
    chromium = shutil.which("chromium")
    if not chromium:
        raise RuntimeError("The verify hook needs its declared Chromium package")
    fonts = subprocess.check_output(["nix", "path-info", "--offline", os.environ["ASK_VERIFY_FONT_PACKAGE"]],
                                    text=True).strip()
    font_config = scratch / "fonts.conf"
    font_config.write_text(f'<fontconfig><dir>{escape(fonts)}/share/fonts</dir>'
                           f'<cachedir>{escape(str(scratch / "font-cache"))}</cachedir></fontconfig>')
    package = Path("packages/interview-card")
    host = scratch / "host"
    shutil.copytree("tests/integration/react-host", host)
    check_reports(cases, host / "public")
    npm = functools.partial(run, "npm", env={**os.environ, "npm_config_registry": "https://registry.npmjs.org"})
    npm("ci", "--ignore-scripts", "--no-audit", cwd=package)
    npm("run", "build", cwd=package)
    npm("pack", "--ignore-scripts", "--pack-destination", scratch, cwd=package)
    [tarball] = scratch.glob("askme-interview-card-*.tgz")
    npm("ci", "--ignore-scripts", "--no-audit", cwd=host)
    npm("install", "--no-save", "--package-lock=false", "--ignore-scripts", "--no-audit", tarball, cwd=host)
    for runtime in ("react", "react-dom"):
        version = json.loads((host / "node_modules" / runtime / "package.json").read_text())["version"]
        if version != "18.3.1":
            raise ValueError(f"Expected {runtime} 18.3.1, got {version}")
    npm("run", "build", cwd=host)
    run("node", "--test", "navigation.test.mjs", cwd=host)
    run(sys.executable, "tests/integration/browser_card.py", host / "public", "--chromium", chromium,
        env={**os.environ, "FONTCONFIG_FILE": str(font_config)})


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("scratch", type=Path)
    scratch = parser.parse_args().scratch.resolve()
    run(sys.executable, "-m", "pytest", "-q", "tests/test_interview_packet.py")
    run_card(scratch, run_c2j(scratch))
