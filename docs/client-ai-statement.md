# How GlobalDev uses AI on your project

<!-- Draft for the delivery lead and legal to review before it is given to any customer. Fill the <...> parts per contract. -->

**Short answer:** AI assists our engineers; people stay accountable for every decision, every merge and every release. You decide whether AI may be used on your project, and how.

## What you decide

| Option | What it means |
|---|---|
| **A: AI allowed** | Our engineers use Claude (Anthropic) on your code under the contract |
| **B: code only** | AI on code; none of your data (production data, documents, personal data) is used. Optionally through <Amazon Bedrock / Google Vertex AI> in <region> |
| **C: no AI** | No AI tools on your code or data |

Your project: **<A | B | C>**, agreed on <date>.

## How your code is handled

- **Provider:** Anthropic Claude through <Claude for Enterprise / Amazon Bedrock / Vertex AI>. Under these terms, your code and prompts are not used to train models. Retention: <per the provider agreement>.
- **Isolation:** AI commands run in a sandbox on the engineer's machine: they can write only inside the project folder and reach only approved network addresses. Secrets (`.env` files, keys) are blocked from being read.
- **Company-wide controls** that engineers cannot switch off: blocked secret files, no force pushes, approved integrations only, usage telemetry off.

## Where people stay in control

- A person approves the requirement, the design and the implementation plan before code is written.
- Every change is tested automatically and checked by an independent AI verifier and an AI review; then a GlobalDev lead reviews and merges it. Nothing is pushed without a recorded review.
- Production deploys, deletions, closing your tickets and anything sent to you are done by a person.
- Your tracker: we read the tickets of the project we work on, and search only within that project; AI never changes a ticket, and we comment only when agreed.

## Records you can ask for

For each change: the requirement (`intent.md`), the spec and test cases, the approved plan, the review result, the test runs, and the AI usage log (time and tokens per change, no personal data). These live in your repository or in a project repository we share with you.

Contact: <delivery lead, email>
