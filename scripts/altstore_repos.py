import argparse
import json
import os
import re
import tempfile
import urllib.error
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

OWNER = "mrdrvt99"
REPO = "Telegram"
RAW_BASE = f"https://raw.githubusercontent.com/{OWNER}/{REPO}/main"
GITHUB_TOKEN = os.environ.get("GITHUB_TOKEN", "")
API_URL = f"https://api.github.com/repos/{OWNER}/{REPO}/releases"
ROOT = Path(__file__).resolve().parent.parent

CLIENTS = {
    "telegram": {
        "title": "Telegram Tweaks",
        "identifier": "com.mrdrvt99.telegram",
        "bundle_id": "ph.telegra.Telegraph",
        "subtitle": "Automated Telegram IPA builds",
        "description": "AltStore/Feather/SideStore/LiveContainer source for Telegram (Lead, TGExtra, iQTele).",
        "icon": f"{RAW_BASE}/assets/Telegram.png",
        "tint": "24A1DE",
        "keywords": ["telegram"],
        "exclude": ["swiftgram", "turrit", "nicegram", "vartagram", "nagram"],
    },
    "swiftgram": {
        "title": "Swiftgram Tweaks",
        "identifier": "com.mrdrvt99.swiftgram",
        "bundle_id": "app.swiftgram.ios",
        "subtitle": "Automated Swiftgram IPA builds",
        "description": "AltStore/Feather/SideStore/LiveContainer source for Swiftgram (Lead, TGExtra, iQTele).",
        "icon": f"{RAW_BASE}/assets/Swiftgram.png",
        "tint": "0088CC",
        "keywords": ["swiftgram"],
        "exclude": [],
    },
    "turrit": {
        "title": "Turrit Tweaks",
        "identifier": "com.mrdrvt99.turrit",
        "bundle_id": "com.seastar.turrit",
        "subtitle": "Automated Turrit IPA builds",
        "description": "AltStore/Feather/SideStore/LiveContainer source for Turrit (Lead, TGExtra, iQTele).",
        "icon": f"{RAW_BASE}/assets/Turrit.png",
        "tint": "1E90FF",
        "keywords": ["turrit"],
        "exclude": [],
    },
    "nagram": {
        "title": "Nagram Tweaks",
        "identifier": "com.mrdrvt99.nagram",
        "bundle_id": "xyz.nextalone.nagram",
        "subtitle": "Automated Nagram IPA builds",
        "description": "AltStore/Feather/SideStore/LiveContainer source for Nagram (Lead, TGExtra, iQTele).",
        "icon": f"{RAW_BASE}/assets/Nagram.png",
        "tint": "24A1DE",
        "keywords": ["nagram"],
        "exclude": [],
    },
}

TWEAKS = [
    {"key": "lead", "label": "Lead", "dev": "Lead", "bundle_suffix": "lead"},
    {"key": "tgextra", "label": "TGExtra", "dev": "TGExtra", "bundle_suffix": "tgextra"},
    {"key": "iqtele", "label": "iQTele", "dev": "iQTele", "bundle_suffix": "iqtele"},
]

SOURCE_CLIENTS = (*CLIENTS.keys(), "leadgram")

COMMON_ENTITLEMENTS = [
    "aps-environment",
    "com.apple.developer.associated-domains",
    "com.apple.security.application-groups",
    "keychain-access-groups",
    "com.apple.developer.siri",
    "com.apple.developer.usernotifications.time-sensitive",
    "com.apple.developer.usernotifications.communication",
    "get-task-allow",
]

ASSET_RE = re.compile(
    r"^.+?_(?P<app_version>\d+(?:\.\d+)*)_"
    r"(?P<tweak>Lead|TGExtra|iQTele)_"
    r"(?P<tweak_version>[A-Za-z0-9.+~-]+)"
    r"(?:-dup)?\.ipa$",
    re.IGNORECASE,
)


def parse_date(value):
    if not value:
        return datetime.min.replace(tzinfo=timezone.utc)
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
        return parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)
    except (TypeError, ValueError):
        return datetime.min.replace(tzinfo=timezone.utc)


