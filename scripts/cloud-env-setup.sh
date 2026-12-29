#!/usr/bin/env bash
# Setup script for a Claude Code cloud environment (claude.ai/code) working on this repo.
#
# The environment's setting outside this repo runs `bash scripts/cloud-env-setup.sh`,
# so this name stays. Everything it does is in cloud_env_setup.py beside it, which
# documents the steps, SKIP_GIZMODUCK=1 and the Codex sign-in left to do by hand.
exec python3 -I "$(dirname "${BASH_SOURCE[0]}")/cloud_env_setup.py" "$@"
