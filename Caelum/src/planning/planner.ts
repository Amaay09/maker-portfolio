import type { PlanningContext, PlanningItem } from "../domain/types";

export interface PlanRecommendation { selected: PlanningItem[]; deferred: PlanningItem[]; rationale: string[]; confidence: number; risks: string[]; }

function score(item: PlanningItem, context: PlanningContext): number {
  const days = item.deadline ? Math.max(0, (Date.parse(item.deadline) - Date.parse(context.now)) / 86_400_000) : 30;
  const urgency = item.externalDeadline ? 40 / (days + 1) : 10 / (days + 1);
  const focus = context.scoreboardFocus === item.category ? 20 : 0;
  const protectedObjective = context.protectedObjectives.includes(item.category) ? 25 : 0;
  const energyFit = item.energyRequired <= context.energy ? 12 : -18;
  return item.importance * 10 + urgency + focus + protectedObjective + energyFit - (item.uncertainty ?? 0) * 5;
}

export function buildDailyPlan(context: PlanningContext): PlanRecommendation {
  const protectedCommitments = context.commitments.filter(item => item.protected);
  let remaining = context.availableMinutes - protectedCommitments.reduce((sum, item) => sum + item.durationMinutes, 0);
  const ranked = [...context.candidates].sort((a, b) => score(b, context) - score(a, context));
  const selected = [...protectedCommitments]; const deferred: PlanningItem[] = [];
  for (const item of ranked) { if (item.durationMinutes <= remaining) { selected.push(item); remaining -= item.durationMinutes; } else deferred.push(item); }
  const risks: string[] = [];
  if (remaining < 0) risks.push("Protected commitments exceed available time.");
  if (context.stress >= 4) risks.push("High stress: avoid fragmentation and preserve recovery time.");
  if (selected.filter(item => !item.protected).length > 4) risks.push("Too many active work items may cause fragmentation.");
  return { selected, deferred, rationale: [
    `${protectedCommitments.length} protected commitment(s) preserved.`,
    context.mode === "correction" ? "Correction mode prioritizes protected and declining categories." : `${context.mode} mode applied.`,
    context.scoreboardFocus ? `Weekly scoreboard focus: ${context.scoreboardFocus}.` : "No weekly scoreboard focus supplied.",
  ], confidence: Math.max(0.4, 0.9 - context.candidates.filter(item => (item.uncertainty ?? 0) > 0.5).length * 0.05), risks };
}
