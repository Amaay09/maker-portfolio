from __future__ import annotations

import json
import shutil
import uuid
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, HTTPException, UploadFile, File, Form
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse

from .ai import AIProviderError, get_provider
from .cad_engine import CadBuildError, engine
from .config import settings
from .database import add_message, connection, init_db, now, project_row, update_project
from .schemas import (AnswersIn, BriefResult, ChatResult, ClarificationResult, EngineeringBrief,
                      CapabilityVerdictRequest,
                      ConstructionStrategy, MessageIn, ParametersPatch, PlanCreate, PlanCandidate, PlanRevisionIn,
                      ProjectCreate, RequirementSpec, RequirementsResult, RevisionPatch,
                      SpecificationResult, UnsupportedResult, DesignSpec, ManufacturingProfile)
from .validator import SpecValidationError, validate_spec
from .references import add_reference, list_references, retrieve
from .export_service import FORMATS, generate_base_exports, generate_export, list_exports
from .operations import operation_catalog
from .capabilities import capability_manifest, evaluate_capability
from .evaluation import SUITE_VERSION, capability_corpus, run_capability_evaluation
from .geometry_evaluation import (
    SUITE_VERSION as GEOMETRY_SUITE_VERSION, geometry_corpus,
    run_geometry_evaluation,
)
from .migration import migrate_to_v3
from .repair import apply_deterministic_repair, repair_catalog
from .strategy_search import evaluate_strategy, generate_strategies, select_strategy, strategy_catalog
from .relationships import relationship_catalog
from .requirement_graph import RequirementCoverageError
from .engineering_constraints import engineering_constraint_catalog
from .requirements import (clarification_questions, engineering_brief, enforce_user_evidence,
                           merge_requirements, parameter_updates_from_text)

@asynccontextmanager
async def lifespan(_app: FastAPI):
    init_db()
    yield


app = FastAPI(title="Forge AI CAD Assistant", version="1.8.0", lifespan=lifespan)
app.add_middleware(CORSMiddleware, allow_origins=["http://localhost:5173", "http://127.0.0.1:5173"], allow_methods=["*"], allow_headers=["*"])


class PlanningCancelled(RuntimeError):
    pass


def require_project(project_id: str):
    project = project_row(project_id)
    if not project: raise HTTPException(404, "Project not found")
    return project


def save_revision(project_id: str, spec, summary: str):
    with connection() as db:
        db.execute("INSERT OR REPLACE INTO revisions(project_id,revision,spec_json,summary,created_at) VALUES(?,?,?,?,?)", (project_id, spec.revision, spec.model_dump_json(), summary, now()))


def log_ai_attempts(project_id: str, role: str, request: dict, diagnostics: dict) -> None:
    attempts = diagnostics.get("attempts") or [diagnostics]
    with connection() as db:
        for attempt in attempts:
            db.execute(
                "INSERT INTO ai_logs(project_id,provider,model,request_json,response_json,error,latency_ms,created_at,usage_json) VALUES(?,?,?,?,?,?,?,?,?)",
                (project_id, get_provider().name, attempt.get("model", settings.planner_model),
                 json.dumps({"role": role, **request}), attempt.get("raw", ""), attempt.get("error", ""),
                 attempt.get("latency_ms", 0), now(), json.dumps(attempt.get("usage", {}))),
            )


def planning_run_row(run_id: str) -> dict:
    with connection() as db:
        row = db.execute("SELECT * FROM planning_runs WHERE id=?", (run_id,)).fetchone()
    if not row: raise HTTPException(404, "Planning run not found")
    data = dict(row)
    for source, target, default in (
        ("brief_json", "brief", {}), ("diagnostics_json", "diagnostics", []),
        ("part_intent_json", "part_intent", None), ("preflight_json", "preflight", None),
        ("capability_verdict_json", "capability_verdict", None),
        ("strategies_json", "strategies", []),
    ):
        raw = data.pop(source)
        data[target] = json.loads(raw) if raw else default
    return data


def save_capability_verdict(project_id: str | None, source: str, verdict) -> str:
    verdict_id = str(uuid.uuid4())
    with connection() as db:
        db.execute(
            "INSERT INTO capability_verdicts(id,project_id,source,manifest_version,status,verdict_json,created_at) "
            "VALUES(?,?,?,?,?,?,?)",
            (verdict_id, project_id, source, verdict.manifest_version, verdict.status,
             verdict.model_dump_json(), now()),
        )
    return verdict_id


