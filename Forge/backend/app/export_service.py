from __future__ import annotations

import hashlib
import html
import json
import zipfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from .cad_engine import CadBuildError, engine
from .schemas import DesignSpec


FORMATS = {
    "step": ("Editable B-rep solid CAD", True),
    "stl": ("Watertight printable mesh", True),
    "3mf": ("Print mesh with millimetre units and metadata", True),
    "glb": ("Shareable interactive 3D preview", True),
    "dxf": ("Planar manufacturing profile", False),
    "zip": ("Complete validated revision bundle", True),
}
MANIFEST_NAME = "artifact-manifest.json"


def spec_fingerprint(spec: DesignSpec) -> str:
    payload = spec.model_dump_json(exclude_none=False)
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def _artifact_path(directory: Path, fmt: str) -> Path:
    return directory / ("forge-bundle.zip" if fmt == "zip" else f"model.{fmt}")


def _manifest_path(directory: Path) -> Path:
    return directory / MANIFEST_NAME


def _read_manifest(directory: Path) -> dict[str, Any]:
    path = _manifest_path(directory)
    if not path.exists():
        return {}
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
        return value if isinstance(value, dict) else {}
    except (OSError, json.JSONDecodeError):
        return {}


def _write_manifest(directory: Path, manifest: dict[str, Any]) -> None:
    directory.mkdir(parents=True, exist_ok=True)
    target = _manifest_path(directory)
    temporary = target.with_suffix(".tmp")
    temporary.write_text(json.dumps(manifest, indent=2, sort_keys=True), encoding="utf-8")
    temporary.replace(target)


def _fresh_manifest(spec: DesignSpec) -> dict[str, Any]:
    return {
        "schema_version": "1.0",
        "spec_fingerprint": spec_fingerprint(spec),
        "project_name": spec.name,
        "revision": spec.revision,
        "units": "mm",
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "formats": {},
    }


def _prepare_manifest(spec: DesignSpec, directory: Path) -> dict[str, Any]:
    manifest = _read_manifest(directory)
    if manifest.get("spec_fingerprint") == spec_fingerprint(spec):
        manifest.setdefault("formats", {})
        return manifest
    # A revision directory should normally be immutable. If a draft or failed
    # write reused it, remove only Forge-owned outputs before rebuilding.
    for fmt in FORMATS:
        _artifact_path(directory, fmt).unlink(missing_ok=True)
    for name in ("design-spec.json", "validation-report.json", MANIFEST_NAME):
        (directory / name).unlink(missing_ok=True)
    return _fresh_manifest(spec)


def _validate_artifact(fmt: str, path: Path) -> None:
    if not path.exists() or path.stat().st_size <= 0:
        raise CadBuildError(f"{fmt.upper()} export is empty")
    if fmt == "step":
        reopened = engine.cq.importers.importStep(str(path))
        solids = reopened.solids().vals()
        if not solids or any(not solid.isValid() for solid in solids):
            raise CadBuildError("STEP reopen validation found no valid solid")
    elif fmt == "stl":
        import trimesh
        mesh = trimesh.load_mesh(str(path), process=True, force="mesh")
        if mesh.is_empty or not len(mesh.faces) or not mesh.is_watertight:
            raise CadBuildError("STL reopen validation requires a non-empty watertight mesh")
    elif fmt == "glb":
        if path.read_bytes()[:4] != b"glTF":
            raise CadBuildError("GLB validation found an invalid header")
        import trimesh
        loaded = trimesh.load(str(path), force="scene")
        if not getattr(loaded, "geometry", None):
            raise CadBuildError("GLB reopen validation found no geometry")
    elif fmt == "3mf":
        with zipfile.ZipFile(path) as archive:
            if archive.testzip() is not None or "3D/3dmodel.model" not in archive.namelist():
                raise CadBuildError("3MF package validation failed")
            if b'<model unit="millimeter"' not in archive.read("3D/3dmodel.model"):
                raise CadBuildError("3MF does not declare millimetre units")
    elif fmt == "dxf":
        text = path.read_text(encoding="utf-8", errors="ignore")
        if "SECTION" not in text or "EOF" not in text:
            raise CadBuildError("DXF reopen validation found no drawing sections")
    elif fmt == "zip":
        with zipfile.ZipFile(path) as archive:
            names = set(archive.namelist())
            if archive.testzip() is not None or not {"design-spec.json", "validation-report.json"} <= names:
                raise CadBuildError("Bundle validation found missing or corrupt metadata")


def _record_format(manifest: dict[str, Any], fmt: str, path: Path) -> None:
    manifest["formats"][fmt] = {
        "filename": path.name,
        "size": path.stat().st_size,
        "validated_at": datetime.now(timezone.utc).isoformat(),
    }


def dxf_eligible(spec: DesignSpec) -> tuple[bool, str]:
    has_planar_source = bool(spec.features and spec.features[0].operation in {"box", "extrude"})
    has_planar_source = has_planar_source or any(feature.operation == "sketch" for feature in spec.features)
    non_planar = {"sphere", "sweep", "loft", "revolve"}
    if not has_planar_source or any(feature.operation in non_planar for feature in spec.features):
        return False, "DXF requires a planar sketch or prismatic top profile."
    return True, ""


def list_exports(spec: DesignSpec | None, directory: Path) -> list[dict]:
    manifest = _read_manifest(directory)
    current = bool(spec and manifest.get("spec_fingerprint") == spec_fingerprint(spec))
    items = []
    for fmt, (description, default_available) in FORMATS.items():
        available, reason = default_available, ""
        if not spec:
            available, reason = False, "Create and approve a design first."
        elif fmt == "dxf":
            available, reason = dxf_eligible(spec)
        path = _artifact_path(directory, fmt)
        metadata = manifest.get("formats", {}).get(fmt, {}) if current else {}
        ready = bool(current and metadata and path.exists() and path.stat().st_size == metadata.get("size"))
        items.append({
            "format": fmt, "description": description, "available": available,
            "reason": reason, "ready": ready, "size": path.stat().st_size if ready else 0,
            "revision": spec.revision if spec else None,
        })
    return items


