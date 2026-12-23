# Integration checks

## C2 pre-merge verify hook

C2 discovers `.c2/recipes/hooks/build/verify.yaml` in the candidate. The hook checks that the worker checkout matches the supplied candidate SHA, then runs the checks from a scratch copy of that commit. It returns `passed` or `failed` plus `verify.log` and, when checks run, `board-evidence.tar.gz` to the merge gate. It does not publish or modify the checkout.

The hook runs the packet unit tests and the three HTTPS c2j cases below before installing the freshly packed card in the clean React/React DOM 18.3.1 host. It checks stored-document and secret references for private staging and reported usage on ordinary provider failure. It then checks the exported navigation helpers and walks the actual audited and budget-shortened packets in Chromium.

The practice-board check builds and packs the export, locks the tarball as a relative `file:` dependency, compares its integrity and verifies there is no unrelated lockfile drift. A separate host install uses only that tarball and the fixture files with `npm ci --ignore-scripts`, then typechecks strictly and builds with Vite. Chromium exercises the built static host and the real standalone demo. Board evidence includes paired desktop and phone screenshots, geometry, and a candidate tarball SHA-256 (not a release receipt). The evidence bundle does not contain the tarball.

The hook also tests a cold pnpm `10.0.0` Git-subdirectory install in a disposable Ask consumer. Neither the consumer nor Git preparation has npm on `PATH`. The test checks both exports and byte-compares all five generated files against an independent clean npm build, rejects stale and missing nested pnpm locks, and tests scripts disabled with the same consumer lock. For the source-only transition from `4c33130f`, the hook builds the reference from that separate base archive; for later bases it uses the candidate's clean npm lane so deliberate board changes can still be tested. The log and JSON receipt are in the evidence bundle. This is an Ask fixture, not a remote Git or Cortex integration check.

To run the board checks alone on a clean commit, put the hook's Chromium on `PATH` and use its pinned font and Python dependencies:

```sh
export ASK_VERIFY_FONT_PACKAGE='github:NixOS/nixpkgs/2ad48bb4ab952d317de4a966aa0af5822c5d3d34#dejavu_fonts'
scratch=$(mktemp -d)
mkdir "$scratch/source"
git archive HEAD | tar -x -C "$scratch/source"
cd "$scratch/source"
uv run --no-project --with-requirements requirements.txt --with playwright==1.61.0 \
  --with PyYAML==6.0.3 --with pytest==9.0.3 \
  python -B tests/integration/verify_candidate.py "$scratch" --board-only
```

The hook declares `ubuntu-26.04-arm64`, pinned Nix Chromium and fonts, and a Python environment. It needs the worker's `c2j`, OpenSSL and Node/npm, loopback access for the stub and browser host, and access to prepare the declared packages and install the npm lockfiles. All c2j fixture jobs and the synthetic key live in the embedded test runtime, so the hook needs no production tenant grant or advertised candidate ref. A hook run tests the candidate on the allocated worker but does not check an external consumer's Git selector, deployed tenant grants, or metric replay.

## Local c2j and clean React host

The synthetic fixture uses two named Markdown documents and an HTTPS response transcript keyed by phase and path. The stub prints only phase/path. Generate a local test certificate and start both stub modes in separate terminals:

```sh
dir=$(mktemp -d)
openssl req -x509 -newkey rsa:2048 -noenc -keyout "$dir/key.pem" -out "$dir/cert.pem" \
  -days 1 -subj '/CN=localhost' -addext 'subjectAltName=DNS:localhost'
python tests/integration/stub.py --cert "$dir/cert.pem" --key "$dir/key.pem"
# Second terminal, with the same dir:
python tests/integration/stub.py --cert "$dir/cert.pem" --key "$dir/key.pem" \
  --port 8444 --failure expand:frequency=daily
```

Run the suite with `SSL_CERT_FILE="$dir/cert.pem" c2j test run --file tests/integration/ask-op-local.test.yaml --include-live --out-dir "$dir/results"`. Only the producer of the stored artifact is mocked; `question-set` runs against HTTPS in the embedded c2j worker with synthetic tenant settings and secret. The ordinary failure case catches the real nonzero op failure and checks its committed usage.

```sh
(cd packages/interview-card && npm ci --ignore-scripts && npm run build && npm pack --ignore-scripts --pack-destination "$dir")
cp -R tests/integration/react-host "$dir/host"
(cd "$dir/host" && npm ci --ignore-scripts && \
  npm install --no-save --package-lock=false --ignore-scripts "$dir/askme-interview-card-1.0.0.tgz" && npm run build)
jq -e '.run.outputs.packet' "$dir/results/cases/stored-documents-and-audit/result.json" > "$dir/host/public/audited.json"
jq -e '.run.outputs.packet' "$dir/results/cases/stored-documents-and-budget-stop/result.json" > "$dir/host/public/budget.json"
(cd "$dir/host" && node --test navigation.test.mjs)
python tests/integration/browser_card.py "$dir/host/public" --screenshots "$dir/screenshots"
```

The tested tools were Python 3.14.4, Playwright 1.61.0, Chromium 152.0.7977.64, Node 24.22.3 and npm 11.19.1. Set `--chromium` to use a worker-provided executable, and configure fonts on minimal workers. The default host shows only the question and answer buttons. Opt-in test modes check Back/Forward, branch pruning, style overrides and host-only CSS, keyboard and touch activation, independent instances, save retry and typed rejection, and delayed saves superseded by navigation or packet replacement. Neither walking nor navigation makes generation requests.

## Separate external consumer check

From an authorized consumer cell, replace `CANDIDATE_FULL_SHA` in `ask-op-consumer.yaml` with the trusted fetchable candidate commit. Bind `documents.json` as a stored job artifact. Configure `ask_model` and a reviewed reachable TLS stub at `ask_api_base_url`; grant **only** the disposable `ask_api_key` to the calling recipe. Keep the documented timeout, and repeat audited success, a budget stop (`max_requests: 2`), and ordinary failure (`expand:frequency=daily`). Inspect `c2j job metrics "$JOB_ID" --name llm_tokens_total --deltas --json` and verify exactly-once replay, sanitization, missing grants, private staging and cleanup, and upper-bound result capture. Use the audited and budget packets from those external jobs in the clean-host commands instead of the embedded outputs. The embedded runtime is not evidence of a Git-pin or intended-worker deployment.
