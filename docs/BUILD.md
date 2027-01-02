# Build and release STASI

The Git tree contains source, tests, the dashboard artwork and the native overlay source. It excludes installed data, certificates, machine identities, compiled binaries, the Python runtime and release ZIPs.

## Get the v0.16.0 source

To check out the tagged release from GitHub, run the following in a terminal with Git installed.

```text
git clone --branch v0.16.0 https://github.com/vadimcro/STASI.git STASI
```

For an offline checkout, download the Git bundle from the [release page](https://github.com/vadimcro/STASI/releases/tag/v0.16.0) and use the following commands instead. Choose a new destination folder if STASI already exists.

```text
git clone -b main STASI-v0.16.0.bundle STASI
cd STASI
git describe --tags --exact-match HEAD
git status
```

Expect `v0.16.0` and a clean working tree. The offline clone's origin points at the local bundle. The online command checks out the tag in detached HEAD state. The source ZIP is a snapshot without Git history. The Windows ZIP is the one to install on a monitored PC.

## Run tests

Use Python 3.14 with OpenSSL 3 and Node.js 22 or later. No pip or npm dependencies are required for the test suites. Run from the repository root.

```text
python -B -m unittest discover -s tests -v
node --check screentime/assets/parent.js
node --check screentime/assets/panel.js
node --test tests/dashboard.test.cjs
```

Some tests require Windows x64. The controller suite covers input filtering, disconnects and focus changes. The Windows API smoke test runs even without a connected controller. Use the [manual checklist](RELEASE-CHECKS.txt) to check real hardware and sound output. The browser logic tests simulate the DOM. They cannot measure GPU activity, confirm physical overlay visibility, install a certificate into a device trust store or verify a real Windows sign-out.

## Create the Windows release

Use an x64 Native Tools Command Prompt for Visual Studio with the C++ toolset and Windows SDK. Run the following commands at the repository root. The package script downloads the pinned Windows embeddable runtime from python.org and checks its SHA-256 before writing the ZIP. For an offline build, append `--runtime PATH_TO_PYTHON_EMBED_ZIP` to the packaging command using the exact version and architecture pinned in `scripts/package.py`.

```bat
if not exist dist mkdir dist
cl.exe /nologo /std:c++17 /W4 /WX /O2 /MT /EHsc /LD native\composition_overlay.cpp /Fo:dist\composition_overlay.obj /link /OUT:dist\ScreenTimeComposition.dll d3d11.lib dcomp.lib d2d1.lib dwrite.lib dxgi.lib uuid.lib
python -B scripts/package.py dist\STASI-v0.16.0-win-x64.zip --composition dist\ScreenTimeComposition.dll
```

The packaged root is **STASI**. The Python runtime, its license, the renderer, the two launchers, the parent guide and the allowlisted application files travel together. Do not redistribute a copy extracted from Program Files or a live machine's data directory.

## Repository map

- **screentime/** contains the service, account and schedule logic, desktop helper, Admin panel, HTTPS server and dashboard assets.
- **screentime/release.py** defines the package manifest. The historical module names and service ID support in-place upgrades.
- **native/** contains the DirectComposition renderer. **scripts/** builds the release from a pinned runtime.
- **tests/** contains Python and JavaScript tests. **docs/RELEASE-CHECKS.txt** is the manual release checklist.
- **installer/** contains obsolete pilot scripts targeting another service. The release launcher handles installation.
- **.github/workflows/verify.yml** runs checks and packages on Windows. The workflow uploads CI artifacts and does not publish a public release.

## Before distribution

1. Keep the version in `screentime/__init__.py`, the documentation and the release tag consistent. Use a tag of the form `v0.16.0`.
2. Build from a clean checkout. Inspect the archive for private data, run the test suite and use the Windows runtime checks in CI. Test both a clean setup and an upgrade with an existing certificate on a Windows PC.
3. Use the manual checklist on a test account with saved work and a separate parent login. Confirm local recovery, restart, dashboard access and the intended certificate identity.
4. Distribute only the intended Windows ZIP and its checksums to parents. A hash detects a mismatch against a trusted reference. The release and Python attribution comments are unsigned.
5. Publish the verified Windows ZIP, source ZIP, Git bundle and SHA-256 manifest together. Use only tracked files from the tagged commit for the source ZIP. Include only the release branch and public tags in the bundle. Retain the bundled license notices.
