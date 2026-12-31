export interface AssistantCitation { index: number; sourceId:string; title: string; uri?: string; excerpt: string; score: number; observedAt?:string; freshness?:"current"|"recent"|"historical"|"unknown"; }
export interface AssistantAnswer { id:string; answer: string; citations: AssistantCitation[]; confidence: number; provider: string; limitations: string[]; }
export interface ConversationTurn {role:"user"|"assistant";text:string;}
export interface AnswerSynthesizer { readonly name: string; synthesize(question: string, citations: AssistantCitation[], conversation?:ConversationTurn[]): Promise<string>; }
