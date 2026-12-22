#!/usr/bin/env bash
set -Eeuo pipefail

die() {
    printf 'ERROR: %s\n' "$*" >&2
    exit 1
}

find_exec() {
    local dir="$1" name
    for name in antigravity-app antigravity; do
        if [[ -f "$dir/$name" && ! -L "$dir/$name" ]]; then
            printf '%s\n' "$name"
            return 0
        fi
    done
    return 1
}

is_running() {
    # Separate calls so neither pattern exceeds procps-ng's 15-char limit.
    pgrep -ix antigravity >/dev/null || pgrep -ix antigravity-app >/dev/null
}

[[ $EUID -ne 0 ]] || die "Run as your normal user, not with sudo."

for tool in curl python3 tar sudo pgrep realpath; do
    command -v "$tool" >/dev/null || die "Missing dependency: $tool"
done

INSTALL_DIR=$(realpath -e -- "${1:-$HOME/Applications/antigravity}") \
    || die "Installation directory not found. Pass its path as an argument."

EXISTING_EXEC=$(find_exec "$INSTALL_DIR") \
    || die "This directory must directly contain the antigravity executable."

[[ "$INSTALL_DIR" != "/" && "$INSTALL_DIR" != "$HOME" ]] \
    || die "Refusing an unsafe installation path."

if dpkg-query -S "$INSTALL_DIR/$EXISTING_EXEC" >/dev/null 2>&1; then
    die "This executable is package-managed. Refusing to overwrite APT files."
fi

if is_running; then
    die "Close Antigravity completely, then run this script again."
fi

case "$(uname -m)" in
    x86_64) PLATFORM="linux-x64"; TOP="Antigravity-x64" ;;
    aarch64|arm64) PLATFORM="linux-arm"; TOP="Antigravity-arm64" ;;
    *) die "Unsupported architecture: $(uname -m)" ;;
esac

PAGE="https://antigravity.google/download/"
API_URL="https://antigravity-hub-auto-updater-974169037036.us-central1.run.app/releases"
WORK=$(mktemp -d)
STAGE=""
BACKUP=""
MOVED_OLD=0
COMMITTED=0

cleanup() {
    status=$?
    trap - EXIT
    set +e

    if [[ "$MOVED_OLD" == 1 && "$COMMITTED" == 0 ]]; then
        if [[ ! -e "$INSTALL_DIR" && ! -L "$INSTALL_DIR" ]]; then
            sudo mv -T -- "$BACKUP" "$INSTALL_DIR" \
                || printf 'Restore the backup manually: %s\n' "$BACKUP" >&2
        else
            printf 'Previous installation retained at: %s\n' "$BACKUP" >&2
        fi
    fi

    [[ -z "$STAGE" ]] || sudo rm -rf -- "$STAGE"
    rm -rf -- "$WORK"
    exit "$status"
}
trap cleanup EXIT
trap 'exit 130' INT
trap 'exit 143' TERM

CURL=(curl --fail --show-error --location
      --proto '=https' --proto-redir '=https' --retry 3)

echo "Checking for Antigravity releases..."
if ! "${CURL[@]}" --silent --compressed "$API_URL" -o "$WORK/releases.json" 2>/dev/null; then
    rm -f "$WORK/releases.json"
fi

if [[ ! -f "$WORK/releases.json" ]]; then
    "${CURL[@]}" --silent --compressed "$PAGE" -o "$WORK/download.html"
fi

python3 - "$WORK" "$PLATFORM" > "$WORK/release.txt" <<'PY'
import json
import re
import sys
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import urljoin

work_dir = Path(sys.argv[1])
platform = sys.argv[2]
releases_file = work_dir / "releases.json"

resolved = False

if releases_file.is_file():
    try:
        data = json.loads(releases_file.read_text(errors="replace"))
        versions = data if isinstance(data, list) else data.get("versions", [])
        if versions:
            latest = versions[0]
            version = str(latest.get("version", ""))
            execution_id = str(latest.get("execution_id", ""))
            if re.fullmatch(r"\d+\.\d+\.\d+", version) and re.fullmatch(r"\d+", execution_id):
                url = (
                    f"https://storage.googleapis.com/antigravity-public/antigravity-hub/"
                    f"{version}-{execution_id}/{platform}/Antigravity.tar.gz"
                )
                print(version, url, sep="\t")
                resolved = True
    except Exception:
        pass

if not resolved:
    html_file = work_dir / "download.html"
    if not html_file.is_file():
        raise SystemExit("Failed to fetch release metadata from both API and download page.")

    class Links(HTMLParser):
        def __init__(self):
            super().__init__()
            self.urls = set()

        def handle_starttag(self, tag, attrs):
            if tag == "a":
                href = dict(attrs).get("href")
                if href:
                    self.urls.add(urljoin("https://antigravity.google/download/", href))

    parser = Links()
    parser.feed(html_file.read_text(errors="replace"))
    pattern = re.compile(
        r"https://storage\.googleapis\.com/antigravity-public/antigravity-hub/"
        r"(\d+\.\d+\.\d+)-\d+/" + re.escape(platform) +
        r"/Antigravity\.tar\.gz"
    )
    matches = [(m.group(1), url) for url in parser.urls if (m := pattern.fullmatch(url))]

    if len(matches) != 1:
        raise SystemExit(
            "Could not uniquely resolve the official download. "
            "Google may have changed its page; no installation files were changed."
        )

    print(*matches[0], sep="\t")
