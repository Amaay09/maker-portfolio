"use strict";
Object.defineProperty(exports, "__esModule", { value: true });
exports.FeedbackStore = void 0;
const node_path_1 = require("node:path");
const jsonStore_1 = require("../core/jsonStore");
const ids_1 = require("../core/ids");
class FeedbackStore {
    constructor(dataDir) { this.store = new jsonStore_1.JsonStore((0, node_path_1.join)(dataDir, "feedback.json"), []); }
    async add(input) { if (input.note && input.note.length > 2000)
        throw new Error("Feedback note is too long."); const values = await this.store.read(); const existing = values.find(value => value.targetType === input.targetType && value.targetId === input.targetId && value.rating === input.rating); if (existing)
        return existing; const record = { ...input, id: (0, ids_1.newId)(), createdAt: new Date().toISOString() }; values.push(record); await this.store.write(values); return record; }
    async sourceBoosts() { const values = await this.store.read(); const boosts = {}; for (const value of values) {
        if (value.targetType !== "answer")
            continue;
        const delta = value.rating === "helpful" ? 0.2 : value.rating === "unhelpful" ? -0.2 : 0;
        for (const source of value.sourceIds)
            boosts[source] = Math.max(-0.6, Math.min(0.8, (boosts[source] ?? 0) + delta));
    } return boosts; }
    async all() { return this.store.read(); }
}
exports.FeedbackStore = FeedbackStore;
