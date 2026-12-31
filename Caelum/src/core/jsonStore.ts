import { mkdir, readFile, rename, writeFile } from "node:fs/promises";
import { dirname } from "node:path";
import {randomUUID} from "node:crypto";

const wait=(milliseconds:number)=>new Promise(resolve=>setTimeout(resolve,milliseconds));

export class JsonStore<T> {
  constructor(private readonly path: string, private readonly initial: T) {}

  async read(): Promise<T> {
    try { return JSON.parse(await readFile(this.path, "utf8")) as T; }
    catch (error) {
      if ((error as NodeJS.ErrnoException).code === "ENOENT") return structuredClone(this.initial);
      throw error;
    }
  }

  async write(value: T): Promise<void> {
    await mkdir(dirname(this.path), { recursive: true });
    const temporary = `${this.path}.${process.pid}.${randomUUID()}.tmp`;
    await writeFile(temporary, `${JSON.stringify(value, null, 2)}\n`, "utf8");
    let lastError:unknown;
    for(let attempt=0;attempt<8;attempt++)try{await rename(temporary,this.path);return;}catch(error){lastError=error;const code=(error as NodeJS.ErrnoException).code;if(!["EPERM","EACCES","EBUSY"].includes(code??""))throw error;await wait(40*2**attempt);}
    throw lastError;
  }
}
