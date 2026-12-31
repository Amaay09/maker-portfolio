from __future__ import annotations

import math
import re
from typing import Any

from .dimensional import DimensionalValidationError, evaluate_expression_value, infer_expression_dimension
from .relationships import parse_semantic_scalar
from .schemas import (
    DesignSpec, IntentInterface, ManufacturingProfile, MatingInterfaceContract,
    Parameter, PartIntent,
)
from .operations import expression_parameter_refs


ENGINEERING_CONSTRAINTS_VERSION = "1.1"


class EngineeringConstraintError(ValueError):
    """A precise failure in an interface or configured manufacturing contract."""

    def __init__(self, code: str, contract_id: str, message: str, suggested_action: str):
        super().__init__(f"{code}: contract '{contract_id}' failed: {message} {suggested_action}")
        self.code = code
        self.contract_id = contract_id
        self.message = message
        self.suggested_action = suggested_action

    def as_dict(self) -> dict[str, str]:
        return {
            "code": self.code,
            "contract_id": self.contract_id,
            "message": self.message,
            "suggested_action": self.suggested_action,
        }


def _safe_id(value: str, fallback: str) -> str:
    cleaned = re.sub(r"[^A-Za-z0-9_-]+", "_", value.strip()).strip("_")
    if not cleaned or not cleaned[0].isalpha():
        cleaned = f"i_{cleaned}" if cleaned else fallback
    return cleaned


def manufacturing_profile_for(method: str) -> ManufacturingProfile:
    """Declare a process without pretending that machine/material limits were configured."""
    lowered = (method or "").strip().lower()
    process = "unspecified"
    if any(term in lowered for term in ("3d print", "additive", "fdm", "sla", "sls")):
        process = "3d_printing"
    elif any(term in lowered for term in ("turning", "lathe")):
        process = "cnc_turning"
    elif any(term in lowered for term in ("cnc", "mill", "machining")):
        process = "cnc_milling"
    elif any(term in lowered for term in ("injection", "mold", "mould")):
        process = "injection_molding"
    elif any(term in lowered for term in ("laser", "waterjet", "sheet cut")):
        process = "laser_cutting"
    elif lowered and lowered not in {"unspecified", "none", "n/a", "na"}:
        process = "custom"
    return ManufacturingProfile(
        process=process,
        process_name=method.strip() if method and method.strip() else "Unspecified",
        configuration_status="unconfigured",
        rules=[],
    )


def compile_intent_interfaces(
    intent: PartIntent, body_results: dict[str, str], parameters: dict[str, Parameter],
) -> tuple[list[MatingInterfaceContract], list[dict[str, Any]]]:
    """Compile AI-extracted interface facts into strict local contracts."""
    contracts: list[MatingInterfaceContract] = []
    diagnostics: list[dict[str, Any]] = []
    seen: set[str] = set()
    for index, draft in enumerate(intent.interfaces):
        item: IntentInterface = draft
        interface_id = _safe_id(item.id, f"interface_{index + 1}")
        original = interface_id
        suffix = 2
        while interface_id in seen:
            interface_id = f"{original}_{suffix}"
            suffix += 1
        seen.add(interface_id)
        if item.body_id not in body_results:
            raise EngineeringConstraintError(
                "interface.unknown_body", interface_id,
                f"body '{item.body_id}' has no compiled result",
                "Revise the semantic decomposition to target an existing body.",
            )
        measurement = item.measurement_parameter.strip() or None
        if measurement and measurement not in parameters:
            raise EngineeringConstraintError(
                "interface.unknown_parameter", interface_id,
                f"measurement parameter '{measurement}' does not exist",
                "Use one of the named DesignSpec parameters.",
            )
        try:
            contract = MatingInterfaceContract(
                id=interface_id,
                kind=item.kind,
                target_feature=body_results[item.body_id],
                measurement_parameter=measurement,
                mating_role=item.mating_role,
                fit_requirement=item.fit_requirement,
                counterpart_nominal=None if item.counterpart_nominal is None else parse_semantic_scalar(item.counterpart_nominal),
                counterpart_tolerance_lower=parse_semantic_scalar(item.counterpart_tolerance_lower),
                counterpart_tolerance_upper=parse_semantic_scalar(item.counterpart_tolerance_upper),
                required_clearance_min=None if item.required_clearance_min is None else parse_semantic_scalar(item.required_clearance_min),
                required_clearance_max=None if item.required_clearance_max is None else parse_semantic_scalar(item.required_clearance_max),
                severity="required" if item.required else "desired",
                provenance=item.provenance,
                description=item.description,
                requirement_ids=list(dict.fromkeys(item.requirement_ids)),
            )
        except (ValueError, DimensionalValidationError) as exc:
            raise EngineeringConstraintError(
                "interface.invalid_contract", interface_id, str(exc),
                "Correct the interface dimensions or safe expression.",
            ) from exc
        contracts.append(contract)
        diagnostics.append({
            "interface_id": interface_id,
            "body_id": item.body_id,
            "target_feature": contract.target_feature,
            "status": "compiled",
        })
    return contracts, diagnostics


