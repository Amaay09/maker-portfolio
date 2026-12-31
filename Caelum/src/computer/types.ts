import type { RiskTier } from "../domain/types";
export type ComputerToolName = "files.search" | "files.open" | "apps.launch" | "browser.open" | "files.write_text" | "documents.create_docx";
export interface ComputerToolDefinition { name: ComputerToolName; description: string; riskTier: RiskTier; reversible: boolean; argumentSchema: Record<string, string>; }
export interface ComputerToolResult { tool: ComputerToolName; success: boolean; summary: string; data?: unknown; verified: boolean; }
