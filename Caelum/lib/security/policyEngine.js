"use strict";
Object.defineProperty(exports, "__esModule", { value: true });
exports.requiredApproval = requiredApproval;
exports.evaluateProposal = evaluateProposal;
function requiredApproval(tier) { return tier >= 2; }
function evaluateProposal(proposal, grants, tool) {
    if (proposal.riskTier === 4)
        return { allowed: false, requiresApproval: true, reason: "Tier 4 actions are prohibited." };
    if (proposal.status !== "approved" && requiredApproval(proposal.riskTier)) {
        return { allowed: false, requiresApproval: true, reason: "Explicit approval is required." };
    }
    if (tool) {
        const grant = grants.find(item => item.tool === tool && item.maximumRiskTier >= proposal.riskTier && (!item.expiresAt || item.expiresAt > new Date().toISOString()));
        if (!grant)
            return { allowed: false, requiresApproval: proposal.requiresApproval, reason: "No active scoped permission grant." };
    }
    return { allowed: true, requiresApproval: proposal.requiresApproval, reason: "Policy requirements satisfied." };
}
