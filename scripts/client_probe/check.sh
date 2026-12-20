#!/usr/bin/env bash
# Run from a disposable, isolated account directory against an existing loopback Meko.
set -euo pipefail
umask 077
: "${MEKO_HOME:?Set MEKO_HOME to the isolated Meko data directory}"
if [[ ${1:-} != --clean-env ]]; then
    exec env -i PATH="$PATH" MEKO_HOME="$(realpath "$MEKO_HOME")" HOME="$HOME" bash "$0" --clean-env
fi
here=$(cd "$(dirname "$0")" && pwd)
repo=$(cd "$here/../.." && pwd)
work=$(mktemp -d "$repo/.clients.XXXXXXXX")
trap 'rm -rf -- "$work"' EXIT
cd "$work"
export PATH="$PATH:/usr/bin:/bin"
mkdir -p run/client .codex .claude .local/bin
ln -s "$(command -v meko)" .local/bin/meko
export HOME="$work" CODEX_HOME="$work/.codex" XDG_CONFIG_HOME="$work/.config"
export XDG_STATE_HOME="$work/.local/state" XDG_CACHE_HOME="$work/.cache"
export CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC=1 DISABLE_TELEMETRY=1
export PYTHONPATH="$repo" PYTHONDONTWRITEBYTECODE=1
meko agent connect claude >run/connect-a.log 2>&1
meko agent connect codex >run/connect-b.log 2>&1
python3 -c 'import json,tomllib
a=json.load(open(".claude.json"))["mcpServers"]["meko"]["url"]
b=tomllib.load(open(".codex/config.toml","rb"))["mcp_servers"]["meko"]["url"]
assert a==b=="http://127.0.0.1:7777/mcp"'
timeout 50 python3 -u "$here/live.py"
timeout 50 python3 -u "$here/reader.py"
cmp run/expected run/result
echo 'CLIENT MCP OK (local scripted tool selection and continuation, no model inference)'
