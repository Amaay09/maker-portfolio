"use strict";
Object.defineProperty(exports, "__esModule", { value: true });
exports.JsonStore = void 0;
const promises_1 = require("node:fs/promises");
const node_path_1 = require("node:path");
const node_crypto_1 = require("node:crypto");
const wait = (milliseconds) => new Promise(resolve => setTimeout(resolve, milliseconds));
class JsonStore {
    constructor(path, initial) {
        this.path = path;
        this.initial = initial;
    }
    async read() {
        try {
            return JSON.parse(await (0, promises_1.readFile)(this.path, "utf8"));
        }
        catch (error) {
            if (error.code === "ENOENT")
                return structuredClone(this.initial);
            throw error;
        }
    }
    async write(value) {
        await (0, promises_1.mkdir)((0, node_path_1.dirname)(this.path), { recursive: true });
        const temporary = `${this.path}.${process.pid}.${(0, node_crypto_1.randomUUID)()}.tmp`;
        await (0, promises_1.writeFile)(temporary, `${JSON.stringify(value, null, 2)}\n`, "utf8");
        let lastError;
        for (let attempt = 0; attempt < 8; attempt++)
            try {
                await (0, promises_1.rename)(temporary, this.path);
                return;
            }
            catch (error) {
                lastError = error;
                const code = error.code;
                if (!["EPERM", "EACCES", "EBUSY"].includes(code ?? ""))
                    throw error;
                await wait(40 * 2 ** attempt);
            }
        throw lastError;
    }
}
exports.JsonStore = JsonStore;
