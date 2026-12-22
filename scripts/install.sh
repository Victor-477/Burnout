#!/usr/bin/env sh
# ============================================================
#  Burnout Native Universal Compiler — POSIX Installer (Linux/macOS)
#
#  Installs the 100% standalone native `burnout` binary (Cryo + Pyro VM,
#  ZERO Python/Go/Node required for Cryo) + stdlib `lib/*.cryo`, writes
#  `burnout.json` with enabled languages and signed auto-update consent,
#  and supports `--portable` for project-local use without touching PATH.
#
#  Examples:
#    ./install.sh
#    ./install.sh --langs "cryo,go,node,python,rust" --auto-update
#    ./install.sh --portable --dir ./burnout-portable --no-auto-update
# ============================================================
set -eu

INSTALL_DIR=""
PORTABLE=0
LANGS=""
AUTO_UPDATE=-1
NO_PATH=0
SOURCE_BIN=""
LIB_DIR=""
UPDATE_URL="https://api.github.com/repos/Victor-477/Burnout/releases/latest"
NON_INTERACTIVE=0

while [ $# -gt 0 ]; do
    case "$1" in
        --dir) INSTALL_DIR="$2"; shift 2 ;;
        --portable) PORTABLE=1; shift ;;
        --langs) LANGS="$2"; shift 2 ;;
        --auto-update) AUTO_UPDATE=1; shift ;;
        --no-auto-update) AUTO_UPDATE=0; shift ;;
        --no-path) NO_PATH=1; shift ;;
        --source-bin) SOURCE_BIN="$2"; shift 2 ;;
        --lib-dir) LIB_DIR="$2"; shift 2 ;;
        --update-url) UPDATE_URL="$2"; shift 2 ;;
        --non-interactive) NON_INTERACTIVE=1; shift ;;
        -h|--help)
            echo "Usage: install.sh [--dir DIR] [--portable] [--langs l1,l2,...] [--auto-update|--no-auto-update] [--no-path] [--non-interactive]"
            exit 0
            ;;
        *) echo "Unknown option: $1" >&2; exit 2 ;;
    esac
done

SCRIPT_DIR=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)
REPO_ROOT=$(CDPATH= cd -- "$SCRIPT_DIR/../.." && pwd)

if [ "$NON_INTERACTIVE" -eq 0 ]; then
    if [ "$PORTABLE" -eq 0 ] && [ -z "$INSTALL_DIR" ]; then
        printf "Install mode: [1] Global (~/.burnout) or [2] Portable (./burnout-portable)? [1]: "
        read -r ans || ans="1"
        if [ "$ans" = "2" ]; then PORTABLE=1; fi
    fi
    if [ -z "$LANGS" ]; then
        echo "Available languages besides Cryo: go, node, python, c, cpp, rust, csharp, typescript, java, zig"
        printf "Languages to enable (comma-separated, Enter for all): "
        read -r lans || lans=""
        if [ -z "$lans" ]; then
            LANGS="cryo,go,node,python,c,cpp,rust,csharp,typescript,java,zig"
        else
            LANGS="cryo,$lans"
        fi
    fi
    if [ "$AUTO_UPDATE" -lt 0 ]; then
        printf "Sign and enable automatic updates when online? [y/N]: "
        read -r au || au="n"
        case "$au" in
            y|Y|s|S|yes|YES) AUTO_UPDATE=1 ;;
            *) AUTO_UPDATE=0 ;;
        esac
    fi
fi

[ -z "$LANGS" ] && LANGS="cryo,go,node,python,c,cpp,rust,csharp,typescript,java,zig"
[ "$AUTO_UPDATE" -lt 0 ] && AUTO_UPDATE=0

if [ -z "$INSTALL_DIR" ]; then
    if [ "$PORTABLE" -eq 1 ]; then
        INSTALL_DIR="$(pwd)/burnout-portable"
    else
        INSTALL_DIR="${HOME}/.burnout"
    fi
fi

if [ -z "$SOURCE_BIN" ]; then
    for cand in "$REPO_ROOT/build/burnout" "$REPO_ROOT/build/cryoc_native" "$SCRIPT_DIR/burnout"; do
        if [ -f "$cand" ]; then SOURCE_BIN="$cand"; break; fi
    done
fi
if [ -z "$SOURCE_BIN" ] || [ ! -f "$SOURCE_BIN" ]; then
    echo "[burnout installer] Native binary 'burnout' not found. Build it first with: python3 Burnout/cryoc.py build-self --verify" >&2
    exit 1
fi

[ -z "$LIB_DIR" ] && [ -d "$REPO_ROOT/Cryo/lib" ] && LIB_DIR="$REPO_ROOT/Cryo/lib"

mkdir -p "$INSTALL_DIR/lib"
cp "$SOURCE_BIN" "$INSTALL_DIR/burnout"
chmod +x "$INSTALL_DIR/burnout"

if [ -n "$LIB_DIR" ] && [ -d "$LIB_DIR" ]; then
    for f in "$LIB_DIR"/*.cryo; do
        [ -f "$f" ] && cp "$f" "$INSTALL_DIR/lib/"
    done
fi

# Format JSON languages array
LANG_JSON="\"cryo\""
OLD_IFS=$IFS
IFS=","
for item in $LANGS; do
    clean=$(echo "$item" | tr '[:upper:]' '[:lower:]' | tr -d ' ')
    if [ -n "$clean" ] && [ "$clean" != "cryo" ]; then
        LANG_JSON="$LANG_JSON, \"$clean\""
    fi
done
IFS=$OLD_IFS

if [ "$AUTO_UPDATE" -eq 1 ]; then
    AU_BOOL="true"
    SIGNED_BY="${USER:-user}"
    SIGNED_AT="$(date -u +"%Y-%m-%dT%H:%M:%SZ" 2>/dev/null || echo "signed")"
else
    AU_BOOL="false"
    SIGNED_BY=""
    SIGNED_AT=""
fi

if [ "$PORTABLE" -eq 1 ]; then
    MODE_STR="portable"
    PORT_BOOL="true"
else
    MODE_STR="installed"
    PORT_BOOL="false"
fi

cat > "$INSTALL_DIR/burnout.json" <<EOF
{
  "version": "1.2.0",
  "mode": "$MODE_STR",
  "portable": $PORT_BOOL,
  "auto_update": $AU_BOOL,
  "auto_update_signed_by": "$SIGNED_BY",
  "auto_update_signed_at": "$SIGNED_AT",
  "update_url": "$UPDATE_URL",
  "languages": [$LANG_JSON]
}
EOF

if [ "$PORTABLE" -eq 0 ] && [ "$NO_PATH" -eq 0 ]; then
    LINE="export PATH=\"$INSTALL_DIR:\$PATH\""
    for rc in "$HOME/.bashrc" "$HOME/.zshrc" "$HOME/.profile"; do
        if [ -f "$rc" ] && ! grep -Fq "$INSTALL_DIR" "$rc"; then
            printf "\n# Burnout Universal Compiler\n%s\n" "$LINE" >> "$rc"
        fi
    done
fi

echo "[burnout installer] Installed in $INSTALL_DIR ($MODE_STR)"
"$INSTALL_DIR/burnout" version
