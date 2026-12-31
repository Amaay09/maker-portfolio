"use strict";
Object.defineProperty(exports, "__esModule", { value: true });
exports.findConflicts = findConflicts;
function findConflicts(events) { const sorted = [...events].sort((a, b) => a.start.localeCompare(b.start)); const conflicts = []; for (let i = 0; i < sorted.length; i++)
    for (let j = i + 1; j < sorted.length; j++) {
        const first = sorted[i], second = sorted[j];
        if (Date.parse(second.start) >= Date.parse(first.end))
            break;
        const overlap = Math.min(Date.parse(first.end), Date.parse(second.end)) - Math.max(Date.parse(first.start), Date.parse(second.start));
        if (overlap > 0)
            conflicts.push({ first, second, overlapMinutes: Math.round(overlap / 60000) });
    } return conflicts; }
