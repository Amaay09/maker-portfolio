from __future__ import annotations

from dataclasses import dataclass
import math
from typing import Any, Callable

import numpy as np

from .dimensional import evaluate_expression_value
from .schemas import (
    ConstrainedSketchFeature, Parameter, SketchArcNode, SketchCircleNode,
    SketchLineNode,
)


class SketchSolveError(ValueError):
    def __init__(self, code: str, message: str, report: dict[str, Any] | None = None):
        super().__init__(message)
        self.code = code
        self.report = report or {}


@dataclass
class SolvedSketch:
    points: dict[str, tuple[float, float]]
    radii: dict[str, float]
    report: dict[str, Any]


def _length(vector: np.ndarray) -> float:
    return float(np.linalg.norm(vector))


def _safe_direction(vector: np.ndarray, label: str) -> np.ndarray:
    magnitude = _length(vector)
    if magnitude <= 1e-10:
        raise SketchSolveError("sketch.degenerate", f"{label} has zero length")
    return vector / magnitude


def _angle_error(actual: float, target: float) -> float:
    return math.atan2(math.sin(actual - target), math.cos(actual - target))


def _validate_graph(feature: ConstrainedSketchFeature) -> tuple[dict[str, Any], dict[str, Any]]:
    point_map: dict[str, Any] = {}
    curve_map: dict[str, Any] = {}
    constraint_ids: set[str] = set()
    profile_ids: set[str] = set()
    for point in feature.points:
        if point.id in point_map:
            raise SketchSolveError("sketch.duplicate_id", f"Sketch {feature.id} has duplicate point id {point.id}")
        point_map[point.id] = point
    for curve in feature.curves:
        if curve.id in curve_map or curve.id in point_map:
            raise SketchSolveError("sketch.duplicate_id", f"Sketch {feature.id} has duplicate entity id {curve.id}")
        curve_map[curve.id] = curve
        point_refs = [curve.start, curve.end] if isinstance(curve, SketchLineNode) else (
            [curve.center] if isinstance(curve, SketchCircleNode) else [curve.center, curve.start, curve.end]
        )
        missing = [point for point in point_refs if point not in point_map]
        if missing:
            raise SketchSolveError(
                "sketch.broken_reference",
                f"Curve {curve.id} references unknown point(s): {', '.join(missing)}",
            )
    for constraint in feature.constraints:
        if constraint.id in constraint_ids:
            raise SketchSolveError("sketch.duplicate_id", f"Sketch {feature.id} has duplicate constraint id {constraint.id}")
        constraint_ids.add(constraint.id)
        data = constraint.model_dump()
        for field in ("point", "point1", "point2"):
            reference = data.get(field)
            if reference is not None and reference not in point_map:
                raise SketchSolveError("sketch.broken_reference", f"Constraint {constraint.id} references unknown point {reference}")
        for field in ("line", "line1", "line2", "axis_line"):
            reference = data.get(field)
            if reference is not None and not isinstance(curve_map.get(reference), SketchLineNode):
                raise SketchSolveError("sketch.broken_reference", f"Constraint {constraint.id} requires line {reference}")
        for field in ("curve", "curve1", "curve2"):
            reference = data.get(field)
            if reference is not None and reference not in curve_map:
                raise SketchSolveError("sketch.broken_reference", f"Constraint {constraint.id} references unknown curve {reference}")
    for profile in feature.profiles:
        if profile.id in profile_ids:
            raise SketchSolveError("sketch.duplicate_id", f"Sketch {feature.id} has duplicate profile id {profile.id}")
        profile_ids.add(profile.id)
        missing = [curve for curve in profile.curve_ids if curve not in curve_map]
        if missing:
            raise SketchSolveError("sketch.broken_reference", f"Profile {profile.id} references unknown curve(s): {', '.join(missing)}")
        if any(curve_map[curve].construction for curve in profile.curve_ids) and profile.role != "construction":
            raise SketchSolveError("sketch.invalid_region", f"Profile {profile.id} uses construction geometry as a material boundary")
    return point_map, curve_map