def atomic_write(path, content):
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w",
            encoding="utf-8",
            dir=path.parent,
            suffix=".tmp",
            delete=False,
        ) as handle:
            temporary = Path(handle.name)
            handle.write(content)
            handle.flush()
            os.fsync(handle.fileno())
        temporary.replace(path)
    finally:
        if temporary and temporary.exists():
            temporary.unlink()


def write_json(path, data):
    content = json.dumps(data, indent=2, ensure_ascii=False) + "\n"
    json.loads(content)
    atomic_write(path, content)


def fetch_releases():
    releases = []
    page = 1
    while True:
        request = urllib.request.Request(
            f"{API_URL}?per_page=100&page={page}",
            headers={
                "Accept": "application/vnd.github+json",
                "User-Agent": "AltStore-Source-Generator",
                "X-GitHub-Api-Version": "2022-11-28",
            },
        )
        if GITHUB_TOKEN:
            request.add_header("Authorization", f"Bearer {GITHUB_TOKEN}")
        try:
            with urllib.request.urlopen(request, timeout=30) as response:
                batch = json.loads(response.read().decode("utf-8"))
        except urllib.error.HTTPError as error:
            detail = error.read().decode("utf-8", errors="replace")
            raise RuntimeError(f"GitHub API returned HTTP {error.code}: {detail}") from error
        except urllib.error.URLError as error:
            raise RuntimeError(f"GitHub API connection failed: {error.reason}") from error
        except json.JSONDecodeError as error:
            raise RuntimeError("GitHub API returned invalid JSON") from error

        if not isinstance(batch, list):
            raise RuntimeError("Unexpected GitHub releases API response")

        releases.extend(batch)
        if len(batch) < 100:
            break
        page += 1
    return releases


def matches_client(text, cfg):
    lowered = text.lower()
    if any(value.lower() in lowered for value in cfg["exclude"]):
        return False
    return any(value.lower() in lowered for value in cfg["keywords"])


def tweak_bundle_id(base_bundle_id, suffix):
    return f"{base_bundle_id}.{suffix}"


def resolve_target_clients(cli_client):
    if cli_client:
        return [cli_client.strip().lower()] if cli_client.strip().lower() in CLIENTS else []

    env_client = os.environ.get("TARGET_CLIENT", "").strip().lower()
    if env_client in CLIENTS:
        return [env_client]

    return list(CLIENTS.keys())


def collect_versions(client_key, cfg, tweak, releases):
    found = []
    expected_prefix = f"https://github.com/{OWNER}/{REPO}/releases/download/"

    for release in releases:
        if release.get("draft"):
            continue

        tag = release.get("tag_name", "")
        release_name = release.get("name", "")

        for asset in release.get("assets", []):
            filename = asset.get("name", "")
            if not filename.lower().endswith(".ipa") or "-dup" in filename.lower():
                continue

            if not matches_client(f"{tag} {release_name} {filename}", cfg):
                continue

            match = ASSET_RE.fullmatch(filename)
            if not match or match.group("tweak").lower() != tweak["key"]:
                continue

            download_url = asset.get("browser_download_url", "")
            size = asset.get("size")
            date_value = (
                asset.get("updated_at")
                or release.get("published_at")
                or release.get("created_at")
            )

            if not download_url.startswith(expected_prefix):
                continue
            if not isinstance(size, int) or size <= 0 or not date_value:
                continue

            app_version = match.group("app_version")
            tweak_version = match.group("tweak_version")
            version_id = f"{app_version}-{tweak['label']}{tweak_version}"
            client_label = cfg["title"].replace(" Tweaks", "")

            found.append({
                "version": version_id,
                "date": date_value,
                "localizedDescription": (
                    f"{client_label} {app_version} with {tweak['label']} {tweak_version}"
                ),
                "downloadURL": download_url,
                "size": size,
                "minOSVersion": "15.0",
                "_identity": (app_version, tweak_version),
            })

    found.sort(key=lambda item: parse_date(item["date"]), reverse=True)

    unique = []
    seen = set()
    for item in found:
        identity = item.pop("_identity")
        if identity in seen:
            continue
        seen.add(identity)
        unique.append(item)

    return unique


