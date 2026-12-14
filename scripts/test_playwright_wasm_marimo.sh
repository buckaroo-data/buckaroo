#!/bin/bash
# Playwright tests against marimo notebooks compiled to WASM/Pyodide
#
# Verifies that Buckaroo renders correctly inside marimo WASM via anywidget.
#
# Pyodide installs the wheel this script finds, not the release on PyPI: the
# Playwright test answers Pyodide's package index request with that wheel.
#
# Usage:
#   bash scripts/test_playwright_wasm_marimo.sh            # uses dist/buckaroo-*.whl
#   BUCKAROO_WHEEL=/path/to/buckaroo-X-py3-none-any.whl bash scripts/test_playwright_wasm_marimo.sh
#   MARIMO_SPEC="marimo==0.19.7" bash scripts/test_playwright_wasm_marimo.sh   # or "marimo@latest"
#
# MARIMO_SPEC exports the notebook with that marimo instead of the locked one. The marimo
# version picks the Pyodide version, and so the packages micropip resolves buckaroo against.
set -e

cd "$(dirname "$0")/.."
ROOT_DIR="$(pwd)"

# Colors for output
RED='\033[0;31m'
GREEN='\033[0;32m'
BLUE='\033[0;34m'
YELLOW='\033[1;33m'
NC='\033[0m'

log_message() {
    echo -e "${BLUE}[$(date +'%H:%M:%S')]${NC} $1"
}

success() {
    echo -e "${GREEN}$1${NC}"
}

error() {
    echo -e "${RED}$1${NC}"
}

warning() {
    echo -e "${YELLOW}$1${NC}"
}

echo "Starting WASM Marimo Playwright Tests"

# ---------- 1. Verify marimo is available -----------------------------------------

if [ -n "${MARIMO_SPEC:-}" ]; then
    MARIMO=(uvx --from "$MARIMO_SPEC" marimo)
else
    MARIMO=(uv run marimo)
fi
log_message "Checking marimo is installed..."
"${MARIMO[@]}" --version || {
    error "marimo not found. Install with: uv pip install marimo"
    exit 1
}
success "marimo is available"

# ---------- 2. Find the built wheel and generate the WASM HTML ----------------------

log_message "Looking for the built wheel..."
if [ -z "${BUCKAROO_WHEEL:-}" ]; then
    BUCKAROO_WHEEL="$(ls "$ROOT_DIR"/dist/buckaroo-*.whl 2>/dev/null | head -1)"
fi
if [ -z "$BUCKAROO_WHEEL" ] || [ ! -f "$BUCKAROO_WHEEL" ]; then
    error "No built wheel. Run scripts/full_build.sh, or set BUCKAROO_WHEEL to a buckaroo-*.whl"
    exit 1
fi
export BUCKAROO_WHEEL
success "Testing wheel: $BUCKAROO_WHEEL"

# Always regenerate: the export embeds the notebook source, so a stale directory
# would test an old notebook.
export WASM_NOTEBOOK_DIR="${WASM_NOTEBOOK_DIR:-$ROOT_DIR/packages/buckaroo-js-core/wasm-notebook-output}"
log_message "Generating WASM HTML from tests/notebooks/marimo_wasm_pw_test.py..."
rm -rf "$WASM_NOTEBOOK_DIR"
"${MARIMO[@]}" export html-wasm "$ROOT_DIR/tests/notebooks/marimo_wasm_pw_test.py" -o "$WASM_NOTEBOOK_DIR" --mode run -f || {
    error "Failed to generate WASM HTML"
    exit 1
}
success "WASM HTML generated"

# ---------- 3. Install npm / playwright deps ----------------------------------------

cd "$ROOT_DIR/packages/buckaroo-js-core"

log_message "Installing npm dependencies..."
if command -v pnpm &> /dev/null; then
    pnpm install
else
    npm install
fi

log_message "Ensuring Playwright browsers are installed..."
if command -v pnpm &> /dev/null; then
    pnpm exec playwright install chromium
else
    npx playwright install chromium
fi

success "Dependencies ready"

# ---------- 4. Run the WASM marimo playwright tests --------------------------------

log_message "Running Playwright tests against WASM marimo notebook..."
warning "Note: First test run may take 15-30 seconds for Pyodide initialization"

if pnpm exec playwright test --config playwright.config.wasm-marimo.ts; then
    success "ALL WASM MARIMO PLAYWRIGHT TESTS PASSED!"
    EXIT_CODE=0
else
    error "WASM MARIMO TESTS FAILED"
    EXIT_CODE=1
fi

exit $EXIT_CODE
