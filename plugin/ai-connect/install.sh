#!/bin/bash
#
# AI-Connect installation for Linux (Windows: install.cmd)
#
# Usage:
#   ./install.sh --client          # Client: venv, config, Claude Code (no service, no sudo)
#   ./install.sh --server          # Server: Bridge service + everything the client gets
#   ./install.sh --server --vpn-subnet=10.0.0.0/24  # firewall hint's remote scope, default is Tailscale's 100.64.0.0/10
#   ./install.sh --client --http   # also the HTTP/SSE service for other MCP clients
#   ./install.sh --update          # Update; detects what is installed
#   ./install.sh --status          # Show status
#   ./install.sh --uninstall       # Uninstall
#   ./install.sh --server --allow-root  # as root: allowed, with a warning (also AI_CONNECT_ALLOW_ROOT=1)
#
# Config and the Claude Code registration are platform independent and live
# in installer.py; this script does the Linux part: venv and systemd.
# The venv is per user and outside this directory (a plugin update replaces the directory):
# ~/.local/share/ai-connect/venv, the one deploy uses; AI_CONNECT_HOME / AI_CONNECT_VENV move it.
# Root: root_policy.py decides (--allow-root > AI_CONNECT_ALLOW_ROOT > install.allow_root).

set -e

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
CONFIG_DIR="$HOME/.config/ai-connect"
# deploy/deploy_core.py spells the same place; hooks/watch.sh looks there first
VENV="${AI_CONNECT_VENV:-${AI_CONNECT_HOME:-$HOME/.local/share/ai-connect}/venv}"
PYTHON="$VENV/bin/python"
BRIDGE_UNIT=/etc/systemd/system/ai-connect.service
HTTP_UNIT=/etc/systemd/system/ai-connect-mcp.service
POLKIT_RULE=/etc/polkit-1/rules.d/50-ai-connect.rules

RED='\033[0;31m'
GREEN='\033[0;32m'
YELLOW='\033[1;33m'
BLUE='\033[0;34m'
NC='\033[0m'

MODE=""          # "server" or "client"
HTTP=false
UPDATE=false
STATUS=false
ALLOW_ROOT=()
UNINSTALL=false
# Only this range should reach the Bridge ports (wss:// with a pinned certificate, and plain ws:// until 0.3.1)
VPN_SUBNET="100.64.0.0/10"

usage() {
    sed -n '3,14p' "$0" | sed 's/^# \{0,1\}//'
}

for arg in "$@"; do
    case $arg in
        --server) MODE="server" ;;
        --client) MODE="client" ;;
        --http) HTTP=true ;;
        --vpn-subnet=*) VPN_SUBNET="${arg#--vpn-subnet=}" ;;
        --update) UPDATE=true ;;
        --status) STATUS=true ;;
        --uninstall) UNINSTALL=true ;;
        --allow-root) ALLOW_ROOT=(--allow-root) ;;
        --help|-h) usage; exit 0 ;;
        *) echo -e "${RED}Unknown option: $arg${NC}"; usage; exit 1 ;;
    esac
done

# Root: nothing before 0.2.13 refused it, and with no switch set nothing does now (as before, every
# root-only step still goes through sudo). AI_CONNECT_ALLOW_ROOT=0 or install.allow_root: false
# refuse it; --allow-root, =1 or true allow it with a warning, without sudo or a polkit rule
SUDO=sudo
UNIT_USER="$USER"
ROOT_MODE=not-root
if [[ $EUID -eq 0 ]] && ! $STATUS; then
    command -v python3 >/dev/null 2>&1 || { echo -e "${RED}python3 not found: it is needed to read the root switch (root_policy.py)${NC}" >&2; exit 1; }
    ROOT_MODE=$(python3 "$SCRIPT_DIR/root_policy.py" check "${ALLOW_ROOT[@]}") || exit 1
    if [[ "$ROOT_MODE" == allowed ]]; then
        SUDO=""
        UNIT_USER="$(id -un)"
        # root_policy.py has said it once; installer.py need not say it on every step
        export AI_CONNECT_ROOT_WARNED=1
    fi
fi

