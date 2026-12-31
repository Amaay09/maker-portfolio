export type EntityId = string;
export type ISODateString = string;

export type EntityType =
  | "person" | "project" | "task" | "commitment" | "planning_cycle"
  | "goal" | "narrative" | "health_state" | "routine" | "decision"
  | "evidence" | "research_item" | "scorecard_category" | "document_chunk";

export type MemoryKind = "fact" | "inference" | "preference" | "plan" | "temporary_state";
export type Sensitivity = "public" | "personal" | "sensitive" | "restricted";
export type RiskTier = 0 | 1 | 2 | 3 | 4;

export interface SourceReference {
  sourceId: string;
  connector: string;
  title?: string;
  uri?: string;
  observedAt: ISODateString;
  excerpt?: string;
}

export interface MemoryRecord<T = unknown> {
  id: EntityId;
  entityType: EntityType;
  kind: MemoryKind;
  value: T;
  provenance: SourceReference[];
  confidence: number;
  sensitivity: Sensitivity;
  validFrom?: ISODateString;
  validUntil?: ISODateString;
  createdAt: ISODateString;
  updatedAt: ISODateString;
  freshnessAt: ISODateString;
  fingerprint: string;
  status: "active" | "superseded" | "conflicted" | "archived";
}

export interface EntityRelationship {
  id: EntityId;
  sourceId: EntityId;
  targetId: EntityId;
  type: string;
  evidence: SourceReference[];
  confidence: number;
  createdAt: ISODateString;
}

export interface Observation {
  id: EntityId;
  connector: string;
  sourceReference: SourceReference;
  content: string;
  contentHash: string;
  sensitivity: Sensitivity;
  status: "new" | "processed" | "failed" | "ignored";
  observedAt: ISODateString;
}

export interface ActionProposal {
  id: EntityId;
  action: "create" | "update" | "link" | "archive" | "execute_tool" | "flag_conflict";
  summary: string;
  targetType: EntityType | "external_action";
  targetId?: EntityId;
  payload: Record<string, unknown>;
  riskTier: RiskTier;
  reversible: boolean;
  evidence: SourceReference[];
  requiresApproval: boolean;
  status: "pending" | "approved" | "rejected" | "executed" | "failed" | "cancelled";
  createdAt: ISODateString;
  reviewedAt?: ISODateString;
  reviewerNote?: string;
}

export interface PermissionGrant {
  id: EntityId;
  tool: string;
  resourceScopes: string[];
  operations: string[];
  maximumRiskTier: RiskTier;
  expiresAt?: ISODateString;
  limits?: Record<string, number>;
}

export interface PlanningItem {
  id: string;
  title: string;
  category: string;
  deadline?: ISODateString;
  durationMinutes: number;
  energyRequired: 1 | 2 | 3 | 4 | 5;
  importance: number;
  externalDeadline: boolean;
  protected: boolean;
  uncertainty?: number;
}

export interface PlanningContext {
  now: ISODateString;
  availableMinutes: number;
  energy: 1 | 2 | 3 | 4 | 5;
  stress: 1 | 2 | 3 | 4 | 5;
  motivation: 1 | 2 | 3 | 4 | 5;
  mode: "correction" | "expansion" | "maintenance";
  scoreboardFocus?: string;
  protectedObjectives: string[];
  commitments: PlanningItem[];
  candidates: PlanningItem[];
}

export interface AgentRun {
  id: EntityId;
  goal: string;
  observations: EntityId[];
  retrievedMemory: EntityId[];
  proposals: EntityId[];
  outcome: "completed" | "blocked" | "failed";
  verification: string[];
  startedAt: ISODateString;
  completedAt?: ISODateString;
}
