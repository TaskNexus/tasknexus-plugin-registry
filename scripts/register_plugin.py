import argparse
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import re

SEMVER_PATTERN = re.compile(r"^(\d+)\.(\d+)\.(\d+)(?:[-+].*)?$")
MAX_RETAINED_OLD_VERSIONS = 10


def parse_semver(version: str) -> tuple[int, int, int, str]:
    match = SEMVER_PATTERN.match(version.strip())
    if not match:
        raise ValueError(f"版本号不合法，仅支持语义化版本：{version}")
    return (int(match.group(1)), int(match.group(2)), int(match.group(3)), version.strip())


def compute_sha256_and_size(archive_path: Path) -> tuple[str, int]:
    digest = hashlib.sha256()
    total = 0
    with archive_path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(65536), b""):
            digest.update(chunk)
            total += len(chunk)
    return digest.hexdigest(), total


def register_release(
    registry_path: Path,
    manifest: dict,
    *,
    download_url: str,
    sha256: str,
    size_bytes: int,
    changelog: str,
    max_old_versions: int = MAX_RETAINED_OLD_VERSIONS,
) -> dict:
    if max_old_versions < 0:
        raise ValueError("保留的旧版本数量不能小于 0。")
    index = json.loads(registry_path.read_text(encoding="utf-8"))
    plugins = index["plugins"]
    plugin_id = manifest["id"].strip()
    version = manifest["version"].strip()
    now_iso = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")

    version_record = {
        "version": version,
        "released_at": now_iso,
        "min_platform_version": manifest.get("min_platform_version", "1.0.0"),
        "sdk_version": manifest.get("sdk_version", "^1.0.0"),
        "download_url": download_url.strip(),
        "sha256": sha256.strip().lower(),
        "size_bytes": size_bytes,
        "changelog": changelog.strip(),
    }

    category = str(manifest.get("category") or "extension").strip().lower() or "extension"
    raw_tags = manifest.get("tags") or []
    tags = list(dict.fromkeys(str(tag).strip().lower() for tag in raw_tags if str(tag).strip()))

    existing = next((item for item in plugins if item["id"] == plugin_id), None)
    if existing is None:
        existing = {
            "id": plugin_id,
            "name": manifest["name"],
            "description": manifest.get("description", ""),
            "author": manifest.get("author", ""),
            "homepage": manifest.get("homepage", ""),
            "icon": manifest.get("icon", "icon-[ri--plug-line]"),
            "category": category,
            "tags": tags,
            "latest_version": version,
            "versions": [],
        }
        plugins.append(existing)
    else:
        existing["name"] = manifest["name"]
        existing["description"] = manifest.get("description", "")
        existing["author"] = manifest.get("author", "")
        existing["homepage"] = manifest.get("homepage", "")
        existing["icon"] = manifest.get("icon", "icon-[ri--plug-line]")
        existing["category"] = category
        existing["tags"] = tags

    remaining_versions = [
        item for item in existing["versions"] if item["version"] != version
    ]
    remaining_versions.append(version_record)
    remaining_versions.sort(key=lambda item: parse_semver(item["version"]), reverse=True)
    remaining_versions = remaining_versions[: max_old_versions + 1]
    existing["versions"] = remaining_versions
    existing["latest_version"] = remaining_versions[0]["version"]

    plugins.sort(key=lambda item: item["id"])
    index["updated_at"] = now_iso
    registry_path.write_text(
        json.dumps(index, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
        newline="\n",
    )
    return index


def main() -> None:
    parser = argparse.ArgumentParser(description="注册或更新 TaskNexus 插件版本至 registry.json")
    parser.add_argument(
        "--registry",
        default=str(Path(__file__).resolve().parent.parent / "registry.json"),
    )
    parser.add_argument("--manifest", required=True)
    parser.add_argument("--download-url", required=True)
    parser.add_argument("--archive", default="")
    parser.add_argument("--sha256", default="")
    parser.add_argument("--size-bytes", type=int, default=0)
    parser.add_argument("--changelog", default="")
    parser.add_argument("--max-old-versions", type=int, default=MAX_RETAINED_OLD_VERSIONS)
    args = parser.parse_args()

    manifest = json.loads(Path(args.manifest).read_text(encoding="utf-8"))
    sha256 = args.sha256
    size_bytes = args.size_bytes
    if args.archive:
        computed_sha256, computed_size = compute_sha256_and_size(Path(args.archive))
        sha256 = sha256 or computed_sha256
        size_bytes = size_bytes or computed_size
    if not sha256:
        raise ValueError("必须提供 --sha256 或 --archive 参数以生成校验摘要。")

    register_release(
        Path(args.registry),
        manifest,
        download_url=args.download_url,
        sha256=sha256,
        size_bytes=size_bytes,
        changelog=args.changelog,
        max_old_versions=args.max_old_versions,
    )
    print(f"已更新注册索引：{manifest['id']}@{manifest['version']}")


if __name__ == "__main__":
    main()