def start_planning_run(project_id: str, brief: EngineeringBrief, references: list[dict],
                       requirements: RequirementSpec | None = None,
                       approved_approximations: list[str] | None = None) -> dict:
    run_id = str(uuid.uuid4()); timestamp = now()
    if requirements is None:
        project = require_project(project_id)
        if project.get("requirements"):
            requirements = RequirementSpec.model_validate(project["requirements"])
    verdict = evaluate_capability(
        requirements=requirements, brief=None if requirements else brief,
        approved_approximations=approved_approximations or [],
    )
    save_capability_verdict(project_id, "planning_run", verdict)
    with connection() as db:
        db.execute(
            "INSERT INTO planning_runs(id,project_id,brief_id,brief_json,stage,status,current_attempt,max_attempts,planner_model,fallback_model,capability_verdict_json,created_at,updated_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (run_id, project_id, brief.id, brief.model_dump_json(), "capability_check", "running", 0,
             settings.planning_max_attempts, settings.planner_model, settings.planner_fallback_model,
             verdict.model_dump_json(), timestamp, timestamp),
        )
    if not verdict.planning_allowed:
        diagnostics = [{
            "stage": "capability_check", "error": verdict.summary,
            "status": verdict.status,
            "gaps": [gap.model_dump(mode="json") for gap in verdict.gaps],
            "action": verdict.gaps[0].suggested_action if verdict.gaps else "Revise the engineering brief.",
        }]
        terminal_stage = {
            "unsupported": "unsupported",
            "supported_with_clarification": "clarifying",
            "supported_with_approximation": "awaiting_approximation",
        }[verdict.status]
        with connection() as db:
            db.execute(
                "UPDATE planning_runs SET stage=?,status='failed',diagnostics_json=?,updated_at=? WHERE id=?",
                (terminal_stage, json.dumps(diagnostics), now(), run_id),
            )
        update_project(project_id, status="planning_failed")
        detail = verdict.gaps[0].message if verdict.gaps else verdict.summary
        action = verdict.gaps[0].suggested_action if verdict.gaps else "Revise the engineering brief."
        add_message(
            project_id, "assistant",
            f"Planning stopped before AI composition: {detail} {action}",
            {"kind": "capability_verdict", "planning_run_id": run_id,
             "verdict": verdict.model_dump(mode="json"), "error": True},
        )
        return planning_run_row(run_id)
    update_project(project_id, status="decomposing")
    with connection() as db:
        db.execute("UPDATE planning_runs SET stage='decomposing',updated_at=? WHERE id=?", (now(), run_id))
    diagnostics: list[dict] = []
    try:
        provider = get_provider()
        def ensure_active() -> None:
            with connection() as db:
                row = db.execute("SELECT status FROM planning_runs WHERE id=?", (run_id,)).fetchone()
            if row and row["status"] == "cancelled":
                raise PlanningCancelled("Planning was cancelled by the user")

        def progress(stage: str) -> None:
            ensure_active()
            update_project(project_id, status=stage)
            with connection() as db:
                db.execute("UPDATE planning_runs SET stage=?,updated_at=? WHERE id=?", (stage, now(), run_id))
        plan, plan_diag = provider.plan(brief, references, progress=progress)
        ensure_active()
        plan.spec = migrate_to_v3(plan.spec)
        reference_spec = plan.spec.model_copy(deep=True)
        if "DesignSpec 3.0 dimensional contracts applied" not in plan.validation_notes:
            plan.validation_notes.append("DesignSpec 3.0 dimensional contracts applied")
        diagnostics.extend(plan_diag.get("attempts", [plan_diag]))
        diagnostics.extend({"stage": "relationship_compilation", **item}
                           for item in plan_diag.get("relationship_compilation", []))
        log_ai_attempts(project_id, "planner", {"run_id": run_id, "brief": brief.model_dump()}, plan_diag)

        # Strategy search is kernel-evidence-driven. The model supplies semantic
        # intent once; deterministic equivalences are then evaluated without
        # additional dimensions or hidden object-name routing.
        progress("strategy_search")
        strategies = generate_strategies(plan.spec)
        strategy_specs: dict[str, ConstructionStrategy] = {}
        strategy_evaluations = []
        for strategy in strategies:
            ensure_active()
            strategy.spec, structural_repairs = _normalize_structural_dependencies(strategy.spec)
            history = list(structural_repairs)
            seen_repairs = {item.get("repair_id") for item in history if item.get("repair_id")}
            candidate_preflight = None
            candidate_error = None
            for local_level in range(0, settings.planning_max_attempts + 1):
                try:
                    validate_spec(strategy.spec)
                    strategy.spec, candidate_preflight = engine.bind_references(strategy.spec)
                    if candidate_preflight["body_count"] != 1:
                        raise CadBuildError(
                            f"Expected one final solid, but preflight found {candidate_preflight['body_count']}"
                        )
                    break
                except Exception as exc:
                    candidate_error = str(exc)
                    if local_level >= settings.planning_max_attempts:
                        break
                    deterministic = apply_deterministic_repair(
                        strategy.spec, candidate_error, local_level + 1
                    )
                    if not deterministic:
                        break
                    repaired_spec, repair_detail = deterministic
                    repair_id = repair_detail.get("repair_id")
                    if repair_id and repair_id in seen_repairs:
                        break
                    if repair_id:
                        seen_repairs.add(repair_id)
                    strategy.spec = repaired_spec
                    strategy.review_required = (
                        strategy.review_required or bool(repair_detail.get("approval_required"))
                    )
                    history.append({"repair_level": local_level + 1, **repair_detail})
            evaluation = evaluate_strategy(
                strategy, reference_spec, candidate_preflight,
                diagnostic=candidate_error if candidate_preflight is None else None,
                repair_history=history,
            )
            strategy_specs[strategy.id] = strategy
            strategy_evaluations.append(evaluation)
            diagnostics.append({
                "stage": "strategy_preflight", "strategy_id": strategy.id,
                "outcome": evaluation.status, "score": evaluation.score.total,
                "error": evaluation.diagnostic,
            })

        selected = select_strategy(strategy_evaluations)
        last_error = next(
            (item.diagnostic for item in reversed(strategy_evaluations) if item.diagnostic), None
        )

        if selected is None and last_error and any(marker in last_error for marker in (
            "engineering.required_contract_failed", "interface.incomplete_fit",
            "interface.invalid_clearance_range", "manufacturing.",
        )):
            raise AIProviderError(
                "A required engineering contract stopped preflight: "
                f"{last_error}. Forge will not alter confirmed mating dimensions, tolerances, or process limits "
                "during automatic geometry repair. Revise the named contract and retry the saved brief.",
                diagnostics,
            )

        # Only when every bounded construction strategy fails do we spend model
        # calls on feature-local repair. Each response is still revalidated by
        # the complete compiler and cannot change confirmed evidence.
        if selected is None:
            update_project(project_id, status="repairing")
            repair_spec = strategy_specs["planner-primary"].spec.model_copy(deep=True)
            repaired_preflight = None
            repair_history: list[dict] = []
            for repair_level in range(0, settings.planning_max_attempts + 1):
                ensure_active()
                try:
                    validate_spec(repair_spec)
                    repair_spec, repaired_preflight = engine.bind_references(repair_spec)
                    if repaired_preflight["body_count"] != 1:
                        raise CadBuildError(
                            f"Expected one final solid, but preflight found {repaired_preflight['body_count']}"
                        )
                    break
                except Exception as exc:
                    last_error = str(exc)
                    diagnostic = last_error
                    repair_history.append({
                        "stage": "preflight", "repair_level": repair_level,
                        "error": diagnostic, "failing_feature": _failing_feature(diagnostic),
                    })
                    if repair_level >= settings.planning_max_attempts or not hasattr(provider, "repair"):
                        break
                    with connection() as db:
                        db.execute(
                            "UPDATE planning_runs SET stage='repairing',current_attempt=?,diagnostics_json=?,updated_at=? WHERE id=?",
                            (repair_level + 1, json.dumps(diagnostics + repair_history), now(), run_id),
                        )
                    try:
                        repair_spec, repair_diag = provider.repair(
                            brief, repair_spec, diagnostic, repair_level + 1, references
                        )
                        attempts = repair_diag.get("attempts", [repair_diag])
                        repair_history.extend(attempts)
                        log_ai_attempts(
                            project_id, "repair", {"run_id": run_id, "diagnostic": diagnostic}, repair_diag
                        )
                    except AIProviderError as repair_error:
                        attempts = repair_error.diagnostics or [{
                            "stage": f"repair_{repair_level + 1}", "error": str(repair_error),
                            "failing_feature": _failing_feature(diagnostic),
                        }]
                        repair_history.extend(attempts)
                        log_ai_attempts(
                            project_id, "repair_failure", {"run_id": run_id, "diagnostic": diagnostic},
                            {"attempts": attempts},
                        )
            if repaired_preflight is not None:
                recovery = ConstructionStrategy(
                    id="repair-recovered", name="Feature-local repaired construction",
                    description="The planner construction after bounded, diagnostic-targeted feature repair.",
                    source="repair", spec=repair_spec, review_required=True,
                    transformations=["Targeted replacement of the failing feature only"],
                    preserved_invariants=["Confirmed parameter ledger", "Feature dependencies and identities"],
                )
                recovery_evaluation = evaluate_strategy(
                    recovery, reference_spec, repaired_preflight, repair_history=repair_history
                )
                strategy_specs[recovery.id] = recovery
                strategy_evaluations.append(recovery_evaluation)
                selected = select_strategy(strategy_evaluations)
                diagnostics.extend(repair_history)

        if selected is None:
            with connection() as db:
                db.execute(
                    "UPDATE planning_runs SET strategies_json=?,diagnostics_json=?,updated_at=? WHERE id=?",
                    (json.dumps([item.model_dump(mode="json") for item in strategy_evaluations]),
                     json.dumps(diagnostics), now(), run_id),
                )
            action = "Revise the named failing feature or its dimensions, then retry this saved brief."
            raise AIProviderError(
                f"No semantics-preserving construction strategy passed preflight. "
                f"Last deterministic failure: {last_error}. {action}"
            )

        chosen_strategy = strategy_specs[selected.id]
        plan.spec = chosen_strategy.spec
        preflight = selected.preflight
        plan.validation_notes.extend([
            f"Selected strategy: {selected.name} ({selected.score.total:.3f} deterministic score)",
            f"Compared {len(strategy_evaluations)} bounded construction candidate(s)",
        ])
        update_project(project_id, status="preflighting")
        with connection() as db:
            db.execute(
                "UPDATE planning_runs SET stage='preflighting',part_intent_json=?,diagnostics_json=?,strategies_json=?,updated_at=? WHERE id=?",
                (json.dumps(plan_diag.get("part_intent")), json.dumps(diagnostics),
                 json.dumps([item.model_dump(mode="json") for item in strategy_evaluations]),
                 now(), run_id),
            )

        preview_dir = Path(settings.artifact_dir) / "preflight" / run_id
        preview_dir.mkdir(parents=True, exist_ok=True)
        preview = preview_dir / "unapproved-preview.stl"
        engine.cq.exporters.export(engine.build(plan.spec), str(preview), tolerance=0.2, angularTolerance=0.2)
        preflight["preview_url"] = f"/api/planning-runs/{run_id}/preview"
        preflight["watermarked"] = True
        plan.id = str(uuid.uuid4())
        plan.validation_notes.extend([f"Preflight: one solid, bounds {preflight['bounds']} mm", "Unapproved preview; exports remain disabled"])
        with connection() as db:
            db.execute(
                "UPDATE plans SET status='cancelled',updated_at=? WHERE project_id=? AND status='pending'",
                (now(), project_id),
            )
            db.execute("INSERT INTO plans(id,project_id,status,brief_json,spec_json,confidence,references_json,notes_json,created_at,updated_at) VALUES(?,?,?,?,?,?,?,?,?,?)",
                       (plan.id, project_id, "pending", plan.brief.model_dump_json(), plan.spec.model_dump_json(), plan.confidence,
                        json.dumps(plan.reference_ids), json.dumps(plan.validation_notes), now(), now()))
            db.execute("UPDATE planning_runs SET stage='awaiting_approval',status='succeeded',candidate_plan_id=?,diagnostics_json=?,preflight_json=?,strategies_json=?,updated_at=? WHERE id=?",
                       (plan.id, json.dumps(diagnostics), json.dumps(preflight),
                        json.dumps([item.model_dump(mode="json") for item in strategy_evaluations]), now(), run_id))
        update_project(project_id, status="awaiting_approval")
        add_message(project_id, "assistant", f"The generalized CAD plan for {plan.spec.name} passed disposable strategy search. Forge compared {len(strategy_evaluations)} construction candidate(s) and selected {selected.name}. Review and approve it before permanent building or export.",
                    {"kind": "plan", "plan_id": plan.id, "planning_run_id": run_id,
                     "strategy_id": selected.id, "strategy_score": selected.score.total})
        return planning_run_row(run_id)
    except PlanningCancelled:
        with connection() as db:
            db.execute("UPDATE planning_runs SET stage='cancelled',status='cancelled',updated_at=? WHERE id=?",
                       (now(), run_id))
        update_project(project_id, status="draft")
        add_message(project_id, "assistant", "Planning cancelled. Your conversation and confirmed requirements are still saved.",
                    {"kind": "planning_cancelled", "planning_run_id": run_id})
        return planning_run_row(run_id)
    except Exception as exc:
        if isinstance(exc, AIProviderError) and exc.diagnostics:
            diagnostics.extend(exc.diagnostics)
            log_ai_attempts(project_id, "planner_failure", {"run_id": run_id, "brief": brief.model_dump()}, {"attempts": exc.diagnostics})
        requirement_gaps = exc.gaps if isinstance(exc, RequirementCoverageError) else []
        friendly_error = str(exc)
        if requirement_gaps:
            friendly_error += " " + " ".join(requirement_gaps[:3])
        diagnostics.append({"stage": "failed", "error": friendly_error,
                            "requirement_gaps": requirement_gaps,
                            "action": "Retry this saved brief or revise only the brief."})
        with connection() as db:
            db.execute("UPDATE planning_runs SET stage='failed',status='failed',diagnostics_json=?,updated_at=? WHERE id=?",
                       (json.dumps(diagnostics), now(), run_id))
        update_project(project_id, status="planning_failed")
        add_message(project_id, "assistant", f"Planning stopped at a precise recoverable error: {friendly_error}",
                    {"kind": "planning_error", "planning_run_id": run_id, "error": True})
        return planning_run_row(run_id)