class _System:
    def __init__(self, feature: ConstrainedSketchFeature, parameters: dict[str, Parameter]):
        self.feature = feature
        self.parameters = parameters
        self.points, self.curves = _validate_graph(feature)
        self.point_slices: dict[str, slice] = {}
        values: list[float] = []
        for point in feature.points:
            start = len(values)
            values.extend(evaluate_expression_value(item, parameters) for item in point.position)
            self.point_slices[point.id] = slice(start, start + 2)
        self.radius_indices: dict[str, int] = {}
        self.fixed_radii: dict[str, float] = {}
        for curve in feature.curves:
            if isinstance(curve, SketchCircleNode):
                radius = evaluate_expression_value(curve.radius, parameters)
                if radius <= 0:
                    raise SketchSolveError("sketch.invalid_radius", f"Circle {curve.id} requires a positive radius")
                if curve.radius_mode == "free":
                    self.radius_indices[curve.id] = len(values)
                    values.append(radius)
                else:
                    self.fixed_radii[curve.id] = radius
        self.initial = np.asarray(values, dtype=float)

    def point(self, state: np.ndarray, point_id: str) -> np.ndarray:
        return state[self.point_slices[point_id]]

    def line(self, state: np.ndarray, line_id: str) -> tuple[np.ndarray, np.ndarray]:
        line = self.curves[line_id]
        return self.point(state, line.start), self.point(state, line.end)

    def center(self, state: np.ndarray, curve_id: str) -> np.ndarray:
        curve = self.curves[curve_id]
        if isinstance(curve, (SketchCircleNode, SketchArcNode)):
            return self.point(state, curve.center)
        raise SketchSolveError("sketch.constraint_type", f"Curve {curve_id} has no center")

    def radius(self, state: np.ndarray, curve_id: str) -> float:
        curve = self.curves[curve_id]
        if isinstance(curve, SketchCircleNode):
            return float(state[self.radius_indices[curve_id]]) if curve_id in self.radius_indices else self.fixed_radii[curve_id]
        if isinstance(curve, SketchArcNode):
            return _length(self.point(state, curve.start) - self.point(state, curve.center))
        raise SketchSolveError("sketch.constraint_type", f"Curve {curve_id} has no radius")

    def curve_radius_capable(self, curve_id: str) -> None:
        if not isinstance(self.curves[curve_id], (SketchCircleNode, SketchArcNode)):
            raise SketchSolveError("sketch.constraint_type", f"Constraint requires circular curve {curve_id}")

    def base_groups(self, state: np.ndarray) -> list[tuple[str, np.ndarray]]:
        groups = []
        for curve in self.feature.curves:
            if isinstance(curve, SketchArcNode):
                center = self.point(state, curve.center)
                start = self.point(state, curve.start)
                end = self.point(state, curve.end)
                groups.append((f"__arc_geometry:{curve.id}", np.asarray([_length(start - center) - _length(end - center)])))
        return groups

    def constraint_group(self, state: np.ndarray, constraint: Any) -> tuple[str, np.ndarray]:
        kind = constraint.kind
        if kind == "fix_point":
            point = self.point(state, constraint.point)
            target = np.asarray([
                evaluate_expression_value(value, self.parameters)
                for value in (constraint.position or self.points[constraint.point].position)
            ])
            residual = point - target
        elif kind == "coincident":
            residual = self.point(state, constraint.point1) - self.point(state, constraint.point2)
        elif kind in {"horizontal", "vertical"}:
            start, end = self.line(state, constraint.line)
            residual = np.asarray([end[1] - start[1] if kind == "horizontal" else end[0] - start[0]])
        elif kind in {"parallel", "perpendicular", "angle"}:
            a1, a2 = self.line(state, constraint.line1)
            b1, b2 = self.line(state, constraint.line2)
            left, right = _safe_direction(a2 - a1, constraint.line1), _safe_direction(b2 - b1, constraint.line2)
            if kind == "parallel":
                residual = np.asarray([left[0] * right[1] - left[1] * right[0]])
            elif kind == "perpendicular":
                residual = np.asarray([float(np.dot(left, right))])
            else:
                actual = math.atan2(left[0] * right[1] - left[1] * right[0], float(np.dot(left, right)))
                target = math.radians(evaluate_expression_value(constraint.value, self.parameters))
                residual = np.asarray([_angle_error(actual, target)])
        elif kind in {"equal_length", "length"}:
            if kind == "equal_length":
                a1, a2 = self.line(state, constraint.line1)
                b1, b2 = self.line(state, constraint.line2)
                residual = np.asarray([_length(a2 - a1) - _length(b2 - b1)])
            else:
                start, end = self.line(state, constraint.line)
                target = evaluate_expression_value(constraint.value, self.parameters)
                residual = np.asarray([_length(end - start) - target])
        elif kind == "distance":
            target = evaluate_expression_value(constraint.value, self.parameters)
            residual = np.asarray([_length(self.point(state, constraint.point2) - self.point(state, constraint.point1)) - target])
        elif kind == "radius":
            self.curve_radius_capable(constraint.curve)
            target = evaluate_expression_value(constraint.value, self.parameters)
            residual = np.asarray([self.radius(state, constraint.curve) - target])
        elif kind in {"concentric", "equal_radius"}:
            self.curve_radius_capable(constraint.curve1)
            self.curve_radius_capable(constraint.curve2)
            if kind == "concentric":
                residual = self.center(state, constraint.curve1) - self.center(state, constraint.curve2)
            else:
                residual = np.asarray([self.radius(state, constraint.curve1) - self.radius(state, constraint.curve2)])
        elif kind == "midpoint":
            start, end = self.line(state, constraint.line)
            residual = self.point(state, constraint.point) - (start + end) / 2
        elif kind == "symmetric":
            axis_start, axis_end = self.line(state, constraint.axis_line)
            axis = _safe_direction(axis_end - axis_start, constraint.axis_line)
            first, second = self.point(state, constraint.point1), self.point(state, constraint.point2)
            midpoint = (first + second) / 2
            offset = midpoint - axis_start
            connector = second - first
            residual = np.asarray([
                axis[0] * offset[1] - axis[1] * offset[0],
                float(np.dot(connector, axis)),
            ])
        elif kind == "tangent":
            first, second = self.curves[constraint.curve1], self.curves[constraint.curve2]
            if isinstance(first, SketchLineNode) and isinstance(second, (SketchCircleNode, SketchArcNode)):
                line, round_curve = first, second
            elif isinstance(second, SketchLineNode) and isinstance(first, (SketchCircleNode, SketchArcNode)):
                line, round_curve = second, first
            elif isinstance(first, (SketchCircleNode, SketchArcNode)) and isinstance(second, (SketchCircleNode, SketchArcNode)):
                distance = _length(self.center(state, first.id) - self.center(state, second.id))
                radii = self.radius(state, first.id) + self.radius(state, second.id) if constraint.mode == "external" else abs(self.radius(state, first.id) - self.radius(state, second.id))
                residual = np.asarray([distance - radii])
                return constraint.id, residual
            else:
                raise SketchSolveError("sketch.constraint_type", f"Tangent constraint {constraint.id} requires line/circular or circular/circular curves")
            start, end = self.line(state, line.id)
            direction = _safe_direction(end - start, line.id)
            center = self.center(state, round_curve.id)
            distance = abs(direction[0] * (center - start)[1] - direction[1] * (center - start)[0])
            residual = np.asarray([distance - self.radius(state, round_curve.id)])
        else:
            raise SketchSolveError("sketch.unsupported_constraint", f"Constraint kind {kind} is not supported by solver 1.0")
        return constraint.id, np.asarray(residual, dtype=float)

    def groups(self, state: np.ndarray) -> list[tuple[str, np.ndarray]]:
        return [*self.base_groups(state), *(self.constraint_group(state, item) for item in self.feature.constraints)]

    def residual(self, state: np.ndarray) -> np.ndarray:
        groups = self.groups(state)
        return np.concatenate([values for _, values in groups]) if groups else np.zeros(0)