def _scalar(value: Any, parameters: dict[str, Parameter], label: str) -> float:
    try:
        result = evaluate_expression_value(value, parameters)
    except Exception as exc:
        raise EngineeringConstraintError(
            "constraint.expression_error", label, str(exc),
            "Use a finite length expression referencing an existing parameter.",
        ) from exc
    if not math.isfinite(result):
        raise EngineeringConstraintError(
            "constraint.non_finite", label, "the resolved value is not finite",
            "Provide a finite dimensional value.",
        )
    return result


def validate_engineering_contracts(spec: DesignSpec) -> None:
    feature_ids = {feature.id for feature in spec.features}
    interface_ids: set[str] = set()
    for interface in spec.interfaces:
        if interface.id in interface_ids:
            raise EngineeringConstraintError(
                "interface.duplicate_id", interface.id, "the interface ID is duplicated",
                "Give every interface a stable unique ID.",
            )
        interface_ids.add(interface.id)
        if interface.target_feature not in feature_ids:
            raise EngineeringConstraintError(
                "interface.unknown_feature", interface.id,
                f"target feature '{interface.target_feature}' does not exist",
                "Target a compiled solid feature.",
            )
        if interface.measurement_parameter and interface.measurement_parameter not in spec.parameters:
            raise EngineeringConstraintError(
                "interface.unknown_parameter", interface.id,
                f"measurement parameter '{interface.measurement_parameter}' does not exist",
                "Target a named DesignSpec parameter.",
            )
        expressions = {
            "counterpart_nominal": interface.counterpart_nominal,
            "counterpart_tolerance_lower": interface.counterpart_tolerance_lower,
            "counterpart_tolerance_upper": interface.counterpart_tolerance_upper,
            "required_clearance_min": interface.required_clearance_min,
            "required_clearance_max": interface.required_clearance_max,
        }
        for label, expression in expressions.items():
            if expression is None:
                continue
            try:
                infer_expression_dimension(expression, spec.parameters, "length")
                value = evaluate_expression_value(expression, spec.parameters)
            except DimensionalValidationError as exc:
                raise EngineeringConstraintError(
                    "interface.dimension_error", interface.id, f"{label}: {exc}",
                    "Use a valid length expression.",
                ) from exc
            if not math.isfinite(value):
                raise EngineeringConstraintError(
                    "interface.non_finite", interface.id, f"{label} is not finite",
                    "Provide a finite dimensional value.",
                )
            if "tolerance" in label and value < 0:
                raise EngineeringConstraintError(
                    "interface.negative_tolerance", interface.id, f"{label} is negative",
                    "Tolerance magnitudes must be non-negative.",
                )
        if interface.required_clearance_min is not None and interface.required_clearance_max is not None:
            minimum = _scalar(interface.required_clearance_min, spec.parameters, interface.id)
            maximum = _scalar(interface.required_clearance_max, spec.parameters, interface.id)
            if minimum > maximum:
                raise EngineeringConstraintError(
                    "interface.invalid_clearance_range", interface.id,
                    f"minimum clearance {minimum:g} mm exceeds maximum {maximum:g} mm",
                    "Correct the acceptable clearance range.",
                )
        needs_dimensional_fit = interface.fit_requirement != "unspecified" or any(
            value is not None for value in (interface.required_clearance_min, interface.required_clearance_max)
        )
        if interface.severity == "required" and needs_dimensional_fit:
            missing = []
            if not interface.measurement_parameter:
                missing.append("measurement_parameter")
            if interface.counterpart_nominal is None:
                missing.append("counterpart_nominal")
            if interface.mating_role == "planar":
                missing.append("a supported linear/diametral mating role")
            if missing:
                raise EngineeringConstraintError(
                    "interface.incomplete_fit", interface.id,
                    "required fit is missing " + ", ".join(missing),
                    "Confirm the mating dimension and whether this part is the internal or external member.",
                )

    profile = spec.manufacturing_profile
    if profile is None:
        return
    rule_ids: set[str] = set()
    for rule in profile.rules:
        if rule.id in rule_ids:
            raise EngineeringConstraintError(
                "manufacturing.duplicate_rule", rule.id, "the rule ID is duplicated",
                "Give each manufacturing rule a unique ID.",
            )
        rule_ids.add(rule.id)
        parameter_rules = {
            "minimum_parameter", "maximum_parameter", "parameter_range", "critical_tolerance",
            "minimum_wall_thickness", "minimum_hole_diameter", "minimum_feature_size",
            "maximum_hole_depth_ratio",
        }
        if rule.kind in parameter_rules and not rule.parameter_id:
            raise EngineeringConstraintError(
                "manufacturing.missing_parameter", rule.id, "no design parameter is selected",
                "Select the named dimension this process rule checks.",
            )
        if rule.parameter_id and rule.parameter_id not in spec.parameters:
            raise EngineeringConstraintError(
                "manufacturing.unknown_parameter", rule.id,
                f"parameter '{rule.parameter_id}' does not exist",
                "Target a named DesignSpec parameter.",
            )
        if rule.secondary_parameter_id and rule.secondary_parameter_id not in spec.parameters:
            raise EngineeringConstraintError(
                "manufacturing.unknown_secondary_parameter", rule.id,
                f"parameter '{rule.secondary_parameter_id}' does not exist",
                "Target a named DesignSpec parameter.",
            )
        referenced_parameters = set().union(*(expression_parameter_refs(feature) for feature in spec.features))
        for parameter_id in (rule.parameter_id, rule.secondary_parameter_id):
            if parameter_id and parameter_id not in referenced_parameters:
                raise EngineeringConstraintError(
                    "manufacturing.unused_parameter", rule.id,
                    f"parameter '{parameter_id}' does not drive the feature graph",
                    "Choose a dimension that actually controls geometry.",
                )
        minimum_kinds = {
            "minimum_parameter", "parameter_range", "minimum_wall_thickness",
            "minimum_hole_diameter", "minimum_feature_size",
        }
        if rule.kind in minimum_kinds and rule.minimum is None:
            raise EngineeringConstraintError(
                "manufacturing.missing_minimum", rule.id, "no minimum is configured",
                "Configure the machine/process minimum.",
            )
        if rule.kind in {"maximum_parameter", "parameter_range"} and rule.maximum is None:
            raise EngineeringConstraintError(
                "manufacturing.missing_maximum", rule.id, "no maximum is configured",
                "Configure the machine/process maximum.",
            )
        if rule.kind == "maximum_hole_depth_ratio":
            if not rule.secondary_parameter_id or rule.maximum is None:
                raise EngineeringConstraintError(
                    "manufacturing.incomplete_aspect_ratio", rule.id,
                    "hole depth, hole diameter, and a maximum ratio are required",
                    "Select depth as the primary parameter, diameter as the secondary parameter, and set the maximum ratio.",
                )
            if rule.parameter_id == rule.secondary_parameter_id:
                raise EngineeringConstraintError(
                    "manufacturing.same_ratio_parameters", rule.id,
                    "depth and diameter cannot use the same parameter",
                    "Select two different named dimensions.",
                )
        if rule.kind == "build_envelope":
            if any(value is None for value in (rule.maximum_x, rule.maximum_y, rule.maximum_z)):
                raise EngineeringConstraintError(
                    "manufacturing.incomplete_envelope", rule.id,
                    "maximum X, Y, and Z are all required",
                    "Enter the usable machine envelope on all three axes.",
                )
            if any(_scalar(value, spec.parameters, rule.id) <= 0
                   for value in (rule.maximum_x, rule.maximum_y, rule.maximum_z)):
                raise EngineeringConstraintError(
                    "manufacturing.invalid_envelope", rule.id,
                    "build-envelope dimensions must be positive",
                    "Enter positive usable travel/build dimensions.",
                )
        if rule.minimum is not None and rule.maximum is not None:
            if _scalar(rule.minimum, spec.parameters, rule.id) > _scalar(rule.maximum, spec.parameters, rule.id):
                raise EngineeringConstraintError(
                    "manufacturing.invalid_range", rule.id, "minimum exceeds maximum",
                    "Correct the configured manufacturing limits.",
                )


