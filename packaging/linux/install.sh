#!/usr/bin/env bash
# litwik @VERSION@ setup for Linux: installs litwik for this user, with no sudo.
#
# Usage:  setup.run [--prefix DIR] [--models DIR] [--build cpu|cu126|cu128] [--bin DIR] [--yes] [--no-models]
#                   [--uninstall] [--print-build]
#
# packaging/make_installers.py writes this script with @VERSION@ filled in, then a line __LITWIK_PAYLOAD__, then a
# gzip tar of the three PyApp launchers (cpu, cu126, cu128). The setup puts the chosen one in <prefix>/litwik, writes
# the `litwik` command in <bin> (a script with the line "# litwik installer" that runs the launcher with its Python in
# <prefix>/python), downloads the search models into <models> (`litwik get-models`) and puts litwik in the desktop's
# menu (`litwik desktop --no-command`). <prefix>/litwik-setup.txt says which build and version are there, and done=1
# only once the whole install has finished: a run that finds anything else installs Python again.
#
# Without --yes it asks: with zenity on a desktop, else in the terminal. --print-build prints the build it picks for
# this computer's NVIDIA cards, then the cards, and exits. --uninstall removes the program and the command; the models
# folder, the wikis and ~/.litwik stay. Exit code: 0 done, 1 not finished (run it again), 2 refused (nothing written).
set -euo pipefail

