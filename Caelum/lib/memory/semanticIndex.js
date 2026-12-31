"use strict";
Object.defineProperty(exports, "__esModule", { value: true });
exports.SemanticIndex = void 0;
const node_path_1 = require("node:path");
const jsonStore_1 = require("../core/jsonStore");
const ids_1 = require("../core/ids");
const stopWords = new Set(["the", "and", "for", "that", "this", "with", "what", "when", "where", "which", "who", "why", "how", "is", "are", "was", "were", "to", "of", "in", "on", "at", "a", "an", "my"]);
const words = (text) => (text.toLowerCase().match(/[a-z0-9]{2,}/g) ?? []).filter(word => !stopWords.has(word));
const frequencies = (text) => { const map = new Map(); for (const word of words(text))
    map.set(word, (map.get(word) ?? 0) + 1); return map; };
class SemanticIndex {
    constructor(dataDir) { this.store = new jsonStore_1.JsonStore((0, node_path_1.join)(dataDir, "search-index.json"), []); }
    async upsert(input) {
        const values = await this.store.read();
        const id = (0, ids_1.fingerprint)({ sourceId: input.sourceId, contentHash: input.contentHash }).slice(0, 32);
        const existing = values.find(value => value.id === id);
        if (existing) {
            if (existing.title !== input.title || existing.uri !== input.uri || existing.observedAt !== input.observedAt) {
                existing.title = input.title;
                existing.uri = input.uri;
                existing.observedAt = input.observedAt;
                await this.store.write(values);
            }
            return false;
        }
        const stale = values.filter(value => value.sourceId === input.sourceId);
        for (const value of stale)
            values.splice(values.indexOf(value), 1);
        values.push({ ...input, id, indexedAt: new Date().toISOString() });
        await this.store.write(values);
        return true;
    }
    async search(query, limit = 8) {
        const documents = await this.store.read();
        const queryTerms = [...new Set(words(query))];
        if (!queryTerms.length)
            return [];
        const documentFrequency = new Map();
        for (const term of queryTerms)
            documentFrequency.set(term, documents.filter(document => words(document.text).includes(term)).length);
        return documents.map(document => {
            const tf = frequencies(document.text);
            const matchedTerms = queryTerms.filter(term => tf.has(term));
            const score = matchedTerms.reduce((sum, term) => sum + (1 + Math.log(tf.get(term) ?? 1)) * (Math.log((documents.length + 1) / ((documentFrequency.get(term) ?? 0) + 1)) + 1) + (document.title.toLowerCase().includes(term) ? 3 : 0), 0);
            return { ...document, score, matchedTerms };
        }).filter(result => result.score > 0).sort((a, b) => b.score - a.score).slice(0, limit);
    }
    async count() { return (await this.store.read()).length; }
    async all() { return this.store.read(); }
}
exports.SemanticIndex = SemanticIndex;
