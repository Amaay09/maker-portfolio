"use strict";
Object.defineProperty(exports, "__esModule", { value: true });
exports.ReviewQueue = void 0;
const node_path_1 = require("node:path");
const jsonStore_1 = require("../core/jsonStore");
class ReviewQueue {
    constructor(dataDir) { this.store = new jsonStore_1.JsonStore((0, node_path_1.join)(dataDir, "review-queue.json"), []); }
    async add(proposal) {
        const values = await this.store.read();
        if (values.some(value => value.id === proposal.id || (value.summary === proposal.summary && value.status === "pending")))
            return false;
        values.push(proposal);
        await this.store.write(values);
        return true;
    }
    async list(status) { const values = await this.store.read(); return status ? values.filter(value => value.status === status) : values; }
    async get(id) { return (await this.store.read()).find(value => value.id === id); }
    async transition(id, status, note) {
        const values = await this.store.read();
        const proposal = values.find(value => value.id === id);
        if (!proposal)
            throw new Error(`Unknown proposal: ${id}`);
        if (proposal.status !== "pending")
            throw new Error(`Cannot transition ${proposal.status} proposal.`);
        proposal.status = status;
        proposal.reviewedAt = new Date().toISOString();
        proposal.reviewerNote = note;
        await this.store.write(values);
        return proposal;
    }
    async markExecuted(id) {
        const values = await this.store.read();
        const proposal = values.find(value => value.id === id);
        if (!proposal)
            throw new Error(`Unknown proposal: ${id}`);
        if (proposal.status !== "approved")
            throw new Error("Only approved proposals can be executed.");
        proposal.status = "executed";
        await this.store.write(values);
        return proposal;
    }
}
exports.ReviewQueue = ReviewQueue;
