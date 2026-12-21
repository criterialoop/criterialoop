#!/usr/bin/env bash
set -euo pipefail

export HOME="/tmp/home-ephemeral-$$"
mkdir -p "${HOME}"
export GIT_CONFIG_GLOBAL=/dev/null
export GIT_CONFIG_NOSYSTEM=1

exec "$@" < /control/prompt.txt
