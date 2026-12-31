"use strict";
Object.defineProperty(exports, "__esModule", { value: true });
exports.routeCommand = routeCommand;
function numberAfter(value, label) { const match = value.match(new RegExp(`\\b${label}\\s*(?:is|was|:|=)?\\s*(\\d+(?:\\.\\d+)?)`, "i")); return match ? Number(match[1]) : undefined; }
function parseDailyCheckIn(value) { if (!/^(?:daily\s+)?check[ -]?in\b/i.test(value))
    return; const sleep = numberAfter(value, "(?:sleep|slept)"); const energy = numberAfter(value, "energy"); const stress = numberAfter(value, "stress"); const motivation = numberAfter(value, "motivation"); const protein = numberAfter(value, "protein"); const gymMatch = value.match(/\bgym\s*(?:is|was|:|=)?\s*(planned|completed|done|rest(?:\s+day)?|missed)\b/i); const missing = [sleep === undefined && "sleep", energy === undefined && "energy", stress === undefined && "stress", motivation === undefined && "motivation", !gymMatch && "gym status"].filter(Boolean); if (missing.length)
    return { kind: "clarification", message: `Complete the check-in with ${missing.join(", ")}. Example: check in sleep 7.5, energy 3, stress 2, motivation 4, gym completed, protein 120.` }; const gymRaw = gymMatch[1].toLowerCase(); const gym = gymRaw === "done" ? "completed" : gymRaw.startsWith("rest") ? "rest" : gymRaw; const noteMatch = value.match(/\bnote\s*(?:is|:|=)?\s*(.+)$/i); return { kind: "daily_checkin", value: { sleepHours: sleep, energy: energy, stress: stress, motivation: motivation, gym, proteinGrams: protein, note: noteMatch?.[1]?.trim() } }; }