PY

IFS=$'\t' read -r VERSION URL < "$WORK/release.txt"

if [[ -f "$INSTALL_DIR/.updater-download-url" ]] &&
   [[ "$(cat "$INSTALL_DIR/.updater-download-url")" == "$URL" ]]; then
    echo "Already updated to the currently published release: $VERSION"
    exit 0
fi

printf 'Latest published version: %s\nInstallation: %s\n' \
    "$VERSION" "$INSTALL_DIR"

"${CURL[@]}" "$URL" -o "$WORK/Antigravity.tar.gz"

echo "Checking archive layout..."
python3 - "$WORK/Antigravity.tar.gz" "$TOP" <<'PY'
import sys
import tarfile
from pathlib import PurePosixPath

with tarfile.open(sys.argv[1], "r:gz") as archive:
    members = archive.getmembers()
    links = set()
    for member in members:
        path = PurePosixPath(member.name)
        if (path.is_absolute() or ".." in path.parts
                or not path.parts or path.parts[0] != sys.argv[2]):
            raise SystemExit(f"Unsafe or unexpected archive path: {member.name}")
        if not (member.isfile() or member.isdir()
                or member.issym() or member.islnk()):
            raise SystemExit(f"Unsupported archive entry: {member.name}")
        if member.issym() or member.islnk():
            target = PurePosixPath(member.linkname)
            if target.is_absolute() or ".." in target.parts or not target.parts:
                raise SystemExit(f"Unsafe archive link: {member.name}")
            if member.islnk() and target.parts[0] != sys.argv[2]:
                raise SystemExit(f"Unexpected hard-link target: {member.linkname}")
            links.add(path)

    for member in members:
        if any(parent in links for parent in PurePosixPath(member.name).parents):
            raise SystemExit(f"Archive entry beneath a link: {member.name}")
PY

mkdir "$WORK/extracted"
tar --no-same-owner --no-same-permissions \
    -xzf "$WORK/Antigravity.tar.gz" -C "$WORK/extracted"

PAYLOAD="$WORK/extracted/$TOP"
NEW_EXEC=$(find_exec "$PAYLOAD") \
    || die "Downloaded archive is missing its executable."
[[ -f "$PAYLOAD/chrome-sandbox" && ! -L "$PAYLOAD/chrome-sandbox" ]] \
    || die "Downloaded archive is missing a valid sandbox helper."

chmod -R a-s "$PAYLOAD"
chmod +x "$PAYLOAD/$NEW_EXEC"

echo "Preparing replacement and sandbox permissions..."
sudo -v
STAGE=$(sudo mktemp -d "$(dirname "$INSTALL_DIR")/.antigravity-update.XXXXXX")
sudo cp -a "$PAYLOAD/." "$STAGE/"
sudo chown -R "$(id -u):$(id -g)" "$STAGE"
chmod 755 "$STAGE"
printf '%s\n' "$URL" > "$STAGE/.updater-download-url"

sudo chown root:root "$STAGE/chrome-sandbox"
sudo chmod 4755 "$STAGE/chrome-sandbox"

BACKUP="${INSTALL_DIR}.backup-$(date +%Y%m%d-%H%M%S)-$$"
[[ ! -e "$BACKUP" ]] || die "Backup path already exists."

if is_running; then
    die "Antigravity was opened during the download. Close it and retry."
fi

echo "Replacing application..."
sudo mv -T -- "$INSTALL_DIR" "$BACKUP"
MOVED_OLD=1
sudo mv -T -- "$STAGE" "$INSTALL_DIR"
STAGE=""
COMMITTED=1

if [[ "$EXISTING_EXEC" != "$NEW_EXEC" ]]; then
    python3 - "$HOME/.local/share/applications/antigravity.desktop" \
        "$INSTALL_DIR/$EXISTING_EXEC" "$INSTALL_DIR/$NEW_EXEC" <<'PY'
import re
import sys
from pathlib import Path

desktop = Path(sys.argv[1])
old_exec, new_exec = sys.argv[2], sys.argv[3]

if desktop.is_file() and not desktop.is_symlink():
    pattern = re.compile(re.escape(old_exec) + r'(?=$|[\s"\'])')
    lines = desktop.read_text().splitlines(keepends=True)
    updated = []
    changed = False
    for line in lines:
        if line.startswith("Exec="):
            new_line, count = pattern.subn(lambda _: new_exec, line)
            if count:
                changed = True
                line = new_line
        updated.append(line)
    if changed:
        desktop.write_text("".join(updated))
        print(f"Updated desktop shortcut: {desktop}")
PY
fi

printf '\nUpdated to Antigravity %s\nBackup retained at: %s\n' \
    "$VERSION" "$BACKUP"
printf 'Launch using your existing shortcut, or:\n  "%s/%s"\n' \
    "$INSTALL_DIR" "$NEW_EXEC"
