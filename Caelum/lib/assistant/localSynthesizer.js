"use strict";
Object.defineProperty(exports, "__esModule", { value: true });
exports.LocalSynthesizer = void 0;
class LocalSynthesizer {
    constructor() {
        this.name = "local-evidence-only";
    }
    async synthesize(question, citations) {
        if (!citations.length)
            return `I do not have enough grounded information to answer “${question}”. I will not guess. Connect or index the relevant source, or enable AI reasoning if it is configured.`;
        const sources = citations.slice(0, 5).map(citation => `• ${citation.title}`).join("\n");
        return `I found potentially relevant sources, but local evidence-only mode cannot reliably synthesize them into an answer. I will not present raw fragments as a conclusion.\n\nRelevant sources found:\n${sources}\n\nFor a reasoned answer, enable AI reasoning on Home. For a known project, ask for its status or project brief to use Caelum’s structured project intelligence.`;
    }
}
exports.LocalSynthesizer = LocalSynthesizer;