def _jacobian(function: Callable[[np.ndarray], np.ndarray], state: np.ndarray) -> np.ndarray:
    base = function(state)
    result = np.zeros((len(base), len(state)))
    for index in range(len(state)):
        step = 1e-6 * max(1.0, abs(float(state[index])))
        shifted = state.copy(); shifted[index] += step
        result[:, index] = (function(shifted) - base) / step
    return result


def _solve(system: _System, tolerance: float) -> tuple[np.ndarray, int, bool]:
    state = system.initial.copy()
    damping = 1e-3
    converged = False
    for iteration in range(1, 121):
        residual = system.residual(state)
        if not len(residual) or float(np.max(np.abs(residual))) <= tolerance:
            converged = True
            return state, iteration - 1, converged
        jacobian = _jacobian(system.residual, state)
        lhs = jacobian.T @ jacobian + damping * np.eye(len(state))
        rhs = -(jacobian.T @ residual)
        try:
            delta = np.linalg.solve(lhs, rhs)
        except np.linalg.LinAlgError:
            delta = np.linalg.lstsq(lhs, rhs, rcond=None)[0]
        candidate = state + delta
        old_cost = float(residual @ residual)
        new_residual = system.residual(candidate)
        new_cost = float(new_residual @ new_residual)
        if new_cost < old_cost:
            state = candidate
            damping = max(damping / 3, 1e-12)
            if _length(delta) <= tolerance and (not len(new_residual) or float(np.max(np.abs(new_residual))) <= tolerance * 10):
                converged = True
                return state, iteration, converged
        else:
            damping = min(damping * 10, 1e12)
    return state, 120, converged


