#!/usr/bin/env python3
"""Mirror Leadgram's newest IPA to a versioned GitHub Release and build its AltStore source.

The workflow runs this script in two phases:
  --prepare  Fetch the upstream API and download/validate the current IPA.
  --publish  Build leadgram.json using the published GitHub Release asset URL.
"""

import argparse
import hashlib
import json
import os
import re
import sys
import urllib.parse
import urllib.request
import zipfile
from pathlib import Path

API_URL = "https://app.leadproject.lol/api/app/v1/altstore.json"
OWNER = "mrdrvt99"
REPO = "Telegram"
RAW_BASE = f"https://raw.githubusercontent.com/{OWNER}/{REPO}/main"
METADATA_FILE = Path("leadgram_release.json")


def mask_github_actions_value(value: str) -> None:
    """Prevent a URL from appearing in subsequent GitHub Actions log output."""
    if os.environ.get("GITHUB_ACTIONS", "").lower() == "true" and value:
        print(f"::add-mask::{value}", flush=True)


def expected_release_asset(metadata: dict) -> tuple[str, str]:
    version = str(metadata.get("version", ""))
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9.+_-]*", version):
        raise ValueError("Release metadata contains an invalid version")
    expected_tag = f"leadgram-{version}"
    expected_asset = f"Leadgram_{version}.ipa"
    if metadata.get("tag") != expected_tag or metadata.get("asset_name") != expected_asset:
        raise ValueError(
            "Release metadata is inconsistent: tag and asset name must match its version"
        )
    return expected_tag, expected_asset


def validate_release_download_url(url: str, metadata: dict) -> None:
    expected_tag, expected_asset = expected_release_asset(metadata)
    expected_path = f"/{OWNER}/{REPO}/releases/download/{expected_tag}/{expected_asset}"

    try:
        parsed = urllib.parse.urlsplit(url)
        valid_authority = (
            parsed.scheme == "https"
            and parsed.hostname == "github.com"
            and parsed.port is None
            and parsed.username is None
            and parsed.password is None
        )
    except (TypeError, ValueError):
        valid_authority = False
        parsed = None

    if (
        not valid_authority
        or parsed is None
        or parsed.path != expected_path
        or parsed.query
        or parsed.fragment
        or "?" in url
        or "#" in url
        or "%" in parsed.path
        or any(ch.isspace() for ch in url)
    ):
        raise ValueError(
            "Invalid GitHub Release asset URL. Expected an HTTPS github.com asset "
            f"for tag '{expected_tag}' and file '{expected_asset}' "
            "(no query string, fragment, credentials, port, or encoded path)."
        )


def fetch_api() -> dict:
    request = urllib.request.Request(
        API_URL,
        headers={
            "Accept": "application/json",
            "User-Agent": "Mozilla/5.0 (compatible; LeadgramAltStoreSource/1.0)",
        },
    )
    try:
        with urllib.request.urlopen(request, timeout=45) as response:
            payload = json.loads(response.read().decode("utf-8"))
    except Exception as exc:
        raise RuntimeError(
            f"Could not retrieve Leadgram metadata ({type(exc).__name__}); "
            "the request URL is intentionally omitted from logs."
        ) from None
    if not isinstance(payload, dict):
        raise ValueError("Leadgram API returned an unexpected document")
    return payload


def get_latest_release(api: dict) -> tuple[dict, dict, str, str]:
    api_apps = api.get("apps")
    if not isinstance(api_apps, list) or not api_apps:
        raise ValueError("Leadgram API did not contain any apps")

    app = next(
        (item for item in api_apps if item.get("bundleIdentifier") == "org.welt.Leedgram"),
        api_apps[0],
    )
    api_versions = app.get("versions")
    if not isinstance(api_versions, list) or not api_versions:
        raise ValueError("Leadgram API did not contain a version history")

    latest_version = app.get("version")
    latest_record = next(
        (item for item in api_versions if latest_version and item.get("version") == latest_version),
        None,
    )
    if latest_record is None:
        if latest_version:
            raise ValueError(f"Latest version {latest_version!r} was not found in Leadgram's version list")
        latest_record = api_versions[0]

    version = latest_version or latest_record.get("version")
    download_url = app.get("downloadURL") or latest_record.get("downloadURL")
    if not version or not download_url:
        raise ValueError("Leadgram API is missing the latest version or IPA URL")
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9.+_-]*", str(version)):
        raise ValueError(f"Unexpected Leadgram version string: {version!r}")
    parsed = urllib.parse.urlparse(download_url)
    if parsed.scheme != "https" or not parsed.path.lower().endswith(".ipa"):
        raise ValueError("Leadgram's latest download URL is not a valid HTTPS IPA URL")

    return app, latest_record, str(version), download_url