def _failing_feature(message: str) -> str:
    import re
    match = re.search(r"Feature\s+'?([A-Za-z][A-Za-z0-9_-]*)'?", message)
    return match.group(1) if match else "final result"


def _repair_feature_dependencies(spec: DesignSpec, diagnostic: str) -> DesignSpec | None:
    repaired = apply_deterministic_repair(spec, diagnostic, 1)
    return repaired[0] if repaired else None


def _normalize_structural_dependencies(spec: DesignSpec) -> tuple[DesignSpec, list[dict]]:
    """Repair all unambiguous missing edges without spending geometry attempts."""
    current = spec
    repairs: list[dict] = []
    for _ in range(len(spec.features) + 1):
        try:
            validate_spec(current)
            break
        except SpecValidationError as exc:
            repaired = apply_deterministic_repair(current, str(exc), 0)
            if not repaired:
                break
            current, detail = repaired
            repairs.append({"stage": "structural_normalization", "repair_level": 0, **detail})
    return current, repairs


@app.get("/api/health")
def health():
    return {
        "status": "ok", "version": app.version, "cad_engine": engine.available,
        "ai_provider": get_provider().name, "model": settings.ai_model,
        "conversation_model": settings.conversation_model,
        "planner_model": settings.planner_model,
        "planner_fallback_model": settings.planner_fallback_model,
        "operation_count": len(operation_catalog(include_schema=False)),
        "relationship_count": len(relationship_catalog()["relationships"]),
        "engineering_constraints_version": engineering_constraint_catalog()["version"],
        "requirement_graph_version": "1.0",
        "export_formats": list(FORMATS),
        "data_location": str(Path(settings.database_path).parent),
    }


