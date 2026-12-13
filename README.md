# AU Compass

**An Evidence-Driven, Self-Updating Banking Knowledge Engine**

*Compile. Verify. Evolve.*

| | |
| --- | --- |
| Hackathon | AUreka 2026 by AU Small Finance Bank |
| Problem statement | PS-01 – AI Discovery Challenge |
| Team | Prompt Pirates |
| Team members | Prakyath Nandigam, Rahul Bind and Chandramuhilan M |

## Overview

AU Compass is a proposed conversational search assistant for banking product information. It will use authorised AU Small Finance Bank content to answer questions with traceable citations, ask for clarification when details are missing, and abstain or point users to official support when evidence is insufficient.

## Core innovations

- **Compile** converts selected product facts and rules into structured, versioned records tied to source excerpts. Executable rules require human approval.
- **Verify** checks material claims, numerical values, and applicability against approved evidence before presenting an answer.
- **Evolve** detects source changes, withdraws affected critical facts, and stages updated knowledge releases for regression testing and approval.

## Proposed stack

The technologies proposed in the [master engineering specification](MASTER_SPEC.md) are pending final team agreement.

| Area | Proposed technologies |
| --- | --- |
| Backend and workers | Python 3.11 or 3.12, FastAPI, Pydantic |
| Storage and retrieval | PostgreSQL, native full-text search, pgvector |
| Frontend | React and TypeScript |
| Local development | Docker Compose and offline fixtures |
| Model providers | Adapters for OpenAI and Amazon Bedrock, with model selection pending evaluation |
| Deployment | One approved AWS compute option, private S3 snapshots, SQS and EventBridge where available, and CloudWatch |

## Development status

Prompt Pirates has been shortlisted for Phase 4. This repository contains the proposed engineering specification and collaboration guidelines. Application development has yet to begin. See [MASTER_SPEC.md](MASTER_SPEC.md) for the design, acceptance criteria, and proposed milestones.

## Collaborating

- Update your local `main` from `origin` before creating a short-lived `feature/...` branch.
- Keep commits focused and open a pull request into `main` for teammate review.
- Run the checks relevant to your change before merging. Keep credentials and the local `references/` directory out of Git.
- Follow [CONTRIBUTING.md](CONTRIBUTING.md) for the full workflow.