def build_client_source(client_key, cfg, releases):
    client_apps = []
    client_label = cfg["title"].replace(" Tweaks", "")

    for tweak in TWEAKS:
        versions = collect_versions(client_key, cfg, tweak, releases)
        if not versions:
            continue

        latest = versions[0]
        client_apps.append({
            "name": f"{client_label} ({tweak['label']})",
            "bundleIdentifier": tweak_bundle_id(cfg["bundle_id"], tweak["bundle_suffix"]),
            "developerName": tweak["dev"],
            "subtitle": f"{client_label} + {tweak['label']}",
            "localizedDescription": f"{client_label} pre-patched with {tweak['label']}.",
            "category": "social",
            "version": latest["version"],
            "versionDate": latest["date"],
            "versionDescription": latest["localizedDescription"],
            "downloadURL": latest["downloadURL"],
            "size": latest["size"],
            "iconURL": cfg["icon"],
            "tintColor": cfg["tint"],
            "screenshotURLs": [],
            "appPermissions": {
                "entitlements": COMMON_ENTITLEMENTS,
                "privacy": {},
            },
            "versions": versions,
        })
        print(f"[{client_key}/{tweak['label']}] {len(versions)} version(s); latest {latest['version']}")

    if not client_apps:
        print(f"No matching releases for {client_key}; keeping existing {client_key}.json")
        return {}

    source = {
        "name": cfg["title"],
        "identifier": cfg["identifier"],
        "apiVersion": "v2",
        "subtitle": cfg["subtitle"],
        "description": cfg["description"],
        "iconURL": cfg["icon"],
        "website": f"https://github.com/{OWNER}/{REPO}",
        "sourceURL": f"{RAW_BASE}/{client_key}.json",
        "apps": client_apps,
        "news": [],
    }

    write_json(ROOT / f"{client_key}.json", source)
    return source


def rebuild_combined_apps():
    all_apps = []

    for client_key in SOURCE_CLIENTS:
        path = ROOT / f"{client_key}.json"
        if not path.exists():
            continue

        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as error:
            raise RuntimeError(f"Could not read {path.name}: {error}") from error

        if not isinstance(data, dict) or not isinstance(data.get("apps", []), list):
            raise RuntimeError(f"{path.name} has an invalid source structure")

        all_apps.extend(data.get("apps", []))

    if not all_apps:
        raise RuntimeError("No client apps found; apps.json was not changed")

    combined = {
        "name": "Telegram Tweaks AIO",
        "identifier": "com.mrdrvt99.telegram.aio",
        "apiVersion": "v2",
        "subtitle": "All Telegram, Swiftgram, Turrit, Nagram & Leadgram Tweaks",
        "description": "Combined AltStore/ESign/Feather/SideStore source for Telegram, Swiftgram, Turrit, Nagram, and Leadgram (Lead, TGExtra, iQTele tweaks for supported clients).",
        "iconURL": f"{RAW_BASE}/assets/Telegram.png",
        "website": f"https://github.com/{OWNER}/{REPO}",
        "sourceURL": f"{RAW_BASE}/apps.json",
        "apps": all_apps,
        "news": [],
    }

    write_json(ROOT / "apps.json", combined)
    print(f"[AIO] Combined {len(all_apps)} app entries")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--client", choices=list(CLIENTS.keys()), default=None)
    args = parser.parse_args()

    targets = resolve_target_clients(args.client)
    if not targets:
        return

    releases = fetch_releases()
    if not releases:
        raise RuntimeError("No published GitHub releases were found")

    for client_key in targets:
        build_client_source(client_key, CLIENTS[client_key], releases)

    rebuild_combined_apps()


if __name__ == "__main__":
    try:
        main()
    except (RuntimeError, OSError, ValueError) as error:
        raise SystemExit(f"ERROR: {error}")