@app.get("/api/engineering-constraints")
def engineering_constraints():
    return engineering_constraint_catalog()


@app.post("/api/projects", status_code=201)
def create_project(body: ProjectCreate):
    project_id, timestamp = str(uuid.uuid4()), now()
    with connection() as db:
        db.execute("INSERT INTO projects(id,name,status,created_at,updated_at) VALUES(?,?,?,?,?)", (project_id, body.name, "draft", timestamp, timestamp))
    return require_project(project_id)


@app.get("/api/projects/{project_id}")
def get_project(project_id: str): return require_project(project_id)

@app.get("/api/projects")
def list_projects():
    with connection() as db:
        rows=db.execute("SELECT id,name,status,updated_at FROM projects WHERE id NOT IN (SELECT project_id FROM project_archives) ORDER BY updated_at DESC").fetchall()
    return [dict(row) for row in rows]

@app.patch("/api/projects/{project_id}")
def rename_project(project_id:str, body:dict):
    require_project(project_id); name=str(body.get("name","")).strip()
    if not name: raise HTTPException(422,"Project name is required")
    update_project(project_id,name=name); return require_project(project_id)

@app.post("/api/projects/{project_id}/archive")
def archive_project(project_id:str):
    require_project(project_id)
    with connection() as db: db.execute("INSERT OR REPLACE INTO project_archives(project_id,archived_at) VALUES(?,?)",(project_id,now()))
    return {"archived":True}


@app.post("/api/projects/{project_id}/messages")
def post_message(project_id: str, body: MessageIn):
    return process_message(project_id, body)


def process_message(project_id: str, body: MessageIn, evidence_text: str | None = None):
    project = require_project(project_id)
    add_message(project_id, "user", body.message)
    if project.get("spec"):
        updates = parameter_updates_from_text(body.message, DesignSpec.model_validate(project["spec"]))
        if updates:
            return rebuild_parameter_revision(
                project_id, project, updates,
                "Updated from conversation: " + ", ".join(
                    f"{key} = {value:g}" for key, value in updates.items()
                ),
                announce=True,
            )
    try:
        references = retrieve(project_id, body.message)
        current_requirements = RequirementSpec.model_validate(project["requirements"]) if project.get("requirements") else None
        result, diagnostics = get_provider().converse(
            body.message,
            None if not project["spec"] else DesignSpec.model_validate(project["spec"]),
            project["messages"], references, current_requirements,
        )
        log_ai_attempts(project_id, "conversation", {"message": body.message}, diagnostics)
    except AIProviderError as exc:
        if exc.diagnostics:
            log_ai_attempts(project_id, "conversation_failure", {"message": body.message}, {"attempts": exc.diagnostics})
        add_message(project_id, "assistant", f"AI service error: {exc}", {"error": True})
        raise HTTPException(502, str(exc))

    if isinstance(result, ChatResult):
        add_message(project_id, "assistant", result.answer, {"kind":"chat"})
    elif isinstance(result, RequirementsResult):
        continuing = project["status"] == "clarifying" or body.message.lower().startswith("clarification answers:")
        evidence_base = current_requirements if continuing else None
        # Clarification messages contain both the fixed question wording and the
        # user's answer. Only the answer is valid evidence; otherwise a question
        # such as "solid or hollow?" can incorrectly confirm "hollow" itself.
        extracted = enforce_user_evidence(result.requirements, evidence_text or body.message, evidence_base)
        requirements = merge_requirements(evidence_base, extracted)
        questions = clarification_questions(requirements)
        update_project(project_id, requirements=requirements.model_dump(mode="json"))
        if questions:
            update_project(project_id, status="clarifying",
                           pending_questions=[question.model_dump() for question in questions])
            add_message(project_id, "assistant", "I need the remaining geometry requirements below before planning.", {
                "kind": "clarification", "requirement_schema": requirements.schema_version,
                "missing_requirement_ids": [question.id for question in questions],
                "questions": [question.model_dump() for question in questions],
            })
            return require_project(project_id)
        brief = engineering_brief(requirements, [item.get("id") for item in references if item.get("id")])
        brief.id = str(uuid.uuid4())
        update_project(project_id, status="planning", pending_questions=[])
        add_message(project_id, "assistant", "The deterministic requirements check passed. I’m creating a controlled CAD plan for review.", {
            "kind": "brief", "brief": brief.model_dump(), "requirement_schema": requirements.schema_version,
        })
        start_planning_run(project_id, brief, references, requirements=requirements)
    elif isinstance(result, BriefResult):
        result.brief.id = str(uuid.uuid4())
        if result.brief.unresolved_questions:
            update_project(project_id,status="clarifying",pending_questions=[q.model_dump() for q in result.brief.unresolved_questions])
            add_message(project_id,"assistant","I need a few engineering decisions before creating the CAD plan.",{"kind":"clarification","questions":[q.model_dump() for q in result.brief.unresolved_questions]})
            return require_project(project_id)
        update_project(project_id, status="planning", pending_questions=[])
        add_message(project_id, "assistant", "I prepared an engineering brief. I’m creating a controlled CAD plan for your review.", {"kind":"brief","brief":result.brief.model_dump()})
        start_planning_run(project_id, result.brief, references)
    elif isinstance(result, ClarificationResult):
        update_project(project_id, status="clarifying", pending_questions=[q.model_dump() for q in result.questions])
        add_message(project_id, "assistant", "I need a few details before building this safely.", {"questions": [q.model_dump() for q in result.questions]})
    elif isinstance(result, SpecificationResult):
        validate_spec(result.spec)
        current_revision = (project["spec"] or {}).get("revision", 0)
        result.spec.revision = current_revision + 1
        save_revision(project_id, result.spec, "Created design from conversation")
        update_project(project_id, name=result.spec.name, status="ready", spec=result.spec.model_dump(mode="json"), pending_questions=[], artifacts={})
        add_message(project_id, "assistant", f"I created the {result.spec.name}. Review the assumptions and generate the solid.")
    elif isinstance(result, RevisionPatch):
        if not project["spec"]: raise HTTPException(409, "There is no design to revise")
        spec = result.replacement_spec or DesignSpec.model_validate(project["spec"])
        for key, value in result.parameter_updates.items():
            if key not in spec.parameters: raise HTTPException(422, f"Unknown parameter: {key}")
            spec.parameters[key].value = value
        spec.revision = project["spec"]["revision"] + 1
        validate_spec(spec)
        save_revision(project_id, spec, result.summary)
        update_project(project_id, status="ready", spec=spec.model_dump(mode="json"), artifacts={})
        add_message(project_id, "assistant", result.summary)
    elif isinstance(result, UnsupportedResult):
        update_project(project_id, status="unsupported")
        add_message(project_id, "assistant", f"{result.reason} {result.suggestion}", {"warning": True})
    return require_project(project_id)


