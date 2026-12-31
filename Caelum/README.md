# Caelum · Offline edition

Caelum started as a personal assistant for my files and apps. After unintended emails, I wanted to examine a specific boundary. If I allow the assistant to prepare a draft, should a request to send it pass the same check?

## Run it

From the repository root, use Node.js 22. No packages or accounts are needed for this demo.

```sh
node Caelum/demo.cjs
```

The runner uses two fictional notes and an isolated temporary queue. It exercises the following source paths.

1. The [search index](src/memory/semanticIndex.ts) and [assistant](src/assistant/assistantService.ts) retrieve a workshop note and check the citation.
2. The [planner](src/planning/planner.ts) schedules tasks against a 45-minute budget.
3. The [router](src/commands/commandRouter.ts) distinguishes drafting from sending. The [proposal factory](src/email/proposalFactory.ts) assigns different risk levels. The [queue](src/review/reviewQueue.ts) suppresses duplicate pending requests.
4. The [policy](src/security/policyEngine.ts) evaluates each request before and after simulated approval. A draft-only grant still blocks sending. [See the result](../RESULTS.md#caelum).

This is the source for the offline edition. It has no delivery adapter, private inbox, account integration or live computer control. The test exercises current behaviour and cannot explain the cause of the earlier incident. The browser preview runs the same router and policy with a small synthetic proposal. The Node runner builds the full proposal and uses the queue.

## Rebuild from TypeScript

The included JavaScript in lib is compiled from src. To regenerate it with TypeScript, run

```sh
cd Caelum
npm install
npm run build
npm run demo
```

I used ChatGPT for debugging and considering alternative implementations. Codex isolated the offline modules and wrote the demonstration runner and synthetic inputs.
