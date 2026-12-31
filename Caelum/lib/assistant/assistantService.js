"use strict";
Object.defineProperty(exports, "__esModule", { value: true });
exports.AssistantService = void 0;
exports.temporalRelevance = temporalRelevance;
const localSynthesizer_1 = require("./localSynthesizer");
const ids_1 = require("../core/ids");
const casualGreeting = /^(?:(?:hey+|hi+|hello+|yo+|sup+|w(?:ha)?t'?s?\s*up|w+s+u+p+|good\s+(?:morning|afternoon|evening)|how(?:'s| is)\s+it\s+going)[\s,!.?]*){1,3}$/i;
const currentIntent = /\b(?:now|today|current(?:ly)?|latest|recent|upcoming|next|priority|priorities|what(?:'s| is) going on|needs? my attention|should i do)\b/i;
const historicalIntent = /\b(?:history|historical|previous|formerly|last (?:week|month|year)|ago|old|sometime|used to|find|recall|remember when)\b/i;
const personalStateConversation = /\b(?:i(?:'m|\s+(?:feel|am feeling|am))\s+(?:(?:a\s+)?(?:little|bit)|quite|very|really|kind of|sort of)?\s*(?:scattered|overwhelmed|stressed|anxious|tired|lost|stuck|confused|low[ -]?energy)|(?:stress(?:ing|es|ed)|overwhelm(?:ing|s|ed))\s+me|help me think|talk (?:this|it) through|need to vent)\b/i;
const explicitPlanningDocument = /\b(?:weekly plan|weekly priorities(?: for this month)?|plan (?:my|this|the) week|monthly plan|plan for this month|pull up my monthly plan)\b/i;
const referentialFollowUp = /^(?:as it is|the exact (?:thing|one|plan)|exactly|verbatim|show me (?:the )?(?:exact|full)|show (?:it|that)|pull (?:it|that) up|give me (?:it|that)(?: exactly)?|what about (?:it|that)|based on (?:it|that)|what should i do (?:first|next)|what is (?:the )?(?:immediate )?next step(?: there| for (?:it|that))?|and (?:it|that)|do (?:it|that))\b/i;
const scheduleLookupIntent = /\b(?:tuition|class|calendar|schedule|appointment|meeting)\b.*\b(?:today|tomorrow|at\s+\d{1,2}(?::\d{2})?\s*(?:am|pm)?)\b|\bwhat (?:tuition|class|meeting)\b/i;
const responseConstraintFollowUp = /^(?:do not|don't|please do not|please don't|keep (?:it|that)|make (?:it|that)|no day-by-day|no schedule)\b/i;
const runtimeQuestion = /\b(?:(?:(?:is|are)\s+)?(?:this|the|my)\s+(?:convo|conversation|chat|app)\s+(?:entirely\s+|fully\s+)?(?:local|private)|where\s+(?:does|is)\s+(?:my\s+)?(?:data|conversation|chat)|what\s+(?:model|provider)\s+(?:are you|is caelum)\s+using|does\s+(?:this|caelum)\s+(?:use|send .* to)\s+(?:groq|openai|gemini)|what\s+(?:can|does)\s+caelum\s+(?:access|store|send))\b/i;
function isCasualGreeting(value) {
    return casualGreeting.test(value.trim());
}
function planningRetrievalQuery(question, now) {
    if (!explicitPlanningDocument.test(question))
        return question;
    const month = now.toLocaleString("en-US", { month: "long", timeZone: "Asia/Kolkata" });
    return `${month} ${now.getFullYear()} Monthly Plan weekly planning protected objectives scorecard`;
}
function resolveConversationQuery(question, conversation) {
    if (!referentialFollowUp.test(question.trim()))
        return question;
    const previous = [...conversation].reverse().find(turn => turn.role === "user" && turn.text.trim());
    return previous ? `${previous.text}\nFollow-up request: ${question}` : question;
}
function activeProjectName(question, conversation) {
    if (!referentialFollowUp.test(question.trim()))
        return;
    const previous = [...conversation].reverse().find(turn => turn.role === "user" && turn.text.trim())?.text ?? "";
    return previous.match(/(?:status|state|update)\s+(?:of|on|for)\s+(.+?)[?.]*$/i)?.[1]?.trim()
        ?? previous.match(/how\s+is\s+(.+?)\s+(?:going|progressing)/i)?.[1]?.trim();
}
function activePersonName(question, conversation) {
    const direct = question.match(/\bwho is ([A-Z][A-Za-z'-]+)\b/i)?.[1];
    if (direct)
        return direct;
    if (!referentialFollowUp.test(question.trim()))
        return;
    const previous = [...conversation].reverse().find(turn => turn.role === "user" && turn.text.trim())?.text ?? "";
    return previous.match(/\bwho is ([A-Z][A-Za-z'-]+)\b/i)?.[1];
}
function associatedProjects(records) {
    const values = new Set();
    for (const record of records) {
        const match = record.text.match(/Associated Projects:\s*\[([^\]]+)\]/i);
        for (const value of match?.[1]?.match(/"([^"]+)"/g) ?? [])
            values.add(value.replaceAll('"', ""));
    }
    return [...values];
}
function isPlanningSource(title) {
    return /\b(?:monthly plan|weekly plan|planning cycle|scorecard|protected objectives?|weekly reflection template)\b/i.test(title);
}
function sourceTime(result) {
    const embedded = [...result.text.matchAll(/\[(\d{4}-\d{2}-\d{2}T[^\]]+)\]/g)]
        .map(match => new Date(match[1])).filter(value => !Number.isNaN(value.getTime()));
    if (embedded.length)
        return new Date(Math.max(...embedded.map(value => value.getTime())));
    const value = new Date(result.observedAt ?? result.indexedAt);
    return Number.isNaN(value.getTime()) ? undefined : value;
}
function historicalWindow(question, now) {
    const daysMatch = question.match(/\b(\d{1,3})\s+days?\s+ago\b/i);
    if (daysMatch) {
        const days = Number(daysMatch[1]), target = now.getTime() - days * 86_400_000;
        return { start: target - 2 * 86_400_000, end: target + 2 * 86_400_000 };
    }
    if (/\b(?:a|one)\s+week\s+ago\b/i.test(question)) {
        const target = now.getTime() - 7 * 86_400_000;
        return { start: target - 2 * 86_400_000, end: target + 2 * 86_400_000 };
    }
    if (/\blast\s+week\b/i.test(question))
        return { start: now.getTime() - 14 * 86_400_000, end: now.getTime() - 4 * 86_400_000 };
    return undefined;
}
function temporalRelevance(question, result, now = new Date()) {
    const time = sourceTime(result);
    if (!time)
        return { factor: .75, freshness: "unknown" };
    const ageDays = Math.max(0, (now.getTime() - time.getTime()) / 86_400_000);
    const freshness = ageDays <= 2 ? "current" : ageDays <= 7 ? "recent" : "historical";
    if (historicalIntent.test(question))
        return { factor: 1, freshness, observedAt: time.toISOString() };
    if (!currentIntent.test(question))
        return { factor: ageDays <= 30 ? 1 : ageDays <= 180 ? .8 : .65, freshness, observedAt: time.toISOString() };
    const factor = ageDays <= 2 ? 1 : ageDays <= 7 ? .6 : ageDays <= 30 ? .2 : ageDays <= 180 ? .08 : .03;
    return { factor, freshness, observedAt: time.toISOString() };
}
function deduplicateCitations(citations) {
    const seen = new Set();
    return citations.filter(citation => {
        const key = citation.uri || citation.sourceId || citation.title.trim().toLowerCase();
        if (seen.has(key))
            return false;
        seen.add(key);
        return true;
    }).map((citation, index) => ({ ...citation, index: index + 1 }));
}
class AssistantService {
    constructor(index, synthesizer = new localSynthesizer_1.LocalSynthesizer(), feedback, runtime = () => ({ reasoningEnabled: false, provider: "local" })) {
        this.index = index;
        this.synthesizer = synthesizer;
        this.feedback = feedback;
        this.runtime = runtime;
    }
    async answer(question, conversation = []) {
        if (!question.trim())
            throw new Error("Question is required.");
        if (isCasualGreeting(question)) {
            const answer = await this.synthesizer.synthesize(question, [], conversation);
            return { id: (0, ids_1.newId)(), answer, citations: [], confidence: .95, provider: this.synthesizer.name, limitations: [] };
        }
        if (personalStateConversation.test(question) || conversation.slice(-4).some(turn => turn.role === "user" && personalStateConversation.test(turn.text))) {
            const answer = await this.synthesizer.synthesize(question, [], conversation);
            return { id: (0, ids_1.newId)(), answer, citations: [], confidence: .9, provider: this.synthesizer.name, limitations: [] };
        }
        if (responseConstraintFollowUp.test(question.trim()) && conversation.length) {
            const answer = await this.synthesizer.synthesize(question, [], conversation);
            return { id: (0, ids_1.newId)(), answer, citations: [], confidence: .95, provider: this.synthesizer.name, limitations: [] };
        }
        if (runtimeQuestion.test(question)) {
            const state = this.runtime();
            const answer = state.reasoningEnabled
                ? `Not entirely. Caelum's app, memory database, retrieval, and safety logic run locally on this computer. AI reasoning is currently enabled through ${state.provider}, so a question and the selected source excerpts needed to answer it are sent to that provider. The visible chat is held in this browser session and is not automatically saved as personal memory. Turn Reasoning off on Home to prevent chat answers from using an external model.`
                : "Yes for the current session. Caelum's app, memory database, retrieval, and deterministic responses are running locally, and external AI reasoning is off. The visible chat is held in this browser session and is not automatically saved as personal memory.";
            return { id: (0, ids_1.newId)(), answer, citations: [], confidence: 1, provider: "local-system", limitations: [] };
        }
        const effectiveQuestion = resolveConversationQuery(question, conversation), projectName = activeProjectName(question, conversation), personName = activePersonName(question, conversation), directPersonQuestion = /\bwho is\b/i.test(question);
        const boosts = await this.feedback?.sourceBoosts() ?? {}, now = new Date(), window = historicalWindow(effectiveQuestion, now), planningRequest = explicitPlanningDocument.test(effectiveQuestion);
        const initialResults = await this.index.search(planningRetrievalQuery(effectiveQuestion, now), 40);
        const personRecords = personName ? (await this.index.all()).filter(result => result.title.toLowerCase() === personName.toLowerCase()).map(result => ({ ...result, score: 10, matchedTerms: [personName] })) : [];
        const personProjects = associatedProjects(personRecords);
        const relatedProjectRecords = personProjects.length ? (await this.index.all()).filter(result => personProjects.some(project => result.title.toLowerCase().includes(project.toLowerCase())) && !/communication export|email/i.test(result.title)).map(result => ({ ...result, score: 8, matchedTerms: personProjects })) : [];
        const planningResults = initialResults.filter(result => isPlanningSource(result.title) && !/communication export|email/i.test(result.title));
        const scheduleRequest = scheduleLookupIntent.test(effectiveQuestion);
        const scheduleResults = initialResults.filter(result => /\b(?:calendar|schedule|routine|tuition|daily state)\b/i.test(result.title) && !/communication export|email/i.test(result.title));
        const projectResults = projectName ? initialResults.filter(result => result.title.toLowerCase().includes(projectName.toLowerCase()) && !/communication export|email/i.test(result.title)) : [];
        const sourceFiltered = directPersonQuestion && personRecords.length ? personRecords : personName && referentialFollowUp.test(question.trim()) && personRecords.length ? [...personRecords, ...relatedProjectRecords] : projectResults.length ? projectResults : planningRequest && planningResults.length ? planningResults : scheduleRequest ? scheduleResults : initialResults;
        let finalSources = sourceFiltered;
        if (/\bwho is [A-Z][A-Za-z'-]+\b/i.test(question) && personRecords.length)
            finalSources = personRecords.filter(result => result.title.toLowerCase() === personName.toLowerCase());
        const results = finalSources.map(result => {
            const temporal = temporalRelevance(effectiveQuestion, result);
            return {
                ...result,
                score: result.score * (1 + (boosts[result.sourceId] ?? 0)) * temporal.factor,
                freshness: temporal.freshness,
                sourceObservedAt: temporal.observedAt
            };
        }).filter(result => { if (!window)
            return true; const time = result.sourceObservedAt ? Date.parse(result.sourceObservedAt) : NaN; return Number.isFinite(time) && time >= window.start && time <= window.end; }).sort((a, b) => b.score - a.score).slice(0, 8);
        let citations = deduplicateCitations(results.map((result, position) => ({
            index: position + 1, sourceId: result.sourceId, title: result.title, uri: result.uri,
            excerpt: result.text.slice(0, 1200), score: result.score,
            observedAt: result.sourceObservedAt, freshness: result.freshness
        })));
        if (personName && /\bwho is\b/i.test(question))
            citations = deduplicateCitations(citations.filter(item => item.title.toLowerCase() === personName.toLowerCase()));
        if (personName && referentialFollowUp.test(question.trim()))
            citations = deduplicateCitations(citations.filter(item => item.title.toLowerCase() === personName.toLowerCase() || personProjects.some(project => item.title.toLowerCase().includes(project.toLowerCase()))));
        const answer = await this.synthesizer.synthesize(question, citations, conversation);
        const confidence = citations.length ? Math.min(.95, .45 + Math.min(.4, citations[0].score / 10) + Math.min(.1, citations.length * .02)) : .15;
        return { id: (0, ids_1.newId)(), answer, citations, confidence, provider: this.synthesizer.name, limitations: citations.length ? [] : ["No matching indexed context was available."] };
    }
}
exports.AssistantService = AssistantService;