def _rank_analysis(system: _System, state: np.ndarray, tolerance: float) -> tuple[int, int, list[str]]:
    jacobian = _jacobian(system.residual, state)
    rank_tolerance = max(tolerance, 1e-9) * max(jacobian.shape or (1,))
    rank = int(np.linalg.matrix_rank(jacobian, tol=rank_tolerance)) if jacobian.size else 0
    dof = max(0, len(state) - rank)
    redundant: list[str] = []
    accumulated = np.zeros((0, len(state)))
    previous_rank = 0
    offset = 0
    for group_id, values in system.groups(state):
        rows = jacobian[offset:offset + len(values)]
        offset += len(values)
        candidate = np.vstack([accumulated, rows])
        candidate_rank = int(np.linalg.matrix_rank(candidate, tol=rank_tolerance)) if candidate.size else 0
        if not group_id.startswith("__") and candidate_rank == previous_rank:
            redundant.append(group_id)
        accumulated = candidate
        previous_rank = candidate_rank
    return rank, dof, redundant


def _curve_points(system: _System, state: np.ndarray, curve: Any, samples: int = 32) -> list[tuple[float, float]]:
    if isinstance(curve, SketchLineNode):
        return [tuple(system.point(state, curve.start)), tuple(system.point(state, curve.end))]
    if isinstance(curve, SketchCircleNode):
        center = system.center(state, curve.id); radius = system.radius(state, curve.id)
        return [tuple(center + radius * np.asarray([math.cos(2 * math.pi * i / samples), math.sin(2 * math.pi * i / samples)])) for i in range(samples + 1)]
    center = system.center(state, curve.id)
    start = system.point(state, curve.start); end = system.point(state, curve.end)
    radius = system.radius(state, curve.id)
    start_angle = math.atan2(start[1] - center[1], start[0] - center[0])
    end_angle = math.atan2(end[1] - center[1], end[0] - center[0])
    if curve.clockwise:
        while end_angle >= start_angle: end_angle -= 2 * math.pi
    else:
        while end_angle <= start_angle: end_angle += 2 * math.pi
    return [tuple(center + radius * np.asarray([math.cos(start_angle + (end_angle - start_angle) * i / samples), math.sin(start_angle + (end_angle - start_angle) * i / samples)])) for i in range(samples + 1)]


