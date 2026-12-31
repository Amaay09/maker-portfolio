"use strict";
Object.defineProperty(exports, "__esModule", { value: true });
exports.validateEmailContent = validateEmailContent;
exports.buildMimeMessage = buildMimeMessage;
const emailPattern = /^[^\s@<>]+@[^\s@<>]+\.[^\s@<>]+$/;
function validateEmailContent(input) { if (!input.to.length)
    throw new Error("At least one recipient is required."); for (const address of [...input.to, ...input.cc])
    if (!emailPattern.test(address) || /[\r\n]/.test(address))
        throw new Error(`Invalid email address: ${address}`); if (!input.subject.trim() || input.subject.length > 500 || /[\r\n]/.test(input.subject))
    throw new Error("Email subject is invalid."); if (!input.body.trim() || Buffer.byteLength(input.body, "utf8") > 200_000)
    throw new Error("Email body must contain 1–200,000 UTF-8 bytes."); }
function buildMimeMessage(input) { validateEmailContent(input); const headers = [`To: ${input.to.join(", ")}`, ...(input.cc.length ? [`Cc: ${input.cc.join(", ")}`] : []), `Subject: ${input.subject}`, "MIME-Version: 1.0", "Content-Type: text/plain; charset=UTF-8", "Content-Transfer-Encoding: 8bit", "", input.body]; return Buffer.from(headers.join("\r\n"), "utf8").toString("base64url"); }
