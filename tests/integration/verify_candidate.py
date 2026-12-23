"""Run the Ask candidate checks inside the pre-merge hook's scratch checkout."""

import argparse
import base64
import hashlib
import json
import os
import shutil
import socket
import ssl
import subprocess
import sys
import tarfile
import threading
import time
from contextlib import ExitStack, contextmanager
from http.server import ThreadingHTTPServer
from pathlib import Path
from urllib.error import URLError
from urllib.request import urlopen
from xml.sax.saxutils import escape

import yaml

from stub import Handler
from verify_board_git import BOARD, BOARD_DIST_FILES, snapshot_source, verify_git_board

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


def browser_env(scratch):
    chromium = shutil.which("chromium")
    if not chromium:
        raise RuntimeError("The verify hook needs its declared Chromium package")
    fonts = subprocess.check_output(["nix", "path-info", "--offline", os.environ["ASK_VERIFY_FONT_PACKAGE"]],
                                    text=True).strip()
    font_config = scratch / "fonts.conf"
    font_config.write_text(f'<fontconfig><dir>{escape(fonts)}/share/fonts</dir>'
                           '<alias><family>sans-serif</family><prefer><family>DejaVu Sans</family></prefer></alias>'
                           f'<cachedir>{escape(str(scratch / "font-cache"))}</cachedir></fontconfig>')
    run(chromium, '--version')
    return {**os.environ, 'FONTCONFIG_FILE': str(font_config), 'ASK_TEST_CHROMIUM': chromium}


def npm(*args, **kwargs):
    run('npm', *args, env={**os.environ, 'npm_config_registry': 'https://registry.npmjs.org'}, **kwargs)


def build_board_npm(package):
    source_lock = (package / 'package-lock.json').read_bytes()
    run('node', '--version')
    npm('--version')
    npm('ci', '--ignore-scripts', '--no-audit', cwd=package)
    npm('run', 'build', cwd=package)
    assert (package / 'package-lock.json').read_bytes() == source_lock
    return (package / 'dist').resolve()


def run_card(scratch, cases, env):
    package = Path("packages/interview-card")
    host = scratch / "host"
    shutil.copytree("tests/integration/react-host", host)
    check_reports(cases, host / "public")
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
    run(sys.executable, "tests/integration/browser_card.py", host / "public", "--chromium", env['ASK_TEST_CHROMIUM'], env=env)


def read_json(path):
    return json.loads(path.read_text())


def write_json(path, data):
    path.write_text(json.dumps(data, indent=2) + '\n')