def _interface_report(interface: MatingInterfaceContract, spec: DesignSpec, valid_features: set[str]) -> dict[str, Any]:
    report: dict[str, Any] = {
        "interface_id": interface.id,
        "kind": interface.kind,
        "fit_requirement": interface.fit_requirement,
        "severity": interface.severity,
        "target_feature": interface.target_feature,
        "status": "valid",
        "diagnostic": "Target feature was kernel-validated.",
    }
    if interface.target_feature not in valid_features:
        report.update(status="invalid", diagnostic="The target feature did not pass kernel validation.")
        return report
    needs_fit = interface.fit_requirement != "unspecified" or any(
        value is not None for value in (interface.required_clearance_min, interface.required_clearance_max)
    )
    if not needs_fit:
        return report
    if not interface.measurement_parameter or interface.counterpart_nominal is None or interface.mating_role == "planar":
        report.update(status="unverified", diagnostic="The interface lacks a complete supported dimensional fit contract.")
        return report
    parameter = spec.parameters[interface.measurement_parameter]
    design_min = parameter.value - (parameter.tolerance_lower or 0.0)
    design_max = parameter.value + (parameter.tolerance_upper or 0.0)
    counterpart = _scalar(interface.counterpart_nominal, spec.parameters, interface.id)
    counterpart_min = counterpart - _scalar(interface.counterpart_tolerance_lower, spec.parameters, interface.id)
    counterpart_max = counterpart + _scalar(interface.counterpart_tolerance_upper, spec.parameters, interface.id)
    if interface.mating_role == "internal":
        clearance_min = design_min - counterpart_max
        clearance_max = design_max - counterpart_min
    else:
        clearance_min = counterpart_min - design_max
        clearance_max = counterpart_max - design_min
    required_min = None if interface.required_clearance_min is None else _scalar(interface.required_clearance_min, spec.parameters, interface.id)
    required_max = None if interface.required_clearance_max is None else _scalar(interface.required_clearance_max, spec.parameters, interface.id)
    passed = True
    reasons: list[str] = []
    if required_min is not None and clearance_min < required_min - 1e-9:
        passed = False; reasons.append(f"worst-case minimum {clearance_min:.6g} mm is below {required_min:.6g} mm")
    if required_max is not None and clearance_max > required_max + 1e-9:
        passed = False; reasons.append(f"worst-case maximum {clearance_max:.6g} mm exceeds {required_max:.6g} mm")
    if interface.fit_requirement == "clearance" and clearance_min <= 1e-9:
        passed = False; reasons.append(f"worst-case clearance is not positive ({clearance_min:.6g} mm)")
    elif interface.fit_requirement == "interference" and clearance_max >= -1e-9:
        passed = False; reasons.append(f"worst-case fit is not interference ({clearance_max:.6g} mm)")
    elif interface.fit_requirement == "transition" and not (clearance_min <= 0 <= clearance_max):
        passed = False; reasons.append("the tolerance bands do not cross zero clearance")
    report.update({
        "design_range_mm": [round(design_min, 9), round(design_max, 9)],
        "counterpart_range_mm": [round(counterpart_min, 9), round(counterpart_max, 9)],
        "clearance_range_mm": [round(clearance_min, 9), round(clearance_max, 9)],
        "required_clearance_range_mm": [required_min, required_max],
        "status": "valid" if passed else "invalid",
        "diagnostic": (
            f"Worst-case clearance is {clearance_min:.6g}..{clearance_max:.6g} mm."
            if passed else "; ".join(reasons)
        ),
    })
    return report