@app.post("/api/projects/{project_id}/answers")
def submit_answers(project_id: str, body: AnswersIn):
    project = require_project(project_id)
    questions = {q["id"]: q["question"] for q in project["pending_questions"]}
    text = "Clarification answers:\n" + "\n".join(f"- {questions.get(k, k)}: {v}" for k, v in body.answers.items())
    answers_only = "\n".join(str(value) for value in body.answers.values())
    return process_message(project_id, MessageIn(message=text), evidence_text=answers_only)

def plan_row(plan_id:str):
    with connection() as db: row=db.execute("SELECT * FROM plans WHERE id=?",(plan_id,)).fetchone()
    if not row: raise HTTPException(404,"Plan not found")
    data=dict(row); data["brief"]=json.loads(data.pop("brief_json")); data["spec"]=json.loads(data.pop("spec_json")); data["reference_ids"]=json.loads(data.pop("references_json")); data["validation_notes"]=json.loads(data.pop("notes_json")); return data

@app.get("/api/projects/{project_id}/plans")
def project_plans(project_id:str):
    require_project(project_id)
    with connection() as db: rows=db.execute("SELECT id FROM plans WHERE project_id=? ORDER BY created_at DESC",(project_id,)).fetchall()
    return [plan_row(r["id"]) for r in rows]


@app.get("/api/projects/{project_id}/requirement-graph")
def project_requirement_graph(project_id: str):
    project = require_project(project_id)
    if project.get("spec"):
        spec = DesignSpec.model_validate(project["spec"])
        if spec.requirement_graph is not None:
            return spec.requirement_graph.model_dump(mode="json")
    with connection() as db:
        row = db.execute(
            "SELECT spec_json FROM plans WHERE project_id=? AND status='pending' ORDER BY created_at DESC LIMIT 1",
            (project_id,),
        ).fetchone()
    if row:
        spec = DesignSpec.model_validate_json(row["spec_json"])
        if spec.requirement_graph is not None:
            return spec.requirement_graph.model_dump(mode="json")
    raise HTTPException(404, "No requirement graph has been compiled for this project yet")


@app.get("/api/plans/{plan_id}/coverage")
def plan_requirement_coverage(plan_id: str):
    spec = DesignSpec.model_validate(plan_row(plan_id)["spec"])
    if spec.requirement_graph is None:
        return {
            "schema_version": None, "status": "historical_untracked",
            "required_total": 0, "required_covered": 0, "fully_verified": False,
            "nodes": [], "coverage": [], "gaps": [
                "This historical plan predates semantic requirement traceability."
            ], "fingerprint": "",
        }
    return spec.requirement_graph.model_dump(mode="json")


@app.get("/api/projects/{project_id}/planning-runs/current")
def current_planning_run(project_id: str):
    require_project(project_id)
    with connection() as db:
        row = db.execute("SELECT id FROM planning_runs WHERE project_id=? ORDER BY created_at DESC LIMIT 1", (project_id,)).fetchone()
    return planning_run_row(row["id"]) if row else None


@app.get("/api/planning-runs/{run_id}")
def get_planning_run(run_id: str):
    return planning_run_row(run_id)


@app.post("/api/planning-runs/{run_id}/retry")
def retry_planning_run(run_id: str):
    old = planning_run_row(run_id)
    if old["status"] != "failed": raise HTTPException(409, "Only a failed planning run can be retried")
    brief = EngineeringBrief.model_validate(old["brief"])
    return start_planning_run(old["project_id"], brief, retrieve(old["project_id"], brief.purpose))


@app.post("/api/planning-runs/{run_id}/cancel")
def cancel_planning_run(run_id: str):
    run = planning_run_row(run_id)
    if run["status"] not in {"running"}:
        raise HTTPException(409, "Only an active planning run can be cancelled")
    with connection() as db:
        db.execute("UPDATE planning_runs SET stage='cancelled',status='cancelled',updated_at=? WHERE id=?",
                   (now(), run_id))
    update_project(run["project_id"], status="draft")
    return planning_run_row(run_id)


@app.get("/api/planning-runs/{run_id}/preview")
def planning_preview(run_id: str):
    planning_run_row(run_id)
    path = Path(settings.artifact_dir) / "preflight" / run_id / "unapproved-preview.stl"
    if not path.exists(): raise HTTPException(404, "Preflight preview is not available")
    return FileResponse(path, filename="UNAPPROVED-preview.stl")


@app.get("/api/planning-runs/{run_id}/strategies")
def planning_strategies(run_id: str):
    run = planning_run_row(run_id)
    return {
        "run_id": run_id, "stage": run["stage"],
        "selected_strategy_id": next(
            (item["id"] for item in run["strategies"] if item.get("selected")), None
        ),
        "strategies": run["strategies"],
    }


@app.get("/api/operations")
def operations():
    return {"design_spec_version": "3.0", "readable_versions": ["1.0", "2.0", "3.0"],
            "operations": operation_catalog(include_schema=False)}


@app.get("/api/strategy-search")
def strategy_search_contract():
    return strategy_catalog()


@app.get("/api/relationships")
def relationships():
    return relationship_catalog()


@app.get("/api/repairs")
def repairs():
    return {"version": "1.0", "repairs": repair_catalog()}


@app.get("/api/capabilities")
def capabilities():
    with connection() as db:
        row = db.execute(
            "SELECT id,status,report_json,created_at FROM evaluation_runs "
            "WHERE suite_version=? ORDER BY created_at DESC LIMIT 1", (SUITE_VERSION,),
        ).fetchone()
        geometry_row = db.execute(
            "SELECT id,status,report_json,created_at FROM evaluation_runs "
            "WHERE suite_version=? ORDER BY created_at DESC LIMIT 1", (GEOMETRY_SUITE_VERSION,),
        ).fetchone()
    verdict_evaluation = None
    if row:
        report = json.loads(row["report_json"])
        verdict_evaluation = {
            "status": row["status"], "run_id": row["id"],
            "suite_version": SUITE_VERSION, "cases": report["total"],
            "pass_rate": report["pass_rate"], "created_at": row["created_at"],
        }
    geometry_evaluation = None
    if geometry_row:
        report = json.loads(geometry_row["report_json"])
        geometry_evaluation = {
            "status": geometry_row["status"], "run_id": geometry_row["id"],
            "suite_version": GEOMETRY_SUITE_VERSION, "cases": report["total"],
            "pass_rate": report["pass_rate"], "rebuilds": report["rebuilds"],
            "exports_validated": report["exports_validated"],
            "operation_coverage": report["operation_coverage"],
            "operation_results": report["operation_results"],
            "created_at": geometry_row["created_at"],
        }
    return capability_manifest(
        verdict_evaluation=verdict_evaluation,
        geometry_evaluation=geometry_evaluation,
    )