VERSION='@VERSION@'
DATA="${XDG_DATA_HOME:-$HOME/.local/share}"
DEFAULT_PREFIX="$DATA/litwik/program"
DEFAULT_MODELS="$DATA/litwik/models"
DEFAULT_BIN="$HOME/.local/bin"
MARKER='# litwik installer'
SETUP_FILE='litwik-setup.txt'
case $0 in /*) SELF=$0 ;; *) SELF=$PWD/$0 ;; esac

refuse() {  # a refusal: one line on stderr, exit 2, nothing written
    printf '%s\n' "$1" >&2
    exit 2
}

# The PyTorch build for this computer's NVIDIA cards, then each card as "<name> (<cap>)". The same rule as
# install.build_for: cards below capability 5.0 are ignored; none left -> cpu; the lowest below 7.5 -> cu126; else cu128.
pick_build() {
    local out='' line name cap major minor lowest=''
    local -a cards=()
    if command -v nvidia-smi >/dev/null 2>&1; then
        out=$(nvidia-smi --query-gpu=name,compute_cap --format=csv,noheader 2>/dev/null) || out=''
    fi
    while IFS= read -r line; do
        [[ $line == *,* ]] || continue
        name=${line%,*}
        cap=${line##*,}
        name=${name#"${name%%[![:space:]]*}"}; name=${name%"${name##*[![:space:]]}"}
        cap=${cap#"${cap%%[![:space:]]*}"}; cap=${cap%"${cap##*[![:space:]]}"}
        [[ -n $name && $cap =~ ^([0-9]+)\.([0-9]+)$ ]] || continue
        major=$((10#${BASH_REMATCH[1]}))
        minor=$((10#${BASH_REMATCH[2]}))
        cards+=("$name ($cap)")
        if (( major >= 5 )) && { [[ -z $lowest ]] || (( major * 1000 + minor < lowest )); }; then
            lowest=$(( major * 1000 + minor ))
        fi
    done <<<"$out"
    if [[ -z $lowest ]]; then
        echo cpu
    elif (( lowest < 7005 )); then
        echo cu126
    else
        echo cu128
    fi
    if (( ${#cards[@]} )); then
        printf '%s\n' "${cards[@]}"
    fi
}

valid_build() {
    case $1 in cpu | cu126 | cu128) return 0 ;; *) return 1 ;; esac
}

# --- options -------------------------------------------------------------------------------------------------------
PREFIX='' MODELS='' BUILD='' BIN='' YES=0 NO_MODELS=0 UNINSTALL=0 PRINT_BUILD=0
while (( $# )); do
    case $1 in
        --prefix | --models | --build | --bin)
            if (( $# < 2 )) || [[ -z $2 || $2 == --* ]]; then
                refuse "setup: $1 needs a value"
            fi
            case $1 in
                --prefix) PREFIX=$2 ;;
                --models) MODELS=$2 ;;
                --bin) BIN=$2 ;;
                --build) valid_build "$2" || refuse "setup: --build is cpu, cu126 or cu128, not $2"; BUILD=$2 ;;
            esac
            shift 2
            ;;
        --yes) YES=1; shift ;;
        --no-models) NO_MODELS=1; shift ;;
        --uninstall) UNINSTALL=1; shift ;;
        --print-build) PRINT_BUILD=1; shift ;;
        *) refuse "setup: unknown option $1" ;;
    esac
done

if (( PRINT_BUILD )); then
    pick_build
    exit 0
fi

# --- questions -----------------------------------------------------------------------------------------------------
# A value a flag gave is not asked for. Defaults fill the rest.
mapfile -t PICKED < <(pick_build)
PICK=${PICKED[0]}
CARDS=("${PICKED[@]:1}")
CARDS_TEXT=$( (( ${#CARDS[@]} )) && printf '%s\n' "${CARDS[@]}" || echo 'no NVIDIA card found')
UI=none
if (( YES || UNINSTALL )); then
    UI=none
elif command -v zenity >/dev/null 2>&1 && [[ -n ${DISPLAY:-} || -n ${WAYLAND_DISPLAY:-} ]]; then
    UI=zenity
elif [[ -t 0 ]]; then
    UI=terminal
else
    refuse 'no terminal and no desktop: run with --yes (and --prefix, --models, --build)'
fi

cancelled() {
    printf '%s\n' 'setup: cancelled; nothing was written' >&2
    exit 1
}

ask_folder() {  # ask_folder <question> <default>: the folder chosen
    local answer
    if [[ $UI == zenity ]]; then
        answer=$(zenity --file-selection --directory --title="litwik setup: $1" --filename="$2/") || cancelled
    else
        read -r -p "$1 [$2]: " answer || answer=''
    fi
    printf '%s\n' "${answer:-$2}"
}

ask_build() {  # the build chosen, the pick preselected
    local answer b
    local -a rows=()
    if [[ $UI == zenity ]]; then
        for b in cpu cu126 cu128; do
            case $b in
                cpu) what='any computer (no graphics card used)' ;;
                cu126) what='NVIDIA GTX 9xx and 10xx (CUDA 12.6)' ;;
                cu128) what='NVIDIA RTX 20xx and newer (CUDA 12.8)' ;;
            esac
            rows+=("$([[ $b == "$PICK" ]] && echo TRUE || echo FALSE)" "$b" "$what")
        done
        answer=$(zenity --list --radiolist --title='litwik setup: PyTorch build' \
            --text="Picked for this computer: $PICK"$'\n'"$CARDS_TEXT" \
            --column='' --column=Build --column=For --print-column=2 "${rows[@]}") || cancelled
    else
        printf '%s\n' "NVIDIA cards: $CARDS_TEXT" >&2
        read -r -p "PyTorch build: cpu, cu126 or cu128 [$PICK]: " answer || answer=''
    fi
    printf '%s\n' "${answer:-$PICK}"
}

expand() {  # ~ and ~/ at the start, as the shell would
    case $1 in
        '~') printf '%s\n' "$HOME" ;;
        '~/'*) printf '%s\n' "$HOME/${1#'~/'}" ;;
        *) printf '%s\n' "$1" ;;
    esac
}
remembered_models() {  # remembered_models <prefix>: the models= line of that prefix's litwik-setup.txt, if any
    local file line
    file="$(realpath -m -- "$(expand "$1")" 2>/dev/null)/$SETUP_FILE" || return 0
    [[ -f $file && ! -L $file ]] || return 0
    while IFS= read -r line || [[ -n $line ]]; do
        [[ $line == models=?* ]] && printf '%s\n' "${line#models=}"
    done <"$file" | tail -n 1
}
if [[ $UI != none ]]; then
    [[ -n $PREFIX ]] || PREFIX=$(ask_folder 'folder for the litwik program' "$DEFAULT_PREFIX")
    # An upgrade asks with the models folder of the earlier install as the default.
    REMEMBERED=$(remembered_models "$PREFIX")
    [[ -n $MODELS ]] || MODELS=$(ask_folder 'folder for the search models' "${REMEMBERED:-$DEFAULT_MODELS}")
    [[ -n $BIN ]] || BIN=$(ask_folder 'folder for the litwik command' "$DEFAULT_BIN")
    [[ -n $BUILD ]] || BUILD=$(ask_build)
    valid_build "$BUILD" || refuse "setup: the build is cpu, cu126 or cu128, not $BUILD"
fi
PREFIX=${PREFIX:-$DEFAULT_PREFIX}
[[ -n $MODELS ]] || REMEMBERED=$(remembered_models "$PREFIX")
MODELS=${MODELS:-${REMEMBERED:-$DEFAULT_MODELS}}
BIN=${BIN:-$DEFAULT_BIN}
BUILD=${BUILD:-$PICK}

# --- checks, before the first write --------------------------------------------------------------------------------
# get-models strips --dir with Python's str.strip(): a folder starting or ending with a character it removes would be
# checked here as one folder and filled there as another, so it is refused. The characters are matched as their UTF-8
# bytes (LC_ALL=C), whatever this shell's locale: every character str.isspace() is true for.
STRIPPED=($'\x09' $'\x0a' $'\x0b' $'\x0c' $'\x0d' $'\x1c' $'\x1d' $'\x1e' $'\x1f' $'\x20' $'\xc2\x85' $'\xc2\xa0'
    $'\xe1\x9a\x80' $'\xe2\x80\x80' $'\xe2\x80\x81' $'\xe2\x80\x82' $'\xe2\x80\x83' $'\xe2\x80\x84' $'\xe2\x80\x85'
    $'\xe2\x80\x86' $'\xe2\x80\x87' $'\xe2\x80\x88' $'\xe2\x80\x89' $'\xe2\x80\x8a' $'\xe2\x80\xa8' $'\xe2\x80\xa9'
    $'\xe2\x80\xaf' $'\xe2\x81\x9f' $'\xe3\x80\x80')
edge_space() {  # edge_space <path>: it starts or ends with a character str.strip() removes
    local LC_ALL=C w
    for w in "${STRIPPED[@]}"; do
        [[ $1 == "$w"* || $1 == *"$w" ]] && return 0
    done
    return 1
}
check_edges() {
    local pair part
    for pair in "--prefix:$PREFIX" "--models:$MODELS" "--bin:$BIN"; do
        part=${pair#*:}
        if edge_space "$part"; then
            refuse "setup: ${pair%%:*} '$part' starts or ends with a space"
        fi
        # A tab or newline is refused, on the value as given: $(realpath ...) would drop a trailing one, and the
        # folder checked would not be the folder given.
        if [[ $part == *[[:cntrl:]]* ]]; then
            refuse "setup: ${pair%%:*} holds a tab, a newline or another control character"
        fi
        # The settings reader expands $VAR in a saved folder (os.path.expandvars), so '/a/$X' would be checked here
        # as itself and used there as wherever $X points: a $ is refused.
        if [[ $part == *'$'* ]]; then
            refuse "setup: ${pair%%:*} $part holds a \$: give the folder without variables"
        fi
    done
}
check_edges
PREFIX=$(expand "$PREFIX")
MODELS=$(expand "$MODELS")
BIN=$(expand "$BIN")
for pair in "--prefix:$PREFIX" "--models:$MODELS" "--bin:$BIN"; do
    [[ ${pair#*:} == /* ]] || refuse "setup: ${pair%%:*} ${pair#*:} is not a full path"
done
PREFIX=$(realpath -m -- "$PREFIX")
MODELS=$(realpath -m -- "$MODELS")
BIN=$(realpath -m -- "$BIN")
# Again on the full paths, which are the ones get-models and the command get ('/a/p /.' ends in a space only now).
check_edges
for pair in "--prefix:$PREFIX" "--models:$MODELS" "--bin:$BIN"; do
    case ${pair#*:} in
        /usr | /usr/* | /opt | /opt/*) refuse "setup: ${pair%%:*} ${pair#*:} is under /usr or /opt: litwik installs for this user only" ;;
    esac
done
within() {  # within <a> <b>: a is b or inside it
    [[ $1 == "$2" || $1 == "${2%/}/"* ]]
}
for a in "--prefix:$PREFIX" "--models:$MODELS" "--bin:$BIN"; do
    for b in "--prefix:$PREFIX" "--models:$MODELS" "--bin:$BIN"; do
        if [[ ${a%%:*} != "${b%%:*}" ]] && within "${a#*:}" "${b#*:}"; then
            refuse "setup: ${a%%:*} ${a#*:} and ${b%%:*} ${b#*:} overlap: give three separate folders"
        fi
    done
done
# The prefix is deleted by --uninstall: it may not hold, or be inside, the settings folder (~/.litwik, or LITWIK_HOME).
# LITWIK_HOME is checked as written and with ~ expanded: litwik reads it as written, a shell may have expanded it.
for home in "$HOME/.litwik" "${LITWIK_HOME:-}" "$(expand "${LITWIK_HOME:-}")"; do
    [[ -n $home ]] || continue
    [[ $home == /* ]] || home="$PWD/$home"
    home=$(realpath -m -- "$home")
    if within "$PREFIX" "$home" || within "$home" "$PREFIX"; then
        refuse "setup: --prefix $PREFIX and the settings folder $home (~/.litwik, or LITWIK_HOME) overlap: --uninstall would delete the settings"
    fi
done
SETUP="$PREFIX/$SETUP_FILE"
if [[ -L $SETUP ]] || { [[ -e $SETUP ]] && [[ ! -f $SETUP ]]; }; then
    refuse "setup: $SETUP is not a regular file"
fi
COMMAND="$BIN/litwik"
ours_command() {  # the command at <bin>/litwik is this installer's
    [[ -f $COMMAND && ! -L $COMMAND ]] && grep -qxF -- "$MARKER" "$COMMAND"
}
# The same checks for install and --uninstall: an uninstall of a folder or a command that is not litwik's is refused.
if [[ -e $PREFIX || -L $PREFIX ]] && [[ ! -f $SETUP ]]; then
    # find prints the first entry's full path (never only newlines, which $(...) would drop); a folder it cannot
    # read counts as holding files.
    if [[ ! -d $PREFIX || -L $PREFIX ]] || ! first=$(find "$PREFIX" -mindepth 1 -maxdepth 1 -print -quit 2>/dev/null) ||
        [[ -n $first ]]; then
        refuse "setup: $PREFIX holds files that are not litwik's (no $SETUP_FILE): give an empty folder with --prefix"
    fi
fi
if [[ -e $COMMAND || -L $COMMAND ]] && ! ours_command; then
    refuse "$COMMAND is not this installer's: give --bin DIR"
fi
for pair in "--prefix:$PREFIX" "--models:$MODELS" "--bin:$BIN"; do
    part=${pair#*:}
    while :; do  # every part of the path that exists is a folder
        if [[ -e $part || -L $part ]] && [[ ! -d $part ]]; then
            refuse "setup: ${pair%%:*} ${pair#*:} is not a folder: $part is a file"
        fi
        [[ $part == / ]] && break
        part=$(dirname -- "$part")
    done
done

# --- one setup at a time -------------------------------------------------------------------------------------------
LOCK_DIR=$(dirname -- "$PREFIX")
mkdir -p -- "$LOCK_DIR"
exec 9>>"$LOCK_DIR/.litwik-setup.lock"
flock -n 9 || refuse 'another litwik setup is running'

# --- litwik-setup.txt ----------------------------------------------------------------------------------------------
read_setup() {  # key=value lines, never sourced
    OLD_BUILD='' OLD_VERSION='' OLD_DONE='' OLD_MODELS='' OLD_FOUND=0
    [[ -f $SETUP ]] || return 0
    OLD_FOUND=1
    local line
    while IFS= read -r line || [[ -n $line ]]; do
        case $line in
            build=*) OLD_BUILD=${line#build=} ;;
            version=*) OLD_VERSION=${line#version=} ;;
            done=*) OLD_DONE=${line#done=} ;;
            models=*) OLD_MODELS=${line#models=} ;;
        esac
    done <"$SETUP"
}
write_setup() {  # write_setup <build> <version> <done> <models>, through a new temp file renamed over the old one
    local tmp
    if [[ ! -e $SETUP ]]; then
        # The first write goes straight to litwik-setup.txt, before any other file in the prefix: a write cut off
        # part way still leaves the marker, so the next run takes the folder as litwik's and installs again.
        printf 'build=%s\nversion=%s\ndone=%s\nmodels=%s\n' "$1" "$2" "$3" "$4" >"$SETUP"
        chmod 644 -- "$SETUP"
        return 0
    fi
    tmp=$(mktemp -- "$PREFIX/.litwik-setup.XXXXXX")
    printf 'build=%s\nversion=%s\ndone=%s\nmodels=%s\n' "$1" "$2" "$3" "$4" >"$tmp"
    chmod 644 -- "$tmp"
    mv -f -- "$tmp" "$SETUP"
}
sh_quote() {  # sh_quote <text>: the text in single quotes, for a /bin/sh script
    printf "'%s'" "${1//\'/\'\\\'\'}"
}
not_finished() {
    printf '%s\n' 'install not finished: run the installer again' >&2
    exit 1
}

# --- uninstall -----------------------------------------------------------------------------------------------------
# litwik-setup.txt reads done=0 before anything is deleted and is deleted last, so a run cut off part way is found again.
uninstall_not_finished() {
    printf '%s\n' "uninstall not finished: $1; run setup --uninstall again" >&2
    exit 1
}
if (( UNINSTALL )); then
    OURS_PREFIX=0
    if [[ -f $SETUP && ! -L $SETUP ]]; then
        OURS_PREFIX=1
        read_setup
        write_setup "$OLD_BUILD" "$OLD_VERSION" 0 "$OLD_MODELS"
    fi
    if ours_command; then
        "$COMMAND" desktop --remove --no-command 9>&- || uninstall_not_finished 'litwik desktop --remove failed'
        rm -f -- "$COMMAND" || uninstall_not_finished "$COMMAND was not removed"
        echo "removed $COMMAND"
    fi
    if (( OURS_PREFIX )); then
        find "$PREFIX" -mindepth 1 -maxdepth 1 ! -name "$SETUP_FILE" -exec rm -rf -- {} + ||
            uninstall_not_finished "$PREFIX was not removed"
        { rm -f -- "$SETUP" && rmdir -- "$PREFIX"; } || uninstall_not_finished "$PREFIX was not removed"
        echo "removed $PREFIX"
    fi
    echo 'litwik uninstalled; the models folder, the wikis and ~/.litwik stay'
    exit 0
fi

# --- install -------------------------------------------------------------------------------------------------------
read_setup
mkdir -p -- "$PREFIX"
write_setup "$BUILD" "$VERSION" 0 "$MODELS"
if (( ! OLD_FOUND )) || [[ $OLD_BUILD != "$BUILD" || $OLD_VERSION != "$VERSION" || $OLD_DONE != 1 ]]; then
    rm -rf -- "$PREFIX/python"
fi

AT=$(awk '/^__LITWIK_PAYLOAD__$/ { print NR + 1; exit }' "$SELF")
[[ -n $AT ]] || { printf '%s\n' "setup: no launchers in $SELF" >&2; exit 1; }
TMP=$(mktemp -- "$PREFIX/.litwik.XXXXXX")
tail -n +"$AT" -- "$SELF" | tar -xzO -f - "$BUILD" >"$TMP" ||
    { rm -f -- "$TMP"; printf '%s\n' "setup: the $BUILD launcher in $SELF did not extract" >&2; exit 1; }
chmod 755 -- "$TMP"
mv -f -- "$TMP" "$PREFIX/litwik"

mkdir -p -- "$BIN"
TMP=$(mktemp -- "$BIN/.litwik.XXXXXX")
{
    printf '#!/bin/sh\n%s\n' "$MARKER"
    # POSIX single quotes, which every sh reads ('\'' for a quote): bash's %q can write $'...', which dash does not.
    printf 'export PYAPP_INSTALL_DIR_LITWIK=%s\n' "$(sh_quote "$PREFIX/python")"
    printf 'exec %s "$@"\n' "$(sh_quote "$PREFIX/litwik")"
} >"$TMP"
chmod 755 -- "$TMP"
mv -f -- "$TMP" "$COMMAND"

# get-models keeps fd 9, the lock, open: a cancelled download whose process lives on still holds it.
GET=(get-models --dir "$MODELS")
(( NO_MODELS )) && GET+=(--no-download)
set +e
if [[ $UI == zenity ]]; then
    # The left side prints its own pid, then becomes get-models (exec keeps the pid), so the pid is read before any
    # progress line. setsid makes that pid the leader of a process group of its own (the pipeline's subshell is not a
    # group leader, so setsid does not fork): PyApp's first run starts uv children, and a cancel (zenity's status
    # non-zero) stops the whole group and waits until it is gone, so nothing writes into the prefix after the lock is
    # released. Both statuses are read from PIPESTATUS.
    { printf '%s\n' "$BASHPID"; exec setsid "$COMMAND" "${GET[@]}"; } |
        {
            IFS= read -r GET_PID
            zenity --progress --auto-close --title='litwik setup' --text='Downloading the search models' 9>&-
            Z=$?
            # zenity closes itself at 100, which get-models can print before its last lines: those are read here,
            # so get-models never writes into a closed pipe.
            (( Z )) || cat >/dev/null
            if (( Z )) && [[ $GET_PID =~ ^[0-9]+$ ]]; then
                kill -TERM -- "-$GET_PID" 2>/dev/null
                for _ in $(seq 100); do  # up to 10 s, then SIGKILL
                    kill -0 -- "-$GET_PID" 2>/dev/null || break
                    sleep 0.1
                done
                kill -KILL -- "-$GET_PID" 2>/dev/null
                for _ in $(seq 50); do
                    kill -0 -- "-$GET_PID" 2>/dev/null || break
                    sleep 0.1
                done
            fi
            exit "$Z"
        }
    STATUS=("${PIPESTATUS[@]}")
else
    "$COMMAND" "${GET[@]}" | while IFS= read -r line; do
        case $line in
            '# '*) printf '%s\n' "${line#'# '}" ;;
            *[!0-9]*) printf '%s\n' "$line" ;;  # (a bare number is zenity's percent: not shown here)
        esac
    done
    STATUS=("${PIPESTATUS[@]}")
fi
set -e
(( STATUS[0] == 0 && STATUS[1] == 0 )) || not_finished

if [[ ${LITWIK_SETUP_NO_DESKTOP:-} != 1 ]]; then
    "$COMMAND" desktop --no-command 9>&- || not_finished
fi
write_setup "$BUILD" "$VERSION" 1 "$MODELS"
echo "litwik installed: $PREFIX; models in $MODELS"
exit 0