def _manufacturing_report(rule: Any, spec: DesignSpec, bounds: list[float] | None) -> dict[str, Any]:
    if rule.kind == "build_envelope":
        limits = [
            _scalar(rule.maximum_x, spec.parameters, rule.id),
            _scalar(rule.maximum_y, spec.parameters, rule.id),
            _scalar(rule.maximum_z, spec.parameters, rule.id),
        ]
        actual = bounds or [math.nan, math.nan, math.nan]
        failures = [f"{axis} size {size:.6g} mm exceeds {limit:.6g} mm"
                    for axis, size, limit in zip("XYZ", actual, limits) if size > limit + 1e-9]
        passed = not failures and all(math.isfinite(value) for value in actual)
        if not all(math.isfinite(value) for value in actual):
            failures.append("kernel bounds were unavailable")
        return {
            "rule_id": rule.id, "kind": rule.kind, "parameter_id": None,
            "parameter_range": [], "configured_range": limits,
            "measured_bounds_mm": [round(value, 9) for value in actual],
            "severity": rule.severity, "source": rule.source,
            "status": "valid" if passed else ("invalid" if rule.severity == "required" else "warning"),
            "diagnostic": "Kernel bounds fit the configured build envelope." if passed else "; ".join(failures),
        }
    parameter = spec.parameters[rule.parameter_id]
    low = parameter.value - (parameter.tolerance_lower or 0.0)
    high = parameter.value + (parameter.tolerance_upper or 0.0)
    passed = True
    reasons: list[str] = []
    minimum = None if rule.minimum is None else _scalar(rule.minimum, spec.parameters, rule.id)
    maximum = None if rule.maximum is None else _scalar(rule.maximum, spec.parameters, rule.id)
    if rule.kind in {"minimum_parameter", "parameter_range", "minimum_wall_thickness", "minimum_hole_diameter", "minimum_feature_size"} and minimum is not None and low < minimum - 1e-9:
        passed = False; reasons.append(f"worst-case minimum {low:.6g} is below {minimum:.6g}")
    if rule.kind in {"maximum_parameter", "parameter_range"} and maximum is not None and high > maximum + 1e-9:
        passed = False; reasons.append(f"worst-case maximum {high:.6g} exceeds {maximum:.6g}")
    if rule.kind == "critical_tolerance" and (parameter.tolerance_lower is None or parameter.tolerance_upper is None):
        passed = False; reasons.append("the manufacturing-critical parameter has no bilateral tolerance")
    ratio = None
    if rule.kind == "maximum_hole_depth_ratio":
        secondary = spec.parameters[rule.secondary_parameter_id]
        denominator = secondary.value - (secondary.tolerance_lower or 0.0)
        numerator = parameter.value + (parameter.tolerance_upper or 0.0)
        if denominator <= 0:
            passed = False; reasons.append("worst-case hole diameter is not positive")
        else:
            ratio = numerator / denominator
            if maximum is not None and ratio > maximum + 1e-9:
                passed = False; reasons.append(f"worst-case depth-to-diameter ratio {ratio:.6g} exceeds {maximum:.6g}")
    return {
        "rule_id": rule.id,
        "kind": rule.kind,
        "parameter_id": rule.parameter_id,
        "parameter_range": [round(low, 9), round(high, 9)],
        "configured_range": [minimum, maximum],
        "measured_ratio": None if ratio is None else round(ratio, 9),
        "severity": rule.severity,
        "source": rule.source,
        "status": "valid" if passed else ("invalid" if rule.severity == "required" else "warning"),
        "diagnostic": "Configured rule passed." if passed else "; ".join(reasons),
    }