function routeCommand(input) {
    const value = input.trim();
    if (!value)
        return { kind: "clarification", message: "Enter a command or question." };
    const checkIn = parseDailyCheckIn(value);
    if (checkIn)
        return checkIn;
    const projectBrief = value.match(/^(?:(?:(?:give|show|tell)\s+me\s+)?(?:what(?:'s| is)\s+)?(?:(?:the|an)\s+)?(?:current\s+)?(?:status|state|update)\s+(?:of|on|for)|project\s+brief(?:\s+for)?)\s+(.+?)[?.]*$/i);
    if (projectBrief)
        return { kind: "project_brief", query: projectBrief[1].trim() };
    const projectProgress = value.match(/^how\s+is\s+(.+?)\s+(?:going|progressing)[?.]*$/i);
    if (projectProgress)
        return { kind: "project_brief", query: projectProgress[1].trim() };
    const focusWithProject = value.match(/^(?:start|begin)\s+(?:a\s+)?(\d+)\s*(?:minute|min)\s+focus(?:\s+block)?\s+on\s+(.+?)\s+(?:to|for)\s+(.+)$/i);
    if (focusWithProject)
        return { kind: "focus_start", durationMinutes: Number(focusWithProject[1]), project: focusWithProject[2].trim(), intention: focusWithProject[3].trim() };
    const focus = value.match(/^(?:start|begin)\s+(?:a\s+)?(\d+)\s*(?:minute|min)\s+focus(?:\s+block)?\s+(?:to|for)\s+(.+)$/i);
    if (focus)
        return { kind: "focus_start", durationMinutes: Number(focus[1]), intention: focus[2].trim() };
    if (/^(?:complete|finish|end)\s+(?:the\s+)?focus(?:\s+block|\s+session)?$/i.test(value))
        return { kind: "focus_end", status: "completed" };
    if (/^(?:cancel|stop)\s+(?:the\s+)?focus(?:\s+block|\s+session)?$/i.test(value))
        return { kind: "focus_end", status: "cancelled" };
    if (/\b(?:monthly reflection|review my month|how did my month go|monthly scorecard|plan next month)\b/i.test(value))
        return { kind: "monthly_reflection" };
    if (/\b(?:how did my week go|review my week|weekly reflection|reflect on (?:my|this) week|what moved this week)\b/i.test(value))
        return { kind: "weekly_reflection" };
    if (/\bwhat should i do about (?:that|it|this)\b/i.test(value))
        return { kind: "question" };
    if (/\b(?:what should i (?:do|focus on|work on)|plan (?:my|the rest of my) day|today'?s (?:plan|priorities|briefing)|daily (?:plan|briefing)|brief me|what matters today|what needs my attention|what are my priorities|(?:current|today(?:'s)?)\s+(?:priorities|focus)|priorities\s+(?:right now|as of today))\b/i.test(value)) {
        const lowEnergy = /\b(?:low[ -]?energy|tired|exhausted|drained)\b/i.test(value), avoidOverload = /\b(?:not|don'?t|do not|avoid)\s+(?:want\s+)?(?:an?\s+)?overload|realistic|gentle|light\s+plan/i.test(value), planRequest = /\b(?:plan|what should i (?:do|focus on|work on))\b/i.test(value);
        return lowEnergy || avoidOverload || planRequest ? { kind: "briefing", lowEnergy, avoidOverload, planRequest } : { kind: "briefing" };
    }
    const find = value.match(/^(?:(?:i\s+want\s+you\s+to|can\s+you|please)\s+)?(?:find|search(?:\s+for)?)\s+(?:me\s+)?(?:my\s+)?(?:files?\s+(?:for\s+)?)?(.+)$/i);
    if (find) {
        const raw = find[1].trim();
        const described = raw.match(/\bwith\s+(.+?)\s+in\s+(?:the\s+)?(?:file\s*)?name\b/i)?.[1] ?? raw.match(/\b(?:named|called)\s+["']?(.+?)["']?(?:\s+(?:on|in|from)\s+my\s+(?:laptop|computer|pc))?[?.]*$/i)?.[1];
        const query = (described ?? raw).trim().replace(/^\s*(?:an?|the)\s+/i, "").replace(/^(?:file|document)\s*(?:about|for|named|called)?\s*/i, "").replace(/\s+(?:in|on|from)\s+my\s+(?:laptop|computer|pc).*$/i, "").replace(/\s+(?:that|which)\s+.*$/i, "").replace(/\s+files?$/i, "").replace(/[?.]+$/g, "").trim();
        return query.length >= 2 ? { kind: "read", tool: "files.search", args: { query } } : { kind: "clarification", message: "Tell me what file or document to search for." };
    }
    const app = value.match(/^(?:open|launch|start)\s+(?:microsoft\s+)?(word|notepad|calculator|calc)$/i);
    if (app)
        return { kind: "proposal", tool: "apps.launch", args: { app: app[1].toLowerCase() === "calc" ? "calculator" : app[1].toLowerCase() } };
    const web = value.match(/^(?:open|visit|browse to)\s+(https?:\/\/\S+)$/i);
    if (web)
        return { kind: "proposal", tool: "browser.open", args: { url: web[1] } };
    const research = value.match(/^(?:research|read|summarize)\s+(https?:\/\/\S+)$/i);
    if (research)
        return { kind: "research", url: research[1] };
    const path = value.match(/^(?:open|show)\s+([a-zA-Z]:[\\/].+)$/);
    if (path)
        return { kind: "proposal", tool: "files.open", args: { path: path[1].trim().replace(/^"|"$/g, "") } };
    const doc = value.match(/^create\s+(?:a\s+)?(?:word\s+)?document\s+(?:at\s+)?"([^"]+\.docx)"(?:\s+title[d]?\s+"([^"]+)")?(?:\s+with\s+content\s+"([\s\S]+)")?$/i);
    if (doc) {
        if (!doc[3])
            return { kind: "clarification", message: "Provide the document content before I create the proposal." };
        return { kind: "proposal", tool: "documents.create_docx", args: { path: doc[1], title: doc[2] ?? "Untitled", content: doc[3] } };
    }
    const email = value.match(/^(draft|send)\s+(?:an\s+)?email\s+to\s+([^\s]+)\s+subject\s+"([^"]+)"\s+body\s+"([\s\S]+)"$/i);
    if (email)
        return { kind: "email_proposal", action: email[1].toLowerCase() === "draft" ? "gmail.create_draft" : "gmail.send", content: { to: email[2].split(",").map(item => item.trim()).filter(Boolean), cc: [], subject: email[3], body: email[4] } };
    if (/^(?:open|launch|start|create|delete|send|write|move|rename)\b/i.test(value))
        return { kind: "clarification", message: "I recognized an action request but need a supported app, allowed path, URL, or complete Word-document command." };
    return { kind: "question" };
}
