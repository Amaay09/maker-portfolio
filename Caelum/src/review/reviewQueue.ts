import { join } from "node:path";
import { JsonStore } from "../core/jsonStore";
import type { ActionProposal } from "../domain/types";

export class ReviewQueue {
  private readonly store: JsonStore<ActionProposal[]>;
  constructor(dataDir: string) { this.store = new JsonStore(join(dataDir, "review-queue.json"), []); }
  async add(proposal: ActionProposal): Promise<boolean> {
    const values = await this.store.read();
    if (values.some(value => value.id === proposal.id || (value.summary === proposal.summary && value.status === "pending"))) return false;
    values.push(proposal); await this.store.write(values); return true;
  }
  async list(status?: ActionProposal["status"]): Promise<ActionProposal[]> { const values = await this.store.read(); return status ? values.filter(value => value.status === status) : values; }
  async get(id: string): Promise<ActionProposal | undefined> { return (await this.store.read()).find(value => value.id === id); }
  async transition(id: string, status: "approved" | "rejected" | "cancelled", note?: string): Promise<ActionProposal> {
    const values = await this.store.read(); const proposal = values.find(value => value.id === id);
    if (!proposal) throw new Error(`Unknown proposal: ${id}`);
    if (proposal.status !== "pending") throw new Error(`Cannot transition ${proposal.status} proposal.`);
    proposal.status = status; proposal.reviewedAt = new Date().toISOString(); proposal.reviewerNote = note;
    await this.store.write(values); return proposal;
  }
  async markExecuted(id: string): Promise<ActionProposal> {
    const values = await this.store.read(); const proposal = values.find(value => value.id === id);
    if (!proposal) throw new Error(`Unknown proposal: ${id}`);
    if (proposal.status !== "approved") throw new Error("Only approved proposals can be executed.");
    proposal.status = "executed"; await this.store.write(values); return proposal;
  }
}