def download_ipa(url: str, destination: Path) -> tuple[int, str]:
    request = urllib.request.Request(
        url,
        headers={"User-Agent": "Mozilla/5.0 (compatible; LeadgramAltStoreMirror/1.0)"},
    )
    digest = hashlib.sha256()
    size = 0
    try:
        with urllib.request.urlopen(request, timeout=90) as response, destination.open("wb") as output:
            while True:
                chunk = response.read(1024 * 1024)
                if not chunk:
                    break
                output.write(chunk)
                digest.update(chunk)
                size += len(chunk)
    except Exception as exc:
        destination.unlink(missing_ok=True)
        raise RuntimeError(
            f"Leadgram IPA download failed ({type(exc).__name__}); "
            "the download URL is intentionally omitted from logs."
        ) from None
    if size == 0 or not zipfile.is_zipfile(destination):
        destination.unlink(missing_ok=True)
        raise ValueError("Downloaded Leadgram file is empty or is not a valid IPA/ZIP archive")
    return size, digest.hexdigest()


def prepare() -> None:
    api = fetch_api()
    app, latest_record, version, upstream_url = get_latest_release(api)
    mask_github_actions_value(upstream_url)
    asset_name = f"Leadgram_{version}.ipa"
    ipa_path = Path(asset_name)
    size, sha256 = download_ipa(upstream_url, ipa_path)

    metadata = {
        "api": api,
        "app": app,
        "latest_record": latest_record,
        "version": version,
        "asset_name": asset_name,
        "size": size,
        "sha256": sha256,
        "tag": f"leadgram-{version}",
        "release_name": f"Leadgram {version}",
    }
    METADATA_FILE.write_text(json.dumps(metadata, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    output_path = os.environ.get("GITHUB_OUTPUT")
    if output_path:
        with open(output_path, "a", encoding="utf-8") as output:
            for key in ("version", "tag", "asset_name", "release_name"):
                output.write(f"{key}={metadata[key]}\n")
    print(f"Prepared Leadgram {version}: {size} bytes, SHA-256 {sha256}")


def build_source(metadata: dict, release_download_url: str) -> dict:
    api = metadata["api"]
    app = metadata["app"]
    latest_record = metadata["latest_record"]
    version = metadata["version"]

    version_entry = dict(latest_record)
    version_entry.update(
        {
            "version": version,
            "date": app.get("versionDate") or latest_record.get("date"),
            "localizedDescription": app.get("versionDescription")
            or latest_record.get("localizedDescription", ""),
            "downloadURL": release_download_url,
            "size": metadata["size"],
            "minOSVersion": latest_record.get("minOSVersion", "15.0"),
        }
    )
    version_entry = {key: value for key, value in version_entry.items() if value is not None}

    app_entry = {
        "name": app.get("name", "Leadgram"),
        "bundleIdentifier": app.get("bundleIdentifier", "org.welt.Leedgram"),
        "developerName": app.get("developerName", "Leadgram Team"),
        "subtitle": app.get("subtitle", ""),
        "localizedDescription": app.get("localizedDescription", ""),
        "category": app.get("category", "social"),
        "version": version,
        "versionDate": version_entry.get("date"),
        "versionDescription": version_entry.get("localizedDescription", ""),
        "downloadURL": release_download_url,
        "size": metadata["size"],
        "iconURL": app.get("iconURL") or api.get("iconURL"),
        "tintColor": app.get("tintColor") or api.get("tintColor", "#0A84FF"),
        "screenshotURLs": app.get("screenshots", app.get("screenshotURLs", [])),
        "versions": [version_entry],
    }
    app_entry = {key: value for key, value in app_entry.items() if value is not None}

    return {
        "name": api.get("name", "Leadgram"),
        "identifier": api.get("identifier", "lol.leadproject.leadgram"),
        "apiVersion": api.get("apiVersion", "v2"),
        "subtitle": api.get("subtitle", "Leadgram AltStore source"),
        "description": api.get("description", "Leadgram source mirrored by Telegram Tweaks."),
        "iconURL": api.get("iconURL") or app_entry.get("iconURL"),
        "website": api.get("website", "https://t.me/Leadgram_ebot"),
        "sourceURL": f"{RAW_BASE}/leadgram.json",
        "apps": [app_entry],
        "news": api.get("news", []),
    }


def publish(release_download_url: str) -> None:
    if not METADATA_FILE.is_file():
        raise FileNotFoundError("Run --prepare before --publish")
    metadata = json.loads(METADATA_FILE.read_text(encoding="utf-8"))
    validate_release_download_url(release_download_url, metadata)

    source = build_source(metadata, release_download_url)
    Path("leadgram.json").write_text(
        json.dumps(source, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )

    repo_root = Path(__file__).resolve().parent.parent
    sys.path.insert(0, str(repo_root))
    from altstore_repos import rebuild_combined_apps

    rebuild_combined_apps()
    print(
        f"Updated leadgram.json: Leadgram {metadata['version']} from the published "
        f"GitHub Release (one IPA version only); rebuilt apps.json"
    )


def main() -> None:
    parser = argparse.ArgumentParser()
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--prepare", action="store_true", help="Fetch API and download the newest IPA")
    mode.add_argument("--publish", action="store_true", help="Generate AltStore JSON after release upload")
    parser.add_argument("--download-url", help="Published GitHub Release asset URL for --publish")
    args = parser.parse_args()

    if args.prepare:
        prepare()
    else:
        if not args.download_url:
            parser.error("--publish requires --download-url")
        publish(args.download_url)


if __name__ == "__main__":
    main()
