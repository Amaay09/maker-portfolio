"use strict";
Object.defineProperty(exports, "__esModule", { value: true });
exports.fingerprint = exports.newId = void 0;
const node_crypto_1 = require("node:crypto");
const newId = () => (0, node_crypto_1.randomUUID)();
exports.newId = newId;
const fingerprint = (value) => (0, node_crypto_1.createHash)("sha256").update(JSON.stringify(value)).digest("hex");
exports.fingerprint = fingerprint;