show_status() {
    echo ""
    echo -e "${BLUE}=== AI-Connect status ===${NC}"
    for UNIT in ai-connect ai-connect-mcp; do
        if [[ -f "/etc/systemd/system/$UNIT.service" ]]; then
            if systemctl is-active --quiet "$UNIT"; then
                echo -e "  $UNIT.service: ${GREEN}running${NC}"
            else
                echo -e "  $UNIT.service: ${RED}stopped${NC}"
            fi
        fi
    done
    if [[ -f "$CONFIG_DIR/config.yaml" ]]; then
        echo -e "  Config: ${GREEN}$CONFIG_DIR/config.yaml${NC}"
    else
        echo -e "  Config: ${RED}missing${NC}"
    fi
    echo ""
}

do_uninstall() {
    read -p "Really uninstall AI-Connect? [y/N]: " CONFIRM
    [[ "$CONFIRM" =~ ^[yY]$ ]] || { echo "Aborted."; exit 0; }

    for UNIT in ai-connect-mcp ai-connect; do
        if [[ -f "/etc/systemd/system/$UNIT.service" ]]; then
            $SUDO systemctl disable --now "$UNIT" 2>/dev/null || true
            $SUDO rm "/etc/systemd/system/$UNIT.service"
            echo -e "  ${GREEN}$UNIT.service removed${NC}"
        fi
    done
    if [[ -f "$POLKIT_RULE" ]]; then
        $SUDO rm "$POLKIT_RULE"
        $SUDO systemctl restart polkit.service
    fi
    $SUDO systemctl daemon-reload 2>/dev/null || true

    # An install from before the venv moved has it in this directory
    [[ -x "$PYTHON" ]] || PYTHON="$SCRIPT_DIR/venv/bin/python"
    if [[ -x "$PYTHON" ]]; then
        "$PYTHON" "$SCRIPT_DIR/installer.py" unregister "${ALLOW_ROOT[@]}"
    else
        # No venv (a plugin update left this directory without one): installer.py cannot run, but the
        # state hooks it wrote into Claude Code's settings would stay and fail on every prompt.
        # state_hooks.py needs only the standard library, so any Python 3 takes them out.
        SYS_PYTHON=""
        for CANDIDATE in python3 python py; do
            if command -v "$CANDIDATE" >/dev/null 2>&1 && "$CANDIDATE" -c 'import sys; sys.exit(sys.version_info < (3, 8))' >/dev/null 2>&1; then
                SYS_PYTHON="$CANDIDATE"
                break
            fi
        done
        if [[ -n "$SYS_PYTHON" ]]; then
            "$SYS_PYTHON" "$SCRIPT_DIR/state_hooks.py" remove
        else
            echo -e "  ${RED}No Python 3 found (tried python3, python, py): the AI-Connect state hooks are still in Claude Code's settings.json. Remove the four peer_set_state hooks there by hand.${NC}" >&2
        fi
        echo "  No venv here, so the MCP server was not unregistered: claude mcp remove -s user ai-connect"
    fi

    read -p "Delete the config ($CONFIG_DIR) too? [y/N]: " DELETE_CONFIG
    if [[ "$DELETE_CONFIG" =~ ^[yY]$ ]]; then
        rm -rf "$CONFIG_DIR"
        echo -e "  ${GREEN}Config deleted${NC}"
    fi
    echo ""
    echo "The venv stays. deploy uses it too: remove it only if nothing deploy set up is still wanted: rm -rf \"$VENV\""
    [[ -d "$SCRIPT_DIR/venv" ]] && echo "An older venv is in this directory too: rm -rf \"$SCRIPT_DIR/venv\""
    exit 0
}

if $UNINSTALL; then do_uninstall; fi
if $STATUS; then show_status; exit 0; fi

# An update keeps what is installed: the services tell server and HTTP,
# the config tells a plain client
if $UPDATE; then
    if [[ -f "$BRIDGE_UNIT" ]]; then MODE="server"; else MODE="client"; fi
    [[ -f "$HTTP_UNIT" ]] && HTTP=true
    if [[ "$MODE" == "client" && ! -f "$CONFIG_DIR/config.yaml" ]]; then
        echo -e "${RED}No installation found. Install first.${NC}"
        exit 1
    fi
