from __future__ import annotations

from collections import Counter
import hashlib
import json
import math
from typing import Any, Callable

from .schemas import (
    AxisParallelEdgeReference, CircularEdgeReference, CylindricalFaceReference,
    DatumAxis, DatumAxisReference, EdgeReference, ExtremeFaceReference,
    FaceReference, PlanarFaceReference, PrincipalAxisReference,
)


class ReferenceResolutionError(ValueError):
    pass


Vector = tuple[float, float, float]


def _vector(value: Any, resolve: Callable[[Any], Any]) -> Vector:
    cooked = resolve(value)
    if not isinstance(cooked, (list, tuple)) or len(cooked) != 3:
        raise ReferenceResolutionError("A topology direction must contain exactly three scalar components")
    return tuple(float(item) for item in cooked)  # type: ignore[return-value]


def _normalize(vector: Vector, label: str) -> Vector:
    magnitude = math.sqrt(sum(value * value for value in vector))
    if magnitude <= 1e-12:
        raise ReferenceResolutionError(f"{label} cannot be a zero vector")
    return tuple(value / magnitude for value in vector)  # type: ignore[return-value]


def _dot(left: Vector, right: Vector) -> float:
    return sum(a * b for a, b in zip(left, right))


def _canonical_direction(vector: Vector) -> Vector:
    normalized = _normalize(vector, "Topology direction")
    for component in normalized:
        if abs(component) > 1e-9:
            if component < 0:
                normalized = tuple(-value for value in normalized)  # type: ignore[assignment]
            break
    return tuple(round(value, 6) for value in normalized)  # type: ignore[return-value]


def axis_vector(axis: PrincipalAxisReference | DatumAxisReference, datums: dict[str, Any],
                resolve: Callable[[Any], Any]) -> Vector:
    if isinstance(axis, PrincipalAxisReference):
        return {"x": (1.0, 0.0, 0.0), "y": (0.0, 1.0, 0.0), "z": (0.0, 0.0, 1.0)}[axis.axis]
    datum = datums.get(axis.datum_id)
    if datum is None:
        raise ReferenceResolutionError(f"Reference uses unknown datum axis '{axis.datum_id}'")
    if not isinstance(datum, DatumAxis):
        raise ReferenceResolutionError(f"Datum '{axis.datum_id}' is not an axis")
    return _normalize(_vector(datum.direction, resolve), f"Datum axis {datum.id}")


def _occ_direction(direction: Any) -> Vector:
    return float(direction.X()), float(direction.Y()), float(direction.Z())


def _face_axis(face: Any) -> Vector | None:
    try:
        adaptor = face._geomAdaptor()
        return _normalize(_occ_direction(adaptor.Axis().Direction()), "Surface axis")
    except Exception:
        return None


def _edge_axis(edge: Any) -> Vector | None:
    try:
        adaptor = edge._geomAdaptor()
        return _normalize(_occ_direction(adaptor.Circle().Axis().Direction()), "Circle axis")
    except Exception:
        return None


