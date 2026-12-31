import { join } from "node:path";
import { JsonStore } from "../core/jsonStore";
import { fingerprint } from "../core/ids";

export interface SearchChunk { id: string; sourceId: string; title: string; uri?: string; text: string; contentHash: string; indexedAt: string; observedAt?:string; }
export interface SearchResult extends SearchChunk { score: number; matchedTerms: string[]; }

const stopWords = new Set(["the","and","for","that","this","with","what","when","where","which","who","why","how","is","are","was","were","to","of","in","on","at","a","an","my"]);
const words = (text: string): string[] => (text.toLowerCase().match(/[a-z0-9]{2,}/g) ?? []).filter(word => !stopWords.has(word));
const frequencies = (text: string): Map<string, number> => { const map = new Map<string, number>(); for (const word of words(text)) map.set(word, (map.get(word) ?? 0) + 1); return map; };

export class SemanticIndex {
  private readonly store: JsonStore<SearchChunk[]>;
  constructor(dataDir: string) { this.store = new JsonStore(join(dataDir, "search-index.json"), []); }
  async upsert(input: Omit<SearchChunk, "id" | "indexedAt">): Promise<boolean> {
    const values = await this.store.read(); const id = fingerprint({ sourceId: input.sourceId, contentHash: input.contentHash }).slice(0, 32);
    const existing = values.find(value => value.id === id);
    if (existing) { if (existing.title !== input.title || existing.uri !== input.uri || existing.observedAt !== input.observedAt) { existing.title = input.title; existing.uri = input.uri; existing.observedAt=input.observedAt; await this.store.write(values); } return false; }
    const stale = values.filter(value => value.sourceId === input.sourceId); for (const value of stale) values.splice(values.indexOf(value), 1);
    values.push({ ...input, id, indexedAt: new Date().toISOString() }); await this.store.write(values); return true;
  }
  async search(query: string, limit = 8): Promise<SearchResult[]> {
    const documents = await this.store.read(); const queryTerms = [...new Set(words(query))]; if (!queryTerms.length) return [];
    const documentFrequency = new Map<string, number>();
    for (const term of queryTerms) documentFrequency.set(term, documents.filter(document => words(document.text).includes(term)).length);
    return documents.map(document => {
      const tf = frequencies(document.text); const matchedTerms = queryTerms.filter(term => tf.has(term));
      const score = matchedTerms.reduce((sum, term) => sum + (1 + Math.log(tf.get(term) ?? 1)) * (Math.log((documents.length + 1) / ((documentFrequency.get(term) ?? 0) + 1)) + 1) + (document.title.toLowerCase().includes(term) ? 3 : 0), 0);
      return { ...document, score, matchedTerms };
    }).filter(result => result.score > 0).sort((a, b) => b.score - a.score).slice(0, limit);
  }
  async count(): Promise<number> { return (await this.store.read()).length; }
  async all(): Promise<SearchChunk[]> { return this.store.read(); }
}