def pack_board(scratch, evidence):
    package = Path('packages/practice-board')
    fixture = Path('tests/integration/practice-board-host')
    version = read_json(package / 'package.json')['version']
    name = '@askme/practice-board'
    build_board_npm(package)
    npm('pack', '--ignore-scripts', '--pack-destination', scratch, cwd=package)
    tarball = scratch / f'askme-practice-board-{version}.tgz'
    with tarfile.open(tarball) as packed:
        contents = sorted(packed.getnames())
        assert contents == sorted(f'package/{path}' for path in (
            'README.md', 'package.json', *(f'dist/{name}' for name in BOARD_DIST_FILES),
        )), contents
        for packed_path, source_path in [('practice-board.mjs', 'practice-board.mjs'), ('style.css', 'practice-board.css')]:
            assert packed.extractfile(f'package/dist/{packed_path}').read() == (Path('app/static') / source_path).read_bytes()

    def stage(host):
        host.mkdir()
        for path in ['package.json', 'package-lock.json', 'app.tsx', 'index.html', 'tsconfig.json']:
            shutil.copy2(fixture / path, host / path)
        shutil.copy2(tarball, host)

    lock_host, clean_host = scratch / 'lock-board', scratch / 'clean-board'
    stage(lock_host)
    manifest = read_json(lock_host / 'package.json')
    relative_spec = f'file:{tarball.name}'
    manifest['dependencies'][name] = relative_spec
    write_json(lock_host / 'package.json', manifest)
    npm('install', '--package-lock-only', '--ignore-scripts', '--no-audit', cwd=lock_host)
    lock = read_json(lock_host / 'package-lock.json')
    entry = lock['packages'][f'node_modules/{name}']
    integrity = 'sha512-' + base64.b64encode(hashlib.sha512(tarball.read_bytes()).digest()).decode('ascii')
    assert (entry['version'], entry['resolved'], entry['integrity']) == (version, relative_spec, integrity), entry
    lock['packages'].pop(f'node_modules/{name}')
    assert lock['packages']['']['dependencies'].pop(name) == relative_spec
    assert lock == read_json(fixture / 'package-lock.json'), 'Packing changed unrelated locked dependencies'

    stage(clean_host)
    for path in ['package.json', 'package-lock.json']:
        shutil.copy2(lock_host / path, clean_host / path)
    npm('ci', '--ignore-scripts', '--no-audit', cwd=clean_host)
    npm('run', 'build', cwd=clean_host)
    modules = clean_host / 'node_modules'
    installed = modules / name
    assert installed.is_dir() and not installed.is_symlink() and not (installed / 'node_modules').exists()
    installed_manifest = read_json(installed / 'package.json')
    assert installed_manifest['version'] == version and 'dependencies' not in installed_manifest
    assert installed_manifest['scripts'] == {'build': 'tsc && node build-assets.mjs', 'prepack': 'pnpm run build'}
    versions = {tool: read_json(modules / tool / 'package.json')['version']
                for tool in ['react', 'react-dom', 'typescript', 'vite']}
    assert versions == {'react': '18.3.1', 'react-dom': '18.3.1', 'typescript': '5.8.3', 'vite': '5.4.21'}
    [css] = (clean_host / 'dist/assets').glob('*.css')
    assert '.decision-board' in css.read_text()
    receipt = dict(package=name, version=version, sha256=hashlib.sha256(tarball.read_bytes()).hexdigest(),
                   relative_spec=relative_spec, lock_entry=entry, files=contents, host_versions=versions)
    write_json(evidence / 'board-pack-check.json', receipt)
    print('Packed board:', json.dumps(receipt), flush=True)
    return clean_host / 'dist'


@contextmanager
def serve_demo(scratch, env):
    with socket.socket() as listener:
        listener.bind(('127.0.0.1', 0))
        port = listener.getsockname()[1]
    base = f'http://127.0.0.1:{port}'
    with subprocess.Popen([sys.executable, '-m', 'app', '--port', str(port), '--log-level', 'warning'],
                          env={**env, 'DATABASE_PATH': str(scratch / 'demo.sqlite3'), 'DEMO_DELAY': '.05',
                               'LLM_API_KEY': '', 'LLM_MODEL': ''}) as server:
        try:
            until = time.monotonic() + 15
            while time.monotonic() < until and server.poll() is None:
                try:
                    with urlopen(base + '/api/config', timeout=1):
                        break
                except URLError:
                    time.sleep(.1)
            else:
                raise RuntimeError('The standalone practice server did not start')
            yield base
        finally:
            server.terminate()
            try:
                server.wait(10)
            except subprocess.TimeoutExpired:
                server.kill()


def run_board(scratch, evidence, env):
    run('node', '--test', 'tests/integration/swipe.test.mjs')
    host = pack_board(scratch, evidence)
    with serve_demo(scratch, env) as base:
        run(sys.executable, 'tests/integration/browser_practice_board.py', host, base, evidence, env=env)
        run(sys.executable, 'tests/browser_smoke.py', env={**env, 'TEST_BASE_URL': base})


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("scratch", type=Path)
    parser.add_argument('--board-only', action='store_true')
    args = parser.parse_args()
    scratch = args.scratch.resolve()
    evidence = scratch / 'review'
    evidence.mkdir(exist_ok=True)
    snapshot = snapshot_source(Path.cwd(), scratch, os.environ.get('ASK_VERIFY_TREE'))
    env = browser_env(scratch)
    if not args.board_only:
        run(sys.executable, "-m", "pytest", "-q", "tests/test_interview_packet.py")
        run_card(scratch, run_c2j(scratch), env)
    run_board(scratch, evidence, env)
    reference_revision = os.environ.get('ASK_VERIFY_NPM_BASELINE')
    reference = (build_board_npm(scratch / 'npm-reference' / BOARD) if reference_revision else
                 (BOARD / 'dist').resolve())
    verify_git_board(snapshot, scratch, evidence, reference,
                     reference_revision or os.environ.get('CANDIDATE'))