def _segments_intersect(a: tuple[float, float], b: tuple[float, float], c: tuple[float, float], d: tuple[float, float], tolerance: float) -> bool:
    def cross(p, q, r): return (q[0] - p[0]) * (r[1] - p[1]) - (q[1] - p[1]) * (r[0] - p[0])
    ab_c, ab_d, cd_a, cd_b = cross(a, b, c), cross(a, b, d), cross(c, d, a), cross(c, d, b)
    return ((ab_c > tolerance and ab_d < -tolerance) or (ab_c < -tolerance and ab_d > tolerance)) and ((cd_a > tolerance and cd_b < -tolerance) or (cd_a < -tolerance and cd_b > tolerance))


def _validate_profiles(system: _System, state: np.ndarray, tolerance: float) -> dict[str, Any]:
    reports = []
    for profile in system.feature.profiles:
        curves = [system.curves[item] for item in profile.curve_ids]
        if len(curves) == 1 and isinstance(curves[0], SketchCircleNode):
            points = _curve_points(system, state, curves[0], 64)
        else:
            if any(isinstance(curve, SketchCircleNode) for curve in curves):
                raise SketchSolveError("sketch.invalid_region", f"Profile {profile.id} can use a circle only as its sole boundary")
            points = []
            for index, curve in enumerate(curves):
                sampled = _curve_points(system, state, curve, 24 if isinstance(curve, SketchArcNode) else 1)
                if points and _length(np.asarray(points[-1]) - np.asarray(sampled[0])) > tolerance * 10:
                    raise SketchSolveError("sketch.open_profile", f"Profile {profile.id} is disconnected between curves {curves[index - 1].id} and {curve.id}")
                points.extend(sampled if not points else sampled[1:])
            if _length(np.asarray(points[-1]) - np.asarray(points[0])) > tolerance * 10:
                raise SketchSolveError("sketch.open_profile", f"Profile {profile.id} does not close")
        segments = list(zip(points[:-1], points[1:]))
        for first in range(len(segments)):
            for second in range(first + 2, len(segments)):
                if first == 0 and second == len(segments) - 1:
                    continue
                if _segments_intersect(*segments[first], *segments[second], tolerance):
                    raise SketchSolveError("sketch.self_intersection", f"Profile {profile.id} self-intersects")
        area = float(abs(sum(points[i][0] * points[i + 1][1] - points[i + 1][0] * points[i][1] for i in range(len(points) - 1)) / 2))
        if profile.role != "construction" and area <= tolerance * tolerance:
            raise SketchSolveError("sketch.zero_area", f"Profile {profile.id} has zero enclosed area")
        reports.append({"profile_id": profile.id, "role": profile.role, "closed": True, "area": area})
    return {"profiles": reports}


