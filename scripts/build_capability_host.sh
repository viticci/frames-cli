#!/bin/bash
# Build "build/Frames Capability Host.app": the Swift host, the Frames engine
# (repo `frames` + host/runner.py), a pinned python-build-standalone runtime
# with Pillow, and the icon, all signed with one identity.
#
#   scripts/build_capability_host.sh
#
# stdout is only the app path, so callers can capture it; progress goes to
# stderr. Downloads and the prepared Python are cached under build/cache, so
# reruns only rebuild Swift, copy, and sign.
#
# Environment:
#   FRAMES_CODESIGN_IDENTITY  signing identity (default: first "Apple Development:")
#   FRAMES_RUNNER_OVERRIDE    runner.py to bundle instead of host/runner.py (testing)
set -euo pipefail
exec 3>&1 1>&2

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
HOST="$ROOT/host"
BUILD="$ROOT/build"
CACHE="$BUILD/cache"
APP="$BUILD/Frames Capability Host.app"
LOCK="$HOST/python-runtime.json"
BUNDLE_ID="net.macstories.frames.capability-host"
ARCH="arm64"

fail() { echo "build_capability_host: $*" >&2; exit 1; }
step() { echo "==> $*" >&2; }
pin() { plutil -extract "$1" raw -o - "$LOCK"; }
sha() { shasum -a 256 "$1" | cut -d' ' -f1; }

[[ "$(uname -m)" == "$ARCH" ]] || fail "only Apple silicon (arm64) builds are supported."
command -v swift >/dev/null || fail "swift is required. Install Xcode."
xcrun --find actool >/dev/null 2>&1 || fail "actool is required to compile the icon. Install Xcode."

RUNNER="${FRAMES_RUNNER_OVERRIDE:-$HOST/runner.py}"
[[ -f "$RUNNER" ]] || fail "missing $RUNNER. The host bundles host/runner.py; write it first, or set FRAMES_RUNNER_OVERRIDE to a stub for testing."
[[ -f "$ROOT/frames" ]] || fail "missing the engine script at $ROOT/frames."

IDENTITY="${FRAMES_CODESIGN_IDENTITY:-}"
if [[ -z "$IDENTITY" ]]; then
    IDENTITY="$(security find-identity -v -p codesigning 2>/dev/null \
        | sed -n 's/^[[:space:]]*[0-9][0-9]*) [0-9A-F]* "\(Apple Development:.*\)"$/\1/p' | head -n 1)"
fi
[[ -n "$IDENTITY" ]] || fail "no signing identity. Set FRAMES_CODESIGN_IDENTITY or add an Apple Development certificate."
# Developer ID builds are meant for notarization, which needs a secure timestamp.
TIMESTAMP="--timestamp=none"
[[ "$IDENTITY" == "Developer ID"* ]] && TIMESTAMP="--timestamp"

# --- Downloads (pinned, checksummed, cached) -------------------------------

fetch() { # url sha256 destination
    local url="$1" expected="$2" destination="$3"
    if [[ -f "$destination" && "$(sha "$destination")" == "$expected" ]]; then return; fi
    step "Downloading $(basename "$destination")"
    mkdir -p "$(dirname "$destination")"
    curl --fail --location --silent --show-error --proto '=https' --tlsv1.2 "$url" -o "$destination.download"
    [[ "$(sha "$destination.download")" == "$expected" ]] || { rm -f "$destination.download"; fail "checksum mismatch for $url"; }
    mv "$destination.download" "$destination"
}

PY_SHA="$(pin "architectures.$ARCH.sha256")"
PILLOW_URL="$(pin "pillow.$ARCH.url")"
PILLOW_SHA="$(pin "pillow.$ARCH.sha256")"
PILLOW_VERSION="$(pin pillow.version)"
SERIES="$(pin series)"
PY_ARCHIVE="$CACHE/$PY_SHA.tar.gz"
WHEEL="$CACHE/$PILLOW_SHA/$(basename "$PILLOW_URL")"
fetch "$(pin "architectures.$ARCH.url")" "$PY_SHA" "$PY_ARCHIVE"
fetch "$PILLOW_URL" "$PILLOW_SHA" "$WHEEL"

# --- Prepared Python (extracted, trimmed, Pillow, bytecode) ---------------