@app.post("/api/capability-verdicts")
def stateless_capability_verdict(body: CapabilityVerdictRequest):
    verdict = evaluate_capability(
        requirements=body.requirements, brief=body.brief,
        approved_approximations=body.approved_approximations,
    )
    verdict_id = save_capability_verdict(None, "stateless_api", verdict)
    return {"id": verdict_id, **verdict.model_dump(mode="json")}


@app.post("/api/projects/{project_id}/capability-verdicts")
def project_capability_verdict(project_id: str, body: CapabilityVerdictRequest | None = None):
    project = require_project(project_id)
    requirements = body.requirements if body else None
    brief = body.brief if body else None
    approved = body.approved_approximations if body else []
    if requirements is None and project.get("requirements"):
        requirements = RequirementSpec.model_validate(project["requirements"])
    if requirements is None and brief is None:
        raise HTTPException(422, "This project has no requirement state or engineering brief to evaluate")
    verdict = evaluate_capability(
        requirements=requirements, brief=brief,
        approved_approximations=approved,
    )
    verdict_id = save_capability_verdict(project_id, "project_api", verdict)
    return {"id": verdict_id, **verdict.model_dump(mode="json")}


@app.get("/api/projects/{project_id}/capability-verdicts/latest")
def latest_project_capability_verdict(project_id: str):
    require_project(project_id)
    with connection() as db:
        row = db.execute(
            "SELECT id,source,verdict_json,created_at FROM capability_verdicts "
            "WHERE project_id=? ORDER BY created_at DESC LIMIT 1", (project_id,),
        ).fetchone()
    if not row:
        raise HTTPException(404, "No capability verdict has been recorded for this project")
    return {"id": row["id"], "source": row["source"], "created_at": row["created_at"],
            **json.loads(row["verdict_json"])}


@app.get("/api/evaluations/suites/{suite_version}")
def evaluation_suite(suite_version: str):
    if suite_version == SUITE_VERSION:
        cases = capability_corpus()
        categories: dict[str, int] = {}
        for case in cases:
            categories[case.category] = categories.get(case.category, 0) + 1
        return {"suite_version": SUITE_VERSION, "cases": len(cases), "categories": categories}
    if suite_version == GEOMETRY_SUITE_VERSION:
        cases = geometry_corpus()
        categories: dict[str, int] = {}
        for case in cases:
            categories[case.category] = categories.get(case.category, 0) + 1
        return {
            "suite_version": GEOMETRY_SUITE_VERSION, "cases": len(cases),
            "categories": categories, "operation_coverage": sorted({
                operation for case in cases for operation in case.operations
            }),
            "case_catalog": [
                {"id": case.id, "category": case.category,
                 "description": case.description, "operations": case.operations}
                for case in cases
            ],
        }
    raise HTTPException(404, "Evaluation suite not found")


@app.post("/api/evaluations/runs", status_code=201)
def create_evaluation_run(suite_version: str = SUITE_VERSION):
    if suite_version == SUITE_VERSION:
        report = run_capability_evaluation()
    elif suite_version == GEOMETRY_SUITE_VERSION:
        report = run_geometry_evaluation()
    else:
        raise HTTPException(404, "Evaluation suite not found")
    run_id = str(uuid.uuid4())
    status = "passed" if report.failed == 0 else "failed"
    with connection() as db:
        db.execute(
            "INSERT INTO evaluation_runs(id,suite_version,status,report_json,created_at) VALUES(?,?,?,?,?)",
            (run_id, report.suite_version, status, report.model_dump_json(), now()),
        )
    return {"id": run_id, "status": status, **report.model_dump(mode="json")}


@app.get("/api/evaluations/runs/{run_id}")
def get_evaluation_run(run_id: str):
    with connection() as db:
        row = db.execute("SELECT * FROM evaluation_runs WHERE id=?", (run_id,)).fetchone()
    if not row:
        raise HTTPException(404, "Evaluation run not found")
    return {"id": row["id"], "status": row["status"], "created_at": row["created_at"],
            **json.loads(row["report_json"])}


@app.get("/api/projects/{project_id}/diagnostics")
def project_diagnostics(project_id: str):
    project = require_project(project_id)
    with connection() as db:
        ai = db.execute(
            "SELECT COUNT(*) attempts, SUM(CASE WHEN error<>'' THEN 1 ELSE 0 END) failures, "
            "COALESCE(AVG(latency_ms),0) average_latency_ms FROM ai_logs WHERE project_id=?",
            (project_id,),
        ).fetchone()
        reference_count = db.execute(
            "SELECT COUNT(*) count FROM reference_items WHERE project_id=? AND approved=1", (project_id,)
        ).fetchone()["count"]
        plan_count = db.execute("SELECT COUNT(*) count FROM plans WHERE project_id=?", (project_id,)).fetchone()["count"]
        latest_error = db.execute(
            "SELECT error,model,created_at FROM ai_logs WHERE project_id=? AND error<>'' ORDER BY id DESC LIMIT 1",
            (project_id,),
        ).fetchone()
    geometry = None
    geometry_error = ""
    if project.get("spec"):
        try:
            geometry = engine.diagnostics(DesignSpec.model_validate(project["spec"]))
        except Exception as exc:
            geometry_error = str(exc)
    spec = DesignSpec.model_validate(project["spec"]) if project.get("spec") else None
    directory = Path(settings.artifact_dir) / project_id / str(spec.revision if spec else 0)
    return {
        "project_id": project_id, "status": project["status"],
        "ai": {**dict(ai), "latest_error": dict(latest_error) if latest_error else None},
        "geometry": geometry, "geometry_error": geometry_error,
        "references": reference_count, "plans": plan_count,
        "exports": list_exports(spec, directory),
    }

@app.get("/api/plans/{plan_id}")
def get_plan(plan_id:str): return plan_row(plan_id)

@app.post("/api/projects/{project_id}/plans")
def create_plan(project_id:str, body:PlanCreate):
    require_project(project_id)
    if not body.brief.id: body.brief.id = str(uuid.uuid4())
    run = start_planning_run(project_id, body.brief, retrieve(project_id,body.brief.purpose))
    if not run.get("candidate_plan_id"): raise HTTPException(422, run["diagnostics"][-1]["error"])
    return plan_row(run["candidate_plan_id"])