fi

if [[ -z "$MODE" ]]; then
    echo "Which installation?"
    echo -e "  ${YELLOW}1)${NC} Client - joins a Bridge running elsewhere"
    echo -e "  ${YELLOW}2)${NC} Server - this machine runs the Bridge (includes the client)"
    read -p "Choice [1/2]: " CHOICE
    case $CHOICE in
        1) MODE="client" ;;
        2) MODE="server" ;;
        *) echo -e "${RED}Invalid choice. Aborted.${NC}"; exit 1 ;;
    esac
    read -p "Also the HTTP/SSE service for other MCP clients (VS Code, Cursor, ...)? [y/N]: " WANT_HTTP
    [[ "$WANT_HTTP" =~ ^[yY]$ ]] && HTTP=true
fi

echo ""
echo -e "${BLUE}=== AI-Connect $MODE $($UPDATE && echo update || echo installation) ===${NC}"

echo -e "${YELLOW}[1/4]${NC} Python venv and dependencies..."
# Made once, and made again only where its Python no longer runs
"$PYTHON" -c 'import sys' >/dev/null 2>&1 || python3 -m venv "$VENV"
# .ai-connect-installer says the installer made this venv (hooks/watch.sh then runs this plugin's watcher).
# The digest is deploy.py's: removed first, so a failed pip leaves the venv reported as stale
: > "$VENV/.ai-connect-installer"
rm -f "$VENV/.ai-connect-requirements.sha256"
"$PYTHON" -m pip install -q --upgrade pip
"$PYTHON" -m pip install -q --upgrade -r "$SCRIPT_DIR/requirements.txt"
DIGEST="$(tr -d '\r' < "$SCRIPT_DIR/requirements.txt" | sha256sum)"
echo "${DIGEST%% *}" > "$VENV/.ai-connect-requirements.sha256"
echo -e "  ${GREEN}Dependencies up to date${NC}"

echo -e "${YELLOW}[2/4]${NC} Configuration..."
"$PYTHON" "$SCRIPT_DIR/installer.py" config --"$MODE" "${ALLOW_ROOT[@]}"

echo -e "${YELLOW}[3/4]${NC} Claude Code..."
"$PYTHON" "$SCRIPT_DIR/installer.py" claude "${ALLOW_ROOT[@]}"

echo -e "${YELLOW}[4/4]${NC} Services..."
install_unit() {
    local UNIT=$1 DESCRIPTION=$2 MODULE=$3 AFTER=$4
    $SUDO tee "/etc/systemd/system/$UNIT.service" > /dev/null << EOF
[Unit]
Description=$DESCRIPTION
After=network.target $AFTER

[Service]
Type=simple
User=$UNIT_USER
WorkingDirectory=$SCRIPT_DIR
ExecStart="$PYTHON" -m $MODULE
Restart=always
RestartSec=5
Environment=PYTHONUNBUFFERED=1

[Install]
WantedBy=multi-user.target
EOF
}