# Bump PREP_REVISION when the preparation steps below change, so the cache
# is rebuilt; python-runtime.json changes rebuild it on their own.
PREP_REVISION=2
PREPARED="$CACHE/python-$(sha "$LOCK" | cut -c1-12)-r$PREP_REVISION"
if [[ ! -f "$PREPARED/.ready" ]]; then
    step "Preparing Python $(pin version) with Pillow $PILLOW_VERSION"
    rm -rf "$PREPARED" "$PREPARED.tmp"
    mkdir -p "$PREPARED.tmp"
    tar -xzf "$PY_ARCHIVE" -C "$PREPARED.tmp"
    PY_HOME="$PREPARED.tmp/python"
    PY="$PY_HOME/bin/python3"
    "$PY" -I -m pip install --quiet --disable-pip-version-check --no-index --no-deps --no-compile \
        --target "$PY_HOME/lib/python$SERIES/site-packages" "$WHEEL"
    # Nothing here is used by the runner: pip, Tk, IDLE, tests, headers, the
    # runtime's own bytecode caches, and libpython (the interpreter is
    # linked statically and Pillow resolves symbols from it).
    rm -rf "$PY_HOME/lib/libpython$SERIES.dylib" "$PY_HOME/include" "$PY_HOME/share" "$PY_HOME/lib/pkgconfig" \
        "$PY_HOME"/lib/tcl* "$PY_HOME"/lib/tk* "$PY_HOME"/lib/itcl* "$PY_HOME"/lib/thread* \
        "$PY_HOME"/lib/libtcl* "$PY_HOME"/lib/libtk* \
        "$PY_HOME/lib/python$SERIES"/{test,idlelib,tkinter,ensurepip,turtledemo,turtle.py} \
        "$PY_HOME/lib/python$SERIES"/lib-dynload/_tkinter* \
        "$PY_HOME/lib/python$SERIES/site-packages"/pip* \
        "$PY_HOME/lib/python$SERIES/site-packages"/setuptools*
    find "$PY_HOME" -name __pycache__ -type d -prune -exec rm -rf {} +
    find "$PY_HOME/bin" -mindepth 1 ! -name python3 ! -name "python$SERIES" -delete
    # The runner starts with -B, so it never writes bytecode. Hash-checked
    # caches stay valid whatever happens to file dates, and the signature
    # seals them.
    "$PY" -B -I -m compileall -q --invalidation-mode checked-hash "$PY_HOME/lib/python$SERIES" >/dev/null
    "$PY" -B -I -c "import PIL.Image; assert PIL.__version__ == '$PILLOW_VERSION', PIL.__version__"
    mv "$PY_HOME" "$PREPARED"
    rm -rf "$PREPARED.tmp"
    touch "$PREPARED/.ready"
fi

# --- Swift --------------------------------------------------------------------

step "Building the host"
swift build -c release --package-path "$HOST" --product FramesCapabilityHost
BIN="$(swift build -c release --package-path "$HOST" --show-bin-path)/FramesCapabilityHost"
[[ -x "$BIN" ]] || fail "swift build produced no $BIN"

# --- Bundle -------------------------------------------------------------------

step "Assembling $APP"
rm -rf "$APP"
mkdir -p "$APP/Contents/MacOS" "$APP/Contents/Resources/Engine"
cp "$BIN" "$APP/Contents/MacOS/Frames Capability Host"
cp "$HOST/Info.plist" "$APP/Contents/Info.plist"
printf 'APPL????' > "$APP/Contents/PkgInfo"
# 3>&-: actool's daemon (ibtoold) outlives it, and holding our stdout made
# callers that capture the app path wait for the daemon to quit.
xcrun actool "$HOST/Frames.icon" --compile "$APP/Contents/Resources" \
    --platform macosx --minimum-deployment-target 15.0 --app-icon Frames \
    --output-partial-info-plist "$BUILD/icon-partial.plist" >/dev/null 3>&- \
    || fail "actool could not compile host/Frames.icon"
[[ -f "$APP/Contents/Resources/Frames.icns" ]] || fail "actool produced no Frames.icns"
install -m 0644 "$ROOT/frames" "$APP/Contents/Resources/Engine/frames"
install -m 0644 "$RUNNER" "$APP/Contents/Resources/Engine/runner.py"
# The MCP server ships in the bundle too, so AI apps run the exact client
# this host was built with, on the bundled Python, whatever their PATH holds.
rsync -a --delete --exclude '__pycache__' --exclude '*.pyc' "$ROOT/frames_mcp/" "$APP/Contents/Resources/Engine/frames_mcp/"
mkdir -p "$APP/Contents/Resources/bin"
cat > "$APP/Contents/Resources/bin/frames" <<'LAUNCHER'
#!/bin/sh
# `frames` on the host's own Python. MCP client configs point here.
resources="$(cd "$(dirname "$0")/.." && pwd -P)"
exec "$resources/Python/bin/python3" -I -B "$resources/Engine/frames" "$@"
LAUNCHER
chmod 0755 "$APP/Contents/Resources/bin/frames"
ditto "$PREPARED" "$APP/Contents/Resources/Python"
rm -f "$APP/Contents/Resources/Python/.ready"
"$APP/Contents/Resources/Python/bin/python3" -B -I -c "import PIL; print('Pillow', PIL.__version__)"

# --- Signing ------------------------------------------------------------------

step "Signing with \"$IDENTITY\""
# Leaves first (every Mach-O in the runtime, Pillow's libraries included),
# then the app, so its seal covers their final signatures.
find "$APP/Contents/Resources/Python" -type f -print0 | while IFS= read -r -d '' file; do
    case "$(head -c 4 "$file" | xxd -p)" in
        cffaedfe|cefaedfe|feedfacf|feedface|cafebabe|bebafeca)
            codesign --force --sign "$IDENTITY" --options runtime "$TIMESTAMP" "$file" 2>/dev/null \
                || fail "could not sign $file" ;;
    esac
done
codesign --force --sign "$IDENTITY" --options runtime "$TIMESTAMP" --identifier "$BUNDLE_ID" "$APP"
codesign --verify --deep --strict "$APP" || fail "the signed app does not verify"

"$APP/Contents/Resources/Python/bin/python3" -B -I -c "import PIL.Image; print('Signed runtime imports Pillow', PIL.__version__)"
echo "$APP" >&3