def solve_constrained_sketch(feature: ConstrainedSketchFeature,
                             parameters: dict[str, Parameter]) -> SolvedSketch:
    system = _System(feature, parameters)
    state, iterations, converged = _solve(system, feature.solver_tolerance)
    residual = system.residual(state)
    max_residual = float(np.max(np.abs(residual))) if len(residual) else 0.0
    rank, dof, redundant = _rank_analysis(system, state, feature.solver_tolerance)
    group_residuals = {
        group_id: float(np.max(np.abs(values))) if len(values) else 0.0
        for group_id, values in system.groups(state) if not group_id.startswith("__")
    }
    conflicts = sorted(group_id for group_id, value in group_residuals.items() if value > feature.solver_tolerance * 10)
    inconsistent = not converged or max_residual > feature.solver_tolerance * 10
    if inconsistent:
        status = "inconsistent"
    elif dof > 0:
        status = "under_constrained"
    elif redundant:
        status = "over_constrained"
    else:
        status = "fully_constrained"
    accepted = (
        status == "fully_constrained"
        or (status == "over_constrained" and feature.solve_policy == "allow_redundant")
        or (status == "under_constrained" and feature.solve_policy == "allow_underconstrained")
    )
    report = {
        "feature_id": feature.id, "solver": "forge-lm-1.0", "status": status,
        "accepted": accepted, "variables": len(state), "equations": len(residual),
        "rank": rank, "degrees_of_freedom": dof, "iterations": iterations,
        "max_residual": max_residual, "redundant_constraints": redundant,
        "conflicting_constraints": conflicts, "constraint_residuals": group_residuals,
    }
    if not accepted:
        if status == "under_constrained":
            raise SketchSolveError(
                "sketch.under_constrained",
                f"Constrained sketch '{feature.id}' has {dof} remaining degree(s) of freedom. Add dimensions or geometric constraints.", report,
            )
        if status == "over_constrained":
            raise SketchSolveError(
                "sketch.over_constrained",
                f"Constrained sketch '{feature.id}' has redundant constraint(s): {', '.join(redundant)}.", report,
            )
        raise SketchSolveError(
            "sketch.inconsistent",
            f"Constrained sketch '{feature.id}' cannot satisfy constraint(s): {', '.join(conflicts) or 'unknown conflict'}. Maximum residual {max_residual:g}.", report,
        )
    profile_report = _validate_profiles(system, state, feature.solver_tolerance)
    report.update(profile_report)
    points = {point_id: tuple(float(value) for value in system.point(state, point_id)) for point_id in system.points}
    radii = {
        curve.id: system.radius(state, curve.id)
        for curve in feature.curves if isinstance(curve, (SketchCircleNode, SketchArcNode))
    }
    report["solved_points"] = {key: list(value) for key, value in points.items()}
    report["solved_radii"] = radii
    return SolvedSketch(points=points, radii=radii, report=report)


def compile_solved_sketch(feature: ConstrainedSketchFeature, solved: SolvedSketch, cq: Any,
                          origin: tuple[float, float, float] | list[float] | None = None,
                          workplane: Any | None = None):
    # A supplied face workplane preserves its parent solid and local coordinate
    # frame. Otherwise the sketch is placed on an explicit principal plane.
    work = workplane if workplane is not None else cq.Workplane(
        feature.plane, origin=tuple(origin or (0.0, 0.0, 0.0))
    )
    curves = {curve.id: curve for curve in feature.curves}
    for profile in feature.profiles:
        if profile.role == "construction":
            continue
        ordered = [curves[item] for item in profile.curve_ids]
        if len(ordered) == 1 and isinstance(ordered[0], SketchCircleNode):
            curve = ordered[0]; center = solved.points[curve.center]
            work = work.center(*center).circle(solved.radii[curve.id]).center(-center[0], -center[1])
            continue
        first = ordered[0]
        start_id = first.start
        work = work.moveTo(*solved.points[start_id])
        for curve in ordered:
            if isinstance(curve, SketchLineNode):
                work = work.lineTo(*solved.points[curve.end])
            elif isinstance(curve, SketchArcNode):
                center = np.asarray(solved.points[curve.center]); start = np.asarray(solved.points[curve.start]); end = np.asarray(solved.points[curve.end])
                start_angle = math.atan2(start[1] - center[1], start[0] - center[0])
                end_angle = math.atan2(end[1] - center[1], end[0] - center[0])
                if curve.clockwise:
                    while end_angle >= start_angle: end_angle -= 2 * math.pi
                else:
                    while end_angle <= start_angle: end_angle += 2 * math.pi
                middle_angle = (start_angle + end_angle) / 2
                middle = center + solved.radii[curve.id] * np.asarray([math.cos(middle_angle), math.sin(middle_angle)])
                work = work.threePointArc(tuple(middle), tuple(end))
            else:
                raise SketchSolveError("sketch.invalid_region", f"Circle {curve.id} must be a standalone profile")
        work = work.close()
    return work
