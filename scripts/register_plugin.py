import argparse
import base64
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import re
import tarfile
import zipfile

SEMVER_PATTERN = re.compile(r"^(\d+)\.(\d+)\.(\d+)(?:[-+].*)?$")
PLUGIN_ID_PATTERN = re.compile(r"^[a-z][a-z0-9_-]{1,63}$")
ICON_CLASS_PATTERN = re.compile(r"^icon-\[[^\s\]]+\]$")
MAX_RETAINED_OLD_VERSIONS = 10
MAX_INLINE_ICON_BYTES = 32768
ICON_MIME_BY_SUFFIX = {
    ".svg": "image/svg+xml",
    ".png": "image/png",
    ".webp": "image/webp",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".gif": "image/gif",
    ".ico": "image/x-icon",
}


def parse_semver(version: str) -> tuple[int, int, int, str]:
    match = SEMVER_PATTERN.match(version.strip())
    if not match:
        raise ValueError(f"版本号不合法，仅支持语义化版本：{version}")
    return (int(match.group(1)), int(match.group(2)), int(match.group(3)), version.strip())


def validate_semver_range(requirement: str) -> str:
    clauses = [part.strip() for part in re.split(r"[\s,]+", str(requirement or "").strip()) if part.strip()]
    if not clauses:
        raise ValueError("依赖版本约束不能为空。")
    for clause in clauses:
        if clause == "*":
            continue
        if clause.startswith(("^", "~", ">", "<")) and not clause.startswith((">=", "<=")):
            parse_semver(clause[1:])
        elif clause.startswith((">=", "<=", "==")):
            parse_semver(clause[2:])
        else:
            parse_semver(clause)
    return ",".join(clauses)


def normalize_dependencies(
    raw_dependencies: object,
    field_name: str,
    *,
    self_id: str,
) -> dict[str, str]:
    if raw_dependencies is None:
        return {}
    if not isinstance(raw_dependencies, dict):
        raise ValueError(f"插件清单 {field_name} 字段必须是对象。")
    normalized: dict[str, str] = {}
    for raw_key, raw_value in raw_dependencies.items():
        dependency_id = str(raw_key or "").strip()
        if not PLUGIN_ID_PATTERN.match(dependency_id):
            raise ValueError(f"插件清单 {field_name} 中的依赖插件 ID 格式不合法：{raw_key}")
        if dependency_id == self_id:
            raise ValueError(f"插件 {self_id} 不能在 {field_name} 中依赖自身。")
        if not isinstance(raw_value, str) or not raw_value.strip():
            raise ValueError(f"插件清单 {field_name}.{dependency_id} 必须是非空版本约束字符串。")
        normalized[dependency_id] = validate_semver_range(raw_value)
    return dict(sorted(normalized.items()))


def compute_sha256_and_size(archive_path: Path) -> tuple[str, int]:
    digest = hashlib.sha256()
    total = 0
    with archive_path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(65536), b""):
            digest.update(chunk)
            total += len(chunk)
    return digest.hexdigest(), total


def read_icon_bytes_from_archive(archive_path: Path, relative_path: str) -> bytes | None:
    if zipfile.is_zipfile(archive_path):
        with zipfile.ZipFile(archive_path, "r") as archive:
            for member in archive.infolist():
                normalized = member.filename.replace("\\", "/").lstrip("./")
                if normalized == relative_path or normalized.endswith(f"/{relative_path}"):
                    return archive.read(member)
        return None
    with tarfile.open(archive_path, "r:*") as archive:
        for member in archive.getmembers():
            normalized = member.name.replace("\\", "/").lstrip("./")
            if member.isfile() and (normalized == relative_path or normalized.endswith(f"/{relative_path}")):
                extracted = archive.extractfile(member)
                return extracted.read() if extracted is not None else None
    return None


def resolve_registry_icon(
    raw_icon: object,
    *,
    manifest_dir: Path | None,
    archive_path: Path | None,
    default: str = "",
) -> str:
    value = str(raw_icon or "").strip()
    if not value:
        return default
    if ICON_CLASS_PATTERN.match(value):
        return value
    lowered = value.lower()
    if lowered.startswith(("http://", "https://", "data:image/")) or value.startswith("/"):
        return value
    normalized = value.replace("\\", "/").lstrip("./")
    if normalized.startswith("/") or ".." in normalized.split("/"):
        raise ValueError(f"插件图标路径不合法：{value}")
    suffix = Path(normalized).suffix.lower()
    mime_type = ICON_MIME_BY_SUFFIX.get(suffix)
    if not mime_type:
        raise ValueError(f"插件图标文件格式不支持：{normalized}")
    icon_bytes: bytes | None = None
    if manifest_dir is not None:
        candidate = manifest_dir / normalized
        if candidate.is_file():
            icon_bytes = candidate.read_bytes()
    if icon_bytes is None and archive_path is not None and archive_path.is_file():
        icon_bytes = read_icon_bytes_from_archive(archive_path, normalized)
    if icon_bytes is None:
        raise FileNotFoundError(f"未找到插件图标文件：{normalized}")
    if len(icon_bytes) > MAX_INLINE_ICON_BYTES:
        raise ValueError(f"插件图标文件超过 {MAX_INLINE_ICON_BYTES} 字节内联限制：{normalized}")
    encoded = base64.b64encode(icon_bytes).decode("ascii")
    return f"data:{mime_type};base64,{encoded}"


