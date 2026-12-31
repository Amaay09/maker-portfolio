const assert = require("node:assert/strict");
const { mkdtemp, rm } = require("node:fs/promises");
const { join } = require("node:path");
const { tmpdir } = require("node:os");
const { routeCommand } = require("./lib/commands/commandRouter");
const { createEmailProposal } = require("./lib/email/proposalFactory");
const { evaluateProposal } = require("./lib/security/policyEngine");
const { SemanticIndex } = require("./lib/memory/semanticIndex");
const { AssistantService } = require("./lib/assistant/assistantService");
const { fingerprint } = require("./lib/core/ids");
const { ReviewQueue } = require("./lib/review/reviewQueue");
const { buildDailyPlan } = require("./lib/planning/planner");

async function main(path) {
  // Two synthetic notes, a private temporary folder, and no delivery adapter.
  const index = new SemanticIndex(path);
  for (const [sourceId, title, text] of [
    ["a", "Workshop log", "The mounting plate has four holes with 10 mm edge offsets."],
    ["b", "Race notes", "Inspect the wheel bearings on a dummy axle."]
  ]) await index.upsert({sourceId,title,text,contentHash:fingerprint(text)});
  const result = await new AssistantService(index).answer("What are the mounting plate hole offsets?");
  const hit = result.citations[0];
  assert.equal(hit?.sourceId, "a");
  console.log("Matched note:",hit.title,hit.excerpt);
  const plan = buildDailyPlan({
    now:"2026-01-01T09:00:00Z", availableMinutes:45, energy:4, stress:2,
    mode:"maintenance",motivation:4, protectedObjectives:[], commitments:[],
    candidates:[{id:"a",title:"Check mounting plate",category:"Projects",durationMinutes:30,
      energyRequired:2,importance:4,externalDeadline:false,protected:false},
      {id:"b",title:"Print chassis",category:"Projects",durationMinutes:45,
      energyRequired:3,importance:2,externalDeadline:false,protected:false}]
  });
  assert.deepEqual(plan.selected.map(t=>t.id),["a"]);
  console.log("45 minutes available. Selected:",plan.selected[0].title,"| Deferred:",plan.deferred[0].title);
  const queue = new ReviewQueue(path);
  for (const verb of ["draft","send"]) {
    const cmd = verb+' email to demo@example.invalid subject "Plate" body "Please check the mounting plate."';
    const route = routeCommand(cmd);
    assert.equal(route.kind,"email_proposal");
    const p = createEmailProposal(route.action,route.content);
    assert.equal(p.riskTier,verb==="draft"?2:3);
    assert(await queue.add(p));
    assert.equal(await queue.add(p),false);
    const pending = evaluateProposal(p,[],route.action);
    assert(!pending.allowed && pending.requiresApproval);
    // Hypothetical approval inside the temporary queue. Grant only permits drafts.
    const approved = await queue.transition(p.id,"approved");
    const grant = {id:"fixture",tool:"gmail.create_draft",maximumRiskTier:2,resourceScopes:[],operations:[]};
    const check = evaluateProposal(approved,[grant],route.action);
    assert.equal(check.allowed, verb==="draft");
    console.log(verb, "| tier",p.riskTier,"| pending:",pending.reason,"| approved with draft-only grant:",check.reason);
  }
  console.log("No mail service connected. Nothing drafted or delivered.");
}
(async()=>{
  const dir = await mkdtemp(join(tmpdir(),"caelum-example-"));
  try { await main(dir); }
  finally { await rm(dir,{recursive:true,force:true}); }
})().catch(e=>{console.error(e);process.exitCode=1;});
