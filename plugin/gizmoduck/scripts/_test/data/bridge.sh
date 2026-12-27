# Test only. Sourced where the suites used to source bootstrap.sh, so that the cases written
# for its functions drive bootstrap.py with the same input and the same expected result.
#
# Each function below runs the Posix method of that name in a python of its own. The shell
# variables a case may set or read go in as BRIDGE_IN_*, and come back as assignments in the
# file $BRIDGE_STATE. A method that ends the run ends the sourcing shell, as `exit` did.
# shellcheck shell=bash disable=SC2034

FAILED=()
SKIPPED=()
PRIV=(sudo)
USER_MODE=0
DRY_RUN=0
BIN_DIR="" OPT_DIR="" APT_LISTS_DIR="" STAGE_DIR="" ZAP_ROOT="" TOOL_HOME=""
BRIDGE_PY="${BASH_SOURCE[0]%.sh}.py"

bridge() {
  local rc
  BRIDGE_IN_USER_MODE="$USER_MODE" BRIDGE_IN_DRY_RUN="$DRY_RUN" \
  BRIDGE_IN_BIN_DIR="$BIN_DIR" BRIDGE_IN_OPT_DIR="$OPT_DIR" \
  BRIDGE_IN_APT_LISTS_DIR="$APT_LISTS_DIR" BRIDGE_IN_STAGE_DIR="$STAGE_DIR" \
  BRIDGE_IN_ZAP_ROOT="$ZAP_ROOT" BRIDGE_IN_TOOL_HOME="$TOOL_HOME" \
  BRIDGE_IN_PRIV="$(printf '%s\n' ${PRIV[@]+"${PRIV[@]}"})" \
  BRIDGE_IN_FAILED="$(printf '%s\n' ${FAILED[@]+"${FAILED[@]}"})" \
  BRIDGE_IN_SKIPPED="$(printf '%s\n' ${SKIPPED[@]+"${SKIPPED[@]}"})" \
    "$BRIDGE_PYTHON" -I "$BRIDGE_PY" bash "$@"
  rc=$?
  # shellcheck disable=SC1090
  source "$BRIDGE_STATE"
  [[ -z "$BRIDGE_EXIT" ]] || exit "$rc"
  return "$rc"
}

for bridged in set_user_dirs decide_privilege github_api resolve_latest_tag already_installed \
    apt_install try_install finish update_nuclei_templates install_prereqs install_nuclei \
    install_nmap install_nikto install_nikto_user install_testssl install_trivy \
    install_trivy_asset install_checkov install_semgrep install_depcheck install_sqlmap \
    install_zap link_user_script nuclei_templates_dir; do
  eval "$bridged() { bridge $bridged \"\$@\"; }"
done

bridge ""   # nothing but the start values