def evaluate_engineering_constraints(
    spec: DesignSpec, feature_reports: list[dict[str, Any]], result: Any | None = None,
) -> dict[str, Any]:
    validate_engineering_contracts(spec)
    valid_features = {item["feature_id"] for item in feature_reports if item.get("status") == "valid"}
    interface_reports = [_interface_report(item, spec, valid_features) for item in spec.interfaces]
    profile = spec.manufacturing_profile
    bounds = None
    if result is not None:
        box = result.val().BoundingBox()
        bounds = [box.xlen, box.ylen, box.zlen]
    manufacturing_reports = [] if profile is None else [_manufacturing_report(rule, spec, bounds) for rule in profile.rules]
    blocking = [
        report for report in interface_reports
        if report["severity"] == "required" and report["status"] != "valid"
    ] + [
        report for report in manufacturing_reports
        if report["severity"] == "required" and report["status"] != "valid"
    ]
    if blocking:
        first = blocking[0]
        contract_id = first.get("interface_id", first.get("rule_id", "engineering_contract"))
        raise EngineeringConstraintError(
            "engineering.required_contract_failed", contract_id, first["diagnostic"],
            "Revise the named dimension, tolerance, mating requirement, or configured process rule.",
        )
    warnings = [report["diagnostic"] for report in manufacturing_reports if report["status"] == "warning"]
    return {
        "version": ENGINEERING_CONSTRAINTS_VERSION,
        "valid": not blocking,
        "interface_reports": interface_reports,
        "manufacturing_profile_status": None if profile is None else profile.configuration_status,
        "manufacturing_reports": manufacturing_reports,
        "warnings": warnings,
    }


def engineering_constraint_catalog() -> dict[str, Any]:
    return {
        "version": ENGINEERING_CONSTRAINTS_VERSION,
        "manufacturing_processes": [
            "unspecified", "3d_printing", "cnc_milling", "cnc_turning",
            "injection_molding", "laser_cutting", "custom",
        ],
        "interface_kinds": ["shaft", "bore", "fastener_hole", "mounting_face", "slot", "cable_passage", "seal", "snap", "hinge", "custom"],
        "fit_requirements": ["unspecified", "clearance", "transition", "interference"],
        "manufacturing_rule_kinds": [
            "minimum_parameter", "maximum_parameter", "parameter_range", "critical_tolerance",
            "minimum_wall_thickness", "minimum_hole_diameter", "minimum_feature_size",
            "maximum_hole_depth_ratio", "build_envelope",
        ],
        "policy": "Only explicit mating dimensions/tolerances and configured process rules are evaluated; Forge does not invent machine capability limits.",
    }
