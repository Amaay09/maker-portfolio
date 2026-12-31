"use strict";
Object.defineProperty(exports, "__esModule", { value: true });
exports.createEmailProposal = createEmailProposal;
const ids_1 = require("../core/ids");
const mime_1 = require("./mime");
function createEmailProposal(action, content) { (0, mime_1.validateEmailContent)(content); return { id: (0, ids_1.newId)(), action: "execute_tool", summary: `${action === "gmail.create_draft" ? "Create Gmail draft" : "Send email"} to ${content.to.join(", ")}: ${content.subject}`, targetType: "external_action", payload: { tool: action, args: content }, riskTier: action === "gmail.create_draft" ? 2 : 3, reversible: action === "gmail.create_draft", evidence: [], requiresApproval: true, status: "pending", createdAt: new Date().toISOString() }; }