@app.post("/api/plans/{plan_id}/approve")
def approve_plan(plan_id:str):
    plan=plan_row(plan_id); project=require_project(plan["project_id"]); spec=DesignSpec.model_validate(plan["spec"]); spec.revision=(project["spec"] or {}).get("revision",0)+1; validate_spec(spec)
    directory=Path(settings.artifact_dir)/plan["project_id"]/str(spec.revision)
    update_project(plan["project_id"], status="building")
    try: artifacts=generate_base_exports(spec,directory)
    except Exception as exc:
        shutil.rmtree(directory, ignore_errors=True)
        update_project(plan["project_id"],status="planning_failed")
        raise HTTPException(422, f"The approved specification changed or failed its deterministic final rebuild at {_failing_feature(str(exc))}: {exc}")
    save_revision(plan["project_id"],spec,"Approved AI plan")
    urls={key:f"/api/projects/{plan['project_id']}/artifacts/{key}" for key in artifacts}
    update_project(plan["project_id"],name=spec.name,status="validated",spec=spec.model_dump(mode="json"),pending_questions=[],artifacts=urls)
    with connection() as db:
        db.execute(
            "UPDATE plans SET status='cancelled',updated_at=? WHERE project_id=? AND status='pending' AND id<>?",
            (now(), plan["project_id"], plan_id),
        )
        db.execute("UPDATE plans SET status='approved',spec_json=?,updated_at=? WHERE id=?",(spec.model_dump_json(),now(),plan_id))
    add_message(plan["project_id"],"assistant","Plan approved. The solid passed validation and is ready to export.",{"kind":"validated","plan_id":plan_id})
    return require_project(plan["project_id"])

@app.post("/api/plans/{plan_id}/revise")
def revise_plan(plan_id:str, body:PlanRevisionIn):
    plan=plan_row(plan_id); brief=EngineeringBrief.model_validate(plan["brief"])
    brief.id = str(uuid.uuid4()); brief.requirements.append(f"User revision request: {body.feedback}")
    with connection() as db: db.execute("UPDATE plans SET status='cancelled',updated_at=? WHERE id=?",(now(),plan_id))
    run=start_planning_run(plan["project_id"],brief,retrieve(plan["project_id"],body.feedback))
    if not run.get("candidate_plan_id"): raise HTTPException(422,run["diagnostics"][-1]["error"])
    return plan_row(run["candidate_plan_id"])


@app.patch("/api/plans/{plan_id}/parameters")
def patch_plan_parameters(plan_id: str, body: ParametersPatch):
    plan = plan_row(plan_id)
    if plan["status"] != "pending":
        raise HTTPException(409, "Only a pending plan can be edited before approval")
    spec = DesignSpec.model_validate(plan["spec"])
    for key, value in body.values.items():
        if key not in spec.parameters:
            raise HTTPException(422, f"Unknown plan parameter: {key}")
        spec.parameters[key].value = value
    try:
        validate_spec(spec)
        spec, preflight = engine.bind_references(spec)
        if preflight["body_count"] != 1:
            raise CadBuildError(f"Expected one final solid, found {preflight['body_count']}")
    except (ValueError, SpecValidationError, CadBuildError) as exc:
        raise HTTPException(422, f"This draft value cannot produce a valid solid: {exc}")
    with connection() as db:
        run = db.execute("SELECT id FROM planning_runs WHERE candidate_plan_id=? ORDER BY created_at DESC LIMIT 1",
                         (plan_id,)).fetchone()
        db.execute("UPDATE plans SET spec_json=?,updated_at=? WHERE id=?", (spec.model_dump_json(), now(), plan_id))
    if run:
        preview_dir = Path(settings.artifact_dir) / "preflight" / run["id"]
        preview_dir.mkdir(parents=True, exist_ok=True)
        engine.cq.exporters.export(engine.build(spec), str(preview_dir / "unapproved-preview.stl"),
                                   tolerance=0.2, angularTolerance=0.2)
        preflight.update({"preview_url": f"/api/planning-runs/{run['id']}/preview", "watermarked": True})
        with connection() as db:
            db.execute("UPDATE planning_runs SET preflight_json=?,updated_at=? WHERE id=?",
                       (json.dumps(preflight), now(), run["id"]))
    return plan_row(plan_id)


@app.patch("/api/plans/{plan_id}/manufacturing-profile")
def patch_plan_manufacturing_profile(plan_id: str, body: ManufacturingProfile):
    """Attach user-supplied machine/process limits and repeat disposable preflight."""
    plan = plan_row(plan_id)
    if plan["status"] != "pending":
        raise HTTPException(409, "Only a pending plan can be checked before approval")
    spec = DesignSpec.model_validate(plan["spec"])
    body.configuration_status = "configured" if body.rules else "unconfigured"
    spec.manufacturing_profile = body
    try:
        validate_spec(spec)
        spec, preflight = engine.bind_references(spec)
        if preflight["body_count"] != 1:
            raise CadBuildError(f"Expected one final solid, found {preflight['body_count']}")
    except (ValueError, SpecValidationError, CadBuildError) as exc:
        raise HTTPException(422, f"Manufacturing profile rejected: {exc}")
    with connection() as db:
        run = db.execute(
            "SELECT id FROM planning_runs WHERE candidate_plan_id=? ORDER BY created_at DESC LIMIT 1",
            (plan_id,),
        ).fetchone()
        db.execute(
            "UPDATE plans SET spec_json=?,updated_at=? WHERE id=?",
            (spec.model_dump_json(), now(), plan_id),
        )
    if run:
        preview_dir = Path(settings.artifact_dir) / "preflight" / run["id"]
        preview_dir.mkdir(parents=True, exist_ok=True)
        engine.cq.exporters.export(
            engine.build(spec), str(preview_dir / "unapproved-preview.stl"),
            tolerance=0.2, angularTolerance=0.2,
        )
        preflight.update({
            "preview_url": f"/api/planning-runs/{run['id']}/preview",
            "watermarked": True,
        })
        with connection() as db:
            db.execute(
                "UPDATE planning_runs SET preflight_json=?,updated_at=? WHERE id=?",
                (json.dumps(preflight), now(), run["id"]),
            )
    return plan_row(plan_id)

@app.post("/api/plans/{plan_id}/cancel")
def cancel_plan(plan_id:str):
    plan=plan_row(plan_id); project=require_project(plan["project_id"])
    with connection() as db: db.execute("UPDATE plans SET status='cancelled',updated_at=? WHERE id=?",(now(),plan_id))
    # Cancelling a draft must never downgrade an already validated permanent
    # revision or relock its revision-bound exports.
    next_status = "validated" if project.get("spec") else "draft"
    update_project(plan["project_id"],status=next_status); return plan_row(plan_id)


@app.patch("/api/projects/{project_id}/parameters")
def patch_parameters(project_id: str, body: ParametersPatch):
    project = require_project(project_id)
    return rebuild_parameter_revision(project_id, project, body.values, "Edited dimensions")