def register_release(
    registry_path: Path,
    manifest: dict,
    *,
    download_url: str,
    sha256: str,
    size_bytes: int,
    changelog: str,
    manifest_dir: Path | None = None,
    archive_path: Path | None = None,
    max_old_versions: int = MAX_RETAINED_OLD_VERSIONS,
) -> dict:
    if max_old_versions < 0:
        raise ValueError("保留的旧版本数量不能小于 0。")
    index = json.loads(registry_path.read_text(encoding="utf-8"))
    plugins = index["plugins"]
    plugin_id = manifest["id"].strip()
    version = manifest["version"].strip()
    now_iso = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")

    dependencies = normalize_dependencies(
        manifest.get("dependencies"),
        "dependencies",
        self_id=plugin_id,
    )
    optional_dependencies = normalize_dependencies(
        manifest.get("optional_dependencies"),
        "optional_dependencies",
        self_id=plugin_id,
    )
    duplicated = sorted(set(dependencies) & set(optional_dependencies))
    if duplicated:
        raise ValueError(
            f"插件清单中不能同时在 dependencies 与 optional_dependencies 声明相同依赖：{'、'.join(duplicated)}。"
        )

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
    if dependencies:
        version_record["dependencies"] = dependencies
    if optional_dependencies:
        version_record["optional_dependencies"] = optional_dependencies

    category = str(manifest.get("category") or "extension").strip().lower() or "extension"
    raw_tags = manifest.get("tags") or []
    tags = list(dict.fromkeys(str(tag).strip().lower() for tag in raw_tags if str(tag).strip()))
    resolved_icon = resolve_registry_icon(
        manifest.get("icon"),
        manifest_dir=manifest_dir,
        archive_path=archive_path,
        default="icon-[ri--plug-line]",
    )
    resolved_icon_dark = resolve_registry_icon(
        manifest.get("icon_dark"),
        manifest_dir=manifest_dir,
        archive_path=archive_path,
        default="",
    )

    existing = next((item for item in plugins if item["id"] == plugin_id), None)
    if existing is None:
        existing = {
            "id": plugin_id,
            "name": manifest["name"],
            "description": manifest.get("description", ""),
            "author": manifest.get("author", ""),
            "homepage": manifest.get("homepage", ""),
            "icon": resolved_icon,
            "category": category,
            "tags": tags,
            "latest_version": version,
            "versions": [],
        }
        if resolved_icon_dark:
            existing["icon_dark"] = resolved_icon_dark
        plugins.append(existing)
    else:
        existing["name"] = manifest["name"]
        existing["description"] = manifest.get("description", "")
        existing["author"] = manifest.get("author", "")
        existing["homepage"] = manifest.get("homepage", "")
        existing["icon"] = resolved_icon
        if resolved_icon_dark:
            existing["icon_dark"] = resolved_icon_dark
        else:
            existing.pop("icon_dark", None)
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
    latest_dependencies = remaining_versions[0].get("dependencies")
    if latest_dependencies:
        existing["dependencies"] = latest_dependencies
    else:
        existing.pop("dependencies", None)
    latest_optional_dependencies = remaining_versions[0].get("optional_dependencies")
    if latest_optional_dependencies:
        existing["optional_dependencies"] = latest_optional_dependencies
    else:
        existing.pop("optional_dependencies", None)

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

    manifest_path = Path(args.manifest).resolve()
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    archive_path = Path(args.archive).resolve() if args.archive else None
    sha256 = args.sha256
    size_bytes = args.size_bytes
    if archive_path is not None:
        computed_sha256, computed_size = compute_sha256_and_size(archive_path)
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
        manifest_dir=manifest_path.parent,
        archive_path=archive_path,
        max_old_versions=args.max_old_versions,
    )
    print(f"已更新注册索引：{manifest['id']}@{manifest['version']}")


if __name__ == "__main__":
    main()