def _hash(payload: dict[str, Any]) -> str:
    encoded = json.dumps(payload, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()[:24]


def _face_signature(face: Any) -> str:
    geometry = str(face.geomType()).upper()
    edge_types = Counter(str(edge.geomType()).upper() for edge in face.Edges())
    payload: dict[str, Any] = {
        "entity": "face", "geometry": geometry,
        "edge_types": dict(sorted(edge_types.items())), "edge_count": len(face.Edges()),
    }
    if geometry == "PLANE":
        payload["normal"] = _canonical_direction(tuple(float(v) for v in face.normalAt().toTuple()))
    elif geometry in {"CYLINDER", "CONE"}:
        axis = _face_axis(face)
        if axis:
            payload["axis"] = _canonical_direction(axis)
    return f"face:{geometry.lower()}:{_hash(payload)}"


def _edge_signature(edge: Any, all_faces: list[Any]) -> str:
    geometry = str(edge.geomType()).upper()
    adjacent: list[str] = []
    for face in all_faces:
        try:
            if any(edge.isSame(candidate) for candidate in face.Edges()):
                adjacent.append(str(face.geomType()).upper())
        except Exception:
            continue
    payload: dict[str, Any] = {
        "entity": "edge", "geometry": geometry,
        "adjacent_faces": sorted(adjacent), "adjacent_count": len(adjacent),
    }
    if geometry == "LINE":
        payload["direction"] = _canonical_direction(tuple(float(v) for v in edge.tangentAt().toTuple()))
    elif geometry == "CIRCLE":
        axis = _edge_axis(edge)
        if axis:
            payload["axis"] = _canonical_direction(axis)
    return f"edge:{geometry.lower()}:{_hash(payload)}"


def _extreme(items: list[Any], direction: Vector, side: str) -> list[Any]:
    if not items:
        return []
    positions = [_dot(tuple(float(v) for v in item.Center().toTuple()), direction) for item in items]
    target = min(positions) if side == "min" else max(positions)
    span = max(positions) - min(positions)
    tolerance = max(1e-7, span * 1e-8)
    return [item for item, position in zip(items, positions) if abs(position - target) <= tolerance]


def _validate_resolution(reference: Any, entity_type: str, candidates: list[Any],
                         signatures: list[str]) -> dict[str, Any]:
    expected_count = reference.expected_count
    if expected_count is not None and len(candidates) != expected_count:
        qualifier = "ambiguous" if len(candidates) > expected_count else "missing"
        raise ReferenceResolutionError(
            f"Reference '{reference.id}' is {qualifier}: expected {expected_count} {entity_type}(s), "
            f"resolved {len(candidates)}. Refine the typed reference or select the intended topology."
        )
    if not candidates:
        raise ReferenceResolutionError(
            f"Reference '{reference.id}' resolved no {entity_type}s. The upstream topology no longer satisfies it."
        )
    expected_signatures = sorted(reference.expected_signatures)
    if expected_signatures and sorted(signatures) != expected_signatures:
        raise ReferenceResolutionError(
            f"Reference '{reference.id}' resolved a different topology signature after rebuild. "
            "Review the changed geometry instead of applying the feature silently."
        )
    return {
        "reference_id": reference.id, "kind": reference.kind,
        "entity_type": entity_type, "count": len(candidates),
        "signatures": sorted(signatures),
        "status": "exact" if expected_signatures else "unbound",
    }


def resolve_faces(source: Any, reference: FaceReference, datums: dict[str, Any],
                  resolve: Callable[[Any], Any]) -> tuple[Any, dict[str, Any]]:
    faces = list(source.faces().vals())
    if isinstance(reference, ExtremeFaceReference):
        direction = axis_vector(reference.axis, datums, resolve)
        candidates = faces
        if reference.surface_type == "planar":
            candidates = [face for face in candidates if str(face.geomType()).upper() == "PLANE"]
        candidates = _extreme(candidates, direction, reference.side)
    elif isinstance(reference, PlanarFaceReference):
        normal = _normalize(_vector(reference.normal, resolve), f"Reference {reference.id} normal")
        candidates = [
            face for face in faces
            if str(face.geomType()).upper() == "PLANE"
            and _dot(_normalize(tuple(float(v) for v in face.normalAt().toTuple()), "Face normal"), normal) >= 1 - 1e-7
        ]
        if reference.side != "any":
            candidates = _extreme(candidates, normal, reference.side)
    elif isinstance(reference, CylindricalFaceReference):
        axis = axis_vector(reference.axis, datums, resolve)
        radius = float(resolve(reference.radius)) if reference.radius is not None else None
        candidates = []
        for face in faces:
            if str(face.geomType()).upper() != "CYLINDER":
                continue
            candidate_axis = _face_axis(face)
            if candidate_axis is None or abs(_dot(candidate_axis, axis)) < 1 - 1e-7:
                continue
            if radius is not None:
                try:
                    actual_radius = float(face._geomAdaptor().Cylinder().Radius())
                except Exception:
                    continue
                if not math.isclose(actual_radius, radius, rel_tol=1e-7, abs_tol=1e-7):
                    continue
            candidates.append(face)
    else:
        raise ReferenceResolutionError(f"Unsupported face reference kind {reference.kind}")
    signatures = [_face_signature(face) for face in candidates]
    report = _validate_resolution(reference, "face", candidates, signatures)
    return source.newObject(candidates), report


def resolve_edges(source: Any, reference: EdgeReference, datums: dict[str, Any],
                  resolve: Callable[[Any], Any]) -> tuple[Any, dict[str, Any]]:
    edges = list(source.edges().vals())
    all_faces = list(source.faces().vals())
    axis = axis_vector(reference.axis, datums, resolve)
    if isinstance(reference, AxisParallelEdgeReference):
        candidates = []
        for edge in edges:
            if str(edge.geomType()).upper() != "LINE":
                continue
            tangent = _normalize(tuple(float(v) for v in edge.tangentAt().toTuple()), "Edge tangent")
            if abs(_dot(tangent, axis)) >= 1 - 1e-7:
                candidates.append(edge)
    elif isinstance(reference, CircularEdgeReference):
        radius = float(resolve(reference.radius)) if reference.radius is not None else None
        candidates = []
        for edge in edges:
            if str(edge.geomType()).upper() != "CIRCLE":
                continue
            candidate_axis = _edge_axis(edge)
            if candidate_axis is None or abs(_dot(candidate_axis, axis)) < 1 - 1e-7:
                continue
            if radius is not None and not math.isclose(float(edge.radius()), radius, rel_tol=1e-7, abs_tol=1e-7):
                continue
            candidates.append(edge)
        if reference.side != "any":
            candidates = _extreme(candidates, axis, reference.side)
    else:
        raise ReferenceResolutionError(f"Unsupported edge reference kind {reference.kind}")
    signatures = [_edge_signature(edge, all_faces) for edge in candidates]
    report = _validate_resolution(reference, "edge", candidates, signatures)
    return source.newObject(candidates), report