configure_firewall() {
    # install.ps1 creates an equivalent Windows Firewall rule itself (scoped
    # to -VpnSubnet, ports 9999 and 10000, Private profile); here we do the
    # same with whatever firewall manager is present, or fall back to printing
    # the command so the operator can run it themselves. 9999 is plain ws://
    # (deprecated, served in 0.2.15 only), 10000 is wss:// (server.tls.port).
    local PORT
    local FAMILY="ipv4"
    [[ "$VPN_SUBNET" == *:* ]] && FAMILY="ipv6"

    if [[ $EUID -ne 0 ]] && ! sudo -n true 2>/dev/null; then
        echo -e "  ${YELLOW}Firewall:${NC} not root and no passwordless sudo; skipping. Allow ports 9999 and 10000 only from your VPN ($VPN_SUBNET) yourself, e.g."
        echo "    sudo ufw allow from $VPN_SUBNET to any port 9999 proto tcp"
        echo "    sudo ufw allow from $VPN_SUBNET to any port 10000 proto tcp"
        return
    fi

    for PORT in 9999 10000; do
        if command -v ufw >/dev/null 2>&1; then
            if $SUDO ufw status | grep -q "^$PORT.*$VPN_SUBNET"; then
                echo -e "  ${GREEN}Firewall: ufw rule for $VPN_SUBNET on port $PORT already present${NC}"
            else
                $SUDO ufw allow from "$VPN_SUBNET" to any port "$PORT" proto tcp comment 'AI-Connect Bridge' >/dev/null
                echo -e "  ${GREEN}Firewall: ufw allow from $VPN_SUBNET to port $PORT added${NC}"
            fi
        elif command -v firewall-cmd >/dev/null 2>&1; then
            local RULE="rule family=\"$FAMILY\" source address=\"$VPN_SUBNET\" port port=\"$PORT\" protocol=\"tcp\" accept"
            if $SUDO firewall-cmd --permanent --query-rich-rule="$RULE" >/dev/null 2>&1; then
                echo -e "  ${GREEN}Firewall: firewalld rule for $VPN_SUBNET on port $PORT already present${NC}"
            else
                $SUDO firewall-cmd --permanent --add-rich-rule="$RULE" >/dev/null
                $SUDO firewall-cmd --reload >/dev/null
                echo -e "  ${GREEN}Firewall: firewalld rule for $VPN_SUBNET on port $PORT added${NC}"
            fi
        else
            echo -e "  ${YELLOW}Firewall:${NC} neither ufw nor firewalld found; allow port $PORT only from your VPN ($VPN_SUBNET) yourself, e.g."
            echo "    sudo ufw allow from $VPN_SUBNET to any port $PORT proto tcp"
        fi
    done
}

UNITS=()
[[ "$MODE" == "server" ]] && UNITS+=(ai-connect)
$HTTP && UNITS+=(ai-connect-mcp)

if [[ ${#UNITS[@]} -eq 0 ]]; then
    echo "  None needed for a client (Claude Code starts its own MCP client per session)"
else
    if [[ "$ROOT_MODE" == allowed ]]; then echo "  (as root: no sudo)"; else echo "  (needs sudo)"; fi
    [[ "$MODE" == "server" ]] && install_unit ai-connect "AI-Connect Bridge Server" server.main ""
    [[ "$MODE" == "server" ]] && configure_firewall
    $HTTP && install_unit ai-connect-mcp "AI-Connect MCP HTTP Server" client.http_server \
        "$([[ "$MODE" == "server" ]] && echo ai-connect.service)"

    if [[ "$ROOT_MODE" == allowed ]]; then
        # Root controls the services already: a polkit rule for it would grant nothing
        echo "  Polkit rule: not needed as root"
    else
        # Lets this user restart the services without sudo
        UNIT_CHECK=$(printf 'action.lookup("unit") == "%s.service" || ' "${UNITS[@]}")
        $SUDO tee "$POLKIT_RULE" > /dev/null << EOF
// PolicyKit rule for the AI-Connect services: user '$USER' may control them
polkit.addRule(function(action, subject) {
    if (action.id == "org.freedesktop.systemd1.manage-units" &&
        subject.user == "$USER" &&
        (${UNIT_CHECK% || })) {
        return polkit.Result.YES;
    }
});
EOF
        $SUDO chmod 644 "$POLKIT_RULE"
        $SUDO systemctl restart polkit.service
    fi
    $SUDO systemctl daemon-reload
    for UNIT in "${UNITS[@]}"; do
        $SUDO systemctl enable "$UNIT" 2>/dev/null
        $SUDO systemctl restart "$UNIT"
        echo -e "  ${GREEN}$UNIT.service running${NC}"
    done
fi

show_status
if [[ "$MODE" == "server" ]]; then
    echo "Each other machine needs its own peer token: $PYTHON $SCRIPT_DIR/installer.py add-peer <name>"
    echo "  (on that machine, put the printed token in client.token and <name> in client.name)"
fi
echo "Behaviour rules for Claude Code: add this line to ~/.claude/CLAUDE.md"
echo "  @$SCRIPT_DIR/integrations/claude-code/CLAUDE.md"
if $HTTP; then
    echo ""
    echo "Other MCP clients connect to http://127.0.0.1:9998/sse"
fi
echo ""
