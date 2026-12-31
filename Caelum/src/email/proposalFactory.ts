import { newId } from "../core/ids";
import type { ActionProposal } from "../domain/types";
import type { EmailAction,EmailContent } from "./types";
import { validateEmailContent } from "./mime";
export function createEmailProposal(action:EmailAction,content:EmailContent):ActionProposal{validateEmailContent(content);return{id:newId(),action:"execute_tool",summary:`${action==="gmail.create_draft"?"Create Gmail draft":"Send email"} to ${content.to.join(", ")}: ${content.subject}`,targetType:"external_action",payload:{tool:action,args:content},riskTier:action==="gmail.create_draft"?2:3,reversible:action==="gmail.create_draft",evidence:[],requiresApproval:true,status:"pending",createdAt:new Date().toISOString()};}