def rebuild_parameter_revision(project_id: str, project: dict, values: dict[str, float],
                               summary: str, announce: bool = False):
    if not project["spec"]: raise HTTPException(409, "There is no design to edit")
    spec = DesignSpec.model_validate(project["spec"])
    if spec.schema_version != "3.0":
        spec = migrate_to_v3(spec)
    for key, value in values.items():
        if key not in spec.parameters: raise HTTPException(422, f"Unknown parameter: {key}")
        spec.parameters[key].value = value
    spec.revision += 1
    try:
        validate_spec(spec)
        spec, _ = engine.bind_references(spec)
    except (CadBuildError, SpecValidationError, ValueError) as exc: raise HTTPException(422, str(exc))
    directory = Path(settings.artifact_dir) / project_id / str(spec.revision)
    try:
        artifacts = generate_base_exports(spec, directory)
    except (CadBuildError, SpecValidationError, ValueError) as exc:
        shutil.rmtree(directory, ignore_errors=True)
        raise HTTPException(422, f"The edited dimensions could not produce a valid solid: {exc}")
    save_revision(project_id, spec, summary)
    urls = {key: f"/api/projects/{project_id}/artifacts/{key}" for key in artifacts}
    update_project(project_id, status="validated", spec=spec.model_dump(mode="json"), artifacts=urls)
    if announce:
        add_message(project_id, "assistant", f"{summary}. Revision {spec.revision} rebuilt and validated without another AI call.",
                    {"kind": "deterministic_revision", "revision": spec.revision, "parameter_updates": values})
    return require_project(project_id)


@app.post("/api/projects/{project_id}/generate")
def generate(project_id: str):
    project = require_project(project_id)
    if not project["spec"]: raise HTTPException(409, "There is no design specification")
    spec = DesignSpec.model_validate(project["spec"])
    if spec.schema_version != "3.0":
        spec = migrate_to_v3(spec)
    directory = Path(settings.artifact_dir) / project_id / str(spec.revision)
    try:
        spec, _ = engine.bind_references(spec)
        artifacts = generate_base_exports(spec, directory)
    except (CadBuildError, SpecValidationError) as exc:
        update_project(project_id, status="error")
        add_message(project_id, "assistant", f"Build failed: {exc}", {"error": True})
        raise HTTPException(422, str(exc))
    urls = {key: f"/api/projects/{project_id}/artifacts/{key}" for key in artifacts}
    update_project(project_id, status="generated", spec=spec.model_dump(mode="json"), artifacts=urls)
    return require_project(project_id)

@app.get("/api/projects/{project_id}/exports")
def exports(project_id:str):
    project=require_project(project_id)
    exportable = project["status"] in {"validated", "generated"}
    spec=DesignSpec.model_validate(project["spec"]) if project["spec"] and exportable else None
    revision=spec.revision if spec else ((project.get("spec") or {}).get("revision", 0))
    return list_exports(spec,Path(settings.artifact_dir)/project_id/str(revision))

@app.post("/api/projects/{project_id}/exports/{format}")
def make_export(project_id:str,format:str):
    project=require_project(project_id)
    if not project["spec"] or project["status"] not in {"validated","generated"}: raise HTTPException(409,"Approve and validate a design before exporting")
    spec=DesignSpec.model_validate(project["spec"]); directory=Path(settings.artifact_dir)/project_id/str(spec.revision)
    try: path=generate_export(spec,directory,format.lower())
    except (ValueError, CadBuildError, SpecValidationError) as exc: raise HTTPException(422,str(exc))
    if not path.exists() or path.stat().st_size==0: raise HTTPException(500,"Export validation failed: empty file")
    return {"format":format.lower(),"ready":True,"size":path.stat().st_size,"url":f"/api/projects/{project_id}/artifacts/{format.lower()}"}

@app.get("/api/projects/{project_id}/references")
def references(project_id:str): require_project(project_id); return list_references(project_id)

@app.post("/api/projects/{project_id}/references",status_code=201)
async def upload_reference(project_id:str,file:UploadFile=File(...),source_url:str=Form(...),provider:str=Form(...),license_id:str=Form(...),attribution:str=Form(...),description:str=Form("")):
    require_project(project_id); data=await file.read()
    if len(data)>50*1024*1024: raise HTTPException(413,"Reference files are limited to 50 MB")
    try: return add_reference(project_id,file.filename or "reference.stl",data,source_url,provider,license_id,attribution,description)
    except ValueError as exc: raise HTTPException(422,str(exc))

@app.delete("/api/projects/{project_id}/references/{reference_id}")
def delete_reference(project_id:str,reference_id:str):
    require_project(project_id)
    with connection() as db:
        row=db.execute("SELECT path FROM reference_items WHERE id=? AND project_id=?",(reference_id,project_id)).fetchone()
        if not row: raise HTTPException(404,"Reference not found")
        Path(row["path"]).unlink(missing_ok=True); db.execute("DELETE FROM reference_items WHERE id=?",(reference_id,))
    return {"deleted":True}


@app.get("/api/projects/{project_id}/artifacts/{format}")
def artifact(project_id: str, format: str):
    project = require_project(project_id)
    if format not in {"step", "stl", "3mf", "glb", "dxf", "zip"} or not project["spec"]: raise HTTPException(404, "Artifact not found")
    filename="forge-bundle.zip" if format=="zip" else f"model.{format}"
    path = Path(settings.artifact_dir) / project_id / str(project["spec"]["revision"]) / filename
    if not path.exists(): raise HTTPException(404, "Generate the design first")
    return FileResponse(path, filename=f"{project['name'].replace(' ', '_')}.{format}")


@app.get("/api/projects/{project_id}/revisions")
def revisions(project_id: str):
    require_project(project_id)
    with connection() as db:
        rows = db.execute("SELECT revision,summary,created_at FROM revisions WHERE project_id=? ORDER BY revision DESC", (project_id,)).fetchall()
    return [dict(row) for row in rows]


@app.post("/api/projects/{project_id}/revisions/{revision}/restore")
def restore(project_id: str, revision: int):
    project = require_project(project_id)
    with connection() as db:
        row = db.execute("SELECT spec_json FROM revisions WHERE project_id=? AND revision=?", (project_id, revision)).fetchone()
    if not row: raise HTTPException(404, "Revision not found")
    spec = DesignSpec.model_validate_json(row["spec_json"])
    spec.revision = (project["spec"] or {}).get("revision", 0) + 1
    save_revision(project_id, spec, f"Restored revision {revision}")
    update_project(project_id, status="ready", spec=spec.model_dump(mode="json"), artifacts={})
    add_message(project_id, "assistant", f"Restored revision {revision} as revision {spec.revision}.")
    return require_project(project_id)