def _write_3mf(stl: Path, target: Path, spec: DesignSpec) -> None:
    import trimesh
    mesh = trimesh.load_mesh(stl, force="mesh")
    vertices = "".join(f'<vertex x="{v[0]:.9g}" y="{v[1]:.9g}" z="{v[2]:.9g}"/>' for v in mesh.vertices)
    triangles = "".join(f'<triangle v1="{f[0]}" v2="{f[1]}" v3="{f[2]}"/>' for f in mesh.faces)
    title = html.escape(spec.name, quote=True)
    model = (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<model unit="millimeter" xml:lang="en-US" xmlns="http://schemas.microsoft.com/3dmanufacturing/core/2015/02">'
        f'<metadata name="Title">{title}</metadata><metadata name="ForgeRevision">{spec.revision}</metadata>'
        f'<resources><object id="1" type="model"><mesh><vertices>{vertices}</vertices>'
        f'<triangles>{triangles}</triangles></mesh></object></resources><build><item objectid="1"/></build></model>'
    )
    with zipfile.ZipFile(target, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("[Content_Types].xml", '<?xml version="1.0"?><Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types"><Default Extension="model" ContentType="application/vnd.ms-package.3dmanufacturing-3dmodel+xml"/></Types>')
        archive.writestr("_rels/.rels", '<?xml version="1.0"?><Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships"><Relationship Target="/3D/3dmodel.model" Id="rel0" Type="http://schemas.microsoft.com/3dmanufacturing/2013/01/3dmodel"/></Relationships>')
        archive.writestr("3D/3dmodel.model", model)


def _ensure_base_exports(spec: DesignSpec, directory: Path, manifest: dict[str, Any]) -> None:
    step, stl = _artifact_path(directory, "step"), _artifact_path(directory, "stl")
    cached = all(
        manifest.get("formats", {}).get(fmt, {}).get("size") == path.stat().st_size
        for fmt, path in (("step", step), ("stl", stl)) if path.exists()
    ) and step.exists() and stl.exists()
    if not cached:
        paths = engine.export(spec, directory)
        step, stl = Path(paths["step"]), Path(paths["stl"])
    for fmt, path in (("step", step), ("stl", stl)):
        _validate_artifact(fmt, path)
        _record_format(manifest, fmt, path)
    _write_manifest(directory, manifest)


def generate_base_exports(spec: DesignSpec, directory: Path) -> dict[str, str]:
    manifest = _prepare_manifest(spec, directory)
    _ensure_base_exports(spec, directory, manifest)
    return {fmt: str(_artifact_path(directory, fmt)) for fmt in ("step", "stl")}


def generate_export(spec: DesignSpec, directory: Path, fmt: str) -> Path:
    fmt = fmt.lower()
    if fmt not in FORMATS:
        raise ValueError("Unsupported export format")
    directory.mkdir(parents=True, exist_ok=True)
    manifest = _prepare_manifest(spec, directory)
    target = _artifact_path(directory, fmt)
    cached = manifest.get("formats", {}).get(fmt)
    if cached and target.exists() and target.stat().st_size == cached.get("size"):
        _validate_artifact(fmt, target)
        return target

    _ensure_base_exports(spec, directory, manifest)
    if fmt in {"step", "stl"}:
        return target
    stl = _artifact_path(directory, "stl")
    if fmt == "glb":
        import trimesh
        mesh = trimesh.load_mesh(stl, force="mesh")
        target.write_bytes(mesh.export(file_type="glb"))
    elif fmt == "3mf":
        _write_3mf(stl, target, spec)
    elif fmt == "dxf":
        eligible, reason = dxf_eligible(spec)
        if not eligible:
            raise ValueError(reason)
        from cadquery.occ_impl.exporters.dxf import DxfDocument
        profile = engine.build(spec).faces(">Z").wires()
        if not profile.vals():
            raise CadBuildError("No top planar profile was available for DXF")
        document = DxfDocument(
            metadata={"Title": spec.name, "Revision": str(spec.revision), "Units": "mm"},
            approx="arc",
        )
        document.add_shape(profile)
        document.document.saveas(target)
    else:
        for child_fmt in ("step", "stl", "3mf", "glb"):
            generate_export(spec, directory, child_fmt)
        eligible, _ = dxf_eligible(spec)
        if eligible:
            generate_export(spec, directory, "dxf")
        diagnostics = engine.diagnostics(spec)
        (directory / "design-spec.json").write_text(spec.model_dump_json(indent=2), encoding="utf-8")
        report = {
            "name": spec.name, "revision": spec.revision,
            "generated_at": datetime.now(timezone.utc).isoformat(), "units": "mm",
            "spec_fingerprint": spec_fingerprint(spec), "validation": diagnostics,
            "notice": "AI-assisted proposal; inspect before fabrication or safety-critical use.",
        }
        (directory / "validation-report.json").write_text(json.dumps(report, indent=2), encoding="utf-8")
        with zipfile.ZipFile(target, "w", zipfile.ZIP_DEFLATED) as archive:
            for path in sorted(directory.iterdir()):
                if path.is_file() and path != target:
                    archive.write(path, path.name)

    _validate_artifact(fmt, target)
    _record_format(manifest, fmt, target)
    _write_manifest(directory, manifest)
    return target
